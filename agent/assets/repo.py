"""Version history of the user's assets, kept as a git repository.

The repository is bare and lives in ``system/assets/repo.git``: the asset
files stay where every other part of CowAgent reads and writes them, and a
snapshot copies whatever changed into a commit. Nothing hooks the writers;
a stat pass finds edits by the Agent, by the console and by hand alike.

Each commit names the device that made it, so a change can be traced to the
machine it came from and undone on its own. Files from another device are
only ever written to paths ``manifest.is_asset_path`` allows, and only when
the file on disk is still what this repository last recorded: an edit that
lands meanwhile is never overwritten, the next snapshot picks it up first.
"""

from __future__ import annotations

import difflib
import itertools
import json
import os
import re
import stat
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from dulwich.diff_tree import tree_changes
from dulwich.index import commit_tree
from dulwich.object_store import iter_tree_contents
from dulwich.objects import Blob, Commit, hex_to_filename
from dulwich.pack import pack_objects_to_data
from dulwich.repo import Repo
from dulwich.walk import ORDER_TOPO, Walker

from agent.assets import manifest
from agent.assets.textmerge import merge_text
from common.log import logger

BRANCH = b"refs/heads/main"
FILE_MODE = 0o100644
EXEC_MODE = 0o100755
KIND_TRAILER = "Cow-Kind"
CONFLICT_TRAILER = "Cow-Conflicts"
REVERT_TRAILER = "Cow-Revert"
# Diffs past this many bytes per side are summarised instead of shown.
MAX_DIFF_BYTES = 512 * 1024
MAX_DIFF_LINES = 3000
# Loose objects, and the small packs every fetch and push leaves behind, are
# folded into one delta-compressed pack once there are this many of either.
COMPACT_OBJECTS = 2000
COMPACT_PACKS = 20
# Objects held in memory at once while packing: a first pass over a large
# workspace is packed in several batches instead of all together.
COMPACT_BATCH_BYTES = 64 * 1024 * 1024
DELTA_WINDOW = 4
# Files past this size are stored whole. Working out a delta between two unlike
# files takes time that grows with the square of their size (about 2 s at
# 256 KB and 25 s at 1 MB on a desktop), dulwich's native build overflows a
# phone's thread stack on a few MB, and the delta is then larger than the file.
DELTA_MAX_BYTES = 256 * 1024

Entries = Dict[str, Tuple[int, bytes]]


class LocalChanged(Exception):
    """A file changed on disk while a write from history was being prepared."""


class AssetError(Exception):
    """A history operation that cannot be done, with a reason for the user."""

    def __init__(self, message: str, reason: str = "", paths: Optional[List[str]] = None):
        super().__init__(message)
        self.reason = reason
        self.paths = paths or []


def _mode_of(st: os.stat_result) -> int:
    return EXEC_MODE if st.st_mode & stat.S_IXUSR else FILE_MODE


def _trailers(message: bytes) -> Dict[str, str]:
    out = {}
    for line in message.decode("utf-8", "replace").splitlines():
        m = re.match(r"^([A-Za-z-]+):\s*(.*)$", line)
        if m and m.group(1).startswith("Cow-"):
            out[m.group(1)] = m.group(2).strip()
    return out


def _real(path: Path) -> str:
    """``realpath`` of a directory that may not exist yet: links resolved
    as far as it does exist, so a linked workspace still contains it."""
    missing: List[str] = []
    while not path.exists() and path != path.parent:
        missing.append(path.name)
        path = path.parent
    return os.path.join(os.path.realpath(path), *reversed(missing))


def _author_parts(author: bytes) -> Tuple[str, str]:
    """Device name and id out of ``Name <id@cowagent>``."""
    text = author.decode("utf-8", "replace")
    m = re.match(r"^(.*?)\s*<([^@>]*)@[^>]*>$", text)
    return (m.group(1), m.group(2)) if m else (text, "")


def _device_and_person(c: Commit) -> Tuple[str, str, str]:
    """The device a version was recorded on, by name and id, and the member
    who made the change, or ""."""
    author, device_id = _author_parts(c.author)
    committer = _author_parts(c.committer)
    if author == committer[0] or not c.author.endswith(b"@cowagent>") or committer[1] != device_id:
        return author, device_id, ""
    return committer[0], device_id, author


