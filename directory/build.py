"""Build the directory: open source alternatives, the AI rule each project wrote, and how open it is to outside PRs.

    python directory/build.py                    # every repo in directory/seeds.json
    python directory/build.py --part 2/7         # one seventh of the list (one batch per day)
    python directory/build.py --offline          # rebuild data.json from the last measurements, no network

Only api.github.com is called, one request at a time, with ETag so unchanged answers come back as 304.
Meant to run in a scheduled GitHub Action with GITHUB_TOKEN.

What gets published (directory/data.json, CC BY-SA 4.0, see LICENSE-DATA):
  * repo facts from the API: stars, license, last push, archived
  * the AI rule ONLY when a person checked it and wrote it to directory/verified.json
  * outside PRs merged and good first issues, counted from the API
The classifier's guesses go to directory/queue.json (not committed). They are never published.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.parse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from knockfirst.policy import check_welcome  # noqa: E402
from knockfirst.safety import check_safety  # noqa: E402
from knockfirst.source import STATS, ETagCache, GitHubRepo, RateLimited, SourceError, get_json, use_cache  # noqa: E402

HERE = os.path.join(ROOT, "directory")
SEEDS = os.path.join(HERE, "seeds.json")
VERIFIED = os.path.join(HERE, "verified.json")
MEASURED = os.path.join(HERE, "measured.json")   # facts from the API, kept between batches (no guesses)
QUEUE = os.path.join(HERE, "queue.json")         # classifier guesses for a person to check, not committed
DATA = os.path.join(HERE, "data.json")
SITE_DATA = os.path.join(ROOT, "site", "data.json")
CACHE = os.path.join(HERE, ".cache", "etags.json")
GUESSES = os.path.join(HERE, ".cache", "guesses.json")  # classifier output, not committed

# author_association values for people outside the project. CONTRIBUTOR can still be an employee who keeps
# their organization private, so the site says "outside PRs" with that warning.
OUTSIDE = {"CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE"}
GOOD_FIRST = re.compile(r"good[\s_-]*first|beginner|first[\s_-]*timers?[\s_-]*only|starter", re.I)
VERDICTS = ("banned", "disclose", "allowed", "mixed", "scoped", "none")
INACTIVE_DAYS = 365


def load_json(path, default):
    if not os.path.isfile(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def outside_prs(slug, token):
    """Merged PRs among the last 100 closed ones, and how many came from people outside the project."""
    pulls = get_json(f"repos/{slug}/pulls?state=closed&per_page=100", token,
                     fields=["merged_at", "author_association", "user.type"]) or []
    merged = [p for p in pulls if p.get("merged_at")]
    outside = [p for p in merged if p.get("author_association") in OUTSIDE
               and (p.get("user") or {}).get("type") != "Bot"]
    oldest = min((p["merged_at"] for p in merged), default=None)
    return {"closed_sample": len(pulls), "merged": len(merged), "outside": len(outside), "since": oldest}


def good_first_issues(slug, token):
    """Open issues under the project's beginner label, if it has one. Pull requests are not counted."""
    labels = get_json(f"repos/{slug}/labels?per_page=100", token, fields=["name"]) or []
    names = [lab["name"] for lab in labels if GOOD_FIRST.search(lab.get("name", ""))][:2]
    best = {"label": None, "open": 0, "capped": False}
    for name in names:
        q = urllib.parse.quote(name, safe="")
        issues = get_json(f"repos/{slug}/issues?state=open&labels={q}&per_page=100", token,
                          fields=["number", "pull_request"]) or []
        count = sum(1 for i in issues if "pull_request" not in i)
        if best["label"] is None or count > best["open"]:
            best = {"label": name, "open": count, "capped": len(issues) == 100}
    return best


def policy_snapshot(source, welcome):
    """Which policy files exist and their blob sha, so a later run knows if anything a person read changed."""
    return {p: source.shas.get(p) for p in welcome.files_read}


def measure(slug, token):
    source = GitHubRepo(slug, token=token)
    meta = source.meta
    welcome = check_welcome(source)
    safety = check_safety(source)
    return {
        "repo": meta["full_name"],
        "url": meta["html_url"],
        "description": meta.get("description") or "",
        "stars": meta.get("stargazers_count", 0),
        "license": (meta.get("license") or {}).get("spdx_id"),
        "pushed_at": meta.get("pushed_at"),
        "archived": bool(meta.get("archived")),
        "ref": source.ref,
        "policy_files": policy_snapshot(source, welcome),
        "guess": welcome.as_dict(),
        "safe": {"verdict": safety.verdict, "partial": safety.partial or source.truncated,
                 "findings": len(safety.findings)},
        "outside_prs": outside_prs(slug, token),
        "good_first": good_first_issues(slug, token),
        "measured_on": time.strftime("%Y-%m-%d", time.gmtime()),
    }


def ai_rule(m, verified):
    """The published AI rule: only from verified.json. Flags it when a policy file changed after the check."""
    v = verified.get(m["repo"].lower())
    if not v:
        return {"status": "unreviewed"}
    changed = sorted(p for p in set(v.get("files", {})) | set(m.get("policy_files", {}))
                     if v.get("files", {}).get(p) != m.get("policy_files", {}).get(p))
    rule = {"status": "changed" if changed else "verified", "verdict": v["verdict"], "quote": v.get("quote", ""),
            "link": v.get("link", ""), "checked_on": v.get("checked_on"), "note": v.get("note", "")}
    if changed:
        rule["changed_files"] = changed
    return rule


def is_inactive(m, today):
    if m.get("archived"):
        return True
    pushed = m.get("pushed_at")
    if not pushed:
        return False
    days = (time.mktime(today) - time.mktime(time.strptime(pushed[:10], "%Y-%m-%d"))) / 86400
    return days > INACTIVE_DAYS


