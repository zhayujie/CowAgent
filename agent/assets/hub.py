"""This device as the place other devices sync with.

Its history is served over git's smart HTTP protocol at ``/api/assets/git``
to devices holding a sync token, so another CowAgent and plain ``git`` alike
can clone, fetch and push. The repository served is a bare copy of its own,
``hub.git``; this device syncs with it like every other device does, which
keeps one code path for everyone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from dulwich.diff_tree import tree_changes
from dulwich.object_store import iter_tree_contents
from dulwich.repo import Repo
from dulwich.server import DictBackend
from dulwich.web import make_wsgi_chain

from agent.assets.repo import BRANCH


def init(path: Path) -> None:
    if (path / "HEAD").is_file():
        return
    path.mkdir(parents=True, exist_ok=True)
    with Repo.init_bare(str(path)) as repo:
        repo.refs.set_symbolic_ref(b"HEAD", BRANCH)


def head(path: Path) -> Optional[bytes]:
    try:
        with Repo(str(path)) as repo:
            return repo.refs[BRANCH]
    except (KeyError, OSError):
        return None


def changed(path: Path, old: Optional[bytes], new: Optional[bytes]) -> List[str]:
    """Files that differ between two versions in ``path``; every file of
    ``new`` when ``old`` is unknown."""
    if not new or new == old:
        return []
    with Repo(str(path)) as repo:
        store = repo.object_store
        new_tree = store[new].tree
        if not old or old not in store:
            return sorted(e.path.decode("utf-8", "replace") for e in iter_tree_contents(store, new_tree))
        out = set()
        for ch in tree_changes(store, store[old].tree, new_tree):
            entry = ch.new if ch.new and ch.new.path else ch.old
            out.add(entry.path.decode("utf-8", "replace"))
        return sorted(out)


def serve(path: Path, environ: dict, suffix: str) -> Tuple[str, List[Tuple[str, str]], bytes]:
    """Run one git HTTP request against ``path``; returns status, headers
    and the whole body. Repositories of notes are small, so the reply is
    gathered rather than streamed."""
    with Repo(str(path)) as repo:
        return _serve(repo, environ, suffix)


def _serve(repo: Repo, environ: dict, suffix: str) -> Tuple[str, List[Tuple[str, str]], bytes]:
    app = make_wsgi_chain(DictBackend({"/": repo}))
    env = dict(environ)
    env["PATH_INFO"] = suffix or "/"
    env["SCRIPT_NAME"] = ""
    # The WSGI server has already decoded a chunked body; dulwich would decode it
    # again and wait for a chunk that never comes.
    env.pop("HTTP_TRANSFER_ENCODING", None)
    chunks: List[bytes] = []
    started = {}

    def start_response(status, headers, exc_info=None):
        started["status"], started["headers"] = status, list(headers)
        return chunks.append

    body: Iterable[bytes] = app(env, start_response)
    try:
        for part in body:
            if part:
                chunks.append(part)
    finally:
        close = getattr(body, "close", None)
        if close:
            close()
    return started.get("status", "500 Internal Server Error"), started.get("headers", []), b"".join(chunks)
