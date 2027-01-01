"""Welcome check: what do the maintainers say about AI help?

The answer is one of four verdicts, always backed by the exact sentence and its line:

    banned    the project says it does not accept AI generated or AI assisted contributions
    disclose  AI help is accepted but must be declared (PR checkbox, trailer, note)
    allowed   AI help is accepted, maybe with conditions (review it, understand it, test it)
    unknown   no written rule was found; read CONTRIBUTING yourself

When a file has rules of several kinds the strictest one wins, so a project that "welcomes AI help
but bans fully generated PRs" reads as banned and the ban is the sentence shown first.
"""

import re
from dataclasses import dataclass, field

ORDER = ["banned", "disclose", "allowed", "unknown"]

# Files where projects write their rules. Matched on the file name, only near the root.
POLICY_NAME = re.compile(
    r"^(contributing|contribute|ai[_-]?(policy|usage|use|contributions?|guidelines?)|llm[_-]?(policy|usage)|"
    r"generative[_-]ai[\w-]*?|agents|claude|pull_request_template|governance|readme|code_of_conduct)"
    r"(?:(?:[._](?P<language>[a-z]{2,3}(?:-[a-z]{2})?))?\.(md|rst|txt|adoc|markdown))?$", re.I)
POLICY_DIRS = ("", ".github/", "docs/", ".github/pull_request_template/", "doc/", "docs/contributing/")
AGENT_FILES = {"agents.md", "claude.md", ".cursorrules", ".windsurfrules", "gemini.md",
               ".github/copilot-instructions.md"}

# A paragraph is only classified when it talks about AI. "AI" is matched case sensitive so that
# words like "said" or "Ai" in a name do not count.
AI_TERM = re.compile(
    r"\bA\.?I\b|\bIA\b|(?i:\binteligência\s+artificial\b|\b(LLMs?|GenAI)\b|\b(large )?language models?\b|\bartificial intelligence\b|\bgenerative\b|\bChatGPT\b|\bCopilot\b|"
    r"\bClaude\b|\bmachine[- ]generated\b|\bvibe[- ]?cod\w*|\bcoding (agents?|assistants?)\b)")

A = (r"(ai|a\.i\.|llms?|genai|generative ai|generative|language models?|artificial intelligence|chatgpt|copilot|"
     r"claude|machine[- ]generated|vibe[- ]?cod\w*)")
NEG = r"(do not|don't|will not|won't|does not|doesn't|cannot|can't|can not|are not|is not|not)"
WORK = r"(code|contributions?|prs?|pull requests?|patch(es)?|commits?|changes|submissions?|content|issues|reports?)"

# A rule is about AI as the author of the work, not about AI as a topic. "LLM provider", "AI library" or
# "Copilot integration" name what a project builds; "AI generated", "used Copilot" or "AI tools" name how a
# change was made. Every cue below needs one of these origin phrases in the same sentence.
O = ("(" + "|".join([
    rf"{A}[- ]?(generated|assisted|written|authored|created|produced|made|aided|driven)",
    rf"{A}[- ]?((code|content|coding|writing) )?(tools?|assistants?|generators?|agents?|output|outputs|assistance|"
    r"help|helpers?|chatbots?|use|usage|spam|slop)\b",
    rf"{A}[- ]?(prs?|pull requests?|patch(es)?|contributions?|submissions?|code)\b",
    rf"\b(generated|written|created|produced|authored|made|assisted|aided)\b[^.;,]{{0,50}}?\b(by|with|using|from|through|via)\b"
    rf"[^.;,]{{0,60}}?\b{A}",
    rf"\b{WORK} (from|by) (an? )?{A}",
    rf"\b(use|using|used|uses|usage)( of)? (an? |any |the )?{A}",
    rf"\b{A} (was|were|is|are|has been|have been) used",
    rf"\b{A} help(s|ed)? (you|to)",
    rf"\b(you are|you're) an? {A}",
]) + ")")