def publish(seeds, measured, verified):
    today = time.gmtime()
    by_repo = {}
    for seed in seeds:
        key = seed["repo"].lower()
        by_repo.setdefault(key, {"names": set(), "alternative_to": [], "categories": set(), "sources": set()})
        entry = by_repo[key]
        entry["names"].add(seed["name"])
        for product in seed.get("alternative_to", []):
            if product not in entry["alternative_to"]:
                entry["alternative_to"].append(product)
        if seed.get("category"):
            entry["categories"].add(seed["category"])
        entry["sources"].add(seed["source"])
    index = {}
    for m in measured.values():
        index[m["repo"].lower()] = m
        index.setdefault(m.get("seed", m["repo"]).lower(), m)
    rows, seen = [], set()
    for key, entry in sorted(by_repo.items()):
        m = index.get(key)
        if m and m["repo"].lower() in seen:
            continue  # two seeds that point at the same repo after a rename
        if m:
            seen.add(m["repo"].lower())
        if not m:
            continue
        rows.append({
            "name": sorted(entry["names"])[0],
            "repo": m["repo"],
            "url": m["url"],
            "description": m["description"][:200],
            "alternative_to": entry["alternative_to"],
            "category": sorted(entry["categories"]),
            "stars": m["stars"],
            "license": m["license"],
            "pushed_at": m["pushed_at"],
            "inactive": is_inactive(m, today),
            "ai": ai_rule(m, verified),
            "outside_prs": m["outside_prs"],
            "good_first": m["good_first"],
            "safe": m["safe"]["verdict"],
            "measured_on": m["measured_on"],
            "seed_sources": sorted(entry["sources"]),
        })
    return {
        "generated": time.strftime("%Y-%m-%d", today),
        "license": "CC-BY-SA-4.0",
        "credits": "Seed list adapted from RunaCapital/awesome-oss-alternatives (MIT). See CREDITS.md.",
        "count": len(rows),
        "rows": rows,
    }


def queue(measured, verified, guesses):
    """Repos a person should read next: never checked, or a policy file changed since the check."""
    items = []
    for key, m in sorted(measured.items()):
        rule = ai_rule(m, verified)
        if rule["status"] == "verified":
            continue
        guess = guesses.get(m["repo"].lower(), {"verdict": "unknown", "rules": []})
        items.append({"repo": m["repo"], "status": rule["status"], "guess": guess["verdict"],
                      "rules": guess["rules"][:5], "policy_files": m["policy_files"],
                      "changed_files": rule.get("changed_files", [])})
    return items


def stalest_first(slugs, measured):
    """Never measured first, then the oldest measurement, so a capped run reaches every repo over the weeks."""
    when = {}
    for m in measured.values():
        for key in (m["repo"].lower(), m.get("seed", m["repo"]).lower()):
            when[key] = m.get("measured_on", "")
    return sorted(slugs, key=lambda s: (when.get(s.lower(), ""), s.lower()))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--part", help="i/n: only measure repos whose position modulo n is i-1 (for daily batches)")
    ap.add_argument("--max-requests", type=int, default=900, help="stop measuring after this many API requests")
    ap.add_argument("--offline", action="store_true", help="do not call the API, only rebuild data.json")
    ap.add_argument("--only", nargs="*", help="measure only these owner/repo slugs")
    args = ap.parse_args(argv)

    seeds = load_json(SEEDS, {"seeds": []})["seeds"]
    verified = {k.lower(): v for k, v in load_json(VERIFIED, {"repos": {}})["repos"].items()}
    measured = load_json(MEASURED, {})
    guesses = load_json(GUESSES, {})
    failed = []

    if not args.offline:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        cache = ETagCache(CACHE)
        use_cache(cache)
        slugs = sorted({s["repo"].lower(): s["repo"] for s in seeds}.values(), key=str.lower)
        if args.only:
            wanted = {s.lower() for s in args.only}
            slugs = [s for s in slugs if s.lower() in wanted]
        if args.part:
            i, n = (int(x) for x in args.part.split("/"))
            slugs = [s for k, s in enumerate(slugs) if k % n == i - 1]
        slugs = stalest_first(slugs, measured)
        for slug in slugs:
            if STATS["requests"] >= args.max_requests:
                print(f"stopped at the request budget ({args.max_requests}); the rest waits for the next run")
                break
            try:
                m = measure(slug, token)
                m["seed"] = slug
                if slug.lower() != m["repo"].lower():
                    measured.pop(slug.lower(), None)  # the repo moved; keep it under its new name
                guesses[m["repo"].lower()] = m.pop("guess")
                measured[m["repo"].lower()] = m
            except RateLimited as err:
                failed.append({"repo": slug, "error": str(err)})
                print(f"  stopping at {slug}: {err}")
                break  # out of quota or bad token: the rest waits for the next run
            except SourceError as err:
                failed.append({"repo": slug, "error": str(err)})  # one repo failed, the batch goes on
                print(f"  {slug}: {err}")
            time.sleep(0.5)
        cache.save()
        save_json(MEASURED, measured)
        save_json(GUESSES, guesses)
        print(f"{STATS['requests']} requests, {STATS['not_modified']} answered 304 (not modified)")

    data = publish(seeds, measured, verified)
    data["failed"] = failed
    save_json(DATA, data)
    save_json(SITE_DATA, data)
    save_json(QUEUE, {"items": queue(measured, verified, guesses)})
    reviewed = sum(1 for r in data["rows"] if r["ai"]["status"] != "unreviewed")
    print(f"{data['count']} repos published, {reviewed} with a checked AI rule, {len(failed)} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
