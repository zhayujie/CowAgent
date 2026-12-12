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
import os
import re
import stat
import threading
import time
from collections import deque
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

from dulwich.diff_tree import tree_changes
from dulwich.index import commit_tree
from dulwich.object_store import iter_tree_contents
from dulwich.objects import Blob, Commit, Tree
from dulwich.pack import UnpackedObject, apply_delta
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
DELTA_WINDOW = 10
# Reading an object replays its whole delta chain; git stops at the same depth.
DELTA_MAX_DEPTH = 50
# Deltas match whole lines (tree entries for trees); longer runs without a line
# end are cut into blocks this long, and pieces shorter than DELTA_MIN_COPY
# only extend a copy, since starting one costs about as much as the bytes.
DELTA_PIECE = 4096
DELTA_MIN_COPY = 8
# Temp files a killed pack write left behind; a write under way is far younger.
STALE_TEMP_SECONDS = 3600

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
        # the last pass are not read again.
        self._stat: Dict[str, Tuple[int, int, int, bytes]] = {}
        if (self.git_dir / "HEAD").is_file():
            self.repo = Repo(str(self.git_dir))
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

    def _scan(self, previous: Entries) -> Entries:
        """Scan the disk, retaining known entries where a read failed."""
        out: Entries = {}
        seen = set()
        unread = set()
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
            out[rel] = (mode, blob.id)
        for rel in list(self._stat):
            if rel not in seen:
                del self._stat[rel]
        if unread:
            prefixes = tuple(path for path in unread if path.endswith("/"))
            for rel, entry in previous.items():
                if rel not in out and (rel in unread or rel.startswith(prefixes)):
                    out[rel] = entry
        return out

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

    def make_commit(self, entries: Entries, parents: List[bytes], kind: str,
                    summary: str, trailers: Optional[Dict[str, str]] = None,
                    when: Optional[int] = None) -> bytes:
        tree = commit_tree(self.store, [(p.encode("utf-8"), sha, mode) for p, (mode, sha) in sorted(entries.items())])
        c = Commit()
        c.tree = tree
        c.parents = parents
        c.author = c.committer = self.author
        c.author_time = c.commit_time = int(when or time.time())
        c.author_timezone = c.commit_timezone = time.localtime().tm_gmtoff
        lines = [f"{KIND_TRAILER}: {kind}"] + [f"{k}: {v}" for k, v in (trailers or {}).items() if v]
        c.message = (summary + "\n\n" + "\n".join(lines) + "\n").encode("utf-8")
        self.store.add_object(c)
        return c.id

    def set_head(self, sha: bytes, expected: Optional[bytes]) -> None:
        if not self.repo.refs.set_if_equals(BRANCH, expected, sha):
            raise LocalChanged("history moved")

    def snapshot(self, kind: str = "edit") -> Optional[bytes]:
        """Record what changed on disk since the last version; the new
        version, or None when nothing did."""
        with self.lock:
            head = self.head()
            old = self.entries(head)
            new = self._scan(old)
            if old and not new:
                # The workspace is gone or unreadable (an unmounted drive, a
                # wiped folder); recording that would delete it everywhere.
                raise AssetError("No assets found in the workspace", "workspace_empty")
            cache: Dict[str, bool] = {}
            for rel, entry in old.items():
                if rel not in new and self._not_here(rel, cache):
                    new[rel] = entry
            if new == old:
                return None
            if not head and not new:
                return None
            changed = [p for p in set(old) | set(new) if old.get(p) != new.get(p)]
            sha = self.make_commit(new, [head] if head else [], kind, summarize(changed))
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
        refused = [p for p in changed if self._not_here(p, cache)]
        if refused:
            logger.info(f"[Assets] Not writing {len(refused)} path(s) this device does not keep: {refused[:5]}")
            changed = [p for p in changed if p not in refused]
        for rel in changed:
            if self._disk_entry(rel) != old.get(rel):
                raise LocalChanged(rel)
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
        name, device_id = _author_parts(c.author)
        trailers = _trailers(c.message)
        view = {
            "id": sha.decode("ascii"),
            "time": c.commit_time,
            "device_name": name,
            "device_id": device_id,
            "kind": trailers.get(KIND_TRAILER, "edit"),
            "summary": c.message.decode("utf-8", "replace").split("\n", 1)[0],
            "parents": [p.decode("ascii") for p in c.parents],
            "conflicts": [p for p in trailers.get(CONFLICT_TRAILER, "").split(", ") if p],
            "reverts": trailers.get(REVERT_TRAILER, ""),
        }
        if len(c.parents) > 1 and c.parents[1] in self.store:
            view["merged_from"] = _author_parts(self.commit(c.parents[1]).author)[0]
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

    def log(self, limit: int = 30, offset: int = 0, path: str = "") -> Tuple[List[dict], bool]:
        head = self.head()
        if not head:
            return [], False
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
            return entry.commit.commit_time, _author_parts(entry.commit.author)[0]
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
            name, device_id = _author_parts(c.author)
            key = device_id or name
            item = seen.setdefault(key, {"id": device_id, "name": name, "last_at": c.commit_time, "dream_at": 0})
            if not item["dream_at"] and _trailers(c.message).get(KIND_TRAILER) == "dream":
                item["dream_at"] = c.commit_time
        return sorted(seen.values(), key=lambda d: d["last_at"], reverse=True)

    # ------------------------------------------------------------ undo

    def revert(self, sha: bytes) -> Optional[bytes]:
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
                                       {REVERT_TRAILER: sha.decode("ascii")})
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

    def restore(self, path: str, sha: bytes, kind: str = "restore") -> Optional[bytes]:
        """Put one file back the way it was in a version (absent there means
        removing it)."""
        self._abs(path)
        if self._not_here(path):
            raise AssetError(f"Not kept on this device: {path}", "not_here")
        wanted = self.entries(sha).get(path)
        return self.write_files({path: wanted}, kind)

    def write_files(self, files: Dict[str, Optional[Tuple[int, bytes]]], kind: str) -> Optional[bytes]:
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
            new_sha = self.make_commit(target, [head] if head else [], kind, summarize(files))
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


