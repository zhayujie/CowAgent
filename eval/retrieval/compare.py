"""Compare two CowAgent memory search settings against labeled Markdown, offline."""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import platform
import sqlite3
import sys
import tempfile
from array import array
from contextlib import ExitStack, closing
from pathlib import Path
from statistics import mean
from time import perf_counter


class InvalidInput(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidInput(message)


def unique_keys(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def load_suite(path):
    suite = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    require(isinstance(suite, dict) and set(suite) == {"documents", "cases", "k", "baseline", "candidate"},
            "expected documents, cases, k, baseline and candidate")
    require(type(suite["k"]) is int and 0 < suite["k"] <= sys.maxsize // 2, "invalid k")
    docs = suite["documents"]
    require(isinstance(docs, dict) and docs and all(nonempty(k) and nonempty(v) for k, v in docs.items()),
            "documents must map IDs to nonempty Markdown strings")
    require(isinstance(suite["cases"], list) and suite["cases"], "cases must be a nonempty list")
    seen = set()
    for i, case in enumerate(suite["cases"], 1):
        require(isinstance(case, dict) and set(case) == {"id", "query", "expected"},
                f"case {i}: expected id, query and expected")
        require(nonempty(case["id"]) and case["id"] not in seen and nonempty(case["query"]),
                f"case {i}: supply a unique ID and a nonempty query")
        seen.add(case["id"])
        gold = case["expected"]
        require(isinstance(gold, list) and gold and all(nonempty(d) and d in docs for d in gold)
                and len(gold) == len(set(gold)), f"case {i}: expected must list distinct known document IDs")
    return suite


class FrozenEmbeddings:
    """Read a closed eval_common.CachedEmbedder snapshot. Never fill cache misses."""

    def __init__(self, db):
        self.db = db
        self.dim = None

    def embed_query(self, text):
        key = hashlib.sha1(text.encode("utf-8")).hexdigest()
        row = self.db.execute("SELECT v FROM emb WHERE h = ?", (key,)).fetchone()
        require(row is not None, "missing cached embedding for a chunk or query")
        raw = row[0]
        v = array("f")
        require(isinstance(raw, bytes) and raw and len(raw) % v.itemsize == 0, "invalid embedding bytes")
        v.frombytes(raw)
        self.dim = self.dim or len(v)
        require(len(v) == self.dim and any(v) and all(map(math.isfinite, v)),
                "inconsistent dimension, zero or non-finite embedding")
        return v.tolist()

    def embed_batch(self, texts):
        return [self.embed_query(text) for text in texts]


def settings(options, hybrid):
    from agent.memory.config import MemoryConfig

    allowed = {"chunk_max_tokens", "chunk_overlap_tokens", "min_score"}
    if hybrid:
        allowed.update(("vector_weight", "keyword_weight"))
    require(isinstance(options, dict) and options.keys() <= allowed,
            "unsupported setting (fusion weights require a cache on that side)")
    cfg = MemoryConfig(workspace_root="", **options)
    require(type(cfg.chunk_max_tokens) is int and type(cfg.chunk_overlap_tokens) is int
            and 0 <= cfg.chunk_overlap_tokens < cfg.chunk_max_tokens,
            "chunk_overlap_tokens must be nonnegative and smaller than chunk_max_tokens")
    values = (cfg.min_score, cfg.vector_weight, cfg.keyword_weight)
    require(all(type(n) in (int, float) and math.isfinite(n) and n >= 0 for n in values)
            and cfg.min_score <= 1 and 0 < cfg.vector_weight + cfg.keyword_weight < math.inf,
            "expected min_score in [0,1] and nonnegative weights with a positive finite sum")
    return {key: getattr(cfg, key) for key in sorted(allowed)}


class SearchErrors(logging.Handler):
    """A silent vector fallback would turn a hybrid comparison into a different experiment."""

    failed = False

    def emit(self, record):
        self.failed = True


def build(side, suite, cache, root, stack):
    from agent.memory.config import MemoryConfig
    from agent.memory.manager import MemoryManager

    class MeasuredSearch(MemoryManager):
        def _merge_results(self, vector_results, keyword_results, *args, **kwargs):
            # Keep the actual candidate window. Increasing K for a second search
            # would also change the per-channel limits and possibly the ranks.
            self.vectors = vector_results
            self.keywords = keyword_results
            self.fused = super()._merge_results(vector_results, keyword_results, *args, **kwargs)
            return self.fused

    options = settings(suite[side], cache is not None)
    provider = None
    if cache is not None:
        path = cache.resolve()
        require(path.is_file() and not any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")),
                "use a closed, checkpointed embedding cache")
        db = stack.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)))
        provider = FrozenEmbeddings(db)
        # Query misses otherwise get swallowed by search's keyword fallback.
        for i, case in enumerate(suite["cases"], 1):
            try:
                provider.embed_query(case["query"])
            except InvalidInput as exc:
                raise InvalidInput(f"{side} case {i}: {exc}") from None

    cfg = MemoryConfig(workspace_root=str(root / side), **options)
    manager = stack.enter_context(closing(MeasuredSearch(cfg, embedding_provider=provider)))
    paths = {}
    for i, (doc, text) in enumerate(suite["documents"].items()):
        # Never interpret user IDs as paths, dates, scopes or file names.
        name = f"note-{i}.md"
        (cfg.get_memory_dir() / name).write_text(text, encoding="utf-8")
        paths[f"memory/{name}"] = doc
    try:
        manager.sync_files(force=True)
    except InvalidInput as exc:
        raise InvalidInput(f"{side} index: {exc}") from None
    require(set(manager.storage.list_paths("memory")) == set(paths), f"{side}: incomplete index")
    return manager, paths, dict(options, mode="hybrid" if provider else "keyword",
                                dimensions=provider.dim if provider else None,
                                chunks=manager.storage.get_stats()["chunks"])


