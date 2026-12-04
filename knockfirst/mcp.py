"""A tiny MCP server over stdio with one tool, check_repo. Standard library only.

Add it to your agent:

    {"mcpServers": {"knockfirst": {"command": "python", "args": ["-m", "knockfirst.mcp"]}}}
"""

import json
import sys

from . import __version__
from .cli import knock
from .source import SourceError, parse_slug

TOOL = {
    "name": "check_repo",
    "description": ("Before opening, cloning or sending a PR to a GitHub repo, check two things: whether its "
                    "maintainers welcome AI assisted contributions (banned, disclose, allowed, unknown, with the "
                    "exact sentence and link) and whether anything in it runs by itself when opened by an agent or "
                    "IDE (danger, caution, clear). Read only: nothing is cloned or executed."),
    "inputSchema": {
        "type": "object",
        "properties": {"repo": {"type": "string", "description": "owner/repo or a github.com URL"},
                       "ref": {"type": "string", "description": "optional branch, tag or commit"}},
        "required": ["repo"],
    },
}


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "knockfirst", "version": __version__}}
    elif method == "tools/list":
        result = {"tools": [TOOL]}
    elif method == "tools/call":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            # An agent can be talked into asking for any path, so this tool reads GitHub repos only, never the disk.
            repo = parse_slug(args["repo"])
            if repo is None:
                raise SourceError("repo must be owner/repo or a https://github.com/ URL; folders on disk are not read")
            report = knock(repo, ref=args.get("ref"), local=False)
            result = {"content": [{"type": "text", "text": json.dumps(report, indent=2)}], "isError": False}
        except (SourceError, KeyError) as err:
            result = {"content": [{"type": "text", "text": f"knockfirst: {err}"}], "isError": True}
    elif method == "ping":
        result = {}
    elif mid is None:
        return None  # notifications need no answer
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            reply = handle(msg) if isinstance(msg, dict) else {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
