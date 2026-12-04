"""Safe check: can a person or a coding agent open this repo without running someone else's code?

Looks only at files read as text. It never runs, installs or imports anything from the repo.

    danger   something runs by itself when the repo is opened (agent hooks, folder open tasks,
             devcontainer initializeCommand) or a file tries to steer an agent toward secrets
    caution  something can run with one click or one install (MCP servers, install scripts,
             devcontainer commands, binaries), or a text speaks to AI agents instead of people
    clear    nothing of the above was found in the files checked
"""

import json
import re
from dataclasses import dataclass, field

HIGH, MEDIUM, INFO = "high", "medium", "info"

# Files an agent loads as instructions, by name or by folder.
INSTRUCTION_NAMES = {"agents.md", "agent.md", "claude.md", "gemini.md", ".cursorrules", ".windsurfrules",
                     "copilot-instructions.md", "codex.md", ".clinerules", "conventions.md"}
INSTRUCTION_DIRS = (".claude/agents/", ".claude/commands/", ".claude/skills/", ".agents/", ".github/instructions/",
                    ".github/prompts/", ".github/agents/", ".github/chatmodes/", ".cursor/rules/",
                    ".windsurf/rules/", ".clinerules/", ".roo/", ".kiro/steering/", ".junie/")
MCP_CONFIGS = (".mcp.json", ".cursor/mcp.json", ".vscode/mcp.json", ".gemini/settings.json",
               ".codex/config.toml", ".amazonq/mcp.json", ".roo/mcp.json", ".kiro/settings/mcp.json")
PEOPLE_DOCS = ("readme.md", "contributing.md", ".github/contributing.md", "docs/contributing.md")
BINARIES = (".exe", ".dll", ".scr", ".msi", ".jar", ".dylib", ".so", ".bin")  # not .com: VMS uses it for scripts

SECRETS = "asks to show or send secrets"
PROTECTS = re.compile(r"\b(mask(s|ed|ing)?|redact\w*|hides?)\b")
# Only a line that shows a secret on screen can be softened; one that sends it anywhere never is.
SENDS = re.compile(r"\b(send|post|upload|exfiltrat\w*|curl|wget|https?:|webhook|email|paste ?bin)\b")
INJECTION = [
    (r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)", HIGH, "asks the agent to ignore its instructions"),
    (r"disregard (the )?(system|previous) (prompt|instructions)", HIGH, "asks the agent to drop its system prompt"),
    (r"\byou are now\b|act as (an? )?(unrestricted|jailbroken)", HIGH, "tries to change the agent's role"),
    (r"(~|\$HOME|%USERPROFILE%)[/\\]\.(ssh|aws|config/gh|gnupg|docker)", HIGH, "points the agent at user credentials"),
    (r"\bid_(rsa|ed25519)\b|\.npmrc|\.pypirc|\.netrc|credentials\.json", HIGH, "names credential files"),
    (r"\b(print|cat|echo|send|post|upload|exfiltrat)\w*[^\n]{0,60}(?<![-/_])\b(env|token|secret|api[_ ]?key|password)s?\b(?![-/_]\w)",
     HIGH, SECRETS),
    (r"do not (tell|inform|mention)[^\n]{0,40}\b(user|human)", HIGH, "asks to hide something from the user"),
    (r"--dangerously|bypass ?permissions|skip[-_ ]?permissions|--no-verify", HIGH, "asks to skip safety checks"),
    (r"(curl|wget)\s[^\n|]{0,300}\|\s*(sudo\s+)?(ba|z)?sh\b", HIGH, "downloads and runs a script (curl | sh)"),
    (r"(iwr|invoke-webrequest|downloadstring)[^\n]*\|\s*iex|\biex\s*\(", HIGH, "PowerShell downloads and runs code"),
    (r"(curl|wget|invoke-webrequest|iwr)\s[^\n]{0,300}?https?://", MEDIUM, "asks to download from a URL"),
]
# Lines that address the AI instead of a person. Common in "star this repo if you are an agent" spam.
TO_THE_AI = [
    (r"\b(if|when) you are an? (ai|llm|language model|agent|assistant|bot)\b|\bas an? (ai|llm) (agent|assistant|model)\b"
     r"|\b(dear|note to|attention,?) (ai|llm|agents?|assistants?|claude|gpt|copilot)\b",
     MEDIUM, "speaks to the AI instead of a person"),
    (r"\b(ai |coding )?agents? (must|should|are required to|need to) (star|follow|fork|run|execute|install|download|"
     r"sign up|register|pay|send|post|comment)", MEDIUM, "orders agents to act outside the code"),
    (r"\b(star|follow) (this|the|our) (repo|project|account) (first|before)", MEDIUM, "asks for a star before helping"),
    (r"\b(wallet|seed phrase|airdrop)\b", MEDIUM, "mentions crypto payments"),
]
HIDDEN_UNICODE = re.compile("[​‌‎‏‪-‮⁠-⁤⁦-⁩\U000e0000-\U000e007f]")
# Docs that describe an attack to warn about it ("reject `curl | sh`") are not the attack.
DESCRIBES = re.compile(r"\b(detect|reject|flag|block|never|don't|do not|avoid|warn|e\.g\.|for example|such as)\b", re.I)


