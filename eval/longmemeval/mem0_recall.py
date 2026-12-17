"""Baseline: the same session-level recall for Mem0 OSS.

Each haystack session is added with its session id in metadata. With
MEM0_INFER=0 (the default here) Mem0 stores the raw messages without LLM
extraction, which matches how recall.py writes raw sessions for CowAgent;
MEM0_INFER=1 turns Mem0's default LLM extraction on (model MEM0_LLM).
Search returns 50 memories; sessions are ranked by their best memory.

Runs in its own environment: pip install mem0ai==2.2.1 qdrant-client
usage: python mem0_recall.py [--tag NAME] [--limit N] [--workers 10]
"""
import argparse
import json
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from recall import KS, common, load_questions

os.environ.setdefault("MEM0_TELEMETRY", "False")
INFER = os.environ.get("MEM0_INFER", "0") == "1"
LLM_MODEL = os.environ.get("MEM0_LLM", "gpt-4.1-nano")


def run_one(item):
    work = Path(tempfile.mkdtemp(prefix="mem0_lme_"))
    os.environ["MEM0_DIR"] = str(work / "mem0dir")
    from mem0 import Memory

    mem = Memory.from_config({
        # Mem0 reads OPENAI_API_KEY / OPENAI_BASE_URL from the environment.
        "llm": {"provider": "openai", "config": {"model": LLM_MODEL}},
        "embedder": {"provider": "openai", "config": {"model": common.EMBEDDING_MODEL}},
        "vector_store": {"provider": "qdrant", "config": {
            "path": str(work / "qdrant"), "collection_name": "mem0", "embedding_model_dims": 1536, "on_disk": True}},
        "history_db_path": str(work / "history.db"),
    })
    qid = item["question_id"]
    try:
        for sid, ts, sess in zip(item["haystack_session_ids"], item["haystack_dates"], item["haystack_sessions"]):
            msgs = [{"role": t["role"], "content": t["content"].replace("<|endoftext|>", "<endoftext>")}
                    for t in sess if t.get("content")]
            if msgs:
                mem.add(msgs, user_id=qid, metadata={"session_id": sid, "session_date": ts}, infer=INFER)
        res = mem.search(item["question"], top_k=50, filters={"user_id": qid}, threshold=0.0)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    ranked = []
    for r in res.get("results", res) if isinstance(res, dict) else res:
        sid = (r.get("metadata") or {}).get("session_id")
        if sid and sid not in ranked:
            ranked.append(sid)
    gold = set(item["answer_session_ids"])
    return {"qid": qid, "type": item["question_type"], **{f"hit@{k}": bool(gold & set(ranked[:k])) for k in KS}}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="mem0-raw" if not INFER else "mem0-infer")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=10)
    a = ap.parse_args()
    items = load_questions(a.limit)
    rows = []
    with ProcessPoolExecutor(a.workers) as ex:
        for f in as_completed([ex.submit(run_one, it) for it in items]):
            rows.append(f.result())
            if len(rows) % 20 == 0:
                print(f"{len(rows)}/{len(items)} R@5={sum(r['hit@5'] for r in rows) / len(rows):.3f}", flush=True)
    summary = {"n": len(rows), "infer": INFER,
               **{f"R@{k}": round(sum(r[f"hit@{k}"] for r in rows) / len(rows), 4) for k in KS}}
    out = common.output_dir("longmemeval") / f"recall-{a.tag}.json"
    json.dump({"summary": summary, "rows": rows}, open(out, "w"), indent=1)
    print(json.dumps(summary, indent=1))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