def compact(store, objects_at: int = COMPACT_OBJECTS, packs_at: int = COMPACT_PACKS) -> int:
    """Fold loose objects and small packs into one delta-compressed pack;
    the number of objects packed. Each version of a note differs little from
    the last, so deltas are what keep a long history small. Packs made by
    earlier passes are left alone: one pass only ever holds one batch."""
    _drop_stale_temp_packs(store)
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
        objects, seen = [], set()
        for obj in [store._get_loose_object(sha) for sha in loose] + [o for p in small for o in p.iterobjects()]:
            if obj is not None and obj.id not in seen:
                seen.add(obj.id)
                objects.append(obj)
        started = time.monotonic()
        count, records = _pack_records(store, objects)
        new = store.add_pack_data(count, records)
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
        logger.info(f"[Assets] Compacted {len(objects)} history objects in {time.monotonic() - started:.1f}s")
        return len(objects)
    except Exception as e:
        logger.warning(f"[Assets] Compacting history failed: {e}")
        return 0


def _pack_records(store, objects: list):
    """The pack stream for one batch. Ordered as git orders it, so versions of
    one file, then files sharing a name, sit next to each other; each object
    becomes a delta against one of the DELTA_WINDOW before it when that is
    smaller. dulwich's own deltas run a recursive byte diff whose time and
    stack depth grow with how far two objects differ, and its native build
    overflows a phone's thread stack on a large binary file."""
    paths = _paths_in(store, [o for o in objects if isinstance(o, Commit)])

    def order(obj):
        path = paths.get(obj.id, b"")
        return obj.type_num, path.rsplit(b"/", 1)[-1], path, -obj.raw_length()

    return len(objects), _deltified(sorted(objects, key=order))