BANNED = [
    rf"\b{NEG} (be )?(accept|allow|permit|merge|take|want|welcome|consider)\w*\b[^.;,]{{0,60}}?{O}",
    rf"{O}[^.;]{{0,90}}?\b(not (be )?(accepted|allowed|permitted|welcome|welcomed|acceptable|merged|considered)|"
    r"not something we (can |will )?accept|prohibited|banned|forbidden|rejected|will be (closed|rejected|declined)|"
    r"closed without|must not be (committed|submitted|used|contributed))",
    r"\b(prohibit\w*|ban(s|ned|ning)?|forbid\w*|disallow\w*|reject(s|ed)?|decline(s|d)?|close(s|d)?|refrain from|"
    rf"zero tolerance)\b[^.;]{{0,100}}?{O}",
    rf"\bno {O}[^.;]{{0,10}}\b{WORK}",
    rf"\bno {A}[- ]?(generated|assisted|written)? ?{WORK}",
    rf"\b(must not|may not|should not|shouldn't|must never|never|do not|don't|please don't|please do not) "
    rf"(submit|send|open|post|contribute|commit|include)\b[^.;]{{0,60}}?{O}",
    # "don't use AI" alone is advice ("...and we'll help you"); it is a rule when it names the work
    rf"\b(must not|may not|should not|shouldn't|must never|never|do not|don't|please don't|please do not) "
    rf"use {A}[^.;]{{0,60}}\b({WORK[1:-1]}|contribut\w*)\b",
    # PR template checkboxes that make you attest no AI was used (Gentoo, NetBSD style)
    rf"\b(has|have|was|were) not been (created|generated|written|made|produced|authored)[^.;]{{0,90}}\b{A}",
    r"\bmust be (written|authored|made|created) by (a )?(human|person|people)\b",
]
# Phrases that turn a "do not" into a condition: "do not submit AI code you have not reviewed". They only count
# inside the same sentence as the rule, so "Please open an issue first unless..." does not soften a ban.
CONDITION = re.compile(
    r"\b((?<!closed )(?<!closing )(?<!rejected )(?<!declined )(?<!removed )(?<!deleted )without (first )?(an? |any )?([\w-]+ ){0,2}?(review|reviewing|understanding|testing|checking|"
    r"verifying|disclos\w*|declar\w*|editing)|"
    r"unless|blindly|unreviewed|not (been )?reviewed|(has|have) not (\w+ )?(read|reviewed|tested|understood)|"
    r"don't understand|do not understand|cannot explain|can't explain|"
    r"low[- ]effort|spam|as long as|provided that)\b", re.I)
DISCLOSE = [
    r"\b(disclose|declare|disclosure|acknowledge|mention|indicate|label|tell us|let us know|reveal|flag)\w*\b"
    rf"[^.;]{{0,90}}?{O}",
    rf"\b(add|leave|include|write) a note\b[^.;]{{0,60}}?{O}",
    rf"\bstate (whether|if|which|that|how|what)\b[^.;]{{0,60}}?{O}",
    rf"{O}[^.;]{{0,90}}?\b(must|should|need to|needs to|has to|have to) be "
    r"(disclosed|declared|mentioned|noted|labeled|labelled|stated|acknowledged)",
    rf"{O}[^.;]{{0,90}}?\b(disclose|declare|mention|reveal|say so|tell us|let us know|state (it|this|that|so))\b",
    rf"{O}[^.;]{{0,90}}?\b(trailer|co-authored-by)\b",
    rf"^\s*[-*]?\s*\[[ xX]?\][^\n]*{O}",
    r"\b(assisted|generated)-by(:| trailer)",
]
ALLOWED = [
    rf"{O}[^.;]{{0,70}}?\b(is|are) (allowed|welcome|permitted|fine|ok|okay|acceptable|accepted)",
    rf"\b(may|can|free to|welcome to|happy for you to|allowed to|okay to|ok to|fine to) (\w+ )?(use|using) "
    rf"(an? |any )?{A}\b",
    rf"\b(welcome|accept)\w*\b[^.;,]{{0,50}}?{O}",
    rf"\b{A}[^.;]{{0,30}}\b(may|can) be used\b",
]
# Brazilian Portuguese. Keep IA out of the English authorship patterns: lowercase
# "ia" is also a verb. Match how a contribution was made, not a project's AI features.
PT_AI = r"(?:ia|inteligência artificial|chatgpt|copilot|claude)\b"
PT_TOOL = rf"(?:ferramentas? de )?{PT_AI}"
PT_MADE = rf"\b(?:gerad|escrit|criad|produzid|assistid)[oa]s? (?:integralmente )?(?:por|pelo|pela|com) (?:a |o )?{PT_TOOL}"
PT_USE = rf"\b(?:uso de|usou|usar|utilizou|utilizar) (?:a |o )?{PT_TOOL}"


