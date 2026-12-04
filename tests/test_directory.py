"""Directory and API client tests. No network: source._open is replaced by recorded answers."""

import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from directory import build, seed_runa, verify
from knockfirst import source


class FakeResponse(io.BytesIO):
    def __init__(self, body, etag=None):
        super().__init__(body)
        self.headers = {"ETag": etag} if etag else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeGitHub:
    """Answers by URL. Remembers every request so tests can check host, headers and order."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        headers = {k.lower(): v for k, v in request.header_items()}
        self.calls.append((url, headers))
        for key, (body, etag) in self.answers.items():
            if url.endswith(key):
                if etag and headers.get("if-none-match") == etag:
                    raise urllib.error.HTTPError(url, 304, "Not Modified", {}, None)
                return FakeResponse(body if isinstance(body, bytes) else json.dumps(body).encode(), etag)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)


def repo_answers(policy_text="We do not accept AI generated pull requests.\n"):
    return {
        "/repos/acme/tool": ({"full_name": "acme/tool", "html_url": "https://github.com/acme/tool",
                              "default_branch": "main", "stargazers_count": 1234, "description": "A tool",
                              "license": {"spdx_id": "MIT"}, "pushed_at": "2026-11-30T00:00:00Z",
                              "archived": False}, '"r1"'),
        "/repos/acme/tool/git/trees/main?recursive=1": (
            {"tree": [{"path": "CONTRIBUTING.md", "type": "blob", "sha": "aaa"}], "truncated": False}, '"t1"'),
        "/repos/acme/tool/contents/CONTRIBUTING.md?ref=main": (policy_text.encode(), '"c1"'),
        "/repos/acme/tool/pulls?state=closed&per_page=100": ([
            {"merged_at": "2026-11-01T00:00:00Z", "author_association": "CONTRIBUTOR", "user": {"type": "User"},
             "body": "x" * 1000},
            {"merged_at": "2026-11-02T00:00:00Z", "author_association": "MEMBER", "user": {"type": "User"}},
            {"merged_at": "2026-11-03T00:00:00Z", "author_association": "NONE", "user": {"type": "Bot"}},
            {"merged_at": None, "author_association": "NONE", "user": {"type": "User"}},
        ], '"p1"'),
        "/repos/acme/tool/labels?per_page=100": ([{"name": "bug"}, {"name": "good first issue"}], '"l1"'),
        "/repos/acme/tool/issues?state=open&labels=good%20first%20issue&per_page=100": (
            [{"number": 1}, {"number": 2}, {"number": 3, "pull_request": {}}], '"i1"'),
    }


class ApiClient(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        source.use_cache(source.ETagCache(os.path.join(self.tmp.name, "etags.json")))

    def tearDown(self):
        source.use_cache(source.ETagCache())
        self.tmp.cleanup()

    def test_files_come_from_the_contents_api_not_raw(self):
        fake = FakeGitHub(repo_answers())
        with mock.patch.object(source, "_open", fake):
            repo = source.GitHubRepo("acme/tool", token="t0k")
            self.assertIn("AI generated", repo.read("CONTRIBUTING.md"))
        for url, headers in fake.calls:
            self.assertTrue(url.startswith("https://api.github.com/"), url)
            self.assertEqual(headers.get("authorization"), "Bearer t0k")
        self.assertEqual(fake.calls[-1][1]["accept"], "application/vnd.github.raw+json")
        self.assertEqual(repo.shas["CONTRIBUTING.md"], "aaa")

    def test_etag_turns_the_second_read_into_a_304(self):
        fake = FakeGitHub(repo_answers())
        with mock.patch.object(source, "_open", fake):
            first = source.GitHubRepo("acme/tool").read("CONTRIBUTING.md")
            before = source.STATS["not_modified"]
            second = source.GitHubRepo("acme/tool").read("CONTRIBUTING.md")
        self.assertEqual(first, second)
        self.assertEqual(source.STATS["not_modified"] - before, 2)  # repo and file; the tree is not cached
        self.assertEqual(fake.calls[-1][1].get("if-none-match"), '"c1"')

    def test_cache_survives_a_restart(self):
        path = os.path.join(self.tmp.name, "etags.json")
        fake = FakeGitHub(repo_answers())
        with mock.patch.object(source, "_open", fake):
            source.GitHubRepo("acme/tool")
            source._CACHE.save()
            source.use_cache(source.ETagCache(path))
            source.GitHubRepo("acme/tool")
        self.assertEqual(fake.calls[-2][1].get("if-none-match"), '"r1"')
        self.assertNotIn("if-none-match", fake.calls[-1][1])  # the tree is fetched in full each time

    def test_only_the_api_host_is_called(self):
        with self.assertRaises(source.SourceError):
            source._get("https://raw.githubusercontent.com/a/b/main/x")
        with self.assertRaises(source.SourceError):
            source._get("https://api.github.com.evil.example/x")

    def test_list_answers_are_cached_small(self):
        fake = FakeGitHub(repo_answers())
        with mock.patch.object(source, "_open", fake):
            build.outside_prs("acme/tool", None)
        cached = [v for k, v in source._CACHE.entries.items() if "pulls" in k][0]["body"]
        self.assertNotIn("xxxx", cached)
        self.assertIn("author_association", cached)

    def test_slug_forms(self):
        for target in ["https://github.com/psf/requests.git", "github.com/psf/requests", "psf/requests.git"]:
            with mock.patch.object(source, "GitHubRepo", side_effect=lambda slug, **kw: slug):
                self.assertEqual(source.open_source(target), "psf/requests")


class Measure(unittest.TestCase):
    def setUp(self):
        source.use_cache(source.ETagCache())

    def test_measure_one_repo(self):
        with mock.patch.object(source, "_open", FakeGitHub(repo_answers())):
            m = build.measure("acme/tool", None)
        self.assertEqual(m["stars"], 1234)
        self.assertEqual(m["outside_prs"], {"closed_sample": 4, "merged": 3, "outside": 1,
                                            "since": "2026-11-01T00:00:00Z"})
        self.assertEqual(m["good_first"], {"label": "good first issue", "open": 2, "capped": False})
        self.assertEqual(m["guess"]["verdict"], "banned")
        self.assertEqual(m["policy_files"], {"CONTRIBUTING.md": "aaa"})


def measured_row(sha="aaa"):
    return {"repo": "acme/tool", "url": "https://github.com/acme/tool", "description": "A tool", "stars": 5,
            "license": "MIT", "pushed_at": "2026-11-30T00:00:00Z", "archived": False, "ref": "main",
            "policy_files": {"CONTRIBUTING.md": sha},
            "safe": {"verdict": "clear", "partial": False, "findings": 0},
            "outside_prs": {"closed_sample": 4, "merged": 3, "outside": 1, "since": None},
            "good_first": {"label": None, "open": 0, "capped": False}, "measured_on": "2026-12-02"}


GUESSES = {"acme/tool": {"verdict": "banned", "rules": [{"kind": "banned", "text": "We do not accept AI PRs",
                          "link": "https://github.com/acme/tool/blob/main/CONTRIBUTING.md#L1"}]}}

SEEDS = [{"name": "Tool", "repo": "acme/tool", "category": "Notes", "alternative_to": ["Notion"],
          "source": "RunaCapital/awesome-oss-alternatives"}]


class Publish(unittest.TestCase):
    def test_guesses_are_never_published(self):
        self.assertNotIn("guess", measured_row())
        data = build.publish(SEEDS, {"acme/tool": measured_row()}, {})
        row = data["rows"][0]
        self.assertEqual(row["ai"], {"status": "unreviewed"})
        self.assertNotIn("We do not accept", json.dumps(data))
        self.assertEqual(row["alternative_to"], ["Notion"])

    def test_verified_rule_is_published(self):
        verified = {"acme/tool": {"verdict": "disclose", "quote": "Say so in the PR.", "files": {"CONTRIBUTING.md": "aaa"},
                                  "link": "https://github.com/acme/tool/blob/main/CONTRIBUTING.md#L3",
                                  "checked_on": "2026-12-02"}}
        row = build.publish(SEEDS, {"acme/tool": measured_row()}, verified)["rows"][0]
        self.assertEqual((row["ai"]["status"], row["ai"]["verdict"]), ("verified", "disclose"))

    def test_changed_policy_is_flagged(self):
        verified = {"acme/tool": {"verdict": "disclose", "files": {"CONTRIBUTING.md": "aaa"}}}
        row = build.publish(SEEDS, {"acme/tool": measured_row(sha="bbb")}, verified)["rows"][0]
        self.assertEqual(row["ai"]["status"], "changed")
        self.assertEqual(row["ai"]["changed_files"], ["CONTRIBUTING.md"])
        queued = build.queue({"acme/tool": measured_row(sha="bbb")}, verified, GUESSES)
        self.assertEqual(queued[0]["status"], "changed")

    def test_new_policy_file_counts_as_a_change(self):
        verified = {"acme/tool": {"verdict": "none", "files": {}}}
        row = build.publish(SEEDS, {"acme/tool": measured_row()}, verified)["rows"][0]
        self.assertEqual(row["ai"]["status"], "changed")

    def test_inactive(self):
        old = measured_row()
        old["pushed_at"] = "2020-01-01T00:00:00Z"
        self.assertTrue(build.publish(SEEDS, {"acme/tool": old}, {})["rows"][0]["inactive"])


class Seeds(unittest.TestCase):
    def test_parse_runa_table(self):
        md = ("intro\n<!-- BEGIN STARTUP LIST -->\n|Category|Company|Description|GitHub Stars|Alternative to|\n"
              "|:--|:--|:--|:--:|:--:|\n"
              "Notes|[AppFlowy](https://appflowy.io)|Notes app|<a href=https://github.com/AppFlowy-IO/appflowy>"
              "<img src=x></a>|[Notion](https://notion.so)\n"
              "API|[Fusio](https://github.com/apioo/fusio)|API tool|stars|[Postman](https://postman.com), [Kong](k)\n"
              "Other|[Closed](https://example.com)|no repo|none|[X](x)\n"
              "<!-- END STARTUP LIST -->\n|Not|a|row|in|the list|\n")
        rows = seed_runa.parse(md)
        self.assertEqual([r["repo"] for r in rows], ["AppFlowy-IO/appflowy", "apioo/fusio"])
        self.assertEqual(rows[1]["alternative_to"], ["Postman", "Kong"])
        self.assertEqual(rows[0]["name"], "AppFlowy")


class Verify(unittest.TestCase):
    def test_link_must_be_a_line_in_the_repo(self):
        self.assertTrue(verify.valid_link("https://github.com/acme/tool/blob/main/CONTRIBUTING.md#L3", "acme/tool"))
        self.assertFalse(verify.valid_link("https://github.com/acme/tool/blob/main/CONTRIBUTING.md", "acme/tool"))
        self.assertFalse(verify.valid_link("https://evil.example/acme/tool#L3", "acme/tool"))

    def test_review_records_files_and_date(self):
        answers = iter(["d", "https://github.com/acme/tool/blob/main/CONTRIBUTING.md#L3", "Say so.", ""])
        verified = {"repos": {}}
        item = build.queue({"acme/tool": measured_row()}, {}, GUESSES)[0]
        out = []
        ok = verify.review(item, measured_row(), verified, "tester", read=lambda _: next(answers), write=out.append)
        self.assertTrue(ok)
        entry = verified["repos"]["acme/tool"]
        self.assertEqual((entry["verdict"], entry["files"], entry["checked_by"]),
                         ("disclose", {"CONTRIBUTING.md": "aaa"}, "tester"))

    def test_skip_records_nothing(self):
        verified = {"repos": {}}
        item = build.queue({"acme/tool": measured_row()}, {}, GUESSES)[0]
        self.assertFalse(verify.review(item, measured_row(), verified, "t", read=lambda _: "k", write=lambda _: None))
        self.assertEqual(verified["repos"], {})


class ClassifierSets(unittest.TestCase):
    """The tuned set must stay perfect. The blind set was scored once before any tuning (24 of 30); it must
    not get worse, and if it gets better because a rule was written for it, the number stops being blind."""

    def score(self, name):
        from knockfirst.policy import classify_paragraph
        path = os.path.join(os.path.dirname(__file__), "fixtures", name)
        with open(path, encoding="utf-8") as fh:
            cases = json.load(fh)
        got = [(classify_paragraph(1, t.splitlines()) or ["none"])[0] for _, t in cases]
        return sum(g == e for g, (e, _) in zip(got, cases)), len(cases)

    def test_review_set(self):
        self.assertEqual(self.score("review23.json"), (25, 25))

    def test_holdout_set(self):
        self.assertEqual(self.score("holdout.json"), (27, 27))

    def test_blind_set_does_not_drop(self):
        hits, total = self.score("blind.json")
        self.assertGreaterEqual(hits, 24)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(unittest.TestCase):
    """Cases from the review of 2 Dec 2026."""

    def setUp(self):
        source.use_cache(source.ETagCache())

    def test_mcp_never_reads_a_folder(self):
        from knockfirst.mcp import handle
        for target in ["../..", "./tests", "..", "acme/..", "acme/.", ".", "C:/x", "/etc/passwd", "a/b/c"]:
            with mock.patch.object(source, "LocalRepo", side_effect=AssertionError("read the disk")):
                out = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "check_repo", "arguments": {"repo": target}}})
            self.assertTrue(out["result"]["isError"], target)

    def test_slug_rules(self):
        good = {"psf/requests": "psf/requests", "https://github.com/a-b/c.d_e/tree/main": "a-b/c.d_e",
                "github.com/x/.github": "x/.github"}
        for target, slug in good.items():
            self.assertEqual(source.parse_slug(target), slug, target)
        for target in ["../..", "a/..", "-a/b", "a--b/c", "a" * 40 + "/b", "a/b/c", "", None, 7]:
            self.assertIsNone(source.parse_slug(target), target)

    def test_redirect_stays_on_the_api_host(self):
        handler = source._SameHostRedirect()
        req = urllib.request.Request("https://api.github.com/repos/a/b", headers={"Authorization": "Bearer t0k"})
        for bad in ["https://evil.example\@api.github.com/x", "https://u@api.github.com/x", "https://evil.example/x", "http://api.github.com/repos/c/d", "https://api.github.com.evil.example/x"]:
            with self.assertRaises(urllib.error.HTTPError):
                handler.redirect_request(req, None, 301, "Moved", {}, bad)
        moved = handler.redirect_request(req, None, 301, "Moved", {}, "https://api.github.com/repositories/1")
        self.assertEqual(moved.full_url, "https://api.github.com/repositories/1")

    def test_403_for_one_repo_is_not_a_rate_limit(self):
        def answer(headers):
            def fake(request, timeout=None):
                raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", headers, None)
            return fake
        with mock.patch.object(source, "_open", answer({})):
            with self.assertRaises(source.SourceError) as caught:
                source._get("https://api.github.com/repos/a/b")
            self.assertNotIsInstance(caught.exception, source.RateLimited)
        def secondary(request, timeout=None):
            body = io.BytesIO(b'{"message": "You have exceeded a secondary rate limit."}')
            raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, body)
        with mock.patch.object(source, "_open", secondary):
            with self.assertRaises(source.RateLimited):
                source._get("https://api.github.com/repos/a/b")
        for headers in [{"x-ratelimit-remaining": "0"}, {"retry-after": "60"}]:
            with mock.patch.object(source, "_open", answer(headers)):
                with self.assertRaises(source.RateLimited):
                    source._get("https://api.github.com/repos/a/b")

    def test_stalest_first(self):
        measured = {"a/new": {"repo": "a/new", "measured_on": "2026-12-01"},
                    "a/old": {"repo": "a/old", "measured_on": "2026-11-01"},
                    "a/renamed": {"repo": "a/renamed", "seed": "a/seed", "measured_on": "2026-11-15"}}
        self.assertEqual(build.stalest_first(["a/new", "a/old", "a/seed", "a/never"], measured),
                         ["a/never", "a/old", "a/seed", "a/new"])

    def test_main_publishes_no_guess_and_goes_on_after_one_repo_fails(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        paths = {name: os.path.join(tmp.name, name.lower() + ".json")
                 for name in ["SEEDS", "VERIFIED", "MEASURED", "GUESSES", "CACHE", "DATA", "SITE_DATA", "QUEUE"]}
        with open(paths["SEEDS"], "w", encoding="utf-8") as f:
            seed = {"category": "Tools", "description": "d", "source": "test"}
            json.dump({"seeds": [dict(seed, name="Blocked", repo="acme/blocked", alternative_to=["x"]),
                                 dict(seed, name="Tool", repo="acme/tool", alternative_to=["y"])]}, f)
        answers = repo_answers()
        fake_ok = FakeGitHub(answers)

        def fake(request, timeout=None):
            if "/repos/acme/blocked" in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)
            return fake_ok(request, timeout)
        with mock.patch.multiple(build, **paths), mock.patch.object(source, "_open", fake), \
                mock.patch.object(build.time, "sleep"), mock.patch("builtins.print"):
            self.assertEqual(build.main([]), 0)
        with open(paths["DATA"], encoding="utf-8") as f:
            data = json.load(f)
        with open(paths["MEASURED"], encoding="utf-8") as f:
            measured_text = f.read()
        self.assertEqual([r["repo"] for r in data["failed"]], ["acme/blocked"])
        self.assertIn("acme/tool", measured_text)
        for text in [measured_text, json.dumps(data)]:
            self.assertNotIn('"guess"', text)
            self.assertNotIn('"banned"', text)
