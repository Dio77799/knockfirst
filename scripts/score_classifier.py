"""Score the AI policy classifier on the sentence sets in tests/fixtures.

    python scripts/score_classifier.py            # prints hits per set and every miss

review23.json and holdout.json were used during tuning. blind.json was written
after the rules and scored once. Language sets use the lang_*.json file pattern.
"""

import glob
import json
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
from knockfirst.policy import classify_paragraph  # noqa: E402


def score(name, verbose=True):
    with open(os.path.join(ROOT, "tests", "fixtures", name), encoding="utf-8") as fh:
        cases = json.load(fh)
    hits = 0
    for expected, text in cases:
        found = classify_paragraph(1, text.splitlines())
        got = found[0] if found else "none"
        if got == expected:
            hits += 1
        elif verbose:
            print(f"  miss: expected {expected}, got {got}: {text}")
    print(f"{name}: {hits} of {len(cases)}")
    return hits, len(cases)


def main():
    fixtures = os.path.join(ROOT, "tests", "fixtures")
    languages = sorted(
        os.path.basename(path)
        for path in glob.glob(os.path.join(fixtures, "lang_*.json"))
        if os.path.basename(path) != "blind.json"
    )
    for name in ("review23.json", "holdout.json", "blind.json", *languages):
        score(name)


if __name__ == "__main__":
    main()
