"""Make directory/seeds.json from the table in RunaCapital/awesome-oss-alternatives (MIT, see CREDITS.md).

    python directory/seed_runa.py                 # fetch the README over the GitHub API
    python directory/seed_runa.py --file README.md

Each row of that table gives a category, a product with its repo, a short description and the closed
products it replaces. Rows without a github.com repo are skipped. Hand added seeds (any "source" other than
Runa) already in seeds.json are kept.
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from knockfirst.source import API, _get  # noqa: E402

RUNA = "RunaCapital/awesome-oss-alternatives"
SEEDS = os.path.join(ROOT, "directory", "seeds.json")
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
REPO = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)", re.I)


def parse(markdown):
    """Rows between the BEGIN and END markers of the startup list."""
    body = markdown.split("<!-- BEGIN STARTUP LIST -->", 1)[-1].split("<!-- END STARTUP LIST -->", 1)[0]
    rows = []
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5 or set(cells[0]) <= set(":- "):
            continue
        category, company, description, stars, replaces = cells[:5]
        repo = REPO.search(stars) or REPO.search(company)
        if not repo:
            continue
        owner, name = repo.group(1), repo.group(2)
        if name.endswith(".git"):
            name = name[:-4]
        named = LINK.search(company)
        products = [m.group(1).strip() for m in LINK.finditer(replaces)] or \
            [p.strip() for p in re.split(r",|/", replaces) if p.strip()]
        rows.append({
            "name": (named.group(1) if named else company).strip(),
            "repo": f"{owner}/{name}",
            "category": category,
            "description": description,
            "alternative_to": products,
            "source": RUNA,
        })
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--file", help="read a local copy of the README instead of the API")
    args = ap.parse_args(argv)
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    else:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        body = _get(f"{API}/repos/{RUNA}/contents/README.md", token, accept="application/vnd.github.raw+json",
                    limit=2_000_000)
        text = body.decode("utf-8")
    rows = parse(text)
    old = []
    if os.path.isfile(SEEDS):
        with open(SEEDS, encoding="utf-8") as fh:
            old = [s for s in json.load(fh)["seeds"] if s["source"] != RUNA]
    seeds = sorted(old + rows, key=lambda s: (s["category"].lower(), s["name"].lower()))
    with open(SEEDS, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"sources": {RUNA: {"license": "MIT", "url": f"https://github.com/{RUNA}"}},
                   "seeds": seeds}, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print(f"{len(rows)} rows from {RUNA}, {len(old)} kept from other sources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