def summarize(paths: Iterable[str]) -> str:
    paths = sorted(paths)
    if not paths:
        return "No changes"
    head = ", ".join(paths[:3])
    return head + (f" and {len(paths) - 3} more" if len(paths) > 3 else "")


class AssetRepo:
    def __init__(self, root, git_dir, author: bytes = b"CowAgent <local@cowagent>"):
        self.root = Path(root)
        self.git_dir = Path(git_dir)
        self.author = author
        self.lock = threading.RLock()
        # rel path -> (mtime_ns, size, mode, blob id): files unchanged since
        # the last pass are not read again, across restarts too.
        self._stat: Dict[str, Tuple[int, int, int, bytes]] = {}
        self._stat_dirty = False
        self._over_cap = 0
        # Asset path, or a folder of them -> who changed it, until recorded.
        self._credits: Dict[str, str] = {}
        self._credits_lock = threading.Lock()
        if (self.git_dir / "HEAD").is_file():
            self.repo = Repo(str(self.git_dir))
            self._stat = self._load_stat()
        else:
            self.git_dir.mkdir(parents=True, exist_ok=True)
            self.repo = Repo.init_bare(str(self.git_dir))
            self.repo.refs.set_symbolic_ref(b"HEAD", BRANCH)

    # ------------------------------------------------------------ reading

    @property
    def store(self):
        return self.repo.object_store

    def head(self) -> Optional[bytes]:
        try:
            return self.repo.refs[BRANCH]
        except KeyError:
            return None

    def commit(self, sha: bytes) -> Commit:
        obj = self.store[sha]
        if not isinstance(obj, Commit):
            raise AssetError("Not a version", "not_found")
        return obj

    def entries(self, commit_sha: Optional[bytes]) -> Entries:
        if not commit_sha:
            return {}
        tree = self.commit(commit_sha).tree
        return {e.path.decode("utf-8"): (e.mode, e.sha) for e in iter_tree_contents(self.store, tree)}

    def blob(self, sha: Optional[bytes]) -> Optional[bytes]:
        return self.store[sha].data if sha else None

    def _abs(self, rel: str) -> Path:
        if not manifest.is_asset_path(rel):
            raise AssetError(f"Not an asset path: {rel}", "bad_path")
        path = self.root.joinpath(*rel.split("/"))
        root = os.path.realpath(self.root)
        parent = _real(path.parent)
        if parent != root and not parent.startswith(root + os.sep):
            raise AssetError(f"Outside the workspace: {rel}", "bad_path")
        return path

    def scan(self) -> Entries:
        """What the asset files on disk hold now; new contents become blobs."""
        return self._scan({})

    def _scan(self, previous: Entries, deferred: Optional[set] = None) -> Entries:
        """Scan the disk, retaining known entries where a read failed."""
        out: Entries = {}
        seen = set()
        unread = set()
        total = over_cap = 0
        started_ns = time.time_ns()
        for rel, path in manifest.iter_assets(self.root, unread):
            try:
                st = path.lstat()
            except OSError:
                unread.add(rel)
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if st.st_size > manifest.MAX_FILE_BYTES:
                unread.add(rel)
                continue
            if total + st.st_size > manifest.MAX_TOTAL_BYTES:
                unread.add(rel)
                over_cap += 1
                continue
            total += st.st_size
            seen.add(rel)
            mode = _mode_of(st)
            cached = self._stat.get(rel)
            if cached and cached[:3] == (st.st_mtime_ns, st.st_size, mode):
                out[rel] = (mode, cached[3])
                continue
            try:
                data = path.read_bytes()
            except OSError:
                unread.add(rel)
                continue
            blob = Blob.from_string(data)
            if blob.id not in self.store:
                self.store.add_object(blob)
            self._stat[rel] = (st.st_mtime_ns, st.st_size, mode, blob.id)
            self._stat_dirty = True
            out[rel] = (mode, blob.id)
        for rel in list(self._stat):
            if rel not in seen:
                del self._stat[rel]
                self._stat_dirty = True
        if over_cap != self._over_cap:
            self._over_cap = over_cap
            if over_cap:
                logger.warning(f"[Assets] History is limited to {manifest.MAX_TOTAL_BYTES // (1024 * 1024)} MB "
                               f"of assets; {over_cap} file(s) past it are not recorded")
        if self._stat_dirty:
            self._save_stat(started_ns)
        if deferred:
            # Only a file actually read on this device can later be deleted
            # here. Entries carried over for read errors do not count.
            deferred.difference_update(out)
        if unread:
            prefixes = tuple(path for path in unread if path.endswith("/"))
            for rel, entry in previous.items():
                if rel not in out and (rel in unread or rel.startswith(prefixes)):
                    out[rel] = entry
        return out

    def _load_stat(self) -> Dict[str, Tuple[int, int, int, bytes]]:
        try:
            raw = json.loads((self.git_dir / "stat.json").read_text(encoding="utf-8"))
            out = {}
            for rel, (mtime_ns, size, mode, sha) in raw.items():
                sha = sha.encode("ascii")
                # Not ``sha in self.store``: that reads and unpacks each loose object.
                if (self.store.contains_packed(sha)
                        or os.path.exists(hex_to_filename(self.store.path, sha))):
                    out[rel] = (int(mtime_ns), int(size), int(mode), sha)
            return out
        except FileNotFoundError:
            return {}
        except Exception as e:
            logger.debug(f"[Assets] Ignoring unreadable stat cache: {e}")
            return {}

    def _save_stat(self, started_ns: int) -> None:
        """Persist the stat cache. A file changed within the last two seconds
        before the pass could change again with the same mtime and size on a
        coarse clock, so it is left out and read again after a restart."""
        from common.atomic_write import write_json_atomic

        racy = started_ns - 2_000_000_000
        data = {rel: [m, s, mode, sha.decode("ascii")]
                for rel, (m, s, mode, sha) in self._stat.items() if m < racy}
        try:
            write_json_atomic(self.git_dir / "stat.json", data)
            self._stat_dirty = False
        except OSError as e:
            logger.debug(f"[Assets] Could not save stat cache: {e}")

    def _deferred(self) -> set:
        """Paths skipped on this device, even across restarts. Never part of the shared tree."""
        try:
            return set(json.loads((self.git_dir / "deferred.json").read_text(encoding="utf-8")))
        except FileNotFoundError:
            return set()

    def _save_deferred(self, paths: set) -> None:
        from common.atomic_write import write_json_atomic

        write_json_atomic(self.git_dir / "deferred.json", sorted(paths))

    def _not_here(self, rel: str, cache: Optional[Dict[str, bool]] = None) -> bool:
        """Whether ``rel`` lies where this device keeps none of its assets:
        an Agent workspace that is not on it, or a folder linked elsewhere
        (an Agent's shared knowledge). Files there are neither written nor
        recorded as deleted, so removing an Agent here leaves it alone on
        the other devices."""
        if not manifest.is_asset_path(rel):
            return True
        parts = rel.split("/")
        prefix = ""
        if parts[0] == "agents":
            prefix = "/".join(parts[:2])
            parts = parts[2:]
        keys = [prefix] if prefix else []
        if len(parts) > 1:
            keys.append(f"{prefix}/{parts[0]}" if prefix else parts[0])
        cache = {} if cache is None else cache
        for key in keys:
            if key not in cache:
                path = self.root.joinpath(*key.split("/"))
                cache[key] = path.is_symlink() or (key == prefix and not path.is_dir())
            if cache[key]:
                return True
        return False

    def _disk_entry(self, rel: str) -> Optional[Tuple[int, bytes]]:
        path = self._abs(rel)
        try:
            st = path.stat()
            if path.is_symlink() or not path.is_file():
                return None
            return _mode_of(st), Blob.from_string(path.read_bytes()).id
        except FileNotFoundError:
            return None

    # ------------------------------------------------------------ writing

    def credit(self, name: str, paths: Iterable[str]) -> bool:
        """Remember who just changed these files or folders (full paths), so
        the version that records the change carries their name."""
        root = os.path.realpath(self.root)
        mine = {}
        for path in paths:
            rel = os.path.relpath(os.path.realpath(path), root).replace(os.sep, "/")
            if manifest.is_asset_path(rel) or os.path.isdir(path) and manifest.is_asset_path(f"{rel}/x.md"):
                mine[rel] = name
        with self._credits_lock:
            self._credits.update(mine)
        return bool(mine)

    def credit_since(self, name: str, since: float) -> bool:
        """The same for whatever was written from ``since`` on, by a command
        that does not say what it touches. Files already credited keep their name."""
        found = {}
        for rel, path in manifest.iter_assets(self.root):
            try:
                if path.stat().st_mtime >= since:
                    found[rel] = name
            except OSError:
                continue
        with self._credits_lock:
            self._credits = {**found, **self._credits}
        return bool(found)

    def _by_person(self, changed: List[str], credits: Dict[str, str]) -> List[Tuple[str, List[str]]]:
        """The changed paths, grouped by who made them; "" for nobody known.
        A file generated from others goes with whoever changed those."""
        who: Dict[str, str] = {}
        for path in changed:
            places = [path[:i] for i, ch in enumerate(path) if ch == "/"] + [path]
            who[path] = next((credits[p] for p in reversed(places) if p in credits), "")
        for path in changed:
            prefix = manifest.generated_in(path)
            if who[path] or prefix is None:
                continue
            folder = f"{prefix}/knowledge/" if prefix else "knowledge/"
            who[path] = next((who[p] for p in changed if who[p] and p.startswith(folder)), "")
        groups: Dict[str, List[str]] = {}
        for path in changed:
            groups.setdefault(who[path], []).append(path)
        return sorted(groups.items())

    def make_commit(self, entries: Entries, parents: List[bytes], kind: str,
                    summary: str, trailers: Optional[Dict[str, str]] = None,
                    when: Optional[int] = None, by: str = "") -> bytes:
        tree = commit_tree(self.store, [(p.encode("utf-8"), sha, mode) for p, (mode, sha) in sorted(entries.items())])
        c = Commit()
        c.tree = tree
        c.parents = parents
        c.author = c.committer = self.author
        # The device stays the committer, and its id stays in the author, which
        # is where an older version of a synced device looks for it.
        by = re.sub(r"[<>\r\n]", "", by).strip()
        if by:
            c.author = f"{by} <{_author_parts(self.author)[1]}@cowagent>".encode("utf-8")
        c.author_time = c.commit_time = int(when or time.time())
        c.author_timezone = c.commit_timezone = time.localtime().tm_gmtoff
        lines = [f"{KIND_TRAILER}: {kind}"] + [f"{k}: {v}" for k, v in (trailers or {}).items() if v]
        c.message = (summary + "\n\n" + "\n".join(lines) + "\n").encode("utf-8")
        self.store.add_object(c)
        return c.id

    def set_head(self, sha: bytes, expected: Optional[bytes]) -> None:
        if not self.repo.refs.set_if_equals(BRANCH, expected, sha):
            raise LocalChanged("history moved")

    def snapshot(self, kind: str = "edit", *, restored: Optional[List[str]] = None) -> Optional[bytes]:
        """Record what changed on disk since the last version; the new
        version, or None when nothing did. Only a sync supplies ``restored``
        to also fill in previously skipped files and report the writes."""
        with self.lock:
            with self._credits_lock:
                credits, self._credits = self._credits, {}
            head = self.head()
            old = self.entries(head)
            previous = self._deferred()
            deferred = previous.intersection(old)
            new = self._scan(old, deferred)
            if old and not new:
                # The workspace is gone or unreadable (an unmounted drive, a
                # wiped folder); recording that would delete it everywhere.
                raise AssetError("No assets found in the workspace", "workspace_empty")
            cache: Dict[str, bool] = {}
            restore: Entries = {}
            for rel, entry in old.items():
                if rel in new:
                    continue
                if self._not_here(rel, cache):
                    new[rel] = entry
                    deferred.add(rel)
                elif rel in deferred:
                    # A place this device skipped (a missing Agent, a linked
                    # folder) is here now. Bring down the current version
                    # without replacing local files.
                    new[rel] = entry
                    if restored is not None:
                        path = self._abs(rel)
                        if not path.is_symlink() and not path.exists():
                            restore[rel] = entry
            if restore and restored is not None:
                written = self.apply({}, restore)
                deferred.difference_update(written)
                restored.extend(written)
            if deferred != previous:
                self._save_deferred(deferred)
            if new == old:
                return None
            if not head and not new:
                return None
            changed = [p for p in set(old) | set(new) if old.get(p) != new.get(p)]
            groups = self._by_person(changed, credits)
            if len(groups) > 1 and any(p.startswith(f"{q}/") for p in changed for q in changed):
                groups = [("", changed)]  # a file became a folder: one step, or neither
            sha, now = head, dict(old)
            for by, paths in groups:
                for path in paths:
                    if path in new:
                        now[path] = new[path]
                    else:
                        now.pop(path, None)
                sha = self.make_commit(now, [sha] if sha else [], "edit" if by else kind, summarize(paths), by=by)
            self.set_head(sha, head)
            return sha

    def apply(self, old: Entries, new: Entries) -> List[str]:
        """Bring the files on disk from ``old`` to ``new``. Raises
        ``LocalChanged`` before writing anything when a file is no longer
        what ``old`` says."""
        changed = sorted(p for p in set(old) | set(new) if old.get(p) != new.get(p))
        # A version from elsewhere may name paths that are not assets here,
        # or lie where this device keeps none; they stay in history only.
        cache: Dict[str, bool] = {}
        # A linked file is kept elsewhere, like a linked folder.
        refused = [p for p in changed
                   if self._not_here(p, cache) or self.root.joinpath(*p.split("/")).is_symlink()]
        if refused:
            logger.info(f"[Assets] Not writing {len(refused)} path(s) this device does not keep: {refused[:5]}")
            changed = [p for p in changed if p not in refused]
        for rel in changed:
            if self._disk_entry(rel) != old.get(rel):
                raise LocalChanged(rel)
        if refused:
            # HEAD will include these files even though the workspace does
            # not. Record that distinction before advancing the ref.
            previous = self._deferred()
            deferred = previous.union(p for p in refused if p in new)
            if deferred != previous:
                self._save_deferred(deferred)
        from common.atomic_write import write_bytes_atomic

        for rel in changed:
            path = self._abs(rel)
            target = new.get(rel)
            if target is None:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                self._prune_dirs(path.parent)
                self._stat.pop(rel, None)
                self._stat_dirty = True
                continue
            mode, sha = target
            path.parent.mkdir(parents=True, exist_ok=True)
            write_bytes_atomic(str(path), self.blob(sha))
            try:
                os.chmod(path, 0o755 if mode == EXEC_MODE else 0o644)
            except OSError:
                pass
            st = path.stat()
            self._stat[rel] = (st.st_mtime_ns, st.st_size, _mode_of(st), sha)
            self._stat_dirty = True
        return changed

    def _prune_dirs(self, directory: Path) -> None:
        """Remove folders a deletion left empty, short of the asset roots."""
        agents = self.root / "agents"
        roots = {self.root, agents} | {self.root / n for n in manifest.TREE_DIRS}
        while directory not in roots and self.root in directory.parents:
            if directory.parent == agents or (
                    directory.name in manifest.TREE_DIRS and directory.parent.parent == agents):
                return
            try:
                directory.rmdir()
            except OSError:
                return
            directory = directory.parent

    # ------------------------------------------------------------ history

    def describe(self, sha: bytes, with_files: bool = True) -> dict:
        c = self.commit(sha)
        name, device_id, member = _device_and_person(c)
        trailers = _trailers(c.message)
        view = {
            "id": sha.decode("ascii"),
            "time": c.commit_time,
            "device_name": name,
            "device_id": device_id,
            "member": member,
            "kind": trailers.get(KIND_TRAILER, "edit"),
            "summary": c.message.decode("utf-8", "replace").split("\n", 1)[0],
            "parents": [p.decode("ascii") for p in c.parents],
            "conflicts": [p for p in trailers.get(CONFLICT_TRAILER, "").split(", ") if p],
            "reverts": trailers.get(REVERT_TRAILER, ""),
        }
        if len(c.parents) > 1 and c.parents[1] in self.store:
            view["merged_from"] = _device_and_person(self.commit(c.parents[1]))[0]
        if with_files:
            view["files"] = [{"path": path, "status": status} for path, status, _, _ in self.changes(sha)]
        return view

    def changes(self, sha: bytes) -> List[Tuple[str, str, Optional[bytes], Optional[bytes]]]:
        """``(path, added|modified|deleted, old blob, new blob)`` against the
        first parent: for a merge, what arrived from the other device."""
        c = self.commit(sha)
        parent_tree = self.commit(c.parents[0]).tree if c.parents else None
        out = []
        for ch in tree_changes(self.store, parent_tree, c.tree):
            old_path = ch.old.path if ch.old else None
            new_path = ch.new.path if ch.new else None
            path = (new_path or old_path).decode("utf-8")
            status = "added" if not old_path else "deleted" if not new_path else "modified"
            out.append((path, status, ch.old.sha if ch.old else None, ch.new.sha if ch.new else None))
        return sorted(out)

    def log(self, limit: int = 30, offset: int = 0, path: str = "",
            member: str = "") -> Tuple[List[dict], bool]:
        head = self.head()
        if not head:
            return [], False
        if member:
            shas = []
            for entry in Walker(self.store, [head], paths=[path.encode("utf-8")] if path else None):
                if _device_and_person(entry.commit)[2] == member:
                    shas.append(entry.commit.id)
                    if len(shas) > offset + limit:
                        break
            return [self.describe(s) for s in shas[offset:offset + limit]], len(shas) > offset + limit
        # Unfiltered, every version comes before the ones it was built on, so
        # the devices' lines can be drawn from the parents.
        kwargs = {"paths": [path.encode("utf-8")]} if path else {"order": ORDER_TOPO}
        walker = Walker(self.store, [head], max_entries=offset + limit + 1, **kwargs)
        shas = [entry.commit.id for entry in walker]
        page = shas[offset:offset + limit]
        return [self.describe(s) for s in page], len(shas) > offset + limit

    def detail(self, sha: bytes, diffs: bool = True) -> dict:
        """One version and the files it changed; without ``diffs`` only their
        paths, for a version too large to diff every file at once."""
        view = self.describe(sha, with_files=False)
        files = []
        for path, status, old, new in self.changes(sha):
            entry = {"path": path, "status": status}
            if diffs:
                entry.update(_diff(self.blob(old), self.blob(new)))
            files.append(entry)
        view["files"] = files
        return view

    def file_diff(self, sha: bytes, path: str) -> dict:
        """How one file changed in a version."""
        for changed, status, old, new in self.changes(sha):
            if changed == path:
                return {"path": changed, "status": status, **_diff(self.blob(old), self.blob(new))}
        raise AssetError(f"{path} did not change in this version", "not_found")

    def last_change(self, commit_sha: bytes, path: str) -> Tuple[int, str]:
        """When ``path`` last changed in the history up to ``commit_sha``,
        and the name of the device that changed it."""
        for entry in Walker(self.store, [commit_sha], paths=[path.encode("utf-8")]):
            # A merge only carried the change over; the edit is further back.
            if len(entry.commit.parents) > 1:
                continue
            return entry.commit.commit_time, _device_and_person(entry.commit)[0]
        return 0, ""

    def authors(self, limit: int = 300) -> List[dict]:
        """The devices behind the latest ``limit`` versions, most recent
        first: when each last changed something, and last dreamed."""
        head = self.head()
        if not head:
            return []
        seen: Dict[str, dict] = {}
        for entry in Walker(self.store, [head], max_entries=limit):
            c = entry.commit
            name, device_id, _ = _device_and_person(c)
            key = device_id or name
            item = seen.setdefault(key, {"id": device_id, "name": name, "last_at": c.commit_time, "dream_at": 0})
            if not item["dream_at"] and _trailers(c.message).get(KIND_TRAILER) == "dream":
                item["dream_at"] = c.commit_time
        return sorted(seen.values(), key=lambda d: d["last_at"], reverse=True)

    # ------------------------------------------------------------ undo

    def revert(self, sha: bytes, by: str = "") -> Optional[bytes]:
        """Undo one version's changes, keeping everything changed since.
        All or nothing: a file edited again since that version (and not
        mergeable) stops the whole revert."""
        c = self.commit(sha)
        if not c.parents:
            raise AssetError("The first version cannot be undone", "first_version")
        with self.lock:
            self.snapshot()
            head = self.head()
            current = self.entries(head)
            target = dict(current)
            blocked = []
            for path, _status, old, new in self.changes(sha):
                now = current.get(path)
                now_sha = now[1] if now else None
                if now_sha == new:
                    if old is None:
                        target.pop(path, None)
                    else:
                        before = self.entries(c.parents[0]).get(path)
                        target[path] = before
                    continue
                if now_sha == old:
                    continue
                if now is None or old is None or new is None:
                    blocked.append(path)
                    continue
                merged, conflicted = merge_text(self.blob(new), self.blob(now_sha), self.blob(old))
                if conflicted or merged is None:
                    blocked.append(path)
                    continue
                blob = Blob.from_string(merged)
                self.store.add_object(blob)
                target[path] = (now[0], blob.id)
            if blocked:
                raise AssetError("Changed again since this version", "changed_since", blocked)
            if target == current:
                return None
            self.apply(current, target)
            changed = [p for p in set(current) | set(target) if current.get(p) != target.get(p)]
            new_sha = self.make_commit(target, [head], "revert", "Revert " + summarize(changed),
                                       {REVERT_TRAILER: sha.decode("ascii")}, by=by)
            self.set_head(new_sha, head)
            return new_sha

    def compare(self, path: str, blob_sha: bytes) -> dict:
        """What ``path`` would become as ``blob_sha``: the diff from the file
        as it is now, and the file now, for a choice between versions."""
        target = self._abs(path)
        if blob_sha not in self.store or not isinstance(self.store[blob_sha], Blob):
            raise AssetError(f"No such version of {path}", "not_found")
        try:
            current = None if target.is_symlink() else target.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            current = None
        view = {"path": path, "exists": current is not None, **_diff(current, self.blob(blob_sha))}
        if current is not None and len(current) <= MAX_DIFF_BYTES and not view["binary"]:
            view["current"] = current.decode("utf-8", "replace")
        return view

    def restore(self, path: str, sha: bytes, kind: str = "restore", by: str = "") -> Optional[bytes]:
        """Put one file back the way it was in a version (absent there means
        removing it)."""
        self._abs(path)
        if self._not_here(path):
            raise AssetError(f"Not kept on this device: {path}", "not_here")
        wanted = self.entries(sha).get(path)
        return self.write_files({path: wanted}, kind, by)

    def write_files(self, files: Dict[str, Optional[Tuple[int, bytes]]], kind: str, by: str = "") -> Optional[bytes]:
        with self.lock:
            self.snapshot()
            head = self.head()
            current = self.entries(head)
            target = dict(current)
            for path, entry in files.items():
                if entry is None:
                    target.pop(path, None)
                else:
                    target[path] = entry
            if target == current:
                return None
            self.apply(current, target)
            new_sha = self.make_commit(target, [head] if head else [], kind, summarize(files), by=by)
            self.set_head(new_sha, head)
            return new_sha

    def compact(self) -> int:
        with self.lock:
            return compact(self.store)


