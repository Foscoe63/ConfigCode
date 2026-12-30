"""Read-only view of what OpenCode 2 has actually loaded, via ``opencode api``.

Config files alone do not tell the whole story: credentials live in OpenCode's
database, and plugins and accounts add providers, MCP servers and skills. Only
names and status are kept here; provider settings can hold API keys.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional

KINDS = ("provider", "mcp", "skill", "plugin", "agent")


class OpenCodeUnavailable(Exception):
    """OpenCode 2 could not be found or did not answer."""


def find_opencode() -> Optional[str]:
    # Apps started from Finder get a minimal PATH, so also check usual places.
    found = shutil.which("opencode")
    if found:
        return found
    home = Path.home()
    for path in (
        Path("/opt/homebrew/bin/opencode"),
        Path("/usr/local/bin/opencode"),
        home / ".opencode" / "bin" / "opencode",
        home / ".local" / "bin" / "opencode",
    ):
        if path.is_file():
            return str(path)
    return None


def _get(binary: str, path: str) -> list:
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([str(Path(binary).parent), env.get("PATH", "")])
    try:
        done = subprocess.run(
            [binary, "api", "get", path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            cwd=str(Path.home()),
            env=env,
        )
        data = json.loads(done.stdout)["data"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        raise OpenCodeUnavailable(f"opencode api get {path} failed") from None
    if not isinstance(data, list):
        raise OpenCodeUnavailable(f"unexpected answer from {path}")
    return data


def _short(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home) :] if path.startswith(home) else path


def _row(name: object, detail: object = "", status: object = "") -> Dict[str, str]:
    return {"name": str(name), "detail": str(detail or ""), "status": str(status or "")}


def fetch(kind: str) -> List[Dict[str, str]]:
    """Rows of ``{name, detail, status}`` for one of ``KINDS``."""
    if kind not in KINDS:
        raise ValueError(kind)
    binary = find_opencode()
    if not binary:
        raise OpenCodeUnavailable("opencode command not found")
    items = _get(binary, f"/api/{kind}")
    if not items:
        # A freshly started service answers before plugins and accounts load.
        time.sleep(3)
        items = _get(binary, f"/api/{kind}")
    rows: List[Dict[str, str]] = []
    if kind == "provider":
        models = _get(binary, "/api/model")
        for item in items:
            count = sum(1 for m in models if m.get("providerID") == item.get("id"))
            name = item.get("name") or item.get("id")
            rows.append(_row(name, item.get("id"), f"{count} models"))
    elif kind == "mcp":
        for item in items:
            status = item.get("status")
            if isinstance(status, dict):
                status = status.get("status")
            rows.append(_row(item.get("name"), "", status))
    elif kind == "skill":
        for item in items:
            path = _short(str(item.get("path") or "built-in"))
            rows.append(_row(item.get("id"), path))
    elif kind == "plugin":
        for item in items:
            source = item.get("source")
            if not isinstance(source, dict) or source.get("type") == "builtin":
                continue
            target = str(source.get("target") or source.get("path") or "")
            state = (item.get("state") or {}).get("status")
            rows.append(_row(item.get("id"), _short(target), state))
    else:
        for item in items:
            if not item.get("hidden"):
                name = item.get("name") or item.get("id")
                rows.append(_row(name, item.get("description"), item.get("mode")))
    return sorted(rows, key=lambda r: r["name"].lower())