async def search(manager, paths, case, k):
    start = perf_counter()
    hits = await manager.search(case["query"], max_results=k)
    elapsed = (perf_counter() - start) * 1000
    ranked = [paths[h.path] for h in hits]
    expected = set(case["expected"])
    found = expected.intersection(ranked)
    first = next((i for i, doc in enumerate(ranked, 1) if doc in expected), None)
    result = dict(top=ranked, hit=int(bool(found)), recall=len(found) / len(expected),
                  reciprocal_rank=1 / first if first else 0, ms=round(elapsed, 4))
    return result, found


def channel_rank(channel, hit):
    return next((i for i, item in enumerate(channel, 1) if item.chunk_id == hit.chunk_id), None)


def loss(manager, paths, doc):
    for rank, hit in enumerate(manager.fused, 1):
        if paths[hit.path] == doc:
            reason = "below_min_score" if hit.score < manager.config.min_score else "outside_top_k"
            return dict(id=doc, reason=reason, fused_rank=rank, score=hit.score,
                        keyword_rank=channel_rank(manager.keywords, hit), vector_rank=channel_rank(manager.vectors, hit))
    return dict(id=doc, reason="absent_from_fused_window")


async def compare(suite, args, root, errors):
    with ExitStack() as stack:
        sides = {side: build(side, suite, cache, root, stack) for side, cache in
                 (("baseline", args.baseline_cache), ("candidate", args.candidate_cache))}
        rows = []
        for i, case in enumerate(suite["cases"]):
            row = {"id": case["id"]}
            found = {}
            for side in (list(reversed(sides)) if i % 2 else sides):
                manager, paths, _ = sides[side]
                row[side], found[side] = await search(manager, paths, case, suite["k"])
                require(not errors.failed, f"{side} case {i+1}: search failed or fell back")
            manager, paths, _ = sides["candidate"]
            row["lost"] = [loss(manager, paths, d) for d in sorted(found["baseline"] - found["candidate"])]
            row["gained"] = sorted(found["candidate"] - found["baseline"])
            rows.append(row)

        summary = {}
        for side, (_, _, options) in sides.items():
            def average(key):
                return mean(r[side][key] for r in rows)

            ms = sorted(r[side]["ms"] for r in rows)
            summary[side] = dict(settings=options, hit_rate=average("hit"), recall=average("recall"),
                                 mrr=average("reciprocal_rank"), p50_ms=ms[math.ceil(.5 * len(ms)) - 1],
                                 p90_ms=ms[math.ceil(.9 * len(ms)) - 1])
        storage = sides["baseline"][0].storage
        environment = dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                           fts5=storage.fts5_available, trigram=storage.trigram_fts5_available,
                           chunker=sides["baseline"][0].chunker.CHUNKER_VERSION)
        return dict(k=suite["k"], environment=environment, summary=summary,
                    cases_with_losses=sum(bool(r["lost"]) for r in rows), cases=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", type=Path, help="JSON with documents, cases, k, baseline and candidate")
    for side in ("baseline", "candidate"):
        parser.add_argument(f"--{side}-cache", type=Path, help="closed CachedEmbedder SQLite snapshot")
    parser.add_argument("--fail-on-loss", action="store_true", help="exit 1 if any expected ID drops out")
    args = parser.parse_args()
    try:
        suite = load_suite(args.suite)
        with tempfile.TemporaryDirectory(prefix="cow-compare-") as directory:
            # This CLI runs in its own process. Redirect app logs before importing
            # CowAgent and keep the user's workspace and providers out of the run.
            os.environ.update(COW_DATA_DIR=directory, HOME=directory, USERPROFILE=directory)
            sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
            from common.log import logger
            from config import conf

            conf().update(agent_workspace=directory, knowledge=False, memory_vector_backend="sqlite")
            errors = SearchErrors(logging.ERROR)
            logger.setLevel(logging.ERROR)
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()
            logger.addHandler(errors)
            report = asyncio.run(compare(suite, args, Path(directory), errors))
    except InvalidInput as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error, ValueError, OverflowError, RuntimeError) as exc:
        parser.error(f"cannot read suite or build indexes ({type(exc).__name__})")
    print(json.dumps(report, indent=2))
    return int(args.fail_on_loss and report["cases_with_losses"] > 0)


if __name__ == "__main__":
    sys.exit(main())
