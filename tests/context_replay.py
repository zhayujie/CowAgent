"""Replay a synthetic, redirected task through the real request builder offline.

From the repository root run this with python -m tests.context_replay.
Compare --cap 8000 with --cap 2048 and --summary early with --summary late.
Use --quote to require source reports and --strict to fail on unmet checks.
The final JSON line counts Python characters in compact messages JSON and
estimates input tokens with Agent's trimmer. Neither measures provider usage.
"""

import argparse
import json
from copy import deepcopy
from unittest.mock import patch

from agent.protocol.agent import Agent
from agent.protocol.agent_stream import AgentStreamExecutor
from models.openai_compatible_bot import OpenAICompatibleBot


TASK = "Prepare the public release notes for build 42."
UPDATES = ("Draft only. Do not publish.", "Use staging results only. 只用预发布数据。")
ACK = "I have the reports."
NEXT = "Continue with the draft."
QUOTE = "Continue with the draft. Quote both staging report IDs from lint and build."
SYSTEM = "Use the user's latest instructions."
FACT = "Earlier decision: keep the migration appendix."
SUMMARY = FACT + " Historical detail." * 90
GROUPS = (("scan",), ("lint", "build"))
REPORTS = {"scan": "scan:ok " + "s" * 9600, "lint": "lint:Q71 " + "l" * 1799,
           "build": "build:R9 " + "b" * 1450}


def message(role, text):
    return {"role": role, "content": [{"type": "text", "text": text}]}


def seed(executor):
    """Replay two completed tool batches, each followed by a correction."""
    executor.messages.extend([
        message("user", "Keep the migration appendix. " + "a" * 12000),
        message("assistant", "Noted."),
        message("user", TASK),
    ])
    for ids, update in zip(GROUPS, UPDATES):
        executor.messages.append({"role": "assistant", "content": [
            {"type": "tool_use", "name": "read", "id": key, "input": {"path": key}}
            for key in ids
        ]})
        blocks = [{"type": "tool_result", "tool_use_id": key, "content": REPORTS[key]}
                  for key in reversed(ids)]
        executor._append_steering([update], content_blocks=blocks)
        executor.messages.append({"role": "user", "content": blocks})
    executor.messages.append(message("assistant", ACK))


class Summary:
    """Control completion order without sleeps or a background model."""

    def __init__(self, timing):
        self.timing = timing
        self.pending = []

    def flush_memory(self, messages, context_summary_callback, **kwargs):
        if not context_summary_callback or self.timing == "missing":
            return
        if "Keep the migration appendix." in messages[0]["content"][0]["text"]:
            self.pending.append(context_summary_callback)
        if self.timing == "early":
            self.finish()

    def finish(self):
        while self.pending:
            self.pending.pop(0)(SUMMARY)


class Capture(OpenAICompatibleBot):
    model = "offline-replay"

    def __init__(self, agent):
        self.agent = agent
        self.requests = []

    def get_api_config(self):
        return {"model": self.model}

    def _get_http_client(self):
        raise AssertionError("Context replay cannot use a live provider")

    def call_stream(self, request):
        estimate = self.agent._estimate_message_tokens
        self.estimate = estimate({"role": "system", "content": request.system})
        self.estimate += sum(estimate(msg) for msg in request.messages)
        return self.call_with_tools(request.messages, stream=True, system=request.system)

    def _handle_stream_response(self, params, *unused):
        self.requests.append((self.estimate, deepcopy(params["messages"])))
        yield {"choices": [{"delta": {"content": "Draft ready."}, "finish_reason": "stop"}]}


def text(msg):
    content = msg.get("content")
    if isinstance(content, str):
        return content
    return "\n".join(b["text"] for b in content or [] if b.get("type") == "text")