def _deltified(objects: list) -> Iterator[UnpackedObject]:
    window: deque = deque()
    depth: Dict[bytes, int] = {}
    for obj in objects:
        raw = obj.as_raw_string()
        tree = obj.type_num == Tree.type_num
        sha = obj.sha().digest()
        best, best_base = None, None
        for base_sha, base_type, base_raw in window:
            if base_type != obj.type_num or depth[base_sha] >= DELTA_MAX_DEPTH:
                continue
            delta = _make_delta(base_raw, raw, tree, len(best) if best else len(raw))
            if delta is not None and _rebuilds(base_raw, delta, raw):
                best, best_base = delta, base_sha
                # Little is left for the rest of the window to win.
                if len(best) <= max(64, len(raw) // 32):
                    break
        if best is None:
            depth[sha] = 0
            yield UnpackedObject(obj.type_num, sha=sha, decomp_chunks=[raw], decomp_len=len(raw))
        else:
            depth[sha] = depth[best_base] + 1
            yield UnpackedObject(obj.type_num, sha=sha, delta_base=best_base,
                                 decomp_chunks=[best], decomp_len=len(best))
        window.appendleft((sha, obj.type_num, raw))
        if len(window) > DELTA_WINDOW:
            window.pop()


def _rebuilds(base: bytes, delta: bytes, raw: bytes) -> bool:
    """Whether ``delta`` gives back ``raw`` exactly; any other delta is
    never stored, the object goes in whole instead."""
    try:
        return b"".join(apply_delta(base, delta)) == raw
    except Exception:
        return False


def _pieces(raw: bytes, tree: bool) -> Iterator[bytes]:
    if tree:
        pos = 0
        while pos < len(raw):
            cut = raw.find(b"\0", pos) + 1
            if not cut:
                yield raw[pos:]
                return
            yield raw[pos:cut]
            yield raw[cut:cut + 20]
            pos = cut + 20
        return
    for line in raw.splitlines(True):
        if len(line) <= DELTA_PIECE:
            yield line
        else:
            for i in range(0, len(line), DELTA_PIECE):
                yield line[i:i + DELTA_PIECE]


def _delta_index(raw: bytes, tree: bool) -> Dict[bytes, int]:
    index: Dict[bytes, int] = {}
    offset = 0
    for piece in _pieces(raw, tree):
        if len(piece) >= DELTA_MIN_COPY:
            index.setdefault(piece, offset)
        offset += len(piece)
    return index


def _make_delta(base: bytes, target: bytes, tree: bool, limit: int) -> Optional[bytes]:
    """A git delta rebuilding ``target`` from ``base``, or None when it would
    not come in under ``limit`` bytes. One pass over each side's pieces; the
    index is built per call so the window holds no more than the objects."""
    index = _delta_index(base, tree)
    out = _delta_size(len(base)) + _delta_size(len(target))
    literal = bytearray()
    copy_at = copy_len = 0
    for piece in _pieces(target, tree):
        n = len(piece)
        end = copy_at + copy_len
        if copy_len and base[end:end + n] == piece:
            copy_len += n
            continue
        if copy_len:
            _delta_copy(out, copy_at, copy_len)
            copy_len = 0
        at = index.get(piece) if n >= DELTA_MIN_COPY else None
        if at is None:
            literal += piece
        else:
            _delta_insert(out, literal)
            literal = bytearray()
            copy_at, copy_len = at, n
        if len(out) + len(literal) >= limit:
            return None
    if copy_len:
        _delta_copy(out, copy_at, copy_len)
    _delta_insert(out, literal)
    return bytes(out) if len(out) < limit else None


def _delta_size(n: int) -> bytearray:
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return out


def _delta_copy(out: bytearray, offset: int, size: int) -> None:
    while size:
        n = min(size, 0xFFFF)
        cmd, args = 0x80, bytearray()
        for i in range(4):
            byte = (offset >> (8 * i)) & 0xFF
            if byte:
                cmd |= 1 << i
                args.append(byte)
        for i in range(2):
            byte = (n >> (8 * i)) & 0xFF
            if byte:
                cmd |= 1 << (4 + i)
                args.append(byte)
        out.append(cmd)
        out += args
        offset += n
        size -= n


def _delta_insert(out: bytearray, data: bytearray) -> None:
    for i in range(0, len(data), 127):
        chunk = data[i:i + 127]
        out.append(len(chunk))
        out += chunk


def _drop_stale_temp_packs(store) -> None:
    pack_dir = getattr(store, "pack_dir", None)
    if not pack_dir:
        return
    try:
        names = os.listdir(pack_dir)
    except OSError:
        return
    cutoff = time.time() - STALE_TEMP_SECONDS
    for name in names:
        if not name.startswith("tmp"):
            continue
        path = os.path.join(pack_dir, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                logger.info(f"[Assets] Removed leftover pack file {name}")
        except OSError as e:
            logger.debug(f"[Assets] Leftover pack file {name} kept: {e}")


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
