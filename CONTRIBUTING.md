# Contributing

Thanks for helping. Three kinds of help matter most.

First time contributing? You are welcome here. Small steps are fine, and we will help you get to the finish.

## 1. A verdict is wrong

Open the "This verdict is wrong" issue with a link to the line in the project's own files. If you maintain that
project, say so: your correction goes first, and we explain after.

## 2. A project is missing

Open the "Add an alternative" issue, or send a PR that adds an entry to `directory/seeds.json` with
`"source": "manual"`, the repo, its name, a category and the products it replaces. Only projects on GitHub for
now.

## 3. The classifier misses a sentence

Add the sentence to `tests/fixtures/review23.json` with the verdict you expect, run
`python scripts/score_classifier.py` and `python -m unittest`, and change `knockfirst/policy.py` until both pass.
Do not edit `tests/fixtures/blind.json` to make a number go up: that set exists to tell us how the rules do on
sentences they were not written for.

For a language baseline, add `tests/fixtures/lang_<code>.json` with the same `[verdict, sentence]` pairs.
The scorer finds each `lang_*.json` file automatically.

## Checking AI rules

Only rules in `directory/verified.json` reach the site. To add some, run `python directory/build.py` with a
`GITHUB_TOKEN`, then `python directory/verify.py`, open each quoted line, and pick the verdict. Each entry keeps
the sha of the policy files, so a later change sends it back to the queue.

## Taking an issue

An issue labeled `good first issue` or `help wanted` is open to anyone. Comment that you are taking it and start,
no need to wait for approval. If you go quiet for two weeks, someone else can pick it up. A new idea starts with an
issue, so we agree on the approach before you write code.

## Tests

`python -m unittest`. No network: the API tests use recorded answers.
