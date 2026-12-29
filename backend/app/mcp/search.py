"""The built-in web search: duckduckgo-mcp-server, which needs no account or key."""

import os
import subprocess
import sys
from pathlib import Path

from ..config import ROOT
from .client import McpServer

SANDBOX = "/usr/bin/sandbox-exec"
# Its routine messages would write every address it opens to the server log.
START = "import logging; logging.disable(logging.INFO); from duckduckgo_mcp_server.server import main; main()"


def sandbox_profile(home: Path, root: Path) -> str:
    """Rules for macOS. For each request, the last rule that matches decides."""
    tools = [root / "backend" / ".venv", root / ".tools" / "python"]
    parents = {parent for tool in tools for parent in tool.parents}
    readable = " ".join(f'(subpath "{path}")' for path in tools)
    visible = " ".join(f'(literal "{path}")' for path in sorted(parents))
    return "\n".join([
        "(version 1)",
        "(allow default)",
        # No chats, keys or personal files. It can read only its own program.
        f'(deny file-read* (subpath "{home}") (subpath "{root}") (subpath "/Volumes"))',
        f"(allow file-read-metadata {visible})",
        f"(allow file-read* {readable})",
        "(deny file-write*)",
        '(allow file-write* (literal "/dev/null"))',
        # It reaches the internet, but not Ollama, the chat or anything else on this Mac.
        '(deny network-outbound (remote ip "localhost:*"))',
        "(deny network-bind) (deny network-inbound)",
    ])


def sandbox_problem(secret: Path, port: int) -> str | None:
    """Try to break the sandbox on macOS. Returns what went wrong, or None if it holds."""
    if sys.platform != "darwin":
        return None
    attempt = (
        "import socket, sys\n"
        "try:\n    open(sys.argv[1], 'rb').read(1); print('READ')\nexcept OSError: pass\n"
        "try:\n    socket.create_connection(('127.0.0.1', int(sys.argv[2])), 3); print('CONNECTED')\n"
        "except OSError: pass\n"
        "import duckduckgo_mcp_server; print('DONE')\n"
    )
    command = [SANDBOX, "-p", sandbox_profile(Path.home().resolve(), ROOT),
               sys.executable, "-I", "-c", attempt, str(secret), str(port)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=60, cwd="/")
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"it did not start: {error}"
    if "READ" in result.stdout:
        return "it could read the chats"
    if "CONNECTED" in result.stdout:
        return "it could connect to other programs on this Mac"
    if "DONE" not in result.stdout:
        return f"it did not start: {result.stderr.strip()[-300:]}"
    return None


def search_server(settings) -> McpServer:
    # -I keeps Python from loading code from the current folder.
    command = [sys.executable, "-I", "-c", START]
    if settings.search_command:  # the tests use a stand-in
        command = settings.search_command.split()
    elif sys.platform == "darwin":
        profile = sandbox_profile(Path.home().resolve(), ROOT)
        command = [SANDBOX, "-p", profile, *command]
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/var/empty",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DDG_REGION": settings.search_region,
        "DDG_REF_URL_THRESHOLD": "0",  # always give full addresses, which the rules check
        "DDG_ALLOW_PRIVATE_URLS": "0",
        "DDG_CACHE_MAX_ENTRIES": "8",
    }
    # A company proxy, if this computer needs one.
    env |= {k: v for k, v in os.environ.items() if k.lower() in ("https_proxy", "no_proxy")}
    return McpServer("Web search", command, env)
