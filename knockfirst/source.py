"""Where the files come from: a GitHub repo read over the GitHub REST API (nothing is cloned) or a local folder.

Both sources expose the same three things: the list of paths, the text of one path, and a link to a line.

Every request goes to api.github.com, one at a time. File text comes from the contents endpoint, not from
raw.githubusercontent.com. With an ETag cache, a file that did not change since the last run costs a
conditional request, and GitHub does not count an authenticated 304 against the primary rate limit:
https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api
"""

import http.client
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

API = "https://api.github.com"
RAW_MEDIA = "application/vnd.github.raw+json"
MAX_FILE_BYTES = 512_000
MAX_TREE_BYTES = 64_000_000  # GitHub caps a recursive tree at 100k entries (about 20 MB) and marks it truncated
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".tox"}


class SourceError(Exception):
    pass


class RateLimited(SourceError):
    """GitHub said stop for this token (quota or secondary limit). Different from a 403 about one repo."""


API_HOST = "api.github.com"
# GitHub rules: owner is 1 to 39 letters, digits or single hyphens; repo is letters, digits, "-", "_" and ".".
OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}"
REPO_NAME = r"(?!\.{1,2}\Z)[A-Za-z0-9._-]{1,100}"
SLUG = re.compile(rf"\A{OWNER}/{REPO_NAME}\Z")


def parse_slug(target):
    """owner/repo from "owner/repo", "github.com/owner/repo" or a https GitHub URL. None if it is anything else."""
    if not isinstance(target, str):
        return None
    t = target.strip()
    for prefix in ("https://github.com/", "http://github.com/", "github.com/"):
        if t.startswith(prefix):
            t = "/".join(t[len(prefix):].strip("/").split("/")[:2])
            break
    if t.endswith(".git"):
        t = t[:-4]
    return t if SLUG.match(t) else None


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only inside api.github.com (renamed repos), so the token never goes to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or parsed.netloc.lower() not in (API_HOST, API_HOST + ":443"):
            raise urllib.error.HTTPError(newurl, code, f"refused redirect to {parsed.hostname}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameHostRedirect)


def _open(request, timeout=30):
    return _OPENER.open(request, timeout=timeout)


class ETagCache:
    """Remembers the ETag and body of each API answer so the next run can ask "changed since?".

    Kept in a JSON file. Bodies are stored as text, so only use it for JSON and text files.
    """

    def __init__(self, path=None):
        self.path = path
        self.entries = {}
        self.hits = 0
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    self.entries = json.load(fh)
            except (OSError, ValueError):
                self.entries = {}

    def get(self, url):
        return self.entries.get(url)

    def put(self, url, etag, body):
        try:
            self.entries[url] = {"etag": etag, "body": body.decode("utf-8")}
        except UnicodeDecodeError:
            pass

    def save(self):
        if not self.path:
            return
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.entries, fh)
        os.replace(tmp, self.path)


_CACHE = ETagCache()
STATS = {"requests": 0, "not_modified": 0}


def use_cache(cache):
    """Share one ETag cache across every request of a run (the directory build does this)."""
    global _CACHE
    _CACHE = cache


