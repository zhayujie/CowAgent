"""Local diagnostics for the current Agent's shared memory index."""

from copy import copy
from pathlib import Path, PurePosixPath

from agent.memory.milvus_backend import MilvusVectorBackend
from agent.memory.reranker import SentenceTransformerReranker
from agent.memory.vector_backend import SQLiteVectorBackend
from agent.tools.utils.credentials import is_credential_path


def _shared_note(workspace, path):
    from common import state_dir
    from config import conf

    path = path.replace("\\", "/")
    parts = PurePosixPath(path).parts
    if (not path.isprintable() or ":" in path or not path.lower().endswith(".md")
            or any(p.startswith(".") or p.lower() == "users" for p in parts)):
        return False
    root = Path(workspace)
    if path.startswith("knowledge/") and conf().get("knowledge", True):
        root = Path(state_dir.knowledge_dir(base=workspace))
        parts = parts[1:]
    elif path.startswith("memory/"):
        if len(parts) > 3 and "daily" in (p.lower() for p in parts):
            return False
    elif path != "MEMORY.md":
        return False
    # Index keys can outlive a symlink change. Never follow one into a
    # different workspace, a private directory or protected files.
    if root.is_symlink():
        return False
    target = root.resolve().joinpath(*parts)
    return target.resolve() == target and not is_credential_path(str(target))


def _visible(storage, workspace, vectors, keywords):
    """Recheck against SQLite before fusion or sending snippets to a reranker.

    Only count positions within the verified set. Both channels must agree
    with the authoritative shared row before contributing to its score.
    """
    ids = list({r.chunk_id for r in vectors + keywords if r.chunk_id})
    if not ids:
        return [], []
    placeholders = ",".join("?" for _ in ids)
    rows = storage.conn.execute(
        "SELECT id, path, start_line, end_line, source, text FROM chunks "
        f"WHERE scope='shared' AND user_id IS NULL AND id IN ({placeholders})", ids)
    allowed = {row["id"]: row for row in rows}
    paths = {}

    def permitted(r):
        row = allowed.get(r.chunk_id)
        if row is None or r.user_id is not None or row["source"] not in ("memory", "knowledge"):
            return False
        path = row["path"]
        if path not in paths:
            paths[path] = _shared_note(workspace, path)
        return paths[path] and (r.path, r.start_line, r.end_line, r.source, r.snippet) == (
            row["path"], row["start_line"], row["end_line"], row["source"],
            storage._truncate_text(row["text"], storage.snippet_max_chars)
        )

    return [r for r in vectors if permitted(r)], [r for r in keywords if permitted(r)]


class _Trace:
    """One pass. Keys stay internal, including for siblings on the same line."""

    def __init__(self, manager, embedding):
        self.embedding = embedding
        self._rows = {}
        self.workspace = manager.config.get_workspace()
        self.vector = "disabled"
        self.rerank = "disabled" if manager.reranker is None else "skipped"
        self.boost = "skipped" if manager._hit_boost_enabled() else "disabled"
        self.backend = {SQLiteVectorBackend: "SQLite", MilvusVectorBackend: "Milvus"}.get(
            type(manager.storage.vector_backend), "unknown")

    def channels(self, storage, vectors, keywords, limit):
        self.limit = limit
        vectors, keywords = _visible(storage, self.workspace, vectors, keywords)
        if self.vector == "searched" and not vectors:
            self.vector = "empty (reason unknown)"
        for name, results in (("vector", vectors), ("keyword", keywords)):
            for rank, result in enumerate(results, 1):
                self._rows.setdefault(result.chunk_id, {
                    "location": f"{result.path}:{result.start_line}-{result.end_line}",
                }).setdefault(name, rank)
        return vectors, keywords

    def row(self, result):
        return self._rows[result.chunk_id]

    def order(self, stage, results):
        for rank, result in enumerate(results, 1):
            self.row(result)[stage] = (rank, float(result.score))

    def cut(self, kept, reason):
        remaining = {r.chunk_id for r in kept}
        for key, row in self._rows.items():
            if key not in remaining:
                row.setdefault("excluded", reason)

    def report(self):
        rows = sorted(self._rows.values(), key=lambda row: (
            row.get("final", (float("inf"),))[0], row.get("fused", (float("inf"),))[0]))
        return dict(backend=self.backend, vector=self.vector, rerank=self.rerank, boost=self.boost,
                    limit=self.limit, weights=self.weights, rrf_k=self.rrf_k, rows=rows)