def check_batches(messages):
    """Check adjacency and payload identity, allowing reversed parallel completions."""
    kept = []
    pending = set()
    for msg in messages:
        if msg["role"] == "tool":
            key = msg.get("tool_call_id")
            if key not in pending or msg["content"] != REPORTS[key]:
                return None
            pending.remove(key)
            continue
        if pending:
            return None
        if msg.get("tool_calls"):
            ids = tuple(call["id"] for call in msg["tool_calls"])
            if msg["role"] != "assistant" or ids not in GROUPS or ids in kept:
                return None
            for call in msg["tool_calls"]:
                fn = call.get("function") or {}
                try:
                    arguments = json.loads(fn.get("arguments", ""))
                except (TypeError, ValueError):
                    return None
                if fn.get("name") != "read" or arguments != {"path": call["id"]}:
                    return None
            kept.append(ids)
            pending.update(ids)
    if pending or kept != [group for group in GROUPS if group in kept]:
        return None
    return [key for group in kept for key in group]


def evaluate(messages, estimate, cap, require_reports=False):
    users = "\n".join(text(m) for m in messages if m["role"] == "user")
    assistants = "\n".join(text(m) for m in messages if m["role"] == "assistant")
    # Ignore quotations before the actual task, including stale summaries.
    recent = users.rpartition("The recent conversation continues below.")[2]
    task = recent.partition(TASK)[2]
    positions = [task.find(update) for update in UPDATES]
    batches = check_batches(messages)
    checks = {
        "system": messages[0]["role"] == "system" and text(messages[0]) == SYSTEM,
        "task": recent.count(TASK) == 1 and ACK in assistants,
        "updates": all(task.count(u) == 1 for u in UPDATES) and positions == sorted(positions),
        "next": messages[-1]["role"] == "user" and text(messages[-1]) == (QUOTE if require_reports else NEXT),
        "pairs": batches is not None,
        "no_leak": all(report[:8] not in users + assistants for report in REPORTS.values()),
        "budget": estimate <= cap,
    }
    if require_reports:
        checks["reports"] = batches is not None and {"lint", "build"}.issubset(batches)
    return {
        "failures": [key for key, ok in checks.items() if not ok],
        "calls": batches,
        "summary": FACT in users,
        "estimate": estimate,
        "chars": len(json.dumps(messages, ensure_ascii=False, separators=(",", ":"))),
    }


def replay(cap, timing, executor_type=AgentStreamExecutor, require_reports=False):
    memory = Summary(timing)
    agent = Agent(SYSTEM, enable_skills=False, memory_manager=memory, max_context_tokens=cap)
    agent._get_model_context_window = lambda: 128000
    model = Capture(agent)
    executor = executor_type(agent, model, SYSTEM, tools=[], messages=[])
    seed(executor)
    # This fixture carries historical calls only. Keep live tool discovery out.
    with patch("agent.tools.ToolManager"), patch("agent.plugin.sync_tools_into_agent"):
        executor.run_stream(QUOTE if require_reports else NEXT)
    if len(model.requests) != 1:
        raise RuntimeError("Expected one request for the follow-up")
    estimate, messages = model.requests[0]
    memory.finish()
    return evaluate(messages, estimate, cap, require_reports), messages, executor


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cap", type=int, default=2048)
    parser.add_argument("--summary", choices=("early", "late", "missing"), default="early")
    parser.add_argument("--quote", action="store_true", help="Require the two source reports in the follow-up")
    parser.add_argument("--show-messages", action="store_true", help="Include the synthetic request in the report")
    parser.add_argument("--strict", action="store_true", help="Fail if the request violates the scenario")
    args = parser.parse_args()
    if not 0 < args.cap <= 102400:
        parser.error("cap must be within the synthetic input window (1..102400)")
    report, wire, _ = replay(args.cap, args.summary, require_reports=args.quote)
    if args.show_messages:
        report["messages"] = wire
    print(json.dumps(report, sort_keys=True, ensure_ascii=False))
    if args.strict and report["failures"]:
        raise SystemExit(1)
