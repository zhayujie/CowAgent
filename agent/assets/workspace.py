"""History of the other files in the workspace, such as code an Agent works on.

Off until the user lists paths in ``assets_workspace_paths``. It is a second
repository beside the assets' own (``system/assets/workspace.git``), because
sync sends that one to other devices whole: what is recorded here never leaves
the machine. Credentials, config files and databases are not recorded at all.
"""

from __future__ import annotations

import functools
import os
import re
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

from agent.assets import manifest
from agent.assets.repo import AssetError, AssetRepo
from common.log import logger

# Folders of an Agent's workspace that hold runtime state, other people's data,
# or the assets, which have a history of their own.
_PRIVATE_DIRS = {"agents", "guests", "runs", "scheduler", "system", "tmp", "users", *manifest.TREE_DIRS}
_SECRET_FILES = {"config.json", "mcp.json", "credentials.json", "secrets.json"}
_SECRET_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
_SECRET_SUFFIXES = (".env", ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")
_DATABASE = re.compile(r"\.(db|sqlite|sqlite3)(-wal|-shm|-journal)?$")


@functools.lru_cache(maxsize=256)
def _parse_entry(item: str) -> str:
    """One configured entry in its plain form, or "" for an unusable one (said once)."""
    text = item.strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or text.startswith(("/", "~")) or ".." in parts or ":" in parts[0]:
        logger.warning(f"[Assets] Ignoring assets_workspace_paths entry {item!r}: not a path inside the workspace")
        return ""
    # An entry covers all that is under it, so "src/**" is "src".
    while len(parts) > 1 and parts[-1] == "**":
        parts.pop()
    return "/".join(parts)


def parse_paths(value) -> Tuple[str, ...]:
    """The configured entries, relative to a workspace; unusable ones are dropped."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return ()
    entries = (_parse_entry(item) for item in value if isinstance(item, str))
    return tuple(dict.fromkeys(e for e in entries if e))


def _regex(entry: str) -> "re.Pattern":
    out = ""
    parts = entry.split("/")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == "**" and not last:
            out += "(?:[^/]+/)*"
            continue
        out += "".join("[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
                       for c in part.replace("**", "*"))
        out += "" if last else "/"
    return re.compile(out + r"(?:/.*)?", re.S)


def _fixed_part(entry: str) -> str:
    """The folders an entry names before its first wildcard."""
    parts = []
    for part in entry.split("/"):
        if "*" in part or "?" in part:
            break
        parts.append(part)
    return "/".join(parts)


def _split(rel: str) -> Tuple[str, str]:
    """``agents/<id>/`` (or "") and the path inside that Agent's workspace."""
    parts = rel.split("/", 2)
    if len(parts) == 3 and parts[0] == "agents" and manifest._AGENT_ID.match(parts[1]):
        return f"agents/{parts[1]}/", parts[2]
    return "", rel


def _skip_dir(name: str) -> bool:
    return name in manifest._SKIP_DIRS or name.startswith(".")


def _skip_file(name: str) -> bool:
    low = name.lower()
    return (manifest._skip_file(name) or low in _SECRET_FILES or low.startswith(_SECRET_PREFIXES)
            or low.endswith(_SECRET_SUFFIXES) or bool(_DATABASE.search(low)))


class WorkspaceRepo(AssetRepo):
    """The listed paths of every Agent's workspace, kept on this device only."""

    def __init__(self, root, git_dir, paths, author: bytes = b"CowAgent <local@cowagent>"):
        super().__init__(root, git_dir, author=author)
        self.set_paths(paths)
        from agent.tools.utils.credentials import credential_paths

        self._real_root = os.path.realpath(self.root)
        self._private = [os.path.realpath(p) for p in credential_paths()]

    def set_paths(self, paths) -> None:
        with self.lock:  # not in the middle of a scan
            self.paths = tuple(paths)
            self._rules = [(_fixed_part(p), _regex(p)) for p in self.paths]

    # ------------------------------------------------------------ what is recorded

    def _is_private(self, rel: str) -> bool:
        path = os.path.join(self._real_root, *rel.split("/"))
        return any(path == p or path.startswith(p + os.sep) for p in self._private)

    def covers(self, rel: str) -> bool:
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            return False
        _, inner = _split(rel)
        dirs = inner.split("/")[:-1]
        if (dirs and dirs[0] in _PRIVATE_DIRS) or any(_skip_dir(d) for d in dirs) or _skip_file(parts[-1]):
            return False
        try:
            rel.encode("utf-8")
        except UnicodeEncodeError:  # a file name git trees written here cannot hold
            return False
        return (not manifest.is_asset_path(rel) and not self._is_private(rel)
                and any(rule.fullmatch(inner) for _, rule in self._rules))

    def _may_hold(self, inner: str) -> bool:
        """Whether anything recorded can be under this folder, so that a scan
        for ``projects`` does not walk the rest of the workspace."""
        return any(not base or inner == base or inner.startswith(base + "/") or base.startswith(inner + "/")
                   for base, _ in self._rules)

    def files(self, unread: Set[str]) -> Iterator[Tuple[str, Path]]:
        agents, _ = manifest._listing(self.root / "agents", "agents/", unread, follow_root_link=True)
        pending = [("", self.root)] + [(f"agents/{name}/", self.root / "agents" / name)
                                       for name in agents if manifest._AGENT_ID.match(name)]
        while pending:
            prefix, directory = pending.pop(0)
            dirs, names = manifest._listing(directory, prefix, unread, follow_root_link=not prefix)
            if "" in unread:
                raise AssetError("The workspace cannot be read", "workspace_empty")
            for name in names:
                if self.covers(prefix + name):
                    yield prefix + name, directory / name
            inner = _split(prefix)[1]
            pending.extend((f"{prefix}{d}/", directory / d) for d in dirs
                           if not _skip_dir(d) and (inner or d not in _PRIVATE_DIRS) and self._may_hold(inner + d))

    def _not_here(self, rel: str, cache: Optional[Dict[str, bool]] = None) -> bool:
        """Files no longer listed, or behind a link, are not deleted ones:
        their history stays as it is."""
        if not self.covers(rel):
            return True
        cache = {} if cache is None else cache
        path = self.root
        for part in rel.split("/")[:-1]:
            path = path / part
            if path == self.root / "agents":  # may be a link, as for the assets
                continue
            key = str(path)
            if key not in cache:
                cache[key] = path.is_symlink()
            if cache[key]:
                return True
        return False

    # Files another device has and this one skipped are a matter of sync. Here a
    # missing file that is listed was deleted, also while it was off the list.
    def _deferred(self) -> set:
        return set()

    def _save_deferred(self, paths: set) -> None:
        pass

    def _may_be_empty(self) -> bool:
        # Nothing here reaches another device, so deleting the only recorded
        # file is a change like any other while the workspace itself is there.
        return self.root.is_dir()

    # ------------------------------------------------------------ undo

    def revert(self, sha: bytes) -> Optional[bytes]:
        gone: List[str] = [path for path, *_ in self.changes(sha) if self._not_here(path)]
        if gone:
            raise AssetError(f"No longer recorded: {', '.join(gone)}", "not_here", gone)
        return super().revert(sha)
