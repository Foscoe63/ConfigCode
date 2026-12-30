"""Find skill files the way OpenCode 2 does."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterator

_MAX_DEPTH = 6
_NAMES = ("SKILL.md", "SKILL.txt")


def iter_skill_files(root: Path) -> Iterator[Path]:
    """Yield each skill file under ``root``, including ones in grouping folders.

    A folder holding a skill file is one skill and is not searched further.
    Hidden folders and ``node_modules`` are skipped.
    """
    if not root.is_dir():
        return
    seen: set[str] = set()
    for current, dirs, files in os.walk(root, followlinks=True):
        real = os.path.realpath(current)
        relative = Path(current).relative_to(root)
        if real in seen or len(relative.parts) > _MAX_DEPTH:
            dirs[:] = []
            continue
        seen.add(real)
        name = next((n for n in _NAMES if n in files), None)
        if name and relative.parts:
            dirs[:] = []
            yield Path(current) / name
            continue
        dirs[:] = sorted(
            d for d in dirs if not d.startswith(".") and d != "node_modules"
        )