def _pt(patterns):
    # Markdown can wrap a sentence between the authorship phrase and the tool.
    return [pat.replace(" ", r"\s+") for pat in patterns]


BANNED += _pt([
    rf"\b(?:não (?:aceitamos|permitimos|enviem?|aceita)|rejeitamos|rejeita)\b[^.;]{{0,80}}?{PT_MADE}",
    rf"{PT_MADE} (?:não (?:são|é) (?:aceit|permitid)|(?:serão|será) (?:recusad|rejeitad))[oa]s?\b",
    rf"\b(?:é proibido|não é permitido|não pode|não permitimos) (?:o )?{PT_USE}",
])
DISCLOSE += _pt([
    rf"\b(?:declare|declarar|informe|informar|mencione|indique)\b[^.;]{{0,60}}?{PT_USE}",
    rf"(?:{PT_USE}|{PT_MADE})[^.;]{{0,70}}?\b(?:informe|declare|mencione|assisted-by|deve ser declarad[oa])\b",
])
ALLOWED += _pt([
    rf"\b(?:pode|podem|é permitido) (?:usar|utilizar) (?:a |o )?{PT_TOOL}",
    rf"\b(?:aceitamos|permitimos)\b[^.;,]{{0,60}}?{PT_MADE}",
    rf"(?:{PT_USE}|{PT_MADE}|\bferramentas? de {PT_AI}) (?:é|são) (?:permitid|aceit|bem-vind)[oa]s?\b",
])
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z*_`\[>(-])|(?<=[.!?])\s*\n")


@dataclass
class Rule:
    kind: str
    path: str
    line: int
    text: str
    link: str
    conditional: bool = False


@dataclass
class Welcome:
    verdict: str = "unknown"
    rules: list = field(default_factory=list)
    files_read: list = field(default_factory=list)
    agent_files: list = field(default_factory=list)

    def as_dict(self):
        return {
            "verdict": self.verdict,
            "rules": [r.__dict__ for r in self.rules],
            "files_read": self.files_read,
            "agent_files": self.agent_files,
        }


def policy_files(paths):
    """Pick the files that can hold a contribution rule, root first, at most 15."""
    picked = []
    for p in paths:
        folder, _, name = p.rpartition("/")
        folder = folder + "/" if folder else ""
        if folder.lower() in POLICY_DIRS and POLICY_NAME.match(name):
            picked.append(p)
        elif re.search(r"(^|/)(ai|llm)[_-]?polic", p, re.I) and p.count("/") <= 3:
            picked.append(p)
    def order(path):
        folder, _, name = path.rpartition("/")
        match = POLICY_NAME.match(name)
        translated = bool(match and match.group("language"))
        if translated:
            name = name[:match.start("language") - 1] + name[match.end("language"):]
        return ("readme" in path.lower(), "code_of_conduct" in path.lower(), translated,
                path.count("/"), folder.lower(), name.lower(), path.lower())

    picked.sort(key=order)
    return picked[:15]


def paragraphs(text):
    """Split markdown into paragraphs and list items, skipping fenced code. Yields (first_line, lines)."""
    block, start, fenced = [], 0, False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
            if block:
                yield start, block
                block = []
            continue
        if fenced:
            continue
        new_item = bool(re.match(r"^([-*+]|\d+[.)])\s", line)) or line.startswith("#")
        if not line or (new_item and block):
            if block:
                yield start, block
            block = []
            if not line:
                continue
        if not block:
            start = n
        block.append(raw)
    if block:
        yield start, block


def _line_of(start, lines, offset):
    pos = 0
    for i, ln in enumerate(lines):
        pos += len(ln) + 1
        if offset < pos:
            return start + i, ln.strip()
    return start + len(lines) - 1, lines[-1].strip()


def _sentences(joined):
    """Split a paragraph into (offset, sentence). A list item or a heading is already its own paragraph."""
    pos = 0
    for m in SENTENCE_END.finditer(joined):
        yield pos, joined[pos:m.start()]
        pos = m.end()
    if pos < len(joined):
        yield pos, joined[pos:]


def _plain(text):
    """Lower case text without markdown emphasis or repeated spaces, and where each kept character came from."""
    out, where = [], []
    for i, ch in enumerate(text.lower()):
        if ch in "*_`":
            continue
        if ch == " " and out and out[-1] == " ":
            continue
        out.append(ch)
        where.append(i)
    where.append(len(text))
    return "".join(out), where


