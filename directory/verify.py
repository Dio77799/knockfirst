"""Check AI rules by hand. Nothing reaches the site until a person runs this and reads the project's own words.

    python directory/verify.py                     # walk the queue made by build.py
    python directory/verify.py --repo owner/repo   # one repo
    python directory/verify.py --list              # what is waiting, no questions asked

For each repo it shows the classifier's guess and the lines it found, with links. Open the link, read the
policy, then type the verdict:

    b  banned     the project does not accept AI generated or AI assisted contributions
    d  disclose   AI help is accepted if you declare it
    a  allowed    AI help is accepted, maybe with conditions
    m  mixed      different rules for different kinds of work, or the files disagree
    s  scoped     a rule that covers only part of the project (for example only issues, or only media)
    n  none       no written AI policy in the files listed
    k  skip       decide later

Then paste the line you based it on (a GitHub link that ends in #L<number>) and, if you like, a short note.
The entry stores the sha of every policy file, so build.py marks it "changed" when any of them moves.
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from directory.build import MEASURED, QUEUE, VERIFIED, load_json, save_json  # noqa: E402
from knockfirst.cli import clean  # noqa: E402

KEYS = {"b": "banned", "d": "disclose", "a": "allowed", "m": "mixed", "s": "scoped", "n": "none"}


def record(verified, m, verdict, link, quote, note, who):
    verified["repos"][m["repo"]] = {
        "verdict": verdict,
        "link": link,
        "quote": quote,
        "note": note,
        "files": m.get("policy_files", {}),
        "checked_on": time.strftime("%Y-%m-%d", time.gmtime()),
        "checked_by": who,
    }


def valid_link(link, repo):
    return link.lower().startswith(f"https://github.com/{repo.lower()}/") and "#L" in link


def ask(prompt, read=input):
    try:
        return read(prompt).strip()
    except EOFError:
        return ""


def review(item, m, verified, who, read=input, write=print):
    write(f"\n{clean(item['repo'])}  ({item['status']}, the classifier guessed {item['guess']})")
    for f in item.get("changed_files", []):
        write(f"  changed since the last check: {clean(f)}")
    for r in item.get("rules", []):
        write(f"  {r['kind']:<8} {clean(r['text'])[:160]}\n           {clean(r['link'])}")
    if not item.get("rules"):
        files = ", ".join(clean(p) for p in item.get("policy_files", {}))
        write(f"  no AI sentence found in: {files}" if files else "  no policy files found")
    key = ask("verdict [b d a m s n, k to skip]: ", read).lower()[:1]
    if key not in KEYS:
        return False
    verdict = KEYS[key]
    link, quote = "", ""
    if verdict != "none":
        while True:
            link = ask("link to the line (https://github.com/.../FILE#L12, empty to skip): ", read)
            if not link:
                return False
            if valid_link(link, m["repo"]):
                break
            write("  that link is not a line in this repo, try again (empty line to skip)")
        quote = ask("the sentence, as written: ", read)
    note = ask("note (optional): ", read)
    record(verified, m, verdict, link, quote, note, who)
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--by", default="maintainer", help="name saved with each check")
    args = ap.parse_args(argv)
    items = load_json(QUEUE, {"items": []})["items"]
    measured = {k.lower(): v for k, v in load_json(MEASURED, {}).items()}
    if args.repo:
        items = [i for i in items if i["repo"].lower() == args.repo.lower()]
    if args.list:
        for i in items:
            print(f"{i['status']:<10} guess {i['guess']:<8} {i['repo']}")
        print(f"{len(items)} waiting")
        return 0
    verified = load_json(VERIFIED, {"repos": {}})
    done = 0
    for item in items:
        m = measured.get(item["repo"].lower())
        if m and review(item, m, verified, args.by):
            done += 1
            save_json(VERIFIED, verified)
    print(f"{done} checked. Run python directory/build.py --offline to rebuild the site data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
