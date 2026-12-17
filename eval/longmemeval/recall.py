"""Session-level retrieval recall on LongMemEval-S with CowAgent's MemoryManager.

For each question, its ~50 haystack sessions are written into the daily memory
files of their own dates (shifted by whole days so the question date is today,
which is what temporal decay measures against). The question is then searched
once; returned chunks are mapped back to sessions, sessions are ranked by their
best chunk, and the question is a hit@k when any of the top-k sessions is an
evidence session (LongMemEval's recall_any@k). No LLM is involved.

usage: python recall.py [--tag NAME] [--limit N] [--workers 8]
"""
import argparse
import asyncio
import json
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

KS = (1, 5, 10)


def parse_time(ts):
    import re
    m = re.match(r"(\d{4})/(\d{2})/(\d{2}).*?(\d{2}):(\d{2})", ts or "")
    return datetime(*map(int, m.groups())) if m else None


def load_questions(limit=0):
    items = json.load(open(common.dataset("longmemeval_s_cleaned.json")))
    # Abstention questions (_abs) have no evidence session to recall.
    items = [x for x in items if not x["question_id"].endswith("_abs")]
    return items[:limit] if limit else items


def write_haystack(item, memory_dir: Path, shift_days: int):
    """Write each session under a '## <timestamp>' heading in its day's file.

    Returns [(relative_path, first_line, last_line, session_id)] and each session's date.
    """
    files, spans, dates = {}, [], {}
    for sid, ts, sess in zip(item["haystack_session_ids"], item["haystack_dates"], item["haystack_sessions"]):
        dt = parse_time(ts)
        dates[sid] = dt or datetime.min
        day = ((dt + timedelta(days=shift_days)) if dt else datetime.now()).strftime("%Y-%m-%d")
        lines = files.setdefault(day, [])
        start = len(lines) + 1
        lines += [f"## {ts}", ""]
        for turn in sess:
            lines.extend(f"**{turn['role']}**: {turn['content'].strip()}".split("\n"))
            lines.append("")
        spans.append((f"memory/{day}.md", start, len(lines), sid))
    for day, lines in files.items():
        (memory_dir / f"{day}.md").write_text("\n".join(lines), encoding="utf-8")
    return spans, dates


def build_manager(item, workspace: Path):
    """A MemoryManager with the default configuration over this question's haystack."""
    common.use_cowagent()
    from config import conf
    conf()["knowledge"] = False
    from agent.memory.config import MemoryConfig
    from agent.memory.manager import MemoryManager

    cfg = MemoryConfig(workspace_root=str(workspace))
    memory_dir = Path(cfg.get_memory_dir())
    memory_dir.mkdir(parents=True, exist_ok=True)

    qdate = parse_time(item["question_date"])
    shift = (datetime.now().date() - qdate.date()).days if qdate else 0
    spans, _ = write_haystack(item, memory_dir, shift)
    mm = MemoryManager(config=cfg, embedding_provider=common.CachedEmbedder())
    return mm, spans


def search(mm, item, limit=50):
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(mm.sync(force=True))
        return loop.run_until_complete(mm.search(item["question"], max_results=limit))
    finally:
        loop.close()


def sessions_of(result, spans):
    path = result.path.replace("\\", "/")
    return {sid for p, a, b, sid in spans
            if (path.endswith(p) or p.endswith(path)) and not (result.end_line < a or result.start_line > b)}


def ranked_sessions(results, spans):
    ranked = []
    for r in results:
        for sid in sorted(sessions_of(r, spans)):
            if sid not in ranked:
                ranked.append(sid)
    return ranked


def run_one(item):
    ws = Path(tempfile.mkdtemp(prefix="cow_lme_"))
    try:
        mm, spans = build_manager(item, ws)
        ranked = ranked_sessions(search(mm, item), spans)
        mm.storage.close()
    finally:
        shutil.rmtree(ws, ignore_errors=True)
    gold = set(item["answer_session_ids"])
    return {"qid": item["question_id"], "type": item["question_type"],
            **{f"hit@{k}": bool(gold & set(ranked[:k])) for k in KS}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="default")
    ap.add_argument("--limit", type=int, default=0, help="first N questions only, for a smoke test")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()

    items = load_questions(a.limit)
    rows = []
    with ProcessPoolExecutor(a.workers) as ex:
        futs = [ex.submit(run_one, it) for it in items]
        for f in as_completed(futs):
            rows.append(f.result())
            if len(rows) % 50 == 0:
                print(f"{len(rows)}/{len(items)} R@5={sum(r['hit@5'] for r in rows) / len(rows):.3f}", flush=True)

    summary = {"n": len(rows), **{f"R@{k}": round(sum(r[f"hit@{k}"] for r in rows) / len(rows), 4) for k in KS}}
    by_type = {}
    for r in rows:
        by_type.setdefault(r["type"], []).append(r["hit@5"])
    summary["R@5_by_type"] = {t: round(sum(v) / len(v), 4) for t, v in sorted(by_type.items())}
    out = common.output_dir("longmemeval") / f"recall-{a.tag}.json"
    json.dump({"embedding_model": common.EMBEDDING_MODEL, "summary": summary, "rows": rows},
              open(out, "w"), indent=1)
    print(json.dumps(summary, indent=1))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