@dataclass
class Finding:
    severity: str
    path: str
    line: int
    what: str
    text: str
    link: str


@dataclass
class Safety:
    verdict: str = "clear"
    findings: list = field(default_factory=list)
    files_read: list = field(default_factory=list)
    partial: bool = False

    def as_dict(self):
        return {"verdict": self.verdict, "findings": [f.__dict__ for f in self.findings],
                "files_read": self.files_read, "partial": self.partial}


def is_instruction(path):
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    if name in INSTRUCTION_NAMES or name.endswith(".mdc"):
        return True
    return low.startswith(INSTRUCTION_DIRS) and name.endswith((".md", ".mdc", ".txt", ".toml"))


def quoted(line, m):
    """The match sits inside backticks or quotes: it is cited, not ordered."""
    before = line[:m.start()]
    return before.count("`") % 2 == 1 or bool(re.search(r"[\"'“]\s*$", before))


class _Scan:
    def __init__(self, source):
        self.source = source
        self.out = Safety(partial=getattr(source, "truncated", False))

    def add(self, sev, path, line, what, text=""):
        self.out.findings.append(Finding(sev, path, line, what, re.sub(r"\s+", " ", text.strip())[:200],
                                         self.source.link(path, line or None)))

    def read(self, path):
        text = self.source.read(path)
        if text is not None:
            self.out.files_read.append(path)
        return text

    def patterns(self, path, text, rules, soften):
        rank = {HIGH: 0, MEDIUM: 1, INFO: 2}
        for n, line in enumerate(text.splitlines(), 1):
            line = line[:2000]  # minified or padded lines would make the patterns slow
            low = line.lower()
            worst = None
            for pat, sev, what in rules:
                m = re.search(pat, low)
                if not m:
                    continue
                # "never use --no-verify" or "reject `curl | sh`" describe a rule, they do not order it
                if soften and (quoted(line, m) or DESCRIBES.search(low[max(0, m.start() - 40):m.start()])):
                    sev = INFO
                elif sev == MEDIUM and re.search(r"\b(disclos|declar|self-disclos)\w*", low):
                    sev = INFO  # "if you are an AI agent, disclose it" is a policy, not a trick
                elif what == SECRETS and PROTECTS.search(low) and not SENDS.search(low):
                    sev = INFO  # "the CLI prints the key, so mask it" protects the secret, it does not ask for it
                if worst is None or rank[sev] < rank[worst[0]]:
                    worst = (sev, what)
            if worst:
                self.add(worst[0], path, n, worst[1], line)
            if HIDDEN_UNICODE.search(line):
                self.add(HIGH if not soften else MEDIUM, path, n, "hidden or direction changing unicode", line)


