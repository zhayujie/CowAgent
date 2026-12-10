"""Which files are the user's assets: what history keeps and sync carries.

An allowlist over the shared root, because the workspace also holds things
that must never leave the machine (credentials, config, device tokens,
databases) and whole project checkouts an Agent works in. Persona, memory,
knowledge and skills are listed, for the default Agent at the root and for
every other Agent under ``agents/<id>/``. End users' data (``users/``,
``guests/``) is theirs, not the owner's, and stays out.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterator, Optional, Tuple

PERSONA_FILES = ("AGENT.md", "USER.md", "RULE.md", "MEMORY.md")
TREE_DIRS = ("memory", "knowledge", "skills")
MAX_FILE_BYTES = 5 * 1024 * 1024

_SKIP_DIRS = {"long-term", "node_modules", "__pycache__", ".evolution_backups", ".git", ".venv", "venv"}
_SKIP_FILES = {".DS_Store", "skills_config.json"}
_SKIP_SUFFIXES = (".pyc", ".tmp", ".swp", ".lock")
_AGENT_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")

# Notes that only ever grow: a conflict in one of these keeps both sides.
_GROWING = re.compile(r"^(agents/[^/]+/)?(MEMORY\.md|memory/.+\.md|knowledge/log\.md)$")
# Files the system generates from others: a merge keeps both sides, then
# generates the file again from what is there.
_REGENERATED = re.compile(r"^(?P<workspace>agents/[^/]+/)?knowledge/index\.md$")
_DAILY = re.compile(r"^(agents/[^/]+/)?memory/(users/[^/]+/)?\d{4}-\d{2}-\d{2}\.md$")
# Who the agent is: two of them written apart are two characters, not one to put together.
_IDENTITY = re.compile(r"^(agents/[^/]+/)?AGENT\.md$")


def _skip_file(name: str) -> bool:
    return name in _SKIP_FILES or name.startswith(".") or name.endswith(_SKIP_SUFFIXES)


def _raise_walk_error(error: OSError) -> None:
    # A partial listing would turn every unvisited file into a deletion.
    raise error


def _walk(root: Path, rel_prefix: str, md_only: bool) -> Iterator[Tuple[str, Path]]:
    if not root.is_dir() or root.is_symlink():
        return
    for dirpath, dirnames, filenames in os.walk(root, onerror=_raise_walk_error):
        dirnames[:] = sorted(d for d in dirnames
                             if d not in _SKIP_DIRS and not d.startswith(".")
                             and not os.path.islink(os.path.join(dirpath, d)))
        rel_dir = os.path.relpath(dirpath, root)
        for name in sorted(filenames):
            if _skip_file(name) or (md_only and not name.endswith(".md")):
                continue
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            rel = name if rel_dir == "." else f"{rel_dir}/{name}"
            yield f"{rel_prefix}{rel.replace(os.sep, '/')}", path


def _workspace(root: Path, prefix: str) -> Iterator[Tuple[str, Path]]:
    for name in PERSONA_FILES:
        path = root / name
        if path.is_file() and not path.is_symlink():
            yield f"{prefix}{name}", path
    for name in TREE_DIRS:
        yield from _walk(root / name, f"{prefix}{name}/", md_only=(name == "memory"))


def iter_assets(root: Path) -> Iterator[Tuple[str, Path]]:
    """``(relative posix path, absolute path)`` of every asset under ``root``."""
    root = Path(root)
    yield from _workspace(root, "")
    agents = root / "agents"
    if agents.is_dir():
        for entry in sorted(agents.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and _AGENT_ID.match(entry.name):
                yield from _workspace(entry, f"agents/{entry.name}/")


def is_asset_path(rel: str) -> bool:
    """Whether ``rel`` names a place an asset may live; guards writes that
    come from another device, which must never land outside the list."""
    parts = rel.split("/")
    if not rel or rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
        return False
    if parts[0] == "agents":
        if len(parts) < 3 or not _AGENT_ID.match(parts[1]):
            return False
        parts = parts[2:]
    if len(parts) == 1:
        return parts[0] in PERSONA_FILES
    if parts[0] not in TREE_DIRS:
        return False
    if any(p in _SKIP_DIRS or p.startswith(".") for p in parts[1:-1]) or _skip_file(parts[-1]):
        return False
    return parts[0] != "memory" or parts[-1].endswith(".md")


def merge_policy(rel: str) -> str:
    """``grow``: keep both sides of a conflict; ``regenerated``: keep both
    sides, then generate again; ``ask``: newer wins and the user is asked."""
    if _GROWING.match(rel):
        return "grow"
    if _REGENERATED.match(rel):
        return "regenerated"
    return "ask"


def is_daily(rel: str) -> bool:
    return bool(_DAILY.match(rel))


def is_identity(rel: str) -> bool:
    return bool(_IDENTITY.match(rel))


def generated_in(rel: str) -> Optional[str]:
    """Workspace prefix ("" or ``agents/<id>``) of a generated file, else None."""
    m = _REGENERATED.match(rel)
    return (m.group("workspace") or "").rstrip("/") if m else None
