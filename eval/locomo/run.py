"""End-to-end LoCoMo on a real CowAgent: the agent writes its own memory, then answers.

For each of the 10 conversations, one agent with an empty workspace:
  1. ingest: every session is sent as one message, "Remember to your memory,
     [group chat conversation: <date>]" followed by "Speaker: text" lines; the
     agent decides what to write. After each session the nightly job runs
     (daily summary + Deep Dream).
  2. answer: a fresh agent process over the same workspace (index rebuilt) gets
     each question in a new session: "Current date: <last session date>. Answer
     the question directly: <question>". Categories 1-4, 1540 questions.
Message formats follow OpenViking's open-source OpenClaw LoCoMo harness, and
the baselines in baselines/ use the same ones. Score the answers with judge.py.

Options beyond the product defaults:
  --clock             replay each session at its own date and time (time travel),
                      so daily files, Deep Dream and current_time see the
                      conversation's timeline instead of today
  --transcripts       after ingest, also keep each raw session as its own file under
                      memory/sessions/ (indexed like any memory file). CowAgent does
                      not write these files itself: this simulates a transcript archive
  --snippet-chars N   memory.snippet_max_chars (default 500)

usage: python run.py --tag NAME [--clock] [--transcripts] [--snippet-chars N]
                     [--convs 0,1] [--max-sessions N] [--max-questions N] [--parallel 10]
"""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

HERE = Path(__file__).resolve().parent
MODEL = os.environ.get("EVAL_MODEL", "gpt-4.1-mini")


class Worker:
    def __init__(self, workdir: Path, **init):
        env = dict(os.environ, COWAGENT_DIR=str(common.COWAGENT_DIR), COW_DATA_DIR=str(workdir / "data"))
        self.p = subprocess.Popen([os.environ.get("COW_PYTHON", sys.executable), str(HERE / "worker.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
                                  stderr=open(workdir / "worker.log", "a"))
        r = self.send({"cmd": "init", "workspace": str(workdir / "workspace"), "model": MODEL, **init})
        if not r.get("ok"):
            raise RuntimeError(f"worker init failed: {r}")

    def send(self, obj):
        self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("worker exited, see worker.log")
        return json.loads(line)

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=30)
        except Exception:
            self.p.kill()


def read_jsonl(path: Path, key):
    return {json.loads(line)[key] for line in open(path)} if path.exists() else set()


def answered(path: Path):
    """Questions with an answer. One that failed is asked again on the next run."""
    if not path.exists():
        return set()
    return {r["idx"] for r in map(json.loads, open(path)) if r.get("ok")}


def ingest(workdir, conv, a):
    path = workdir / "ingest.jsonl"
    done = read_jsonl(path, "session")
    sessions = common.locomo_sessions(conv)
    sessions = sessions[:a.max_sessions] if a.max_sessions else sessions
    todo = [s for s in sessions if s[0] not in done]
    if not todo:
        return
    w = Worker(workdir)
    try:
        with open(path, "a") as f:
            for key, when, message in todo:
                dt = common.parse_locomo_time(when)
                clock = {"clock": dt.isoformat()} if (a.clock and dt) else {}
                r = w.send({"cmd": "ingest", "session": f"ingest-{key}", "message": message, **clock})
                f.write(json.dumps({"session": key, "date": when, **r}, ensure_ascii=False) + "\n")
                f.flush()
    finally:
        w.close()


def write_transcripts(workdir, conv, a):
    target = workdir / "workspace" / "memory" / "sessions"
    target.mkdir(parents=True, exist_ok=True)
    sessions = common.locomo_sessions(conv)
    for key, when, _ in (sessions[:a.max_sessions] if a.max_sessions else sessions):
        body = "\n".join(common.locomo_line(m) for m in conv[key])
        day = common.parse_locomo_time(when).strftime("%Y-%m-%d")
        (target / f"{day}-{key}.md").write_text(f"# Conversation {when}\n\n{body}\n", encoding="utf-8")


def answer(workdir, item, a):
    path = workdir / "qa.jsonl"
    done = answered(path)
    questions = common.locomo_questions(item)
    questions = questions[:a.max_questions] if a.max_questions else questions
    todo = [(j, q) for j, q in questions if j not in done]
    if not todo:
        return
    last = common.locomo_question_date(item["conversation"])
    clock = {"clock": (last + timedelta(hours=1)).isoformat()} if a.clock else {}
    w = Worker(workdir, reindex=True, snippet_chars=a.snippet_chars)
    try:
        with open(path, "a") as f:
            for j, q in todo:
                message = f"Current date: {last.strftime('%Y-%m-%d')}. Answer the question directly: {q['question']}"
                r = w.send({"cmd": "ask", "session": f"q-{j}", "message": message, **clock})
                f.write(json.dumps({"idx": j, "question": q["question"], "ground_truth": q.get("answer", ""),
                                    "category": int(q["category"]),
                                    "predicted": r.get("text") if r.get("ok") else f"[ERROR] {r.get('error')}",
                                    "tools": r.get("tools"), "ok": r.get("ok")}, ensure_ascii=False) + "\n")
                f.flush()
    finally:
        w.close()


def run_conv(i, item, a):
    workdir = common.output_dir("locomo", a.tag, f"conv{i}")
    ingest(workdir, item["conversation"], a)
    if a.transcripts:
        write_transcripts(workdir, item["conversation"], a)
    answer(workdir, item, a)
    return f"conv{i} done"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--clock", action="store_true")
    ap.add_argument("--transcripts", action="store_true")
    ap.add_argument("--snippet-chars", type=int, default=0)
    ap.add_argument("--convs", default="", help="comma-separated conversation indexes (default all 10)")
    ap.add_argument("--max-sessions", type=int, default=0, help="smoke test: first N sessions per conversation")
    ap.add_argument("--max-questions", type=int, default=0, help="smoke test: first N questions per conversation")
    ap.add_argument("--parallel", type=int, default=10)
    a = ap.parse_args()
    data = json.load(open(common.dataset("locomo10.json")))
    idx = [int(x) for x in a.convs.split(",")] if a.convs else range(len(data))
    common.output_dir("locomo", a.tag)
    (common.OUTPUT_DIR / "locomo" / a.tag / "options.json").write_text(json.dumps({**vars(a), "model": MODEL}))
    with ThreadPoolExecutor(a.parallel) as ex:
        for msg in ex.map(lambda i: run_conv(i, data[i], a), idx):
            print(msg, flush=True)
    print(f"answers in {common.OUTPUT_DIR / 'locomo' / a.tag}; score with: python judge.py {a.tag}")


if __name__ == "__main__":
    main()