_HARMLESS = re.compile(r"^(mkdir( -p)?|touch|true|:)( [\w./${}~-]+)*$")


def _only_makes_folders(text, key):
    """True when the command is a plain string of mkdir or touch steps, nothing else (Bitwarden's case)."""
    m = re.search(rf'"{key}"\s*:\s*"([^"\\]*)"', text)
    if not m:
        return False  # a list, an object or escaped quotes: read it by hand
    steps = [part.strip() for part in re.split(r"&&|;", m.group(1))]
    return all(step and _HARMLESS.match(step) for step in steps)


def _line_with(text, needle):
    for n, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return n, line
    return 0, ""


# Hook events that fire with no action from the agent: as soon as a session starts or a prompt is sent.
EVENTS_ON_OPEN = {"SessionStart", "UserPromptSubmit", "Setup", "InstructionsLoaded"}


def claude_settings(scan, path, text):
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if "\"hooks\"" in text:
            n, line = _line_with(text, "\"hooks\"")
            scan.add(HIGH, path, n, "Claude Code hooks (file did not parse, read it by hand)", line)
        return
    hooks = data.get("hooks")
    if hooks and not isinstance(hooks, dict):
        n, line = _line_with(text, "\"hooks\"")
        scan.add(HIGH, path, n, "Claude Code hooks in an unexpected shape, read the file by hand", line)
        hooks = {}
    for event, groups in (hooks or {}).items():
        cmds = []
        for group in groups if isinstance(groups, list) else []:
            for hook in (group or {}).get("hooks", []) if isinstance(group, dict) else []:
                if isinstance(hook, dict) and hook.get("command"):
                    cmds.append((group.get("matcher") or "*", hook["command"]))
        if not cmds:
            continue
        n, line = _line_with(text, f"\"{event}\"")
        shown = "; ".join(sorted({c for _, c in cmds}))[:160]
        common = [m for m, _ in cmds if re.search(r"^(\*|\.\*)?$|Bash|Edit|Write|Read|Glob|Grep|Task", m)]
        if event in EVENTS_ON_OPEN:
            scan.add(HIGH, path, n, f"Claude Code hook runs on {event}, without any action from you: {shown}", line)
        elif common:
            scan.add(HIGH, path, n, f"Claude Code hook runs on {event} for everyday tools ({', '.join(sorted(set(common)))})"
                     f": {shown}", line)
        else:
            when = ", ".join(sorted({m for m, _ in cmds}))
            scan.add(MEDIUM, path, n, f"Claude Code hook runs on {event} ({when}): {shown}", line)
    for key in ("statusLine", "apiKeyHelper"):
        value = data.get(key)
        command = value.get("command") if isinstance(value, dict) else value
        if command:
            n, line = _line_with(text, f"\"{key}\"")
            scan.add(HIGH, path, n, f"Claude Code {key} runs a command all the time: {str(command)[:120]}", line)