# "we close AI PRs without review" is a ban: a "without" that comes after the closing verb describes how they
# close, not a condition on the contributor.
CLOSING = re.compile(r"\b(we|we'll|we will|maintainers|they|will be|are|is|gets?|may be|can be) (\w+ ){0,2}?(clos|reject|declin|remov|delet|ban)\w*\b")


def _condition(low):
    if re.search(r"\b(?:desde que|revise (?:cada linha|o resultado))\b", low):
        return True
    if re.search(r"\bsem (?:revisão|revisar|testar)\b", low) and not re.search(
            r"\b(?:rejeitamos|recusamos|fechamos) sem revisão\b", low):
        return True
    for m in CONDITION.finditer(low):
        clause = re.split(r"[,;:]", low[:m.start()])[-1]  # only the part of the sentence the "without" is in
        if m.group(0).startswith("without") and CLOSING.search(clause):
            continue
        return m
    return None


def classify_sentence(sentence):
    """Return (kind, match_start, conditional) for one sentence, or None."""
    low, where = _plain(sentence)
    for kind, patterns in (("banned", BANNED), ("disclose", DISCLOSE), ("allowed", ALLOWED)):
        for pat in patterns:
            m = re.search(pat, low, re.M)
            if not m:
                continue
            if kind == "allowed" and re.search(r"\b(no|not|never|não)\s+(\w+\s+)?$", low[:m.start()]):
                continue  # "No AI generated media is allowed" is not a permission
            if kind == "banned" and _condition(low):
                return "allowed", where[m.start()], True  # "we close AI PRs that were not reviewed" is a condition
            return kind, where[m.start()], kind == "allowed" and bool(_condition(low))
    return None


def classify_paragraph(start, lines):
    joined = "\n".join(lines)
    if not AI_TERM.search(joined):
        return None
    found = []
    for offset, sentence in _sentences(joined):
        hit = classify_sentence(sentence)
        if hit:
            kind, at, cond = hit
            # quote the line where the AI word sits, not where a long match happens to begin
            term = re.search(rf"\b(?:{A}|ia\b|inteligência\s+artificial\b)", sentence[at:].lower())
            line, text = _line_of(start, lines, offset + at + (term.start() if term else 0))
            found.append((kind, line, text, cond))
    if not found:
        return None
    return min(found, key=lambda f: ORDER.index(f[0]))


def check_welcome(source):
    paths = source.paths()
    result = Welcome()
    lower = {p.lower(): p for p in paths}
    result.agent_files = sorted(lower[a] for a in AGENT_FILES if a in lower)
    for path in policy_files(paths):
        text = source.read(path)
        if text is None:
            continue
        result.files_read.append(path)
        for start, lines in paragraphs(text):
            found = classify_paragraph(start, lines)
            if found:
                kind, line, quote, cond = found
                quote = re.sub(r"\s+", " ", quote)[:240]
                result.rules.append(Rule(kind, path, line, quote, source.link(path, line), cond))
    if result.rules:
        result.verdict = min((r.kind for r in result.rules), key=ORDER.index)
    return result