def _paths_in(store, commits: Iterable[Commit]) -> Dict[bytes, bytes]:
    """Object id -> path, for the trees and files the given versions hold."""
    paths: Dict[bytes, bytes] = {}
    stack = [(c.tree, b"") for c in commits]
    while stack:
        sha, path = stack.pop()
        if sha in paths:
            continue
        paths[sha] = path
        try:
            tree = store[sha]
        except KeyError:
            continue
        for entry in tree.iteritems():
            child = path + b"/" + entry.path if path else entry.path
            if stat.S_ISDIR(entry.mode):
                stack.append((entry.sha, child))
            else:
                paths.setdefault(entry.sha, child)
    return paths


def _kept(pack) -> bool:
    """A pack an earlier pass made, which later passes leave as it is."""
    base = getattr(pack, "_basename", None)
    return bool(base) and os.path.exists(base + ".keep")


def compact(store, objects_at: int = COMPACT_OBJECTS, packs_at: int = COMPACT_PACKS,
            batch_bytes: int = COMPACT_BATCH_BYTES) -> int:
    """Fold loose objects and small packs into delta-compressed packs, one per
    ``batch_bytes`` of content; the number of objects packed. Each version of
    a note differs little from the last, so deltas are what keep a long
    history small. Packs made by earlier passes are left alone."""
    # Private calls whose names moved between dulwich releases; without them
    # history simply stays as it is.
    delete_loose = getattr(store, "delete_loose_object", None) or getattr(store, "_remove_loose_object", None)
    if delete_loose is None or not all(hasattr(store, n) for n in (
            "_iter_loose_objects", "_get_loose_object", "_remove_pack", "add_pack_data")):
        return 0
    try:
        loose = list(store._iter_loose_objects())
        small = [p for p in store.packs if len(p) < objects_at and not _kept(p)]
        if len(loose) + sum(len(p) for p in small) < objects_at and len(small) < packs_at:
            return 0
        if not loose and len(small) < 2:
            return 0
        total = 0
        while loose or small:
            objects, seen, size = [], set(), 0
            batch_loose, batch_packs = [], []
            while loose and size < batch_bytes:
                sha = loose.pop()
                batch_loose.append(sha)
                obj = store._get_loose_object(sha)
                if obj is not None and obj.id not in seen:
                    seen.add(obj.id)
                    objects.append(obj)
                    size += obj.raw_length()
            while small and size < batch_bytes:
                pack = small.pop()
                batch_packs.append(pack)
                for obj in pack.iterobjects():
                    if obj.id not in seen:
                        seen.add(obj.id)
                        objects.append(obj)
                        size += obj.raw_length()
            total += _pack_batch(store, objects, batch_loose, batch_packs, delete_loose)
        logger.info(f"[Assets] Compacted {total} history objects")
        return total
    except Exception as e:
        logger.warning(f"[Assets] Compacting history failed: {e}")
        return 0


