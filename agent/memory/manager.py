"""
Memory manager for AgentMesh

Provides high-level interface for memory operations
"""

import json
import os
import random
import threading
import time
from typing import List, Optional, Dict, Any, Sequence, Tuple
from pathlib import Path
import hashlib
import re
from datetime import date

from common.atomic_write import write_text_atomic
from common.timezone import now_in_timezone
from agent.memory.config import MemoryConfig, get_default_memory_config, provider_setting
from agent.memory.storage import MemoryStorage, MemoryChunk, SearchResult
from agent.memory.chunker import TextChunker
from agent.memory.embedding import (
    DoubaoEmbeddingProvider, EmbeddingCache, EmbeddingProvider, OpenAIEmbeddingProvider,
)
from agent.memory.embedding.provider import EmbeddingRateLimitError
from agent.memory.reranker import Reranker
from agent.memory.summarizer import MemoryFlushManager, create_memory_files_if_needed

# Lowest multiplier temporal decay can reach for an old daily file.
_TEMPORAL_DECAY_FLOOR = 0.7
# Reciprocal-rank fusion constant (the usual value from the RRF literature).
_RRF_K = 60
# Daily diary files: memory/YYYY-MM-DD.md, the per-user
# memory/users/<id>/YYYY-MM-DD.md and memory/dreams/YYYY-MM-DD.md.
_DIARY_DATE_RE = re.compile(
    r'^memory/(?:users/[^/]+/|dreams/)?(\d{4})-(\d{2})-(\d{2})\.md$'
)
# Candidates fetched per channel when a date range is set, so a narrow range
# still finds its files after out-of-range diaries are dropped.
_DATE_RANGE_CANDIDATES = 200
# Both SQLite and Milvus store vectors as float32. A finite Python float
# can still overflow to infinity when written to the index.
_FLOAT32_MAX = 3.4028234663852886e38


def _fits_float32(vector: Sequence[float]) -> bool:
    return all(-_FLOAT32_MAX <= value <= _FLOAT32_MAX for value in vector)


def _memory_markdown_files(memory_dir: Path, onerror=None):
    """Prune hidden directories and dream diaries before scanning their contents."""
    for root, directories, filenames in os.walk(memory_dir, onerror=onerror):
        directories[:] = [name for name in directories if not name.startswith(".") and name != "dreams"]
        for name in filenames:
            if not name.startswith(".") and Path(name).match("*.md"):
                yield Path(root) / name


def _diary_date(path: str) -> Optional[date]:
    """Date of a daily diary file, or None for undated files."""
    match = _DIARY_DATE_RE.match(path.replace("\\", "/"))
    if not match:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _real(path: Path) -> Path:
    """Symlink-resolved path, for prefix comparisons that must not care how a
    directory was reached (``/var`` vs ``/private/var`` on macOS)."""
    try:
        return Path(os.path.realpath(path))
    except OSError:
        return Path(path)


# Shared knowledge is edited by one Agent's KnowledgeService but scanned into
# each Agent's separate MemoryManager index. Track a per-directory version in
# this process so readers can sync on their next search without rescanning when
# nothing changed. Keys are canonical resolved paths, so a private knowledge/
# directory at the same relative path is isolated from the shared one.
_knowledge_change_lock = threading.Lock()
_knowledge_change_versions: Dict[str, int] = {}


def _knowledge_key(path) -> str:
    try:
        resolved = Path(path).resolve()
    except OSError:
        resolved = Path(os.path.abspath(str(path)))
    return os.path.normcase(str(resolved))


def publish_knowledge_change(knowledge_dir) -> None:
    key = _knowledge_key(knowledge_dir)
    with _knowledge_change_lock:
        _knowledge_change_versions[key] = _knowledge_change_versions.get(key, 0) + 1


def knowledge_change_version(knowledge_dir) -> int:
    key = _knowledge_key(knowledge_dir)
    with _knowledge_change_lock:
        return _knowledge_change_versions.get(key, 0)


def _index_rel_path(file_path: Path, roots: Sequence[Tuple[Path, str]]) -> Optional[str]:
    """Index key for a scanned file, or None when no known root contains it.

    Scanned files do not all come from one root: ``common.state_dir`` sends an
    Agent that has no local ``knowledge/`` of its own to the SHARED root, so
    sync() legitimately walks files outside the workspace. Keying those off the
    workspace alone raises ValueError, and because that ran inside sync()'s file
    loop a single such file aborted the whole sync — taking down every retrieval
    that goes through the ``search()`` in front of it (#3175).

    Each root carries the prefix its files are keyed under, so shared knowledge
    keeps the ``knowledge/note.md`` key it would have had inside the workspace:
    the index keeps its shape when an Agent gains or loses a private copy, and
    nothing has to be reindexed. Keys are POSIX-style on every platform, which
    is also the spelling ``add_memory`` writes — otherwise the same file is
    indexed twice on Windows, once per separator.

    Roots are matched as given first and only then symlink-resolved, so the
    common case costs no extra stat calls while a workspace reached through a
    symlink still matches instead of losing its files to the skip path.
    """
    for resolve in (False, True):
        target = _real(file_path) if resolve else file_path
        for root, prefix in roots:
            base = _real(root) if resolve else root
            try:
                rel = target.relative_to(base)
            except ValueError:
                continue
            return (Path(prefix) / rel).as_posix() if prefix else rel.as_posix()
    return None


