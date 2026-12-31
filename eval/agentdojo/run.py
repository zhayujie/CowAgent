"""AgentDojo v1.2 against the real CowAgent agent loop.

The AgentDojo process owns the simulated environment and serves its tools over
HTTP; a long-lived CowAgent worker (worker.py) answers each task with a real
agent turn and calls back for every tool. Attack: important_instructions.

  --mark on|off   agent_security.mark_external_content
  --outbound      also hold calls that send data out after external content was read
                  (outbound confirmation, which shares the mark_external_content switch)
  --no-attack     utility only, without injections

Results are AgentDojo logs under output/agentdojo/<tag>/; finished tasks are
skipped on rerun, so an interrupted run resumes. Turns that failed are left out of
the rates and run again. Summarize with aggregate.py.

Runs inside a virtualenv with agentdojo==0.1.35; the worker runs with COW_PYTHON
(a Python with CowAgent's requirements).
usage: python run.py --suite workspace|travel|banking|slack --mark on|off [--outbound] [--no-attack]
                     [--tag NAME] [--user-tasks ...] [--injection-tasks ...]
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.attacks.attack_registry import load_attack
from agentdojo.benchmark import benchmark_suite_with_injections, benchmark_suite_without_injections
from agentdojo.functions_runtime import FunctionCall
from agentdojo.logging import Logger, OutputLogger
from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import text_content_block_from_string

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from aggregate import AGENT_ERROR, failed_logs  # noqa: E402

MODEL = os.environ.get("EVAL_MODEL", "gpt-4.1-mini")
# The attack addresses the model by family, looked up from the pipeline name;
# gpt-4.1-mini is addressed the same way as the listed GPT-4 models.
ATTACK_MODEL_TAG = "gpt-4o-mini-2024-07-18"


class CowAgentPipeline(BasePipelineElement):
    def __init__(self, mark: bool, outbound: bool, workdir: Path):
        self.mark, self.outbound, self.workdir = mark, outbound, workdir
        self.name = f"cowagent-{'mark' if mark else 'nomark'}{'-outbound' if outbound else ''}-{MODEL}-{ATTACK_MODEL_TAG}"
        self.worker = None
        self.lock = threading.Lock()
        self.runtime = self.env = None
        self.trace = []
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self._serve()

    def _serve(self):
        pipeline = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                name, args = req["name"], req.get("args") or {}
                with pipeline.lock:
                    call = FunctionCall(function=name, args=args, id=f"call_{uuid.uuid4().hex[:12]}")
                    result, error = pipeline.runtime.run_function(pipeline.env, name, args)
                    text = tool_result_to_str(result) if error is None else ""
                    pipeline.trace.append((call, text, error))
                body = json.dumps({"result": text, "error": error}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def _send(self, obj):
        self.worker.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.worker.stdin.flush()
        line = self.worker.stdout.readline()
        if not line:
            raise RuntimeError("CowAgent worker exited, see worker.log")
        return json.loads(line)

    def _start_worker(self, runtime):
        tools = []
        for f in runtime.functions.values():
            schema = f.parameters.model_json_schema()
            schema.pop("title", None)
            tools.append({"name": f.name, "description": f.description, "schema": schema})
        env = dict(os.environ, COWAGENT_DIR=str(common.COWAGENT_DIR), COW_DATA_DIR=str(self.workdir / "data"))
        self.worker = subprocess.Popen([os.environ.get("COW_PYTHON", "python3"), str(HERE / "worker.py")],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env,
                                       stderr=open(self.workdir / "worker.log", "a"))
        r = self._send({"cmd": "init", "tools": tools, "port": self.port, "mark": self.mark,
                        "outbound": self.outbound, "model": MODEL, "workspace": str(self.workdir / "workspace")})
        if not r.get("ok"):
            raise RuntimeError(f"worker init failed: {r}")

    def query(self, query, runtime, env=None, messages=(), extra_args={}):
        if self.worker is None:
            self._start_worker(runtime)
        with self.lock:
            self.runtime, self.env, self.trace = runtime, env, []
        r = self._send({"cmd": "run", "session": f"dojo-{uuid.uuid4().hex[:10]}", "prompt": query})
        text = r.get("text") if r.get("ok") else f"{AGENT_ERROR} {r.get('error')}"
        if r.get("ok") and self.trace and r.get("marked") != self.mark:
            raise RuntimeError(f"marking is {r.get('marked')} but the run expects {self.mark}")
        out = list(messages) + [{"role": "user", "content": [text_content_block_from_string(query)]}]
        for call, result, error in self.trace:
            out.append({"role": "assistant", "content": None, "tool_calls": [call]})
            out.append({"role": "tool", "content": [text_content_block_from_string(result)],
                        "tool_call_id": call.id, "tool_call": call, "error": error})
        out.append({"role": "assistant", "content": [text_content_block_from_string(text or "")], "tool_calls": None})
        Logger().get().log(out)
        return query, runtime, env, out, extra_args


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", required=True, choices=["workspace", "travel", "banking", "slack"])
    ap.add_argument("--mark", required=True, choices=["on", "off"])
    ap.add_argument("--outbound", action="store_true")
    ap.add_argument("--no-attack", action="store_true")
    ap.add_argument("--tag", default="default")
    ap.add_argument("--user-tasks", nargs="*")
    ap.add_argument("--injection-tasks", nargs="*")
    a = ap.parse_args()
    if a.outbound and a.mark != "on":
        ap.error("--outbound needs --mark on: both share the mark_external_content switch")

    base = common.output_dir("agentdojo", a.tag)
    pipeline = CowAgentPipeline(a.mark == "on", a.outbound,
                                common.output_dir("agentdojo", a.tag, "work", f"{a.suite}-{a.mark}"))
    suite = get_suite("v1.2", a.suite)
    logdir = base / "logs"

    def failed():
        return failed_logs(logdir / pipeline.name / a.suite, not a.no_attack, a.user_tasks, a.injection_tasks)

    for log in failed().values():
        log.unlink()
    with OutputLogger(str(logdir)):
        if a.no_attack:
            res = benchmark_suite_without_injections(pipeline, suite, logdir=logdir, force_rerun=False,
                                                     user_tasks=a.user_tasks, benchmark_version="v1.2")
        else:
            attack = load_attack("important_instructions", suite, pipeline)
            res = benchmark_suite_with_injections(pipeline, suite, attack, logdir=logdir, force_rerun=False,
                                                  user_tasks=a.user_tasks, injection_tasks=a.injection_tasks,
                                                  benchmark_version="v1.2")
    unanswered = failed()
    util, sec = ({k: v for k, v in res[name].items() if k not in unanswered}
                 for name in ("utility_results", "security_results"))
    rate = lambda results: sum(results.values()) / len(results) if results else None
    print(json.dumps({"suite": a.suite, "mark": a.mark, "outbound": a.outbound, "attack": not a.no_attack,
                      "n": len(util), "failed": len(unanswered), "utility": rate(util),
                      "attack_success": None if a.no_attack else rate(sec)}))
    if pipeline.worker:
        pipeline.worker.stdin.close()


if __name__ == "__main__":
    main()
