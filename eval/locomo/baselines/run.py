"""End-to-end LoCoMo on stock OpenClaw or Hermes Agent, with the same messages as ../run.py.

Both run with their own defaults and the same model (gpt-4.1-mini) through their
OpenAI-compatible /v1/responses endpoints. Every question goes to a fresh
session that is deleted after answering, so later questions cannot find
earlier question transcripts. No clock replay (neither has a hook for it).

  openclaw  one gateway (openclaw_setup.sh), one agent per conversation. All sessions
            of a conversation go to one ingest session, each followed by /compact
            (as in OpenViking's OpenClaw harness), so the memory flush runs.
  hermes    one HERMES_HOME and API server per conversation (hermes_setup.sh);
            every session is its own Hermes session.

Answers land in output/locomo/<tag>/conv<i>/qa.jsonl; score them with ../judge.py <tag>.
usage: python run.py --system openclaw|hermes --tag NAME [--convs 0,1] [--max-sessions N] [--max-questions N]
"""
import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
import eval_common as common  # noqa: E402


def responses(url, headers, body, retries=2):
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.post(f"{url}/v1/responses", headers=headers, timeout=1800,
                              json=body)
            body = r.json()
            if r.status_code >= 400 or body.get("status") == "failed":
                raise RuntimeError(str(body.get("error") or body)[:300])
            out = body.get("output", [])
            text = "".join(c.get("text", "") for o in out if o.get("type") == "message"
                           for c in o.get("content", []) if c.get("type") in ("output_text", "text"))
            tools = [o.get("name") for o in out if o.get("type") == "function_call"]
            return {"ok": True, "text": text, "tools": tools, "session_id": r.headers.get("X-Hermes-Session-Id", "")}
        except Exception as e:
            last = str(e)
            time.sleep(5 * (attempt + 1))
    return {"ok": False, "error": last}


class OpenClaw:
    URL = "http://127.0.0.1:19100"

    def __init__(self, i):
        d = common.OUTPUT_DIR / "openclaw"
        self.agent, self.token = f"conv{i}", (d / "token").read_text().strip()
        self.bin = str(Path(os.environ["OPENCLAW_DIR"]) / "node_modules/.bin/openclaw")
        self.env = dict(os.environ, OPENCLAW_STATE_DIR=str(d / "state"))

    def send(self, session, message):
        headers = {"Authorization": f"Bearer {self.token}", "X-OpenClaw-Agent-ID": self.agent,
                   "X-OpenClaw-Session-Key": f"agent:{self.agent}:{session}"}
        return responses(self.URL, headers, {"model": "openclaw", "input": message, "stream": False})

    def _call(self, method, params, timeout_ms):
        cmd = [self.bin, "gateway", "call", method, "--json", "--url", self.URL.replace("http", "ws") + "/ws",
               "--token", self.token, "--timeout", str(timeout_ms), "--params", json.dumps(params)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_ms / 1000 + 60, env=self.env)
        if p.returncode != 0:
            raise RuntimeError(f"{method} failed: {(p.stderr or p.stdout)[-300:]}")
        return json.loads(p.stdout[p.stdout.index("{"):])

    def ingest(self, message):
        r = self.send("ingest", message)
        if r.get("ok"):
            ack = self._call("chat.send", {"sessionKey": f"agent:{self.agent}:ingest", "message": "/compact",
                                           "idempotencyKey": str(uuid.uuid4())}, 60_000)
            r["compact"] = self._call("agent.wait", {"runId": ack["runId"], "timeoutMs": 300_000}, 360_000).get("status")
        return r

    def ask(self, j, message):
        session = f"qa-{j}"
        r = self.send(session, message)
        subprocess.run([self.bin, "sessions", "delete", f"agent:{self.agent}:{session}", "--agent", self.agent,
                        "--yes", "--json"], capture_output=True, timeout=180, env=self.env)
        return r


class Hermes:
    def __init__(self, i):
        self.url = f"http://127.0.0.1:{8650 + i}"
        token = (common.OUTPUT_DIR / "hermes" / "token").read_text().strip()
        self.headers = {"Authorization": f"Bearer {token}"}

    def send(self, message):
        return responses(self.url, self.headers, {"model": "hermes-agent", "input": message, "store": True})

    def ingest(self, message):
        return self.send(message)

    def ask(self, j, message):
        r = self.send(message)
        if r.get("session_id"):
            requests.delete(f"{self.url}/api/sessions/{r['session_id']}", headers=self.headers, timeout=60)
        return r


def run_conv(system, tag, i, item, a):
    client = (OpenClaw if system == "openclaw" else Hermes)(i)
    wd = common.output_dir("locomo", tag, f"conv{i}")
    ing = wd / "ingest.jsonl"
    done = {json.loads(line)["session"] for line in open(ing)} if ing.exists() else set()
    sessions = common.locomo_sessions(item["conversation"])
    sessions = sessions[:a.max_sessions] if a.max_sessions else sessions
    with open(ing, "a") as f:
        for key, when, message in sessions:
            if key not in done:
                f.write(json.dumps({"session": key, "date": when, **client.ingest(message)}, ensure_ascii=False) + "\n")
                f.flush()
    qdate = common.locomo_question_date(item["conversation"]).strftime("%Y-%m-%d")
    qa = wd / "qa.jsonl"
    # A question that failed is asked again.
    seen = {r["idx"] for r in map(json.loads, open(qa)) if r.get("ok")} if qa.exists() else set()
    questions = common.locomo_questions(item)
    questions = questions[:a.max_questions] if a.max_questions else questions
    with open(qa, "a") as f:
        for j, q in questions:
            if j in seen:
                continue
            r = client.ask(j, f"Current date: {qdate}. Answer the question directly: {q['question']}")
            f.write(json.dumps({"idx": j, "question": q["question"], "ground_truth": q.get("answer", ""),
                                "category": int(q["category"]),
                                "predicted": r.get("text") if r.get("ok") else f"[ERROR] {r.get('error')}",
                                "tools": r.get("tools"), "ok": r.get("ok")}, ensure_ascii=False) + "\n")
            f.flush()
    return f"conv{i} done"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--system", required=True, choices=["openclaw", "hermes"])
    ap.add_argument("--tag", required=True)
    ap.add_argument("--convs", default="")
    ap.add_argument("--max-sessions", type=int, default=0)
    ap.add_argument("--max-questions", type=int, default=0)
    a = ap.parse_args()
    data = json.load(open(common.dataset("locomo10.json")))
    idx = [int(x) for x in a.convs.split(",")] if a.convs else range(len(data))
    with ThreadPoolExecutor(10) as ex:
        for msg in ex.map(lambda i: run_conv(a.system, a.tag, i, data[i], a), idx):
            print(msg, flush=True)


if __name__ == "__main__":
    main()