def _pack_batch(store, objects: list, loose: list, small: list, delete_loose) -> int:
    """Write one batch as a kept pack, then drop the loose objects and packs it replaces."""
    # Working out a delta is slow, so a file is only compared with other
    # versions of its path in this batch; one seen for the first time, or
    # past DELTA_MAX_BYTES, is stored whole, which keeps a first sync of
    # many files cheap.
    paths = _paths_in(store, [o for o in objects if isinstance(o, Commit)])
    versions: Dict[bytes, int] = {}
    for obj in objects:
        if isinstance(obj, Blob) and obj.id in paths:
            versions[paths[obj.id]] = versions.get(paths[obj.id], 0) + 1
    similar, whole = [], []
    for obj in objects:
        path = paths.get(obj.id)
        if not isinstance(obj, Blob):
            similar.append((obj, path or b""))
        elif path is not None and versions[path] > 1 and obj.raw_length() <= DELTA_MAX_BYTES:
            similar.append((obj, path))
        else:
            whole.append((obj, None))
    count, records = pack_objects_to_data(similar, deltify=True, delta_window_size=DELTA_WINDOW)
    rest, plain = pack_objects_to_data(whole, deltify=False)
    new = store.add_pack_data(count + rest, itertools.chain(records, plain))
    if new is not None and hasattr(new, "keep"):
        new.keep(b"cowagent")
    for sha in loose:
        delete_loose(sha)
    removed = []
    for pack in small:
        if new is not None and pack.name() == new.name():
            continue
        try:
            store._remove_pack(pack)
            removed.append(pack)
        except OSError as e:
            # Still open elsewhere (Windows); its objects are in the new pack too.
            logger.debug(f"[Assets] Old pack left for later: {e}")
    # Some releases keep removed packs cached, and reading one then fails.
    cache = getattr(store, "_pack_cache", None)
    if isinstance(cache, dict):
        for key, pack in list(cache.items()):
            if any(pack is p for p in removed):
                del cache[key]
    return len(objects)


def _diff(old: Optional[bytes], new: Optional[bytes]) -> dict:
    sides = [old or b"", new or b""]
    if any(len(s) > MAX_DIFF_BYTES for s in sides):
        return {"binary": False, "too_large": True, "lines": [], "added": 0, "removed": 0}
    try:
        texts = [s.decode("utf-8") for s in sides]
    except UnicodeDecodeError:
        return {"binary": True, "lines": [], "added": 0, "removed": 0}
    if any("\0" in t for t in texts):
        return {"binary": True, "lines": [], "added": 0, "removed": 0}
    a, b = (t.splitlines() for t in texts)
    lines = list(difflib.unified_diff(a, b, lineterm="", n=3))[2:]
    added = sum(1 for line in lines if line.startswith("+"))
    removed = sum(1 for line in lines if line.startswith("-"))
    truncated = len(lines) > MAX_DIFF_LINES
    return {"binary": False, "lines": lines[:MAX_DIFF_LINES], "truncated": truncated,
            "added": added, "removed": removed}