async def explain_search(manager, query, *, k=10, min_score=0.1, start=None, end=None):
    """Explain the same date probe and optional retry as memory_search."""
    if not query.strip() or not 1 <= k <= 20 or not 0 <= min_score <= 1:
        raise ValueError("Invalid query, K or minimum score")
    if start and end and start > end:
        start, end = end, start
    # The local reranker memoizes a failed first load across sessions.
    # Isolate that state while retaining the loaded model and its lock.
    if isinstance(manager.reranker, SentenceTransformerReranker):
        manager = copy(manager)
        manager.reranker = copy(manager.reranker)
    passes = []
    embedding = None
    for lower, upper in [(start, end), (None, None)]:
        trace = _Trace(manager, embedding)
        probe = bool(lower or upper)
        top = await manager._search(query, user_id=None, max_results=k, min_score=min_score,
                                    include_shared=True, date_from=lower, date_to=upper,
                                    require_diary_hit=probe, trace=trace)
        embedding = trace.embedding
        passes.append(dict(start=lower, end=upper, **trace.report()))
        if top or not probe:
            break
    return dict(k=k, min_score=min_score, passes=passes)


def _position(row, stage):
    if stage not in row:
        return "unknown"
    rank, score = row[stage]
    return f"#{rank} ({score:.5f})"


def render(report):
    lines = [
        f"Shared index only | K={report['k']} min_score={report['min_score']} | "
        "no sync or hit writes",
        "Channel ranks beyond the retrieved window and missing measurements are unknown.",
    ]
    for i, p in enumerate(report["passes"]):
        if i:
            lines.append("No daily result in top K. Retrying all dates.")
        if p["start"] or p["end"]:
            lines.append(f"Diary window {p['start'] or '*'} to {p['end'] or '*'}")
        lines.append(f"Per-channel limit {p['limit']} | vector {p['backend']} {p['vector']} | "
                     f"RRF k={p['rrf_k']} weights (vector, keyword)={p['weights']} | "
                     f"rerank {p['rerank']} | boost {p['boost']}")
        if not p["rows"]:
            lines.append("No visible candidates. Cause unknown.")
        for n, row in enumerate(p["rows"][:30], 1):
            outcome = row.get("excluded") or "final " + _position(row, "final")
            lines.append(f"Candidate {n} | {row['location']} | {outcome}")
            channels = f"  keyword {row.get('keyword', 'unknown')} vector {row.get('vector', 'unknown')}"
            if "rrf" not in row:
                lines.append(f"{channels} | fused unknown")
                continue
            lines.append(f"{channels} | normalized RRF (keyword {row['keyword_part']:.5f} "
                         f"+ vector {row['vector_part']:.5f}) = {row['rrf']:.5f} "
                         f"x decay {row['decay']:.5f} -> fused {_position(row, 'fused')}")
            if "reranked" in row and (p["rerank"] != "disabled" or p["boost"] != "disabled"):
                model = (f"{row['model_score']:.5f} x {row['rerank_decay']:.5f}"
                         if "model_score" in row else "unknown")
                factor = f"{row['multiplier']:.5f}" if "multiplier" in row else "unknown"
                stages = []
                if p["rerank"] != "disabled":
                    stages.append(f"rerank {model} -> {_position(row, 'reranked')}")
                if p["boost"] != "disabled":
                    stages.append(f"boost x {factor} -> {_position(row, 'boosted')}")
                lines.append("  " + " | ".join(stages))
        if len(p["rows"]) > 30:
            lines.append(f"Showing 30 of {len(p['rows'])} visible candidates (final hits first).")
    return "\n".join(lines)