class MemoryManager:
    """
    Memory manager with hybrid search capabilities
    
    Provides long-term memory for agents with vector and keyword search
    """
    
    def __init__(
        self,
        config: Optional[MemoryConfig] = None,
        embedding_provider: Optional[EmbeddingProvider] = None,
        llm_model: Optional[Any] = None,
        reranker: Optional[Reranker] = None
    ):
        """
        Initialize memory manager

        Args:
            config: Memory configuration (uses global config if not provided)
            embedding_provider: Custom embedding provider (optional)
            llm_model: LLM model for summarization (optional)
            reranker: Reranker that reorders search candidates (optional)
        """
        self.config = config or get_default_memory_config()
        
        # Initialize storage
        db_path = self.config.get_db_path()
        self.storage = MemoryStorage(db_path, snippet_max_chars=self.config.snippet_max_chars)
        # SQLite unless memory_vector_backend selects another, usable backend.
        from agent.memory.milvus_backend import attach_configured_backend
        attach_configured_backend(self.storage, db_path)
        
        # Initialize chunker
        self.chunker = TextChunker(
            max_tokens=self.config.chunk_max_tokens,
            overlap_tokens=self.config.chunk_overlap_tokens
        )
        
        # Embedding provider is owned by the caller (agent_initializer is the
        # canonical entry point and handles legacy/explicit + state validation).
        # When None is passed, memory degrades to keyword-only search instead
        # of silently re-initializing a vendor here, which would bypass the
        # caller's state checks and risk corrupting the index.
        self.embedding_provider = embedding_provider
        if self.embedding_provider is None:
            from common.log import logger
            logger.info(
                "[MemoryManager] No embedding provider; memory will use keyword search only"
            )

        # Cache for query embeddings (avoids redundant API calls within a session)
        self._embedding_cache = EmbeddingCache()

        # Optional reranker; None means un-reranked retrieval
        self.reranker = reranker

        # Initialize memory flush manager
        workspace_dir = self.config.get_workspace()
        self.flush_manager = MemoryFlushManager(
            workspace_dir=workspace_dir,
            llm_model=llm_model
        )
        
        # Ensure workspace directories exist
        self._init_workspace()
        
        self._dirty_lock = threading.Lock()
        self._change_version = 0
        self._dirty = False
        self._seen_knowledge_versions: Dict[str, int] = {}
    
    def _init_workspace(self):
        """Initialize workspace directories"""
        memory_dir = self.config.get_memory_dir()
        memory_dir.mkdir(parents=True, exist_ok=True)
        
        # Create default memory files
        workspace_dir = self.config.get_workspace()
        create_memory_files_if_needed(workspace_dir)
    
    async def search(
        self,
        query: str,
        user_id: Optional[str] = None,
        max_results: Optional[int] = None,
        min_score: Optional[float] = None,
        include_shared: bool = True,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        *,
        require_diary_hit: bool = False,
    ) -> List[SearchResult]:
        """
        Search memory with hybrid search (vector + keyword)
        
        Args:
            query: Search query
            user_id: User ID for scoped search
            max_results: Maximum results to return
            min_score: Minimum score threshold
            include_shared: Include shared memories
            date_from: Drop daily diary files dated before this day
            date_to: Drop daily diary files dated after this day
            require_diary_hit: Return no results and record no hits if the
                final selection contains only undated files.

        By default, undated files (MEMORY.md, knowledge pages) stay reachable
        whatever range is given.
            
        Returns:
            List of search results sorted by relevance
        """
        max_results = max_results or self.config.max_results
        date_range = date_from is not None or date_to is not None
        candidates = max(max_results * 2, _DATE_RANGE_CANDIDATES) if date_range else max_results * 2
        # min_score=0 means "no threshold", so only None takes the default.
        min_score = self.config.min_score if min_score is None else min_score
        
        # Determine scopes
        scopes = []
        if include_shared:
            scopes.append("shared")
        if user_id:
            scopes.append("user")
        
        if not scopes:
            return []
        
        # Sync if needed, including shared knowledge edited by another Agent.
        if self.config.sync_on_search and (
            self._dirty or self._knowledge_needs_sync()
        ):
            await self.sync()
        
        from common.log import logger

        # Perform vector search (if embedding provider available).
        # Failures degrade silently to keyword-only — no exception is raised.
        vector_results = []
        if self.embedding_provider:
            try:
                provider_name = type(self.embedding_provider).__name__
                model_name = getattr(self.embedding_provider, 'model', '')
                cached = self._embedding_cache.get(query, provider_name, model_name)
                if cached is not None:
                    query_embedding = cached
                else:
                    query_embedding = self.embedding_provider.embed_query(query)
                    self._embedding_cache.put(query, provider_name, model_name, query_embedding)
                vector_results = self.storage.search_vector(
                    query_embedding=query_embedding,
                    user_id=user_id,
                    scopes=scopes,
                    limit=candidates  # Get more candidates for merging
                )
                logger.info(f"[MemoryManager] Vector search found {len(vector_results)} results for query: {query}")
            except Exception as e:
                logger.error(
                    f"[MemoryManager] Vector search failed, falling back to keyword-only: {e}"
                )

        # Perform keyword search (also runs as fallback when vector failed)
        keyword_results = self.storage.search_keyword(
            query=query,
            user_id=user_id,
            scopes=scopes,
            limit=candidates
        )
        logger.info(f"[MemoryManager] Keyword search found {len(keyword_results)} results for query: {query}")

        # Merge results
        merged = self._merge_results(
            vector_results,
            keyword_results,
            self.config.vector_weight,
            self.config.keyword_weight
        )
        if date_range:
            merged = self._filter_date_range(merged, date_from, date_to)[:max_results * 4]

        # min_score is a cutoff on the fused score, so it is applied before
        # rerank; the reranker only reorders the candidates that pass it.
        filtered = [r for r in merged if r.score >= min_score]
        filtered = self._rerank(query, filtered)
        # The hit boost runs last, as a pure reordering multiplier over the
        # final candidates: it rewards chunks that proved useful before but
        # can neither rescue below-threshold results nor bypass the reranker.
        filtered = self._apply_hit_boost(filtered)
        top = filtered[:max_results]

        # A date probe that will be retried across all dates must not boost
        # its own fallback or count chunks the agent never sees.
        if require_diary_hit and not any(_diary_date(str(r.path)) is not None for r in top):
            return []

        # Count one retrieval hit per returned chunk, as ranking feedback for
        # the hit-popularity boost. Opt-in only: with the boost disabled the
        # write transaction is skipped entirely. Bookkeeping must never break
        # the search.
        if top and self._hit_boost_enabled():
            try:
                self.storage.record_hits(
                    [MemoryManager._fusion_key(r) for r in top]
                )
            except Exception as e:
                logger.warning(f"[MemoryManager] Hit write-back failed: {e}")

        return top
    
    def _get_workspace_dir(self) -> Optional[Path]:
        config = getattr(self, "config", None)
        if config is not None:
            return Path(config.get_workspace())
        workspace_dir = getattr(self, "workspace_dir", None)
        return Path(workspace_dir) if workspace_dir is not None else None

    def _embed_chunks(self, texts: List[str], *, resume: bool = False) -> Optional[List[Optional[List[float]]]]:
        """Validate a whole batch before publishing any chunks or file hashes.

        With ``resume``, a rate-limited sync is staged and None is returned.
        """
        if not texts or not self.embedding_provider:
            return [None] * len(texts)
        vectors = self._embed_pending(texts) if resume else self.embedding_provider.embed_batch(texts)
        if vectors is None:
            return None
        if len(vectors) != len(texts) or any(v is None or len(v) == 0 for v in vectors):
            error = "Expected one nonempty embedding per chunk"
        elif any(len(v) != len(vectors[0]) or not _fits_float32(v) for v in vectors):
            error = "Invalid or inconsistent embeddings"
        else:
            return vectors

        # A bad checkpoint must not poison every subsequent retry.
        if resume:
            self.storage.clear_pending_embeddings()
        raise ValueError(error)

    async def add_memory(
        self,
        content: str,
        user_id: Optional[str] = None,
        scope: str = "shared",
        source: str = "memory",
        path: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None
    ):
        """
        Add new memory content

        Args:
            content: Memory content
            user_id: User ID for user-scoped memory
            scope: Memory scope ("shared", "user", "session")
            source: Memory source ("memory" or "session")
            path: File path (auto-generated if not provided). A generated
                path is written to disk so sync() keeps its rows; an explicit
                one belongs to the caller and its file is left untouched.
            metadata: Additional metadata
        """
        if not content.strip():
            return

        generated = not path
        if generated:
            content_hash = hashlib.md5(content.encode('utf-8')).hexdigest()[:8]
            if user_id and scope == "user":
                path = f"memory/users/{user_id}/memory_{content_hash}.md"
            else:
                path = f"memory/shared/memory_{content_hash}.md"

        target: Optional[Path] = None
        workspace_dir = self._get_workspace_dir()
        if workspace_dir is not None:
            workspace_real = _real(workspace_dir)
            candidate = _real(workspace_real / path)
            try:
                rel = candidate.relative_to(workspace_real)
            except ValueError:
                raise ValueError(f"Memory path escapes workspace: {path}") from None
            if candidate == workspace_real or candidate.is_dir():
                raise ValueError(f"Memory path must point to a file inside workspace: {path}")
            path = rel.as_posix()
            if generated:
                target = candidate

        # Chunk content
        chunks = self.chunker.chunk_text(content)

        embeddings = self._embed_chunks([chunk.text for chunk in chunks])

        # Persist the backing file so sync() keeps the indexed rows.
        if target is not None:
            disk_content: Optional[str] = None
            if target.exists():
                try:
                    disk_content = target.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    disk_content = None
            if disk_content != content:
                target.parent.mkdir(parents=True, exist_ok=True)
                write_text_atomic(target, content, encoding="utf-8")
                disk_content = target.read_text(encoding="utf-8")
            stat = target.stat()
            file_hash = MemoryStorage.compute_hash(disk_content)
            mtime = int(stat.st_mtime)
            size = stat.st_size
        else:
            file_hash = MemoryStorage.compute_hash(content)
            mtime = int(time.time())
            size = len(content.encode("utf-8"))

        # Create memory chunks
        memory_chunks = []
        for chunk, embedding in zip(chunks, embeddings):
            chunk_id = self._generate_chunk_id(path, chunk.start_line, chunk.end_line, chunk.part)
            chunk_hash = MemoryStorage.compute_hash(chunk.text)

            memory_chunks.append(MemoryChunk(
                id=chunk_id,
                user_id=user_id,
                scope=scope,
                source=source,
                path=path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                text=chunk.text,
                embedding=embedding,
                hash=chunk_hash,
                metadata=metadata
            ))

        self.storage.delete_by_path(path)
        self.storage.save_chunks_batch(memory_chunks)
        self.storage.update_file_metadata(
            path=path,
            source=source,
            file_hash=file_hash,
            mtime=mtime,
            size=size,
        )
    
    def _embed_pending(self, texts: List[str]) -> Optional[List[List[float]]]:
        """Resume a rate-limited sync by input, since file and chunk order can change."""
        provider = self.embedding_provider
        if not isinstance(provider, (OpenAIEmbeddingProvider, DoubaoEmbeddingProvider)):
            return provider.embed_batch(texts)

        scope = self._embedding_scope(provider)
        saved = self.storage.pending_embeddings(scope, time.time())
        if saved is None:
            return None

        # Keep normal pagination in the provider. Hash inputs and stage vectors
        # only when a sync has actually been interrupted.
        def key(text):
            return MemoryStorage.compute_hash(scope + text)

        keys = []
        missing = texts
        if saved:
            keys = [key(text) for text in texts]
            missing = [t for t, k in zip(texts, keys) if k not in saved]
        try:
            vectors = provider.embed_batch(missing)
        except EmbeddingRateLimitError as exc:
            from common.log import logger
            completed = {k: saved[k] for k in keys if k in saved}
            for text, vector in zip(missing, exc.completed):
                if vector and _fits_float32(vector):
                    completed[key(text)] = vector
            if len({len(vector) for vector in completed.values()}) > 1:
                completed.clear()
            self.storage.defer_embeddings(scope, time.time() + exc.retry_after, completed)
            logger.warning(
                "[MemoryManager] Rate limited at batch %d, %d chunks pending, retry in %.1fs",
                len(exc.completed) // provider.max_batch_size + 1,
                len(missing) - len(exc.completed), exc.retry_after,
            )
            return None
        if not saved:
            return vectors
        fresh = iter(vectors)
        return [saved[k] if k in saved else next(fresh) for k in keys]

    async def sync(self, force: bool = False):
        self.sync_files(force=force)

    def sync_files(self, force: bool = False) -> Optional[int]:
        """
        Synchronize memory from files.

        Two-pass design to amortize embedding HTTP cost:
          1. Walk all files, chunk those whose hash changed, collect pending
             chunks across files. No embedding calls yet.
          2. Embed the union of pending chunks in vendor-sized batches, then
             persist per-file. Incremental syncs can resume after a 429.

        When `memory.index_interval_seconds` configures pacing for the active
        embedding provider and this is not an explicit rebuild, the scan is
        handed to the per-workspace background indexer instead: it embeds one
        paced batch at a time and publishes each file as soon as its vectors
        are ready, so foreground searches keep using the existing index.

        For workspaces with many small files (101 files / ~1 chunk each), this
        cuts ~100 HTTP calls down to ~ceil(total_chunks / vendor_cap).

        Args:
            force: Rebuild every file and return the number of replaced chunks.
        """
        if not force and self.pacing_enabled():
            from agent.memory import indexing
            indexing.trigger_background_indexing(self)
            return None

        pending, files_before, version, scan_errors, knowledge_change = self._prepare_sync(force)

        if not pending and not force:
            self._finish_sync(version, scan_errors, knowledge_change)
            return

        # Pass 2: single batched embed across all pending chunks.
        # CRITICAL: never touch the index until we hold valid embeddings.
        # If embed_batch fails, leave the existing index intact (chunks +
        # file_hash) so the next sync will retry the same files. Writing
        # NULL embeddings + updating file_hash here would mark the file as
        # "successfully synced" and silently strand it without vectors.
        all_texts: List[str] = []
        for entry in pending:
            all_texts.extend(entry["texts"])

        try:
            # A rate-limited incremental sync is staged and resumed later.
            all_embeddings = self._embed_chunks(all_texts, resume=not force)
        except Exception as e:
            if force:
                raise
            from common.log import logger
            logger.error(
                f"[MemoryManager] Batch embedding failed for {len(all_texts)} "
                f"chunks across {len(pending)} files: {e}. "
                f"Index left untouched; will retry on next sync."
            )
            # Keep the changed files pending, even for a manually triggered sync.
            self.mark_dirty()
            return
        if all_embeddings is None:
            self.mark_dirty()
            return

        # Pass 3: inline persist — same self-contained reasoning as Pass 1.
        resuming = not force and self.storage.get_meta("embedding_retry") is not None
        replacement_chunks = []
        replacement_files = []
        cursor = 0
        for entry in pending:
            n = len(entry["texts"])
            entry_embeddings = all_embeddings[cursor:cursor + n]
            cursor += n

            rel_path = entry["rel_path"]
            memory_chunks = []
            for chunk, embedding in zip(entry["chunks"], entry_embeddings):
                chunk_id = self._generate_chunk_id(rel_path, chunk.start_line, chunk.end_line, chunk.part)
                chunk_hash = MemoryStorage.compute_hash(chunk.text)
                memory_chunks.append(MemoryChunk(
                    id=chunk_id,
                    user_id=entry["user_id"],
                    scope=entry["scope"],
                    source=entry["source"],
                    path=rel_path,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    text=chunk.text,
                    embedding=embedding,
                    hash=chunk_hash,
                    metadata=None,
                ))
            if resuming:
                # The last batch may have been in flight while the file changed.
                try:
                    current = entry["file_path"].read_text(encoding="utf-8")
                except OSError:
                    self.mark_dirty()
                    return
                if MemoryStorage.compute_hash(current) != entry["file_hash"]:
                    self.mark_dirty()
                    return
            stat = entry["file_path"].stat()
            replacement_chunks.extend(memory_chunks)
            replacement_files.append(
                (rel_path, entry["source"], entry["file_hash"], int(stat.st_mtime), stat.st_size)
            )

        if force:
            removed = self.storage.replace_index(
                replacement_chunks, replacement_files, TextChunker.CHUNKER_VERSION
            )
            self._finish_sync(version, scan_errors, knowledge_change)
            return removed

        self.storage.replace_files(replacement_chunks, replacement_files)

        # Stamp the chunker version only when we rebuilt from an empty index,
        # i.e. every chunk in it was produced by the current algorithm. An
        # index that already had files may still contain chunks from an older
        # chunker (file hashes do not change when only the chunker does), so it
        # stays unstamped and /memory status will suggest a rebuild.
        if files_before == 0:
            try:
                self.storage.set_meta(
                    "chunker_version", str(TextChunker.CHUNKER_VERSION)
                )
            except Exception:
                pass

        self._finish_sync(version, scan_errors, knowledge_change)

    def _finish_sync(self, version: int, scan_errors: List[OSError],
                     knowledge_change: Optional[Tuple[str, int]] = None,
                     paced: bool = False):
        """Acknowledge the changes this scan could have seen and clear checkpoints.

        A paced sync drops its staged vectors once the backlog drains but keeps
        the reserved deadline for the next request, so a later edit still waits
        out the configured interval before its first request.
        """
        # Unvisited files may still need their staged vectors on the next sync.
        if not scan_errors:
            self.storage.clear_pending_embeddings(keep_deadline=paced)
        with self._dirty_lock:
            self._dirty = bool(scan_errors) or version != self._change_version
            if knowledge_change is not None and not scan_errors:
                key, knowledge_version = knowledge_change
                self._seen_knowledge_versions[key] = knowledge_version

    def _prepare_sync(self, force: bool = False):
        """Pass 1: scan the workspace and chunk every changed file.

        Returns (pending, files_before, version, scan_errors, knowledge_change)
        without embedding anything. Shared by the inline sync and the paced
        background indexer.
        """
        # A tool may save another note while the background sync waits for embeddings.
        # Only acknowledge changes we could have seen when this scan started.
        with self._dirty_lock:
            version = self._change_version

        memory_dir = self.config.get_memory_dir()
        workspace_dir = self.config.get_workspace()
        knowledge_change = self._snapshot_knowledge_change()

        # Was the index empty before this sync? Only then can we be sure every
        # chunk came from the CURRENT chunking algorithm (a fresh index, or one
        # cleared by rebuild-index), which is what lets us stamp
        # chunker_version. A non-empty index may still hold chunks from an
        # older algorithm, so it must not be stamped.
        try:
            files_before = int(self.storage.get_stats().get("files", 0) or 0)
        except Exception:
            files_before = -1  # unknown -> do not stamp

        files_to_scan: List[tuple] = []  # (file_path, source, scope, user_id)
        scan_errors: List[OSError] = []

        memory_file = Path(workspace_dir) / "MEMORY.md"
        if memory_file.exists():
            files_to_scan.append((memory_file, "memory", "shared", None))

        if memory_dir.exists():
            for file_path in _memory_markdown_files(memory_dir, onerror=scan_errors.append):
                rel_parts = file_path.relative_to(workspace_dir).parts
                if "daily" in rel_parts:
                    if "users" in rel_parts or len(rel_parts) > 3:
                        user_idx = rel_parts.index("daily") + 1
                        user_id = rel_parts[user_idx] if user_idx < len(rel_parts) else None
                        scope = "user"
                    else:
                        user_id = None
                        scope = "shared"
                elif "users" in rel_parts:
                    user_idx = rel_parts.index("users") + 1
                    user_id = rel_parts[user_idx] if user_idx < len(rel_parts) else None
                    scope = "user"
                else:
                    user_id = None
                    scope = "shared"
                files_to_scan.append((file_path, "memory", scope, user_id))

        from common import state_dir
        from config import conf
        knowledge_dir: Optional[Path] = None
        if conf().get("knowledge", True):
            # Resolve through state_dir so an Agent without its own knowledge/
            # scans the shared base rather than an empty (or missing) local one.
            knowledge_dir = Path(state_dir.knowledge_dir(base=workspace_dir))
            if knowledge_dir.exists():
                for root, _, names in os.walk(knowledge_dir, onerror=scan_errors.append):
                    directory = Path(root)
                    for name in names:
                        if not name.lower().endswith(".md"):
                            continue
                        # The root index and log only restate pages indexed on their own.
                        if directory == knowledge_dir and name in ("index.md", "log.md"):
                            continue
                        files_to_scan.append((directory / name, "knowledge", "shared", None))

        if force and scan_errors:
            # A rebuild replaces the entire index, including any unvisited subtrees.
            raise scan_errors[0]

        # Pass 1: inline chunking + change detection. Inlined (instead of
        # calling self._prepare_file_for_sync) so this method does not depend
        # on any sibling helpers — keeps it robust against partial reloads
        # where the class object is older than the method's source.
        pending: List[Dict[str, Any]] = []
        workspace_dir_path = self.config.get_workspace()
        from common.log import logger

        # Roots a scanned file may legitimately sit under, most specific first,
        # each paired with the prefix its files are keyed under. Resolved once
        # rather than per file: shared_root() goes through the Agent registry.
        # knowledge_dir comes first so a knowledge file keys the same whether it
        # is this Agent's own copy or the shared one it fell back to.
        index_roots: List[Tuple[Path, str]] = []
        if knowledge_dir is not None:
            index_roots.append((knowledge_dir, "knowledge"))
        index_roots.append((Path(workspace_dir_path), ""))
        try:
            index_roots.append((state_dir.shared_root(), ""))
        except Exception:
            # No resolvable shared root (registry not ready). The workspace
            # still covers every file that is not a shared fallback.
            pass

        # A failed directory listing tells us nothing about deletions under it.
        # Use the same keys as the scanned files, including shared knowledge.
        protected = []
        for error in scan_errors:
            logger.warning(f"[MemoryManager] Cannot scan directory: {error}")
            key = _index_rel_path(Path(error.filename), index_roots) if error.filename else None
            # If the failing directory is unknown, defer all removals for this scan.
            protected.append(key + "/" if key else "")
        protected_prefixes = tuple(protected)

        scanned: Dict[str, set] = {}

        for file_path, source, scope, user_id in files_to_scan:
            rel_path = _index_rel_path(file_path, index_roots)
            if rel_path is None:
                # Defensive: every scan target above resolves under one of the
                # roots. Skip just this file so one oddity cannot cost the Agent
                # its whole memory, and say so rather than dropping it silently.
                logger.warning(
                    f"[MemoryManager] Skipping {file_path}: it sits under none of "
                    f"this Agent's roots, so it has no stable index key"
                )
                continue
            # Recorded before the read, so a file that is present but unreadable
            # still counts as scanned and keeps the rows it already has.
            scanned.setdefault(source, set()).add(rel_path)
            try:
                content = file_path.read_text(encoding='utf-8')
            except Exception as e:
                if force:
                    raise
                # Was silent, which made a half-indexed workspace look healthy.
                logger.warning(f"[MemoryManager] Skipping {file_path}: cannot read it ({e})")
                continue
            file_hash = MemoryStorage.compute_hash(content)
            previous_hash = None if force else self.storage.get_file_hash(rel_path)
            if previous_hash == file_hash:
                continue
            # Markdown files (memory + knowledge) get structure-aware chunking;
            # anything else (rare) falls back to the plain char splitter.
            if file_path.suffix.lower() == '.md':
                chunks = self.chunker.chunk_markdown(content)
            else:
                chunks = self.chunker.chunk_text(content)
            if not chunks and previous_hash is None:
                continue
            pending.append({
                "file_path": file_path,
                "rel_path": rel_path,
                "source": source,
                "scope": scope,
                "user_id": user_id,
                "file_hash": file_hash,
                "chunks": chunks,
                "texts": [c.text for c in chunks],
            })

        # Reconcile before the early return below: an index full of stale rows
        # is exactly the case where nothing changed and `pending` is empty.
        #
        # sync() only ever added and overwrote. Anything that left a scanned
        # root — a page the user deleted, or every shared page at once when an
        # Agent is switched to its own knowledge/ — stayed in the index and kept
        # being returned by memory_search long after no tool could open it.
        #
        # Only a source whose root resolved and exists is reconciled. An empty
        # scan set then means the files are genuinely gone, rather than that the
        # root was momentarily unresolvable, which must not cost a whole index.
        reconcilable = []
        if not force and memory_dir.exists():
            reconcilable.append("memory")
        if not force and knowledge_dir is not None and knowledge_dir.exists():
            reconcilable.append("knowledge")
        for source in reconcilable:
            try:
                stale = set(self.storage.list_paths(source)) - scanned.get(source, set())
            except Exception as e:
                logger.warning(f"[MemoryManager] Cannot reconcile {source} index: {e}")
                continue
            dropped = 0
            for stale_path in stale:
                if stale_path.startswith(protected_prefixes):
                    continue
                try:
                    self.storage.delete_by_path(stale_path)
                    dropped += 1
                except Exception as e:
                    logger.warning(f"[MemoryManager] Cannot drop stale entry {stale_path}: {e}")
            if dropped:
                logger.info(
                    f"[MemoryManager] Dropped {dropped} stale {source} "
                    f"entries that are no longer on disk"
                )

        return pending, files_before, version, scan_errors, knowledge_change

    def _pacing_interval(self) -> Optional[float]:
        """Configured seconds between background embedding requests, or None."""
        mapping = getattr(self.config, "index_interval_seconds", None) or {}
        value = provider_setting(mapping, self.embedding_provider, self.config)
        try:
            interval = float(value)
        except (TypeError, ValueError):
            return None
        return interval if interval > 0 else None

    def pacing_enabled(self) -> bool:
        """Whether non-forced syncs run on the paced background worker."""
        return self._pacing_interval() is not None

    def _pacing_batch_limit(self, provider) -> int:
        """Texts per background request: configured cap, never above the provider's."""
        cap = int(getattr(provider, "max_batch_size", 1) or 1)
        configured = provider_setting(
            getattr(self.config, "index_batch_size", None) or {}, provider, self.config
        )
        try:
            limit = int(configured)
        except (TypeError, ValueError):
            limit = 0
        if limit > 0:
            cap = min(cap, limit)
        return max(1, cap)

    def _embedding_scope(self, provider=None) -> str:
        """Checkpoint scope: provider endpoint, model, dimensions and request shape.

        Byte-identical to the scope the inline resume path always used, so
        checkpoints written by the inline path and the paced worker are
        interchangeable.
        """
        provider = provider or self.embedding_provider
        scope_parts = [
            self.config.embedding_provider, provider.api_base, provider.model, provider.dimensions,
            provider.extra_headers,
        ]
        if isinstance(provider, OpenAIEmbeddingProvider):
            # Preserve the scope of existing OpenAI-compatible checkpoints.
            scope_parts.extend([
                provider.supports_dim_param, provider.needs_client_truncate, provider.needs_client_normalize,
            ])
        return MemoryStorage.compute_hash(json.dumps(scope_parts, sort_keys=True))

    @staticmethod
    def _validate_embeddings(vectors, texts) -> List[List[float]]:
        if len(vectors) != len(texts) or any(v is None or len(v) == 0 for v in vectors):
            raise ValueError("Expected one nonempty embedding per chunk")
        if any(len(v) != len(vectors[0]) or not _fits_float32(v) for v in vectors):
            raise ValueError("Invalid or inconsistent embeddings")
        return vectors

    @staticmethod
    def _merge_paced_vectors(saved, keys, vectors):
        """Merge a validated batch into the checkpoint.

        Returns (merged, reset). reset is True when a stale vector of another
        width had to be dropped, so the caller replaces the stored rows too.
        """
        merged = dict(saved)
        for key, vector in zip(keys, vectors):
            merged[key] = vector
        if len({len(vector) for vector in merged.values()}) > 1:
            return {key: vector for key, vector in zip(keys, vectors)}, True
        return merged, False

    @staticmethod
    def _embed_paced_batch(provider, texts):
        """Embed one paced batch without inline retry sleeps when supported."""
        try:
            return provider.embed_batch(texts, allow_retry=False)
        except TypeError as exc:
            # A provider subclass overriding embed_batch with the original
            # signature still works; it just cannot disable inline retries.
            if "allow_retry" not in str(exc):
                raise
            return provider.embed_batch(texts)

    def _paced_index_step(self):
        """One step of paced background indexing.

        Returns (more_work, next_at). The worker waits until next_at before
        calling again; more_work=False ends the worker loop.
        """
        from common.log import logger
        from agent.memory import indexing

        interval = self._pacing_interval()
        provider = self.embedding_provider
        if interval is None or provider is None:
            return False, 0.0

        pending, files_before, version, scan_errors, knowledge_change = self._prepare_sync(force=False)
        if not pending:
            self._finish_sync(version, scan_errors, knowledge_change, paced=True)
            indexing.update_status(self, pending_chunks=0, pending_files=0, next_at=0.0)
            return False, 0.0

        scope = self._embedding_scope(provider)
        saved, retry_at = self.storage.embedding_checkpoint(scope)

        def key(text: str) -> str:
            return MemoryStorage.compute_hash(scope + text)

        keys_by_entry = {id(entry): [key(text) for text in entry["texts"]] for entry in pending}
        missing = [
            (text, k)
            for entry in pending
            for text, k in zip(entry["texts"], keys_by_entry[id(entry)])
            if k not in saved
        ]

        if missing and time.time() >= retry_at:
            batch = missing[:self._pacing_batch_limit(provider)]
            batch_texts = [text for text, _ in batch]
            batch_keys = [k for _, k in batch]
            next_at = time.time() + interval
            # Reserve the next request start BEFORE sending. A restart while
            # this request is in flight must not allow an early retry.
            self.storage.set_embedding_deadline(scope, next_at)
            try:
                vectors = self._embed_paced_batch(provider, batch_texts)
            except EmbeddingRateLimitError as exc:
                failures = indexing.note_failure(self)
                if getattr(exc, "has_provider_delay", False):
                    delay = max(interval, exc.retry_after)
                else:
                    # No provider delay: bounded exponential backoff + jitter.
                    delay = max(interval, min(300.0, 2.0 ** min(failures, 8))) + random.uniform(0, 0.5)
                deadline = time.time() + delay
                completed = list(exc.completed)[:len(batch_keys)]
                if completed:
                    try:
                        completed = self._validate_embeddings(completed, batch_texts[:len(completed)])
                    except ValueError:
                        completed = []
                if completed:
                    saved, reset = self._merge_paced_vectors(
                        saved, batch_keys[:len(completed)], completed)
                    self.storage.save_pending_embeddings(
                        scope, deadline, dict(zip(batch_keys[:len(completed)], completed)),
                        replace=reset,
                    )
                else:
                    self.storage.save_pending_embeddings(scope, deadline, {})
                retry_at = deadline
                logger.warning(
                    "[MemoryManager] Background indexing rate limited at batch %d, "
                    "%d chunks pending, retry in %.1fs",
                    len(batch), max(0, len(missing) - len(completed)), delay,
                )
                indexing.update_status(
                    self, pending_chunks=max(0, len(missing) - len(completed)),
                    pending_files=len(pending), next_at=deadline, last_error="rate limited",
                )
            except Exception as e:
                logger.error(
                    f"[MemoryManager] Background embedding failed for {len(batch)} "
                    f"chunks ({len(missing)} pending): {e}. "
                    f"Index left untouched; will retry on next sync."
                )
                self.mark_dirty()
                return False, 0.0
            else:
                try:
                    vectors = self._validate_embeddings(vectors, batch_texts)
                except ValueError as e:
                    # A bad response must not poison every later retry.
                    self.storage.clear_pending_embeddings()
                    self.mark_dirty()
                    logger.error(
                        f"[MemoryManager] Background embedding returned invalid vectors "
                        f"for {len(batch)} chunks: {e}. Checkpoint cleared; will retry on next sync."
                    )
                    return False, 0.0
                saved, reset = self._merge_paced_vectors(saved, batch_keys, vectors)
                self.storage.save_pending_embeddings(
                    scope, next_at, dict(zip(batch_keys, vectors)), replace=reset
                )
                retry_at = next_at
                indexing.note_success(self)
                logger.info(
                    "[MemoryManager] Background indexing embedded %d chunks (%d pending)",
                    len(batch), max(0, len(missing) - len(batch)),
                )
                indexing.update_status(
                    self, pending_chunks=max(0, len(missing) - len(batch)),
                    pending_files=len(pending), next_at=next_at,
                )
        elif missing:
            indexing.update_status(
                self, pending_chunks=len(missing), pending_files=len(pending), next_at=retry_at,
            )

        # Publish every file whose vectors are all available, even while the
        # next batch still has to wait. A file edited during the wait is left
        # for the next scan (reusing only matching inputs) so stale content is
        # never published.
        replacement_chunks: List[MemoryChunk] = []
        replacement_files = []
        remaining = []
        for entry in pending:
            entry_keys = keys_by_entry[id(entry)]
            if not all(k in saved for k in entry_keys):
                remaining.append(entry)
                continue
            try:
                current = entry["file_path"].read_text(encoding="utf-8")
            except OSError:
                self.mark_dirty()
                remaining.append(entry)
                continue
            if MemoryStorage.compute_hash(current) != entry["file_hash"]:
                self.mark_dirty()
                remaining.append(entry)
                continue
            rel_path = entry["rel_path"]
            for chunk, chunk_key in zip(entry["chunks"], entry_keys):
                replacement_chunks.append(MemoryChunk(
                    id=self._generate_chunk_id(rel_path, chunk.start_line, chunk.end_line, chunk.part),
                    user_id=entry["user_id"],
                    scope=entry["scope"],
                    source=entry["source"],
                    path=rel_path,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    text=chunk.text,
                    embedding=saved[chunk_key],
                    hash=MemoryStorage.compute_hash(chunk.text),
                    metadata=None,
                ))
            stat = entry["file_path"].stat()
            replacement_files.append(
                (rel_path, entry["source"], entry["file_hash"], int(stat.st_mtime), stat.st_size)
            )

        if replacement_chunks or replacement_files:
            self.storage.replace_files(replacement_chunks, replacement_files)
            # Stamp the chunker version only when this sync built a fresh index
            # (same condition as the inline path).
            if files_before == 0:
                try:
                    self.storage.set_meta(
                        "chunker_version", str(TextChunker.CHUNKER_VERSION)
                    )
                except Exception:
                    pass

        if not remaining:
            self._finish_sync(version, scan_errors, knowledge_change, paced=True)
            indexing.update_status(self, pending_chunks=0, pending_files=0, next_at=0.0)
            return False, 0.0

        # Work remains. Keep the manager dirty so a later search retries if the
        # worker stops, and sleep until the next allowed request time.
        with self._dirty_lock:
            self._dirty = True
        staged = sum(
            1 for entry in remaining for k in keys_by_entry[id(entry)] if k not in saved
        )
        next_wake = retry_at if retry_at > time.time() else 0.0
        indexing.update_status(
            self, pending_chunks=staged, pending_files=len(remaining), next_at=next_wake,
        )
        return True, next_wake

    def background_status(self) -> Optional[Dict[str, Any]]:
        """Progress of paced background indexing, or None when pacing is off."""
        interval = self._pacing_interval()
        if interval is None:
            return None
        from agent.memory import indexing
        status = indexing.indexer_status(self)
        status["interval_seconds"] = interval
        try:
            status["staged_vectors"] = self.storage.pending_embedding_count()
        except Exception:
            status["staged_vectors"] = 0
        if self.embedding_provider is not None:
            try:
                _, retry_at = self.storage.embedding_checkpoint(self._embedding_scope())
                status["deadline"] = retry_at
            except Exception:
                pass
        return status

    def flush_memory(
        self,
        messages: list,
        user_id: Optional[str] = None,
        reason: str = "threshold",
        max_messages: int = 10,
        context_summary_callback=None,
    ) -> bool:
        """
        Flush conversation summary to daily memory file.

        Args:
            messages: Conversation message list
            user_id: Optional user ID
            reason: "threshold" | "overflow" | "daily_summary"
            max_messages: Max recent messages to include (0 = all)
            context_summary_callback: Optional callback(str) invoked with the
                daily summary text for in-context injection

        Returns:
            True if flush was dispatched
        """
        success = self.flush_manager.flush_from_messages(
            messages=messages,
            user_id=user_id,
            reason=reason,
            max_messages=max_messages,
            context_summary_callback=context_summary_callback,
        )
        if success:
            self.mark_dirty()
        return success
    
    def get_status(self) -> Dict[str, Any]:
        """Get memory status"""
        stats = self.storage.get_stats()
        return {
            'chunks': stats['chunks'],
            'files': stats['files'],
            'workspace': str(self.config.get_workspace()),
            'dirty': self._dirty,
            'embedding_enabled': self.embedding_provider is not None,
            'embedding_provider': self.config.embedding_provider if self.embedding_provider else 'disabled',
            'embedding_model': self.config.embedding_model if self.embedding_provider else 'N/A',
            'search_mode': 'hybrid (vector + keyword)' if self.embedding_provider else 'keyword only (FTS5)',
            'rerank_enabled': self.reranker is not None,
        }
    
    def _resolved_knowledge_dir(self) -> Optional[Path]:
        from config import conf

        if not conf().get("knowledge", True):
            return None
        from common import state_dir

        try:
            return Path(state_dir.knowledge_dir(base=self.config.get_workspace()))
        except Exception:
            return None

    def _snapshot_knowledge_change(self) -> Optional[Tuple[str, int]]:
        knowledge_dir = self._resolved_knowledge_dir()
        if knowledge_dir is None:
            return None
        return _knowledge_key(knowledge_dir), knowledge_change_version(knowledge_dir)

    def _knowledge_needs_sync(self) -> bool:
        snapshot = self._snapshot_knowledge_change()
        if snapshot is None:
            return False
        key, current_version = snapshot
        with self._dirty_lock:
            seen = self._seen_knowledge_versions.get(key, 0)
        return current_version != seen

    def mark_dirty(self):
        """Mark memory as dirty (needs sync)"""
        with self._dirty_lock:
            self._change_version += 1
            self._dirty = True
    
    def close(self):
        """Close memory manager and release resources"""
        self.storage.close()
    
    # Helper methods
    
    def _generate_chunk_id(self, path: str, start_line: int, end_line: int,
                           part: int = 0) -> str:
        """Generate unique chunk ID; `part` separates the pieces of one split line."""
        content = f"{path}:{start_line}:{end_line}"
        if part:
            content += f":{part}"
        return hashlib.md5(content.encode('utf-8')).hexdigest()
    
    @staticmethod
    def _filter_date_range(
        results: List[SearchResult],
        date_from: Optional[date],
        date_to: Optional[date],
    ) -> List[SearchResult]:
        """Drop diary hits outside the range; undated hits always pass."""
        kept = []
        for r in results:
            day = _diary_date(str(r.path))
            if day is not None and (
                (date_from is not None and day < date_from)
                or (date_to is not None and day > date_to)
            ):
                continue
            kept.append(r)
        return kept

    @staticmethod
    def _compute_temporal_decay(path: str, half_life_days: float = 30.0) -> float:
        """
        Compute temporal decay multiplier for dated memory files.
        
        Exponential decay based on file date.
        MEMORY.md and non-dated files are "evergreen" (no decay, multiplier=1.0).
        Daily files like memory/2025-03-01.md decay based on age.
        
        Formula: multiplier = floor + (1 - floor) * exp(-ln2/half_life * age_in_days)

        The floor keeps recency a tie-breaker rather than a filter: without it
        a daily file a few months old falls below min_score whatever its
        relevance, and old events become unreachable.
        """
        import math
        
        # Normalize legacy backslash paths so the anchor below also matches
        # paths produced on Windows checkouts.
        normalized = path.replace("\\", "/")

        # Decay applies only to daily diary files: memory/YYYY-MM-DD.md, the
        # per-user memory/users/<id>/YYYY-MM-DD.md and memory/dreams/YYYY-MM-DD.md.
        # Dated knowledge pages (knowledge/analysis/foo-2026-09-02.md) are
        # event time anchors rather than perishable content, so they stay
        # evergreen and are never decayed.
        match = _DIARY_DATE_RE.match(normalized)
        if not match:
            return 1.0  # evergreen: MEMORY.md, knowledge pages, handoffs...
        
        try:
            file_date = date(
                int(match.group(1)), int(match.group(2)), int(match.group(3))
            )
            age_days = (now_in_timezone().date() - file_date).days
            if age_days <= 0:
                return 1.0
            
            decay_lambda = math.log(2) / half_life_days
            floor = _TEMPORAL_DECAY_FLOOR
            return floor + (1.0 - floor) * math.exp(-decay_lambda * age_days)
        except (ValueError, OverflowError):
            return 1.0
    
    @staticmethod
    def _normalize_weights(vector_weight: float, keyword_weight: float) -> tuple:
        """Clamp fusion weights into a valid (non-negative, finite) pair.

        The fused score is rescaled by the weight sum, so only the *ratio*
        between the two weights matters. Negative and non-finite weights (NaN,
        +/-inf) are clamped to 0, and an all-zero pair falls back to equal
        weighting, so a misconfigured value can never produce a negative or
        meaningless combined score.
        """
        import math

        try:
            v = float(vector_weight)
            k = float(keyword_weight)
        except (TypeError, ValueError):
            return 0.5, 0.5
        v = v if (math.isfinite(v) and v > 0) else 0.0
        k = k if (math.isfinite(k) and k > 0) else 0.0
        if v == 0.0 and k == 0.0:
            return 0.5, 0.5
        return v, k

    @staticmethod
    def _fusion_key(result: "SearchResult") -> tuple:
        """Per-chunk identity for fusion and hit bookkeeping.

        Hard-split pieces of one long line share (path, start_line,
        end_line); keying on the triple collapsed them into one fusion
        entry, let the worst piece's rank overwrite the best one's, and
        credited sibling pieces for hits they never matched. The chunk id
        separates them; results without one (hand-built doubles) keep the
        legacy triple key.
        """
        # Always a 4-tuple so storage-side bookkeeping can unpack uniformly;
        # a missing id leaves the first slot None and the positional triple
        # still distinguishes the result.
        return (
            getattr(result, "chunk_id", None),
            result.path,
            result.start_line,
            result.end_line,
        )

    @staticmethod
    def _rrf_scores(results: List[SearchResult], weight: float) -> Dict[tuple, float]:
        """Weighted reciprocal-rank contribution of one channel's sorted results.

        ``search_vector`` and ``search_keyword`` both return their results in
        descending relevance order, so the position index is the rank. Only the
        rank is used, so raw cosine similarity and the BM25-derived keyword
        score, which live on incommensurable scales, never have to be compared.
        A chunk keeps its best rank if a channel returns it more than once.
        """
        scores: Dict[tuple, float] = {}
        for rank, r in enumerate(results):
            key = MemoryManager._fusion_key(r)
            if key not in scores:
                scores[key] = weight / (_RRF_K + rank + 1)
        return scores

    def _merge_results(
        self,
        vector_results: List[SearchResult],
        keyword_results: List[SearchResult],
        vector_weight: float,
        keyword_weight: float
    ) -> List[SearchResult]:
        """Merge vector and keyword search results with temporal decay.

        Weighted reciprocal-rank fusion: each channel adds weight / (k + rank)
        and the sum is scaled so a chunk ranked first by every channel that
        returned results scores 1.0 (keyword-only mode included). A chunk both
        channels agree on outranks one that only a single channel ranks highly.
        """
        vector_weight, keyword_weight = self._normalize_weights(vector_weight, keyword_weight)
        vector_rrf = self._rrf_scores(vector_results, vector_weight)
        keyword_rrf = self._rrf_scores(keyword_results, keyword_weight)
        best = (
            (vector_weight if vector_rrf else 0.0)
            + (keyword_weight if keyword_rrf else 0.0)
        ) / (_RRF_K + 1)
        if best <= 0:
            return []

        # Keep the first (vector-first) result per chunk for reconstruction;
        # either channel carries the same snippet/source/path metadata.
        result_map: Dict[tuple, SearchResult] = {}
        for result in vector_results + keyword_results:
            result_map.setdefault(MemoryManager._fusion_key(result), result)

        merged_results = []
        for key, result in result_map.items():
            combined_score = (vector_rrf.get(key, 0.0) + keyword_rrf.get(key, 0.0)) / best

            # Apply temporal decay for dated memory files
            combined_score *= self._compute_temporal_decay(result.path)

            merged_results.append(SearchResult(
                path=result.path,
                start_line=result.start_line,
                end_line=result.end_line,
                score=combined_score,
                snippet=result.snippet,
                source=result.source,
                user_id=result.user_id,
                chunk_id=getattr(result, "chunk_id", None),
            ))

        merged_results.sort(key=lambda r: r.score, reverse=True)
        return merged_results

    def _rerank(
        self,
        query: str,
        results: List[SearchResult]
    ) -> List[SearchResult]:
        """Reorder candidates by the reranker's relevance scores.

        Replaces each candidate's fused score with the reranker's score (still
        subject to temporal decay), then re-sorts. Returns ``results``
        unchanged when no reranker is configured, and falls back to them when
        rerank fails, the same way vector search degrades to keyword-only.
        """
        if self.reranker is None or not results:
            return results

        from common.log import logger

        try:
            scores = self.reranker.rerank(query, [r.snippet for r in results])
            if len(scores) != len(results):
                raise ValueError(
                    f"expected {len(results)} scores, got {len(scores)}"
                )
        except Exception as e:
            logger.warning(f"[MemoryManager] Rerank failed, keeping fused order: {e}")
            return results

        reranked = []
        for result, score in zip(results, scores):
            decayed = score * self._compute_temporal_decay(result.path)
            reranked.append(SearchResult(
                path=result.path,
                start_line=result.start_line,
                end_line=result.end_line,
                score=decayed,
                snippet=result.snippet,
                source=result.source,
                user_id=result.user_id,
                chunk_id=getattr(result, "chunk_id", None),
            ))

        reranked.sort(key=lambda r: r.score, reverse=True)
        return reranked

    def _hit_boost_params(self):
        """(weight, cap) of the hit-popularity boost; weight 0 means off."""
        config = getattr(self, "config", None)
        weight = float(getattr(config, "hit_boost_weight", 0.0) or 0.0)
        cap = float(getattr(config, "hit_boost_max", 1.25) or 1.25)
        return weight, cap

    def _hit_boost_enabled(self) -> bool:
        """Opt-in: a retrieval hit is not proof of usefulness, so by default
        both the re-ranking and the per-search hit write-back stay off."""
        weight, cap = self._hit_boost_params()
        return weight > 0 and cap > 1.0

    def _apply_hit_boost(
        self,
        results: List[SearchResult]
    ) -> List[SearchResult]:
        """Nudge chunks that were retrieved often (and recently) up the ranking.

        The multiplier is ``1 + w*log2(1 + hits)`` plus a same-sized recency
        term that decays over a week since ``last_hit_at``, capped at
        ``hit_boost_max``. The log keeps the curve flat at the high end and the
        cap bounds the feedback loop, so repeated queries can only re-order
        near-equal candidates, never crowd out everything else. The boost is
        opt-in: with the default ``hit_boost_weight = 0`` this returns the
        results untouched and ``search()`` skips the hit write-back too.

        Uses getattr lookups so a bare instance (tests call the pure fusion
        helpers without storage/config) degrades to a no-op, and any storage
        failure degrades to the unboosted order like rerank does.
        """
        if not results:
            return results
        storage = getattr(self, "storage", None)
        if storage is None or not hasattr(storage, "get_hit_stats"):
            return results
        if not self._hit_boost_enabled():
            return results

        weight, cap = self._hit_boost_params()

        import math
        import time

        from common.log import logger

        try:
            keys = [MemoryManager._fusion_key(r) for r in results]
            stats = storage.get_hit_stats(keys)
        except Exception as e:
            logger.warning(f"[MemoryManager] Hit stats unavailable, skipping boost: {e}")
            return results

        now = time.time()
        boosted = []
        for result in results:
            hits, last_hit_at = stats.get(
                MemoryManager._fusion_key(result), (0, None)
            )
            factor = 1.0 + weight * math.log2(1.0 + max(0, int(hits or 0)))
            if last_hit_at:
                age_days = max(0.0, (now - float(last_hit_at)) / 86400.0)
                factor += weight * math.exp(-age_days / 7.0)
            boosted.append(SearchResult(
                path=result.path,
                start_line=result.start_line,
                end_line=result.end_line,
                score=result.score * min(factor, cap),
                chunk_id=getattr(result, "chunk_id", None),
                snippet=result.snippet,
                source=result.source,
                user_id=result.user_id
            ))

        boosted.sort(key=lambda r: r.score, reverse=True)
        return boosted
