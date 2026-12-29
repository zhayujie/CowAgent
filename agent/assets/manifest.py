"""Which files are the user's assets: what history keeps and sync carries.

An allowlist over the shared root, because the workspace also holds things
that must never leave the machine (credentials, config, device tokens,
databases) and whole project checkouts an Agent works in. Persona, memory,
knowledge and skills are listed, for the default Agent at the root and for
every other Agent under ``agents/<id>/``. End users' data (``users/``,
``guests/``) is theirs, not the owner's, and stays out.
"""

from __future__ import annotations

import functools
import os
import re
import stat
from pathlib import Path
from typing import Iterator, List, Optional, Set, Tuple

PERSONA_FILES = ("AGENT.md", "USER.md", "RULE.md", "MEMORY.md")
TREE_DIRS = ("memory", "knowledge", "skills")
MAX_FILE_BYTES = 5 * 1024 * 1024
# History covers assets up to this much in all, in listing order; files past
# it are left as history last recorded them, so a workspace that holds large
# data sets is not copied into history whole.
MAX_TOTAL_BYTES = 512 * 1024 * 1024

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


@functools.lru_cache(maxsize=1)
def _shipped_skills() -> frozenset:
    """Skills the installation ships. Startup copies them over each workspace's
    copy (``_sync_builtin_skills`` in app.py), so every device runs its own
    install's version: carried between devices of different versions they would
    only clash, and be overwritten at the next start anyway."""
    builtin = Path(__file__).resolve().parents[2] / "skills"
    try:
        return frozenset(e.name for e in os.scandir(builtin) if e.is_dir() and (Path(e.path) / "SKILL.md").is_file())
    except OSError:
        return frozenset()


def _skip_file(name: str) -> bool:
    return name in _SKIP_FILES or name.startswith(".") or name.endswith(_SKIP_SUFFIXES)


def _listing(directory: Path, prefix: str, unread: Set[str], *,
             follow_root_link: bool = False) -> Tuple[List[str], List[str]]:
    """List real directories and regular files. A failed listing covers the whole prefix."""
    dirs, files = [], []
    try:
        if not follow_root_link and directory.is_symlink():
            return [], []
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    dirs.append(entry.name)
                elif entry.is_file(follow_symlinks=False):
                    files.append(entry.name)
    except (FileNotFoundError, NotADirectoryError):
        return [], []
    except OSError:
        unread.add(prefix)
    return sorted(dirs), sorted(files)


def _workspace(root: Path, prefix: str, unread: Set[str]) -> Iterator[Tuple[str, Path]]:
    for name in PERSONA_FILES:
        path = root / name
        try:
            mode = path.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            unread.add(f"{prefix}{name}")
            continue
        if stat.S_ISREG(mode):
            yield f"{prefix}{name}", path
    for tree in TREE_DIRS:
        pending = [(root / tree, f"{prefix}{tree}/")]
        while pending:
            directory, rel_dir = pending.pop()
            dirs, files = _listing(directory, rel_dir, unread)
            for name in files:
                if not _skip_file(name) and (tree != "memory" or name.endswith(".md")):
                    yield f"{rel_dir}{name}", directory / name
            shipped = _shipped_skills() if rel_dir == f"{prefix}skills/" else ()
            pending.extend((directory / d, f"{rel_dir}{d}/") for d in reversed(dirs)
                           if d not in _SKIP_DIRS and not d.startswith(".") and d not in shipped)


def iter_assets(root: Path, unread: Optional[Set[str]] = None) -> Iterator[Tuple[str, Path]]:
    """Yield assets and collect unread file paths and directory prefixes (ending in '/')."""
    root = Path(root)
    unread = set() if unread is None else unread
    yield from _workspace(root, "", unread)
    agents = root / "agents"
    dirs, _ = _listing(agents, "agents/", unread, follow_root_link=True)
    for name in dirs:
        if _AGENT_ID.match(name):
            yield from _workspace(agents / name, f"agents/{name}/", unread)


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
    if parts[0] == "skills" and len(parts) > 2 and parts[1] in _shipped_skills():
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
