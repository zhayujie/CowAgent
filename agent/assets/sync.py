"""Bringing two devices' asset histories together.

The remote only stores versions; every merge happens here, on the device.
That lets the remote be another CowAgent (``/api/assets/git``) or any git
host, and it never needs to read the files.

One round: record local edits, fetch the remote, then fast-forward, push,
or merge both ways and push the merge. A push that loses a race simply runs
the round again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from dulwich.client import get_transport_and_path
from dulwich.graph import can_fast_forward, find_merge_base
from dulwich.objects import Blob

from agent.assets import manifest
from agent.assets.repo import BRANCH, CONFLICT_TRAILER, TIDY_TRAILER, AssetRepo, Entries, LocalChanged
from agent.assets.textmerge import merge_text, sort_sections
from common.log import logger

REMOTE_REF = b"refs/remotes/origin/main"
MAX_ROUNDS = 3
TIMEOUT = 30


class RemoteMoved(Exception):
    """The remote branch is no longer where this round found it."""


class SyncError(Exception):
    def __init__(self, message: str, reason: str = ""):
        super().__init__(message)
        self.reason = reason


@dataclass
class Conflict:
    path: str
    kept: str            # "ours" or "theirs"
    kept_device: str
    other_device: str
    other_mode: int
    other_sha: bytes


@dataclass
class RoundResult:
    changed: List[str] = field(default_factory=list)
    conflicts: List[Conflict] = field(default_factory=list)
    pushed: bool = False


def _auth_reason(error: Exception) -> str:
    text = str(error)
    if re.search(r"\b(401|403)\b|auth|denied|credential", text, re.I):
        return "auth"
    if re.search(r"\b404\b|not found|does not appear to be a git repository", text, re.I):
        return "not_found"
    return "unreachable"


def _http_transport(url: str, username: Optional[str], password: Optional[str]):
    """An HTTP client that gives up on a silent server. Where the timeout
    goes differs across dulwich releases."""
    try:
        return get_transport_and_path(url, username=username, password=password, timeout=TIMEOUT)
    except TypeError:
        pass
    kwargs = {}
    try:
        from dulwich.client import default_urllib3_manager

        kwargs["pool_manager"] = default_urllib3_manager(None, timeout=TIMEOUT)
    except TypeError:
        logger.debug("[Assets] This dulwich takes no HTTP timeout")
    return get_transport_and_path(url, username=username, password=password, **kwargs)


class Remote:
    """A git remote holding one branch, ``main``."""

    def __init__(self, url: str, username: str = "", password: str = ""):
        self.url = url
        if url.startswith(("http://", "https://")):
            self.client, self.path = _http_transport(url, username or None, password or None)
        else:
            self.client, self.path = get_transport_and_path(url)

    def head(self) -> Optional[bytes]:
        try:
            refs = self.client.get_refs(self.path)
            refs = getattr(refs, "refs", refs)
        except Exception as e:
            raise SyncError(str(e), _auth_reason(e)) from e
        return refs.get(BRANCH)

    def fetch(self, repo: AssetRepo) -> Optional[bytes]:
        store = repo.store

        def wants(refs, depth=None):
            sha = refs.get(BRANCH)
            return [sha] if sha and sha not in store else []

        try:
            result = self.client.fetch(self.path, repo.repo, determine_wants=wants)
        except Exception as e:
            raise SyncError(str(e), _auth_reason(e)) from e
        sha = result.refs.get(BRANCH)
        if sha:
            repo.repo.refs[REMOTE_REF] = sha
        return sha

    def push(self, repo: AssetRepo, expected: Optional[bytes], new: bytes) -> None:
        def update(refs):
            if refs.get(BRANCH) != expected:
                raise RemoteMoved()
            return {BRANCH: new}

        try:
            result = self.client.send_pack(self.path, update, generate_pack_data=repo.repo.generate_pack_data)
        except RemoteMoved:
            raise
        except Exception as e:
            if "fast-forward" in str(e) or "failed to update" in str(e):
                raise RemoteMoved() from e
            raise SyncError(str(e), _auth_reason(e)) from e
        status = (getattr(result, "ref_status", None) or {}).get(BRANCH)
        if status:
            raise RemoteMoved()
        repo.repo.refs[REMOTE_REF] = new


# ---------------------------------------------------------------- merging

def _templates() -> set:
    """The files a fresh install writes: on either side of a merge, one of
    these yields to a real edit instead of counting as a conflict."""
    try:
        from agent.prompt import workspace
    except Exception:
        return set()
    out = set()
    for name, value in vars(workspace).items():
        if re.match(r"^_[A-Z_]+_TEMPLATE(_ZH|_EN)?$", name) and isinstance(value, str):
            out.add(value.strip())
    for getter in ("_get_knowledge_index_template", "_get_knowledge_log_template"):
        fn = getattr(workspace, getter, None)
        try:
            if fn:
                out.add(fn().strip())
        except Exception:
            pass
    return out


def _is_template(data: Optional[bytes], templates: set) -> bool:
    if not data:
        return True
    try:
        return data.decode("utf-8").strip() in templates
    except UnicodeDecodeError:
        return False


def _store(repo: AssetRepo, data: bytes) -> bytes:
    blob = Blob.from_string(data)
    if blob.id not in repo.store:
        repo.store.add_object(blob)
    return blob.id


def merge_entries(repo: AssetRepo, local: bytes, remote: bytes, joining: bool) -> tuple:
    """Merged entries of two versions, the conflicts settled on the way, and
    the MEMORY.md files a join merged from two devices.

    A file both sides changed is merged line by line; notes that only grow
    keep both sides. Where two edits touch the same lines, those lines come
    from the side edited last, or the remote on the first round after
    joining, and the user may switch to the other side's lines.
    """
    bases = find_merge_base(repo.repo, [local, remote])
    base = repo.entries(bases[0]) if bases else {}
    ours, theirs = repo.entries(local), repo.entries(remote)
    templates = _templates()
    result: Entries = {}
    conflicts: List[Conflict] = []
    tidy: List[str] = []
    for path in sorted(set(base) | set(ours) | set(theirs)):
        b, o, t = base.get(path), ours.get(path), theirs.get(path)
        if o == t or t == b:
            if o:
                result[path] = o
            continue
        if o == b:
            if t:
                result[path] = t
            continue
        # Removed on one side and edited on the other: the edit is kept.
        if o is None or t is None:
            result[path] = o or t
            continue
        ob, tb = repo.blob(o[1]), repo.blob(t[1])
        if _is_template(ob, templates) != _is_template(tb, templates):
            result[path] = t if _is_template(ob, templates) else o
            continue
        policy = manifest.merge_policy(path)
        bb = repo.blob(b[1]) if b else None
        merged, conflicted = merge_text(bb, ob, tb, union=(policy == "grow"))
        if merged is not None and not conflicted:
            if manifest.is_daily(path):
                merged = sort_sections(merged)
            result[path] = (o[0], _store(repo, merged))
            if joining and manifest.main_memory(path) is not None:
                tidy.append(path)
            continue
        ours_time, ours_device = repo.last_change(local, path)
        theirs_time, theirs_device = repo.last_change(remote, path)
        keep_ours = not joining and ours_time >= theirs_time
        kept, other = (o, t) if keep_ours else (t, o)
        if merged is not None and policy == "ask":
            kept_text, _ = merge_text(bb, ob, tb, prefer="ours" if keep_ours else "theirs")
            other_text, _ = merge_text(bb, ob, tb, prefer="theirs" if keep_ours else "ours")
            kept, other = (kept[0], _store(repo, kept_text)), (other[0], _store(repo, other_text))
        result[path] = kept
        if policy == "ask":
            conflicts.append(Conflict(
                path=path, kept="ours" if keep_ours else "theirs",
                kept_device=ours_device if keep_ours else theirs_device,
                other_device=theirs_device if keep_ours else ours_device,
                other_mode=other[0], other_sha=other[1],
            ))
    return result, conflicts, tidy


def sync_round(repo: AssetRepo, remote: Remote, joining: bool = False, remote_name: str = "",
               on_applied: Optional[Callable[[RoundResult], None]] = None) -> RoundResult:
    """One full round; retried when the remote moves underneath it.
    ``on_applied`` hears about files written and conflicts settled as soon
    as they are on disk, before the push that may still fail."""
    for _ in range(MAX_ROUNDS):
        try:
            return _round(repo, remote, joining, remote_name, on_applied or (lambda r: None))
        except RemoteMoved:
            logger.debug("[Assets] Remote moved during sync, trying again")
    raise SyncError("The remote kept changing", "busy")


def _round(repo: AssetRepo, remote: Remote, joining: bool, remote_name: str,
           on_applied: Callable[[RoundResult], None]) -> RoundResult:
    out = RoundResult()
    repo.snapshot()
    remote_head = remote.fetch(repo)
    with repo.lock:
        local = repo.head()
    if remote_head == local:
        return out
    if remote_head is None:
        if local:
            remote.push(repo, None, local)
            out.pushed = True
        return out
    with repo.lock:
        if repo.head() != local:
            raise RemoteMoved()
        fast_forward = local is None or can_fast_forward(repo.repo, local, remote_head)
        if fast_forward:
            out.changed = repo.apply(repo.entries(local), repo.entries(remote_head))
            repo.set_head(remote_head, local)
    if fast_forward:
        on_applied(out)
        return out
    if can_fast_forward(repo.repo, remote_head, local):
        remote.push(repo, remote_head, local)
        out.pushed = True
        return out
    with repo.lock:
        if repo.head() != local:
            raise RemoteMoved()
        merged, conflicts, tidy = merge_entries(repo, local, remote_head, joining)
        trailers = {CONFLICT_TRAILER: ", ".join(c.path for c in conflicts), TIDY_TRAILER: ", ".join(tidy)}
        summary = f"Merge from {remote_name}" if remote_name else "Merge"
        merge_sha = repo.make_commit(merged, [local, remote_head], "merge", summary, trailers)
        out.changed = repo.apply(repo.entries(local), merged)
        repo.set_head(merge_sha, local)
        out.conflicts = conflicts
    on_applied(out)
    remote.push(repo, remote_head, merge_sha)
    out.pushed = True
    return out


__all__ = ["Remote", "SyncError", "RemoteMoved", "LocalChanged", "sync_round", "merge_entries",
           "Conflict", "RoundResult"]
