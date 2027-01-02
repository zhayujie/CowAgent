"""
Knowledge service for handling knowledge base operations.

Provides a unified interface for listing, reading, and graphing knowledge files,
callable from the web console, API, or CLI.

Knowledge file layout (under workspace_root):
    knowledge/index.md
    knowledge/log.md
    knowledge/<category>/<slug>.md
"""

import os
import posixpath
import re
import asyncio
import shutil
import stat
import threading
from pathlib import Path
from typing import Dict, Optional, Iterable
from urllib.parse import quote, unquote

from common.atomic_write import create_text_exclusive, write_text_atomic
from common.log import logger
from common.text_encoding import decode_text
from config import conf
from agent.memory.config import MemoryConfig
from agent.memory.manager import MemoryManager, publish_knowledge_change


# Trailing "#anchor" is optional so section links still count as edges;
# "<...>" is the CommonMark form for targets containing spaces.
# A bare destination may contain balanced parentheses, a <...> one any of them,
# and CommonMark allows an optional title after either.
_GRAPH_LINK_RE = re.compile(
    r'\[[^\]]*\]\(\s*(?:<(?=[^<>\n]*>))?'
    r'((?:(?<=<)[^#<>\n]+?|(?<!<)(?:[^()#<>]|\([^()#<>]*\))+?)\.md)>?(?:#[^)]*?)?'
    r"""(?:\s+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?\s*\)""",
    re.IGNORECASE,
)

# Fenced code, inline code, or the target of a link, image or reference
# definition. Code comes first so that links quoted inside it are passed over;
# a fence may open on a list item's own line.
_CODE_OR_TARGET_RE = re.compile(
    r'^[ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(?P<fence>`{3,}(?=[^`\n]*$)|~{3,}).*?'
    r'(?:^[ \t>]*(?P=fence)[`~]*[ \t\r]*$|\Z)'
    r'|(?<!`)(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\r?\n).)+?(?<!`)(?P=ticks)(?!`)'
    r'|(?:(?<!\\)\]\(|^ {0,3}\[[^\]\n]+\]:)\s*'
    r'(?:<(?P<angle>[^<>\n?#]+)(?=[>?#])'
    r'|(?P<bare>(?:[^\s()<>?#]|\([^\s()<>?#]*\))+)(?=[?#]|\s*\)|\s+["\'(]|[ \t\r]*$))',
    re.DOTALL | re.MULTILINE,
)

# Per-page H1 and outgoing links, keyed by absolute path and reused while the
# file's mtime and size are unchanged. Listing a large base otherwise opens
# every page on every request, which dominates the cost of the tree and graph.
_PAGE_META: Dict[str, tuple] = {}
_PAGE_META_MAX = 200_000
_PAGE_META_TITLE_LINES = 20


def _page_meta(path: str, st: os.stat_result, with_links: bool = False) -> tuple:
    """Return ``(h1, links)`` for a markdown page, reading it only on a miss.

    ``h1`` is the text of a "# " heading on the first non-blank line, or None.
    ``links`` is None unless ``with_links`` is set.
    """
    key = (st.st_mtime_ns, st.st_size)
    cached = _PAGE_META.get(path)
    if cached is not None and cached[0] == key and (not with_links or cached[2] is not None):
        return cached[1], cached[2]

    first_line, links = "", None
    try:
        # utf-8-sig: files saved by Windows editors may carry a BOM, which
        # would otherwise hide the "# " title line.
        with open(path, "r", encoding="utf-8-sig") as f:
            if with_links:
                content = f.read()
                first_line = content.lstrip().split("\n", 1)[0].strip()
                links = _GRAPH_LINK_RE.findall(content)
            else:
                for _ in range(_PAGE_META_TITLE_LINES):
                    line = f.readline()
                    if not line or line.strip():
                        first_line = line.strip()
                        break
    except Exception:
        if with_links:
            links = []
    h1 = (first_line[2:].strip() or None) if first_line.startswith("# ") else None
    if len(_PAGE_META) >= _PAGE_META_MAX:
        _PAGE_META.clear()
    _PAGE_META[path] = (key, h1, links)
    return h1, links


def _follow(path: str, moves: dict) -> str:
    """Where ``path`` is after ``moves``, which map old to new paths of
    documents or whole categories."""
    for old, new in moves.items():
        if f"{path}/".startswith(f"{old}/"):
            return new + path[len(old):]
    return path


def _is_junction(path: str) -> bool:
    """Whether ``path`` is a Windows directory junction, which ``is_symlink``
    does not report and which can point outside the knowledge root."""
    if os.name != "nt":
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return isjunction(path)
    try:
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except (OSError, AttributeError):
        return False


