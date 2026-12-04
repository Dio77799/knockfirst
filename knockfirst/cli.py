"""knockfirst command line.

    knockfirst owner/repo [owner/repo ...]   read over the GitHub API, nothing is cloned
    knockfirst ./some/folder                 a folder already on disk, nothing is executed
"""

import argparse
import json
import os
import re
import sys

from . import __version__
from .policy import check_welcome
from .safety import HIGH, INFO, MEDIUM, check_safety
from .source import SourceError, open_github, open_source

WELCOME_TEXT = {
    "banned": "AI help is not welcome here",
    "disclose": "AI help is accepted if you disclose it",
    "allowed": "AI help is accepted",
    "unknown": "no written AI policy found, read CONTRIBUTING yourself",
}
SAFE_TEXT = {
    "danger": "something runs by itself or steers agents, read before opening",
    "caution": "something can run with one click or one install",
    "clear": "nothing runs on open in the files checked",
}
COLORS = {"banned": 31, "danger": 31, "disclose": 33, "caution": 33, "allowed": 32, "clear": 32, "unknown": 36,
          HIGH: 31, MEDIUM: 33, INFO: 90}


CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text):
    """Text from the repo must not drive the terminal (ANSI colors, OSC links, cursor moves)."""
    return CONTROL.sub("?", str(text))


def paint(text, key, on):
    return f"\033[{COLORS.get(key, 0)}m{text}\033[0m" if on else text


def knock(target, token=None, ref=None, local=True):
    """local=False reads only GitHub repos, never a folder on disk (the MCP server needs that)."""
    source = open_source(target, token=token, ref=ref) if local else open_github(target, token=token, ref=ref)
    welcome = check_welcome(source)
    safety = check_safety(source)
    return {"repo": source.slug, "ref": getattr(source, "ref", None),
            "welcome": welcome.as_dict(), "safe": safety.as_dict()}


def render(report, color, verbose):
    w, s = report["welcome"], report["safe"]
    out = [f"\033[1m{clean(report['repo'])}\033[0m" if color else clean(report["repo"])]
    out.append(f"  Welcome  {paint(w['verdict'].upper(), w['verdict'], color)}  {WELCOME_TEXT[w['verdict']]}")
    order = ["banned", "disclose", "allowed"]
    rules = sorted(w["rules"], key=lambda r: order.index(r["kind"]))
    for r in rules[: (None if verbose else 3)]:
        tag = r["kind"] + (" (with conditions)" if r.get("conditional") else "")
        out.append(f"    {paint(tag, r['kind'], color)}: \"{clean(r['text'])}\"")
        out.append(f"      {clean(r['link'])}")
    if len(rules) > 3 and not verbose:
        out.append(f"    ... {len(rules) - 3} more, use -v")
    if w["verdict"] == "unknown" and w["agent_files"]:
        out.append(f"    note: ships instructions for agents ({clean(', '.join(w['agent_files']))}), "
                   "so agents are expected here")
    out.append(f"  Safe     {paint(s['verdict'].upper(), s['verdict'], color)}  {SAFE_TEXT[s['verdict']]}")
    shown = [f for f in s["findings"] if verbose or f["severity"] != INFO]
    for f in shown[: (None if verbose else 6)]:
        out.append(f"    {paint(f['severity'], f['severity'], color)}: {clean(f['what'])}")
        out.append(f"      {clean(f['link'])}")
    if len(shown) > 6 and not verbose:
        out.append(f"    ... {len(shown) - 6} more, use -v")
    if s["partial"]:
        out.append("    note: partial check (big repo or file budget reached)")
    return "\n".join(out)


def should_fail(report, fail_on):
    if not fail_on:
        return False
    keys = {report["welcome"]["verdict"], report["safe"]["verdict"]}
    return bool(keys & {k.strip() for k in fail_on.split(",")})


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="knockfirst",
        description="Before you or your agent touch a repo: is it safe to open, and do the maintainers welcome AI help?")
    parser.add_argument("targets", nargs="+", help="owner/repo, a github.com URL, or a local folder")
    parser.add_argument("--json", action="store_true", help="print JSON (one object, or a list for several repos)")
    parser.add_argument("--token", help="GitHub token (default: GITHUB_TOKEN or GH_TOKEN)")
    parser.add_argument("--ref", help="branch, tag or commit to read (default: the repo's default branch)")
    parser.add_argument("--fail-on", default="",
                        help="comma list of verdicts that make the exit code 1, e.g. banned,danger")
    parser.add_argument("-v", "--verbose", action="store_true", help="show every rule and finding")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--version", action="version", version=f"knockfirst {__version__}")
    args = parser.parse_args(argv)

    color = sys.stdout.isatty() and not args.no_color and "NO_COLOR" not in os.environ
    reports, failed, errors = [], False, 0
    for target in args.targets:
        try:
            report = knock(target, token=args.token, ref=args.ref)
        except SourceError as err:
            print(f"knockfirst: {target}: {err}", file=sys.stderr)
            errors += 1
            continue
        reports.append(report)
        failed |= should_fail(report, args.fail_on)
        if not args.json:
            print(render(report, color, args.verbose))
            print()
    if args.json:
        print(json.dumps(reports[0] if len(reports) == 1 and len(args.targets) == 1 else reports, indent=2))
    if errors:
        return 2
    return 1 if failed else 0