def _get(url, token=None, accept="application/vnd.github+json", retries=3, limit=MAX_FILE_BYTES, shrink=None,
         cache=True):
    """Fetch an API URL. Returns None on 404 and at most limit + 1 bytes, so callers can tell a file was too big.

    shrink, if given, turns the body into the smaller bytes that are cached and returned.
    """
    if not url.startswith(API + "/"):
        raise SourceError(f"refusing to fetch {url}: only {API} is used")
    headers = {"User-Agent": f"knockfirst/{__version__}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    key = f"{accept} {url}"
    cached = _CACHE.get(key) if cache else None
    if cached:
        headers["If-None-Match"] = cached["etag"]
    last = None
    for attempt in range(retries):
        STATS["requests"] += 1
        try:
            with _open(urllib.request.Request(url, headers=headers), timeout=30) as resp:
                body = resp.read(limit + 1)
                expected = resp.headers.get("Content-Length")
                if expected and len(body) <= limit and len(body) != int(expected):
                    raise ConnectionError(f"short read: {len(body)} of {expected} bytes")
                etag = resp.headers.get("ETag")
                if shrink and len(body) <= limit:
                    body = shrink(body)
                if cache and etag and len(body) <= limit:
                    _CACHE.put(key, etag, body)
                return body
        except urllib.error.HTTPError as err:
            if err.code == 304 and cached:
                STATS["not_modified"] += 1
                _CACHE.hits += 1
                return cached["body"].encode("utf-8")
            if err.code == 404:
                return None
            hdrs = err.headers or {}
            text = ""
            if err.code == 403:
                try:
                    text = (err.read(2000) or b"").decode("utf-8", "replace").lower()
                except Exception:
                    text = ""
            limited = err.code == 429 or (err.code == 403 and (
                hdrs.get("x-ratelimit-remaining") == "0" or hdrs.get("retry-after") is not None
                or "rate limit" in text))
            if err.code == 401 or limited:
                raise RateLimited(
                    f"GitHub API said {err.code} for {url}. Unauthenticated calls are limited to 60 per hour; "
                    "set GITHUB_TOKEN or pass --token. If it says secondary rate limit, wait a few minutes.") from err
            if err.code == 403:
                raise SourceError(f"GitHub API said 403 for {url} (this repo is blocked or not readable)") from err
            last = err
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as err:
            last = err
        time.sleep(1.5 * (attempt + 1))
    raise SourceError(f"could not fetch {url}: {last}")


def _pick(item, fields):
    out = {}
    for f in fields:
        head, _, rest = f.partition(".")
        if head not in item:
            continue
        if rest and isinstance(item[head], dict):
            out.setdefault(head, {}).update(_pick(item[head], [rest]))
        elif not rest:
            out[head] = item[head]
    return out


MAX_JSON_BYTES = 16_000_000  # 100 pull requests with their bodies can pass 1 MB


def get_json(path, token=None, fields=None):
    """GET api.github.com/<path> and parse it. None on 404.

    fields keeps only those keys of each item of a list answer (a dotted name like "user.type" keeps a nested
    key), so the ETag cache stays small.
    """
    shrink = None
    if fields:
        def shrink(raw):
            try:
                items = json.loads(raw)
            except ValueError:
                return raw
            if not isinstance(items, list):
                return raw
            return json.dumps([_pick(i, fields) for i in items if isinstance(i, dict)]).encode("utf-8")
    body = _get(f"{API}/{path.lstrip('/')}", token, limit=MAX_JSON_BYTES, shrink=shrink)
    if body is None:
        return None
    if len(body) > MAX_JSON_BYTES:
        raise SourceError(f"the answer for {path} is too big to read")
    try:
        return json.loads(body)
    except ValueError as err:
        raise SourceError(f"GitHub sent broken JSON for {path}") from err


class GitHubRepo:
    """Reads a public repo with two API calls (repo info and the file tree) plus one contents call per file."""

    def __init__(self, slug, token=None, ref=None):
        if slug.count("/") != 1:
            raise SourceError(f"expected owner/repo, got {slug!r}")
        self.slug = slug
        self.token = token
        meta = get_json(f"repos/{slug}", token)
        if meta is None:
            raise SourceError(f"repo {slug} not found (or it is private)")
        self.meta = meta
        self.ref = ref or meta["default_branch"]
        self.web = meta["html_url"]
        # the file list of a big repo is tens of MB, so it is fetched each time instead of cached
        tree = _get(f"{API}/repos/{slug}/git/trees/{urllib.parse.quote(self.ref)}?recursive=1", token,
                    limit=MAX_TREE_BYTES, cache=False)
        if tree is None:
            raise SourceError(f"ref {self.ref!r} not found in {slug}")
        if len(tree) > MAX_TREE_BYTES:
            raise SourceError(f"the file list of {slug} is too big to read")
        try:
            data = json.loads(tree)
        except ValueError as err:
            raise SourceError(f"GitHub sent a broken file list for {slug}, try again") from err
        self.truncated = bool(data.get("truncated"))
        blobs = [e for e in data.get("tree", []) if e.get("type") == "blob"]
        self._paths = [e["path"] for e in blobs]
        self.shas = {e["path"]: e.get("sha") for e in blobs}

    def paths(self):
        return self._paths

    def read(self, path):
        url = f"{API}/repos/{self.slug}/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(self.ref, safe='')}"
        body = _get(url, self.token, accept=RAW_MEDIA)
        if body is None or len(body) > MAX_FILE_BYTES:
            return None
        return body.decode("utf-8", errors="replace")

    def link(self, path, line=None):
        url = f"{self.web}/blob/{self.ref}/{path}"
        return f"{url}#L{line}" if line else url


class LocalRepo:
    """Reads a folder that is already on disk. Nothing inside it is executed."""

    def __init__(self, root):
        if not os.path.isdir(root):
            raise SourceError(f"{root} is not a folder")
        self.root = os.path.abspath(root)
        self.slug = os.path.basename(self.root.rstrip("/\\"))
        self.truncated = False
        found = []
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for name in files:
                if os.path.islink(os.path.join(base, name)):
                    continue  # a link can point outside the repo or at /dev/zero
                found.append(os.path.relpath(os.path.join(base, name), self.root).replace(os.sep, "/"))
        self._paths = sorted(found)

    def paths(self):
        return self._paths

    def read(self, path):
        full = os.path.join(self.root, *path.split("/"))
        real = os.path.realpath(full)
        if os.path.islink(full) or not os.path.isfile(real) or os.path.commonpath([real, os.path.realpath(self.root)]) != os.path.realpath(self.root):
            return None
        try:
            if os.path.getsize(full) > MAX_FILE_BYTES:
                return None
            with open(full, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return None

    def link(self, path, line=None):
        return f"{path}:{line}" if line else path


def open_source(target, token=None, ref=None):
    if os.path.isdir(target):
        return LocalRepo(target)
    return open_github(target, token=token, ref=ref)


def open_github(target, token=None, ref=None):
    """Only a GitHub repo, never a folder on disk. The MCP server uses this."""
    slug = parse_slug(target)
    if slug is None:
        raise SourceError(f"expected owner/repo or a https://github.com/ URL, got {str(target)[:80]!r}")
    token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    return GitHubRepo(slug, token=token, ref=ref)