class KnowledgeService:
    """
    High-level service for knowledge base queries.
    Operates directly on the filesystem.
    """

    PROTECTED_FILES = {"index.md", "log.md"}
    INVALID_NAME_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
    # Reserved Windows device names, including those with an extension
    # (CON.md). INVALID_NAME_RE already rejects Windows-illegal punctuation;
    # without this, create_document("CON.md") and create_category("NUL")
    # succeed on POSIX and fail or open a device on Windows.
    WINDOWS_RESERVED_NAME_RE = re.compile(
        r'^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$',
        re.IGNORECASE,
    )
    # Hand-written links can enclose paths with spaces or parentheses in <...>.
    # Generated links percent-encode those characters.
    INDEX_SUMMARY_RE = re.compile(
        r'\]\((?:\s*<([^<>]+)>\s*|([^)\s]+))\)\s*(?:—|–|--?)\s*(.+?)\s*$'
    )
    IMPORT_EXTENSIONS = {".md", ".txt"}
    MAX_IMPORT_FILES = 100
    MAX_IMPORT_FILE_SIZE = 10 * 1024 * 1024
    MAX_IMPORT_TOTAL_SIZE = 200 * 1024 * 1024

    # One reindex queue per knowledge root, shared by every instance in the
    # process. Two requests must not sync the same index at once, and a burst
    # of saves needs one sync after the last of them, not one each.
    _reindex_lock = threading.Lock()
    _reindex_queues: Dict[str, dict] = {}

    def __init__(self, workspace_root: str, memory_manager=None,
                 reindex_in_background: bool = False):
        """
        :param reindex_in_background: answer a write as soon as the files are
            on disk and reindex on a worker thread. For request handlers: a
            save should not wait on the embedding provider or on the Agent
            holding the index. Left off, a caller that exits right after
            (the CLI) would take the worker down with it mid-sync.
        """
        from common import state_dir

        self.workspace_root = os.path.abspath(workspace_root)
        # Resolved rather than joined, so an Agent without a knowledge/ of its
        # own reads the shared one instead of an empty tree.
        self.knowledge_dir = str(state_dir.knowledge_dir(base=self.workspace_root))
        self._memory_manager = memory_manager
        self.reindex_in_background = reindex_in_background

    def _is_invalid_name(self, part: str) -> bool:
        return (
            not part
            or part in (".", "..")
            or bool(self.INVALID_NAME_RE.search(part))
            or bool(self.WINDOWS_RESERVED_NAME_RE.match(part))
        )

    def _resolve_path(self, rel_path: str, *, kind: Optional[str] = None,
                      allow_missing: bool = True) -> tuple:
        if not isinstance(rel_path, str) or not rel_path.strip():
            raise ValueError("path is required")
        rel_path = rel_path.replace("\\", "/").strip("/")
        parts = rel_path.split("/")
        if any(self._is_invalid_name(p) for p in parts):
            raise ValueError("invalid path")
        if kind == "document" and not rel_path.lower().endswith(".md"):
            raise ValueError("document path must end with .md")

        root = Path(self.knowledge_dir).resolve()
        candidate = root.joinpath(*parts)
        # Resolve the final path too: exists() is false for a dangling
        # symlink, even though opening it can create an out-of-root target.
        try:
            candidate.resolve().relative_to(root)
        except ValueError:
            raise ValueError("path outside knowledge dir")
        if not candidate.exists() and not allow_missing:
            raise FileNotFoundError(f"path not found: {rel_path}")
        return rel_path, candidate

    def _ensure_not_protected(self, rel_path: str):
        if rel_path in self.PROTECTED_FILES:
            raise ValueError(f"protected knowledge file: {rel_path}")

    def _manager(self):
        if self._memory_manager is None:
            # Reuse the shared embedding provider selection so knowledge index
            # sync gets vectors too, instead of degrading to keyword-only.
            from agent.memory.embedding import create_default_embedding_provider
            embedding_provider = create_default_embedding_provider()
            self._memory_manager = MemoryManager(
                MemoryConfig(workspace_root=self.workspace_root),
                embedding_provider=embedding_provider,
            )
        return self._memory_manager

    @staticmethod
    def _run_sync(coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        result = []
        error = []

        def runner():
            try:
                result.append(asyncio.run(coro))
            except Exception as exc:
                error.append(exc)

        thread = threading.Thread(target=runner)
        thread.start()
        thread.join()
        if error:
            raise error[0]
        return result[0] if result else None

    def _sync_index(self, old_paths: Iterable[str], force: bool = False):
        old_paths = sorted(set(old_paths))
        if not old_paths and not force:
            return
        # Every caller has already written its files by the time this runs, so
        # an index that will not open - an old SQLite meeting a database from a
        # newer one, a lock held by another process - must not report a saved
        # edit as lost. Nothing is stranded either: sync decides what to
        # re-embed by comparing file hashes, not by what this call managed.
        try:
            manager = self._manager()
            for rel_path in old_paths:
                manager.storage.delete_by_path(f"knowledge/{rel_path}")
            manager.mark_dirty()
            self._run_sync(manager.sync())
        except Exception as exc:
            logger.warning(f"[KnowledgeService] Index sync failed, search will catch up "
                           f"on the next one: {exc}")

    def _reindex(self, old_paths: Iterable[str], force: bool = False):
        """Reindex now, or queue it for the worker when built to answer first."""
        old_paths = sorted(set(old_paths))
        if not old_paths and not force:
            return
        # Publish the change for this resolved knowledge directory so other
        # Agents sharing it sync their separate indexes on their next search.
        publish_knowledge_change(self.knowledge_dir)
        if not self.reindex_in_background:
            self._sync_index(old_paths, force)
            return
        old_paths = set(old_paths)
        key = str(Path(self.knowledge_dir).resolve())
        with KnowledgeService._reindex_lock:
            queue = KnowledgeService._reindex_queues.setdefault(
                key, {"paths": set(), "force": False, "worker": None})
            queue["paths"].update(old_paths)
            queue["force"] = queue["force"] or force
            worker = queue["worker"]
            # A worker re-reads the queue before it exits, so what was just
            # added is covered by the one already on the job.
            if worker is not None and worker.is_alive():
                return
            worker = threading.Thread(target=self._drain_reindex_queue, args=(key,),
                                      name="knowledge-reindex", daemon=True)
            queue["worker"] = worker
            # Started while holding the lock, so the slot is never occupied by a
            # thread that has not begun: a second caller would read it as dead
            # and start a rival sync of the same index, and wait_for_reindex
            # would try to join it. The worker's first move is to take this same
            # lock, so it waits out the rest of this block.
            worker.start()

    def _drain_reindex_queue(self, key: str):
        while True:
            with KnowledgeService._reindex_lock:
                queue = KnowledgeService._reindex_queues[key]
                paths, force = queue["paths"], queue["force"]
                if not paths and not force:
                    queue["worker"] = None
                    return
                queue["paths"], queue["force"] = set(), False
            # Never raises, so the queue cannot be left with a dead worker
            # holding its slot.
            self._sync_index(paths, force)

    @classmethod
    def wait_for_reindex(cls, timeout: Optional[float] = None):
        """Block until every queued reindex has run.

        For tests, and for a caller that turned the worker on but is about to
        exit and wants the index it just changed to be complete.
        """
        with cls._reindex_lock:
            workers = [q["worker"] for q in cls._reindex_queues.values() if q["worker"]]
        for worker in workers:
            worker.join(timeout)

    @staticmethod
    def _extract_title(md_path: Path, fallback: str) -> str:
        """Read a markdown file's H1 title, falling back to the file stem."""
        try:
            # utf-8-sig: match _page_meta so a Windows BOM cannot hide the H1
            # and leave rebuild_index_md falling back to the file stem.
            with open(md_path, "r", encoding="utf-8-sig") as f:
                for _ in range(20):
                    line = f.readline()
                    if not line:
                        break
                    stripped = line.strip()
                    if stripped.startswith("# "):
                        return stripped[2:].strip() or fallback
        except Exception:
            pass
        return fallback

    def rebuild_index_md(self, renamed: Optional[dict] = None) -> bool:
        """Regenerate knowledge/index.md from the actual directory tree.

        Keeps the index in sync with real files so it never drifts or loses
        documents. Summaries the model wrote on existing lines are carried over
        by path (see _read_index_summaries) instead of being dropped;
        ``renamed`` maps old -> new relative paths so a moved document keeps
        its summary. Returns True when the file was (re)written.
        """
        root = Path(self.knowledge_dir)
        all_entries = []
        try:
            if not root.is_dir():
                return False
            # A partial listing would turn a transient read error into a
            # permanent deletion of the missing pages' hand-written summaries.
            for rel, full_path, _st in self._iter_markdown_files(self.knowledge_dir, strict=True):
                if rel in self.PROTECTED_FILES:
                    continue
                md = Path(full_path)
                all_entries.append((rel, self._extract_title(md, md.stem)))
            summaries = self._read_index_summaries()
        except (OSError, UnicodeError) as exc:
            logger.warning(f"[KnowledgeService] Keeping previous index.md after read failure: {exc}")
            return False
        all_entries.sort(key=lambda item: item[0].split("/"))
        for old_rel, new_rel in (renamed or {}).items():
            if old_rel in summaries:
                summaries.setdefault(new_rel, summaries.pop(old_rel))

        def link(rel: str) -> str:
            # Encode each path segment so spaces / special chars stay valid in
            # markdown links, while keeping the slashes between segments.
            encoded = "/".join(quote(part) for part in rel.split("/"))
            return f"./{encoded}"

        def entry_line(rel: str, title: str) -> str:
            line = f"- [{title}]({link(rel)})"
            summary = summaries.get(rel)
            if summary:
                line = f"{line} — {summary}"
            return line

        lines = ["# 知识库目录", ""]
        # Root-level documents first (no category dir).
        root_docs = [(rel, title) for rel, title in all_entries if "/" not in rel]
        for rel, title in root_docs:
            lines.append(entry_line(rel, title))
        if root_docs:
            lines.append("")

        # Group remaining documents by their top-level category.
        categories = {}
        for rel, title in all_entries:
            if "/" not in rel:
                continue
            category = rel.split("/", 1)[0]
            categories.setdefault(category, []).append((rel, title))

        for category in sorted(categories.keys()):
            lines.append(f"## {category}")
            for rel, title in categories[category]:
                lines.append(entry_line(rel, title))
            lines.append("")

        content = "\n".join(lines).rstrip() + "\n"
        index_path = root / "index.md"
        try:
            write_text_atomic(index_path, content)
            return True
        except Exception as exc:
            logger.warning(f"[KnowledgeService] Failed to rebuild index.md: {exc}")
            return False

    def _update_links(self, moves: dict):
        """Point the links between pages at the new paths after a move.

        ``moves`` maps old to new paths of documents or whole categories. Only
        links that the move broke are rewritten: those to what moved, and the
        relative ones of the moved pages themselves. Everything else in a page
        stays as it was, byte for byte. index.md is rebuilt separately.
        """
        origins = {new: old for old, new in moves.items()}
        names = {posixpath.basename(old) for old in moves}
        for rel, full_path, _st in self._iter_markdown_files(self.knowledge_dir):
            if rel in self.PROTECTED_FILES:
                continue
            was, here = posixpath.dirname(_follow(rel, origins)), posixpath.dirname(rel)

            def retarget(match) -> str:
                group = "angle" if match["angle"] else "bare"
                target = match[group]
                if not target:  # code
                    return match[0]
                # Relative to the page first, then to the knowledge root, like
                # _resolve_graph_link.
                lead = re.match(r"/*(?:knowledge/)?", target)[0]
                for prefix, before, after in (("", was, here), (lead, "", "")):
                    if target.startswith("/") and not prefix:
                        continue
                    written = unquote(target[len(prefix):])
                    # Joined to "/" so that a "../" too many stops at the root,
                    # as it does in the document viewer.
                    old = posixpath.normpath(posixpath.join("/", before, written))[1:]
                    new = _follow(old, moves)
                    if not os.path.exists(os.path.join(self.knowledge_dir, new)):
                        continue
                    if (new, after) == (old, before) or posixpath.normpath(posixpath.join(after, written)) == new:
                        break  # not touched by the move, or still right after it
                    path = posixpath.relpath(f"/{new}", f"/{after}")
                    unsafe = r"[#?%]" if group == "angle" else r"[\s()#?%]"
                    if unquote(target) != target and target.isascii():
                        path = quote(path)
                    else:
                        path = re.sub(unsafe, lambda m: quote(m[0]), path)
                    if target.startswith("./") and not path.startswith("../"):
                        path = f"./{path}"
                    start = match.start(group) - match.start()
                    return match[0][:start] + prefix + path + match[0][start + len(target):]
                return match[0]

            try:
                with open(full_path, "rb") as f:
                    text = f.read().decode("utf-8")
                plain = unquote(text)
                if was == here and not any(name in plain for name in names):
                    continue
                result = _CODE_OR_TARGET_RE.sub(retarget, text)
                if result != text:
                    write_text_atomic(full_path, result, newline="")
            except (OSError, UnicodeError) as exc:
                logger.warning(f"[KnowledgeService] Links in {rel} not updated: {exc}")

    def _read_index_summaries(self) -> dict:
        """Map index entries to the one-line summaries already written there.

        The model maintains index.md by hand (the knowledge-wiki skill asks for
        ``[Title](path) — one-line summary``) while the console rebuilds the
        file from the directory tree. Reading the old summaries back before the
        rewrite is what keeps a rebuild from dropping them; a summary for a file
        that no longer exists is simply not emitted, which also clears the stale
        index lines an earlier rebuild left behind.
        """
        index_path = Path(self.knowledge_dir) / "index.md"
        try:
            text = index_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}

        summaries = {}
        for line in text.splitlines():
            match = self.INDEX_SUMMARY_RE.search(line)
            if not match:
                continue
            bracketed, bare, summary = match.groups()
            target = unquote(bracketed or bare)
            if target.startswith("./"):
                target = target[2:]
            if target:
                summaries[target] = summary.strip()
        return summaries

    def _validate_document_paths(self, paths: Iterable[str]):
        # Reject the whole batch up front so a bad entry cannot abort the loop
        # after earlier entries were already deleted or moved.
        for path in paths:
            self._ensure_not_protected(self._resolve_path(path, kind="document")[0])

    def _sanitize_document_name(self, filename: str) -> str:
        name = os.path.basename((filename or "").replace("\\", "/")).strip()
        if not name:
            raise ValueError("filename is required")
        stem, ext = os.path.splitext(name)
        if ext.lower() not in self.IMPORT_EXTENSIONS:
            raise ValueError(f"unsupported file type: {ext or name}")
        if self._is_invalid_name(stem):
            raise ValueError("invalid filename")
        safe_name = f"{stem}.md"
        self._ensure_not_protected(safe_name)
        return safe_name

    @staticmethod
    def _decode_document_content(content) -> str:
        if isinstance(content, str):
            return content
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("document content is required")
        content = bytes(content)
        try:
            return decode_text(content)[0]
        except UnicodeDecodeError:
            return content.decode("utf-8-sig", errors="replace")

    def _import_document(self, target_category: str, filename: str, content,
                         conflict_strategy: str) -> tuple:
        target_rel, target_full = self._resolve_path(target_category, kind="category")
        if not target_full.is_dir():
            raise FileNotFoundError(f"category not found: {target_rel}")

        safe_name = self._sanitize_document_name(filename)
        stem, suffix = os.path.splitext(safe_name)
        for index in range(1000):
            name = safe_name if index == 0 else f"{stem}-{index}{suffix}"
            occupied = os.path.lexists(target_full / name)
            # An occupied suffix is never a candidate for publication.
            if index and occupied:
                continue
            rel_path, destination = self._resolve_path(f"{target_rel}/{name}", kind="document")
            if conflict_strategy == "overwrite":
                existed = destination.exists()
                write_text_atomic(destination, self._decode_document_content(content), newline="")
                return rel_path, "overwritten" if existed else "created"

            if not occupied:
                try:
                    # Preserve uploaded CRLF verbatim, including on Windows.
                    create_text_exclusive(destination, self._decode_document_content(content), newline="")
                    return rel_path, "created"
                except FileExistsError:
                    # Another publisher took this name after the existence check.
                    pass
            if conflict_strategy == "skip":
                return rel_path, "skipped"
            if conflict_strategy != "rename":
                raise ValueError("invalid conflict strategy")
        raise FileExistsError(f"target already exists: {target_rel}/{safe_name}")

    def create_document(self, path: str, content: str = "", overwrite: bool = False) -> dict:
        rel_path, full_path = self._resolve_path(path, kind="document")
        self._ensure_not_protected(rel_path)
        if len((content or "").encode("utf-8")) > self.MAX_IMPORT_FILE_SIZE:
            raise ValueError("file too large")
        if not overwrite and os.path.lexists(full_path):
            raise FileExistsError(f"target already exists: {rel_path}")
        old_paths = [rel_path] if overwrite and full_path.exists() else []
        full_path.parent.mkdir(parents=True, exist_ok=True)
        if overwrite:
            write_text_atomic(full_path, content or "")
        else:
            try:
                create_text_exclusive(full_path, content or "")
            except FileExistsError as exc:
                raise FileExistsError(f"target already exists: {rel_path}") from exc
        # Keep index.md in sync before reindexing so it is indexed too.
        self.rebuild_index_md()
        self._reindex(old_paths, force=True)
        return {"path": rel_path, "created": True, "overwritten": bool(old_paths)}

    def update_document(self, path: str, content: str,
                        expected_mtime: Optional[float] = None) -> dict:
        """Rewrite an existing document and reindex it.

        The write goes through :class:`WorkspaceService`, which replaces the
        file atomically and refuses the save when the Agent rewrote the page
        while the user was typing (``expected_mtime``).

        The index keys a document by its path, so the edited page keeps
        answering searches with its pre-edit text unless that key is dropped
        and the memory manager is told it has work to do — which is what
        :meth:`_reindex` arranges, inline or on the worker. index.md is
        rebuilt before answering either way: the tree the client re-reads
        right after a save takes its titles from there.
        """
        from agent.workspace.service import WorkspaceService

        rel_path, full_path = self._resolve_path(path, kind="document", allow_missing=False)
        self._ensure_not_protected(rel_path)
        if not full_path.is_file():
            raise FileNotFoundError(f"file not found: {rel_path}")
        if not isinstance(content, str):
            raise ValueError("content is required")
        result = WorkspaceService(self.knowledge_dir).write_text(
            rel_path, content, expected_mtime=expected_mtime
        )
        # The H1 doubles as the document's title, so index.md is rebuilt before
        # reindexing to keep the links and the tree in step with the edit.
        self.rebuild_index_md()
        self._reindex([rel_path])
        return {"path": rel_path, "updated": True,
                "size": result["size"], "mtime": result["mtime"]}

    def import_documents(self, target_category: str, files: Iterable[dict],
                         conflict_strategy: str = "skip") -> dict:
        if not isinstance(files, list):
            raise ValueError("files must be a list")
        if len(files) > self.MAX_IMPORT_FILES:
            raise ValueError(f"too many files: max {self.MAX_IMPORT_FILES}")
        results = []
        old_paths = []
        imported = skipped = failed = 0
        total_size = 0

        for item in files:
            filename = item.get("filename") if isinstance(item, dict) else None
            try:
                content_bytes = item.get("content") if isinstance(item, dict) else None
                size = len(content_bytes.encode("utf-8")) if isinstance(content_bytes, str) else len(content_bytes or b"")
                total_size += size
                if total_size > self.MAX_IMPORT_TOTAL_SIZE:
                    raise ValueError("import batch too large")
                if size > self.MAX_IMPORT_FILE_SIZE:
                    raise ValueError("file too large")
                rel_path, mode = self._import_document(
                    target_category, filename, content_bytes, conflict_strategy
                )
                if mode == "skipped":
                    skipped += 1
                    results.append({"filename": filename, "path": rel_path, "status": "skipped",
                                    "reason": "target_exists"})
                    continue

                if mode == "overwritten":
                    old_paths.append(rel_path)
                imported += 1
                results.append({"filename": filename, "path": rel_path, "status": "imported",
                                "overwritten": mode == "overwritten"})
            except Exception as exc:
                failed += 1
                results.append({"filename": filename or "", "status": "failed", "reason": str(exc)})

        if imported:
            # Keep index.md in sync before reindexing so it is indexed too.
            self.rebuild_index_md()
            self._reindex(old_paths, force=True)
        return {"results": results, "imported": imported, "skipped": skipped, "failed": failed}

    @staticmethod
    def _check_category_name(rel_path: str) -> None:
        # The index rebuild lists every *.md path as a document, directories included.
        if any(part.lower().endswith(".md") for part in rel_path.replace("\\", "/").split("/")):
            raise ValueError(f"category name must not end with .md: {rel_path}")

    def create_category(self, path: str) -> dict:
        rel_path, full_path = self._resolve_path(path, kind="category")
        self._check_category_name(rel_path)
        if full_path.exists():
            return {"path": rel_path, "created": False, "reason": "already_exists"}
        full_path.mkdir(parents=True)
        return {"path": rel_path, "created": True}

    def rename_category(self, path: str, new_path: str) -> dict:
        old_rel, old_full = self._resolve_path(path, kind="category", allow_missing=False)
        new_rel, new_full = self._resolve_path(new_path, kind="category")
        self._check_category_name(new_rel)
        if not old_full.is_dir():
            raise ValueError(f"not a category: {old_rel}")
        if new_full.exists():
            raise FileExistsError(f"target already exists: {new_rel}")
        old_documents = [str(p.relative_to(old_full)).replace(os.sep, "/")
                         for p in old_full.rglob("*.[mM][dD]") if p.is_file()]
        new_full.parent.mkdir(parents=True, exist_ok=True)
        try:
            old_full.rename(new_full)
        except FileNotFoundError:
            return {"old_path": old_rel, "path": new_rel, "moved": False, "reason": "not_found"}
        except FileExistsError:
            raise FileExistsError(f"target already exists: {new_rel}")
        renamed = {f"{old_rel}/{p}": f"{new_rel}/{p}" for p in old_documents}
        self._update_links({old_rel: new_rel})
        self.rebuild_index_md(renamed=renamed)
        self._reindex(renamed.keys())
        return {"old_path": old_rel, "path": new_rel, "moved_documents": len(old_documents)}

    def delete_category(self, path: str, confirm: bool = False) -> dict:
        rel_path, full_path = self._resolve_path(path, kind="category")
        if not full_path.exists():
            return {"path": rel_path, "deleted": False, "reason": "not_found"}
        if not full_path.is_dir():
            raise ValueError(f"not a category: {rel_path}")
        knowledge_root = Path(self.knowledge_dir).resolve()
        documents = [str(p.relative_to(knowledge_root)).replace(os.sep, "/")
                     for p in full_path.rglob("*.[mM][dD]") if p.is_file()]
        if any(p in self.PROTECTED_FILES for p in documents):
            raise ValueError("category contains protected knowledge files")
        if any(full_path.iterdir()) and not confirm:
            raise ValueError("category is not empty; confirmation is required")
        try:
            shutil.rmtree(full_path)
        except FileNotFoundError:
            return {"path": rel_path, "deleted": False, "reason": "not_found"}
        self.rebuild_index_md()
        self._reindex(documents)
        return {"path": rel_path, "deleted": True, "deleted_documents": len(documents)}

    def delete_documents(self, paths: Iterable[str]) -> dict:
        if not isinstance(paths, list):
            raise ValueError("paths must be a list")
        self._validate_document_paths(paths)
        results = []
        deleted = []
        removed_files = []
        # Files removed before a mid-batch failure must still leave index.md
        # and the search index consistent.
        try:
            for path in paths:
                rel_path, full_path = self._resolve_path(path, kind="document")
                self._ensure_not_protected(rel_path)
                if not full_path.exists():
                    deleted.append(rel_path)
                    results.append({"path": rel_path, "deleted": False, "reason": "not_found"})
                    continue
                if not full_path.is_file():
                    raise ValueError(f"not a document: {rel_path}")
                try:
                    full_path.unlink()
                    deleted.append(rel_path)
                    removed_files.append(rel_path)
                    results.append({"path": rel_path, "deleted": True})
                except FileNotFoundError:
                    deleted.append(rel_path)
                    results.append({"path": rel_path, "deleted": False, "reason": "not_found"})
        finally:
            if removed_files:
                self.rebuild_index_md()
            self._reindex(deleted)
        return {"results": results, "deleted": sum(1 for item in results if item["deleted"])}

    def move_documents(self, paths: Iterable[str], target_category: str) -> dict:
        if not isinstance(paths, list):
            raise ValueError("paths must be a list")
        self._validate_document_paths(paths)
        target_rel, target_full = self._resolve_path(target_category, kind="category")
        if not target_full.is_dir():
            raise FileNotFoundError(f"category not found: {target_rel}")
        results = []
        moved = {}
        try:
            for path in paths:
                rel_path, full_path = self._resolve_path(path, kind="document")
                self._ensure_not_protected(rel_path)
                if not full_path.exists():
                    results.append({"path": rel_path, "moved": False, "reason": "not_found"})
                    continue
                destination = target_full / full_path.name
                new_rel = str(destination.relative_to(Path(self.knowledge_dir).resolve())).replace(os.sep, "/")
                if destination.exists():
                    results.append({"path": rel_path, "moved": False, "reason": "target_exists",
                                    "target": new_rel})
                    continue
                try:
                    os.link(full_path, destination)
                    full_path.unlink()
                    moved[rel_path] = new_rel
                    results.append({"path": rel_path, "moved": True, "target": new_rel})
                except FileExistsError:
                    results.append({"path": rel_path, "moved": False, "reason": "target_exists",
                                    "target": new_rel})
                except FileNotFoundError:
                    results.append({"path": rel_path, "moved": False, "reason": "not_found"})
        finally:
            if moved:
                self._update_links(moved)
                self.rebuild_index_md(renamed=moved)
            self._reindex(moved.keys())
        return {"results": results, "moved": len(moved)}

    # ------------------------------------------------------------------
    # list — directory tree with stats
    # ------------------------------------------------------------------
    def list_tree(self) -> dict:
        """
        Return the knowledge directory tree grouped by category,
        supporting arbitrarily nested sub-directories.

        Returns::

            {
                "tree": [
                    {
                        "dir": "concepts",
                        "files": [
                            {"name": "moe.md", "title": "MoE", "size": 1234},
                        ],
                        "children": []
                    },
                    {
                        "dir": "platform",
                        "files": [],
                        "children": [
                            {
                                "dir": "analysis",
                                "files": [{"name": "perf.md", ...}],
                                "children": []
                            }
                        ]
                    },
                ],
                "stats": {"pages": 15, "size": 32768},
                "enabled": true
            }
        """
        if not os.path.isdir(self.knowledge_dir):
            return {"tree": [], "stats": {"pages": 0, "size": 0}, "enabled": conf().get("knowledge", True)}

        stats = {"pages": 0, "size": 0}
        root_files, tree = self._scan_dir(self.knowledge_dir, stats, is_root=True)

        return {
            "root_files": root_files,
            "tree": tree,
            "stats": stats,
            "enabled": conf().get("knowledge", True),
        }

    def _scan_dir(self, dir_path: str, stats: dict, is_root: bool = False) -> tuple:
        """
        Recursively scan a directory.

        :return: (files, children) where files is a list of .md file dicts
                 in this directory and children is a list of sub-directory nodes.
        """
        files = []
        children = []
        try:
            with os.scandir(dir_path) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return files, children
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_symlink() or _is_junction(entry.path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    sub_files, sub_children = self._scan_dir(entry.path, stats)
                    children.append({"dir": name, "files": sub_files, "children": sub_children})
                    continue
                if not name.lower().endswith(".md"):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not is_root:
                stats["pages"] += 1
                stats["size"] += st.st_size
            # Prefer the H1 heading as a readable title for normal docs.
            # System files (index.md / log.md) keep their filename so the
            # tree never hides what they actually are.
            title = name[:-3]
            if name not in self.PROTECTED_FILES:
                title = _page_meta(entry.path, st)[0] or title
            files.append({"name": name, "title": title, "size": st.st_size})
        return files, children

    def _iter_markdown_files(self, dir_path: str, prefix: str = "", *, strict: bool = False):
        """Yield ``(rel_posix, full_path, stat_result)`` for regular ``.md`` files.

        Applies the same boundary as ``_scan_dir``: skips hidden dot-entries,
        symlinks, Windows junctions, and non-file entries inside ``knowledge_dir``
        while still traversing a symlinked ``knowledge_dir`` root itself.
        Graphs can show partial results. Index rebuilds require a complete scan.
        """
        try:
            with os.scandir(dir_path) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            if strict:
                raise
            return
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_symlink() or _is_junction(entry.path):
                    continue
                rel = f"{prefix}/{name}" if prefix else name
                if entry.is_dir(follow_symlinks=False):
                    yield from self._iter_markdown_files(entry.path, rel, strict=strict)
                    continue
                if not name.lower().endswith(".md") or not entry.is_file(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
            except OSError:
                if strict:
                    raise
                continue
            yield rel, entry.path, st

    # ------------------------------------------------------------------
    # read — single file content
    # ------------------------------------------------------------------
    def read_file(self, rel_path: str) -> dict:
        """
        Read a single knowledge markdown file.

        :param rel_path: Relative path within knowledge/, e.g. ``concepts/moe.md``
        :return: dict with ``content``, ``path``, and the ``mtime`` /
                 ``editable`` pair an editor needs to offer a safe save
        :raises ValueError: if path is invalid or escapes knowledge dir
        :raises FileNotFoundError: if file does not exist
        """
        from agent.workspace.service import MAX_TEXT_BYTES

        rel_path, full_path = self._resolve_path(rel_path, kind="document")
        if not full_path.is_file():
            raise FileNotFoundError(f"file not found: {rel_path}")

        # utf-8-sig: the same BOM that would hide the H1 in _extract_title
        # would otherwise stay in the editor body and break heading render.
        with open(full_path, "r", encoding="utf-8-sig") as f:
            # The editor's save baseline must describe the same revision it displays.
            snapshot = os.fstat(f.fileno())
            content = f.read()
        return {
            "content": content,
            "path": rel_path,
            "mtime": snapshot.st_mtime,
            # index.md is regenerated from the tree and log.md is the Agent's
            # own journal, so neither is offered for editing. The size bound is
            # the one update_document would enforce on the way back in.
            "editable": (rel_path not in self.PROTECTED_FILES
                         and snapshot.st_size <= MAX_TEXT_BYTES),
        }

    # ------------------------------------------------------------------
    # graph — nodes and links for visualization
    # ------------------------------------------------------------------
    def build_graph(self) -> dict:
        """
        Parse all knowledge pages and extract cross-reference links.

        Returns::

            {
                "nodes": [
                    {"id": "concepts/moe.md", "label": "MoE", "category": "concepts"},
                    ...
                ],
                "links": [
                    {"source": "concepts/moe.md", "target": "entities/deepseek.md"},
                    ...
                ]
            }
        """
        knowledge_path = Path(self.knowledge_dir)
        if not knowledge_path.is_dir():
            return {"nodes": [], "links": []}

        nodes = {}
        hrefs = {}
        for rel, full_path, st in self._iter_markdown_files(self.knowledge_dir):
            if rel in self.PROTECTED_FILES:
                continue
            parts = rel.split("/")
            category = parts[0] if len(parts) > 1 else "root"
            title = Path(full_path).stem.replace("-", " ").title()
            try:
                h1, hrefs[rel] = _page_meta(full_path, st, with_links=True)
                title = h1 or title
            except OSError:
                pass
            nodes[rel] = {"id": rel, "label": title, "category": category}

        by_name = {}
        for rel in nodes:
            by_name.setdefault(rel.rsplit("/", 1)[-1], []).append(rel)

        seen = set()
        links = []
        for rel, targets in hrefs.items():
            for href in targets:
                target_rel = self._resolve_graph_link(rel, href, nodes, by_name)
                if not target_rel or target_rel == rel:
                    continue
                key = tuple(sorted([rel, target_rel]))
                if key not in seen:
                    seen.add(key)
                    links.append({"source": rel, "target": target_rel})

        return {"nodes": list(nodes.values()), "links": links}

    @staticmethod
    def _resolve_graph_link(source_rel: str, href: str, nodes: dict,
                            by_name: dict) -> Optional[str]:
        """Map a link found in ``source_rel`` to a page id, or None.

        Resolved purely on the relative paths, never against the filesystem:
        resolving would follow a symlinked or junctioned knowledge dir out of
        the root and drop every edge. Accepts the same forms the document
        viewer opens: relative to the page, relative to the knowledge root
        (optionally ``/`` or ``knowledge/`` prefixed), or a bare filename that
        names exactly one page.
        """
        # Links written by the index generator are percent-encoded; they must
        # be decoded to match a path on disk.
        target = unquote(href).strip().replace("\\", "/")
        if "://" in target:
            return None
        candidates = []
        if not target.startswith("/"):
            candidates.append(posixpath.join(posixpath.dirname(source_rel), target))
        root_rel = target.lstrip("/")
        if root_rel.startswith("knowledge/"):
            root_rel = root_rel[len("knowledge/"):]
        candidates.append(root_rel)
        for candidate in candidates:
            candidate = posixpath.normpath(candidate)
            if candidate in nodes:
                return candidate
        matches = by_name.get(posixpath.basename(target), [])
        return matches[0] if len(matches) == 1 else None

    # ------------------------------------------------------------------
    # dispatch — single entry point for protocol messages
    # ------------------------------------------------------------------
    def dispatch(self, action: str, payload: Optional[dict] = None) -> dict:
        """
        Dispatch a knowledge management action.

        :param action: ``list``, ``read``, or ``graph``
        :param payload: action-specific payload
        :return: protocol-compatible response dict
        """
        from agent.workspace.service import WorkspaceConflictError

        payload = payload or {}
        try:
            if action == "list":
                result = self.list_tree()
                return {"action": action, "code": 200, "message": "success", "payload": result}

            elif action == "read":
                path = payload.get("path")
                if not path:
                    return {"action": action, "code": 400, "message": "path is required", "payload": None}
                result = self.read_file(path)
                return {"action": action, "code": 200, "message": "success", "payload": result}

            elif action == "graph":
                result = self.build_graph()
                return {"action": action, "code": 200, "message": "success", "payload": result}

            elif action == "create_category":
                result = self.create_category(payload.get("path"))
            elif action == "rename_category":
                result = self.rename_category(payload.get("path"), payload.get("new_path"))
            elif action == "delete_category":
                result = self.delete_category(payload.get("path"), payload.get("confirm", False))
            elif action == "delete_documents":
                result = self.delete_documents(payload.get("paths") or [])
            elif action == "move_documents":
                result = self.move_documents(payload.get("paths") or [], payload.get("target_category"))
            elif action == "create_document":
                result = self.create_document(payload.get("path"), payload.get("content", ""),
                                              payload.get("overwrite", False))
            elif action == "update_document":
                result = self.update_document(payload.get("path"), payload.get("content"),
                                              payload.get("expected_mtime"))
            elif action == "import_documents":
                result = self.import_documents(
                    payload.get("target_category"),
                    payload.get("files") or [],
                    payload.get("conflict_strategy", "skip"),
                )
            else:
                return {"action": action, "code": 400, "message": f"unknown action: {action}", "payload": None}
            return {"action": action, "code": 200, "message": "success", "payload": result}

        except WorkspaceConflictError as e:
            # Flagged apart from the other 409s: the client can resolve this
            # one by saving again over what the Agent wrote mid-edit.
            return {"action": action, "code": 409, "message": str(e),
                    "payload": {"conflict": True}}
        except ValueError as e:
            return {"action": action, "code": 403, "message": str(e), "payload": None}
        except FileNotFoundError as e:
            return {"action": action, "code": 404, "message": str(e), "payload": None}
        except FileExistsError as e:
            return {"action": action, "code": 409, "message": str(e), "payload": None}
        except Exception as e:
            logger.error(f"[KnowledgeService] dispatch error: action={action}, error={e}")
            return {"action": action, "code": 500, "message": str(e), "payload": None}