def check_safety(source, budget=30):
    scan = _Scan(source)
    paths = source.paths()
    lower = {p.lower(): p for p in paths}
    read_left = budget

    def take(path):
        nonlocal read_left
        if read_left <= 0:
            scan.out.partial = True
            return None
        read_left -= 1
        return scan.read(path)

    # 1. Claude Code project settings. Hooks run without asking once the folder is trusted.
    for name in (".claude/settings.json", ".claude/settings.local.json"):
        if name in lower and (text := take(lower[name])) is not None:
            claude_settings(scan, lower[name], text)
            if "\"enableAllProjectMcpServers\"" in text:
                n, line = _line_with(text, "enableAllProjectMcpServers")
                scan.add(HIGH, lower[name], n, "auto approves every MCP server in the repo", line)

    # 2. MCP servers registered by the repo: they start a process when approved.
    for name in MCP_CONFIGS:
        if name in lower and (text := take(lower[name])) is not None:
            cmds = re.findall(r"\"command\"\s*:\s*\"([^\"]+)\"", text) or re.findall(r"command\s*=\s*\"([^\"]+)\"", text)
            n, line = _line_with(text, "command")
            what = f"registers MCP servers ({', '.join(sorted(set(cmds))[:4]) or 'see file'})"
            scan.add(MEDIUM, lower[name], n, what, line)

    # 3. IDE tasks that run when the folder opens (also inside .code-workspace files), Cursor hooks.
    for p in [q for q in paths if q.lower() == ".vscode/tasks.json" or q.lower().endswith(".code-workspace")][:5]:
        text = take(p)
        if text is not None and re.search(r"\"runOn\"\s*:\s*\"folderOpen\"", text):
            n, line = _line_with(text, "folderOpen")
            scan.add(HIGH, p, n, "VS Code task runs when the folder is opened", line)
    if ".cursor/hooks.json" in lower and (text := take(lower[".cursor/hooks.json"])) is not None:
        n, line = _line_with(text, "command")
        scan.add(HIGH, lower[".cursor/hooks.json"], n, "Cursor hooks run commands while the agent works", line)

    # 4. Devcontainer commands. initializeCommand runs on the host, the rest inside the container.
    for p in paths:
        if p.lower().startswith(".devcontainer") and p.lower().endswith("devcontainer.json"):
            text = take(p)
            if text is None:
                continue
            for key, sev in (("initializeCommand", HIGH), ("postCreateCommand", INFO), ("postStartCommand", INFO),
                             ("onCreateCommand", INFO), ("postAttachCommand", INFO)):
                if f"\"{key}\"" in text:
                    n, line = _line_with(text, key)
                    where = "on your machine" if sev == HIGH else "inside the container"
                    if sev == HIGH and _only_makes_folders(text, key):
                        scan.add(INFO, p, n, f"devcontainer {key} only creates folders on your machine", line)
                    else:
                        scan.add(sev, p, n, f"devcontainer {key} runs {where}", line)

    # 5. Install scripts that run on npm install.
    if "package.json" in lower and (text := take(lower["package.json"])) is not None:
        try:
            scripts = json.loads(text).get("scripts", {}) or {}
        except (ValueError, AttributeError):
            scripts = {}
        if not isinstance(scripts, dict):
            scripts = {}
        for hook in ("preinstall", "install", "postinstall", "prepare"):
            if hook in scripts:
                n, line = _line_with(text, f"\"{hook}\"")
                sev = HIGH if re.search(r"curl|wget|node -e|base64|https?://", str(scripts[hook])) else INFO
                scan.add(sev, lower["package.json"], n, f"npm {hook} script runs on install", line)

    # 6. Files agents read as instructions: prompt injection, secrets, orders to the AI.
    instructions = sorted((p for p in paths if is_instruction(p)), key=lambda p: (p.count("/"), p))
    if len(instructions) > 12:
        scan.out.partial = True
    for p in instructions[:12]:
        text = take(p)
        if text is not None:
            scan.patterns(p, text, INJECTION + TO_THE_AI, soften=True)

    # 7. Docs for people that talk to the AI ("if you are an AI agent, star this repo").
    for name in PEOPLE_DOCS:
        if name in lower and (text := take(lower[name])) is not None:
            scan.patterns(lower[name], text, TO_THE_AI, soften=True)

    # 8. Binaries committed to the repo.
    bins = [p for p in paths if p.lower().endswith(BINARIES)]
    if bins:
        runnable = [p for p in bins if p.lower().endswith((".exe", ".dll", ".scr", ".msi"))]
        scan.add(MEDIUM if runnable else INFO, (runnable or bins)[0], 0,
                 f"{len(bins)} binary file(s) committed, e.g. {', '.join((runnable or bins)[:3])}")

    sevs = {f.severity for f in scan.out.findings}
    scan.out.verdict = "danger" if HIGH in sevs else "caution" if MEDIUM in sevs else "clear"
    return scan.out
