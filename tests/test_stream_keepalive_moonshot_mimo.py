"""An SSE stream that carries only keep-alive comments must not hang the turn.

Moonshot and MiMo parse the OpenAI-compatible SSE stream with the same block
DeepSeek used: any line that is not `data:` is skipped, and the socket read
timeout is per-read, so a server that holds the request open with only
": keep-alive" comments keeps resetting it. Nothing reaches the caller, so the
turn sits there for as long as the server likes, cancel is never noticed, and
the next message in the session waits behind it — the same failure DeepSeek was
just fixed for.

Both bots should now forward an empty chunk per keep-alive (so the caller's
cancel probe runs) and give up with a retryable 504 once only keep-alives have
arrived for STREAM_KEEPALIVE_MAX_SECONDS.

The first two cases fail on the old code, which yields nothing at all for a
keep-alive-only stream; the third is the control that ordinary data still
parses.
"""

import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.protocol.agent_stream import AgentStreamExecutor  # noqa: E402
from models.mimo import mimo_bot  # noqa: E402
from models.moonshot import moonshot_bot  # noqa: E402

KEEPALIVE = b": keep-alive"
DATA = b'data: {"choices":[{"delta":{"content":"hi"},"finish_reason":null}]}'
DONE = b"data: [DONE]"


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, lines):
        self._lines = lines
        self.closed = False

    def iter_lines(self):
        for line in self._lines:
            yield line

    def close(self):
        self.closed = True


def _provider_param():
    return [
        pytest.param(moonshot_bot, "MoonshotBot", "base_url", id="moonshot"),
        pytest.param(mimo_bot, "MimoBot", "api_base", id="mimo"),
    ]


def _make_bot(mod, class_name, base_attr, monkeypatch):
    cls = getattr(mod, class_name)
    cls = getattr(cls, "__wrapped__", cls)
    # base_url / api_base are properties reading conf(), so pin the class
    # attribute instead of the instance.
    monkeypatch.setattr(cls, base_attr, property(lambda self: "http://stream.invalid"), raising=False)
    bot = cls.__new__(cls)
    bot._build_headers = lambda: {}
    return bot


def _run(mod, class_name, base_attr, lines, monkeypatch, tick_seconds):
    """Drive the provider's stream handler over `lines` with a fake clock."""
    response = FakeResponse(lines)
    monkeypatch.setattr(mod.requests, "post", lambda *a, **kw: response)
    ticks = iter(range(0, tick_seconds * (len(lines) + 2), tick_seconds))
    monkeypatch.setattr(
        mod, "time", SimpleNamespace(time=lambda: next(ticks), monotonic=lambda: next(ticks))
    )
    bot = _make_bot(mod, class_name, base_attr, monkeypatch)
    return list(bot._handle_stream_response({"model": "m", "messages": []}))


@pytest.mark.parametrize("mod,class_name,base_attr", _provider_param())
def test_a_keepalive_only_stream_fails_instead_of_hanging(mod, class_name, base_attr, monkeypatch):
    monkeypatch.setattr(mod, "STREAM_KEEPALIVE_MAX_SECONDS", 0, raising=False)
    chunks = _run(mod, class_name, base_attr, [KEEPALIVE] * 3, monkeypatch, tick_seconds=100)

    errors = [c for c in chunks if c.get("error")]
    assert len(errors) == 1, f"a keep-alive-only stream yielded {chunks}"
    assert errors[0]["status_code"] == 504, "the caller must be able to retry this"
    assert "keep-alive" in errors[0]["message"]


@pytest.mark.parametrize("mod,class_name,base_attr", _provider_param())
def test_keepalive_forwards_an_empty_chunk_so_cancel_can_run(mod, class_name, base_attr, monkeypatch):
    chunks = _run(
        mod, class_name, base_attr,
        [KEEPALIVE, KEEPALIVE, DATA, DONE],
        monkeypatch, tick_seconds=1,
    )

    assert chunks[:2] == [{}, {}], (
        f"each keep-alive must reach the caller as an empty chunk, got {chunks[:2]}"
    )
    assert not any(c.get("error") for c in chunks)


@pytest.mark.parametrize("mod,class_name,base_attr", _provider_param())
def test_ordinary_data_still_parses(mod, class_name, base_attr, monkeypatch):
    chunks = _run(mod, class_name, base_attr, [DATA, DONE], monkeypatch, tick_seconds=1)

    texts = [
        c["choices"][0]["delta"].get("content")
        for c in chunks
        if isinstance(c.get("choices"), list) and c["choices"]
    ]
    assert [t for t in texts if t] == ["hi"], f"content chunks were {chunks}"
    assert not any(c.get("error") for c in chunks)
    json.dumps(chunks)  # the forwarded {} must stay JSON-serialisable


def _moonshot_stream(chunks, monkeypatch):
    lines = [f"data: {json.dumps(c)}".encode("utf-8") for c in chunks] + [DONE]
    return _run(moonshot_bot, "MoonshotBot", "base_url", lines, monkeypatch, tick_seconds=1)


def _choices(out):
    return [c["choices"][0] for c in out if c.get("choices")]


def _joined(out, key):
    return "".join(c["delta"].get(key) or "" for c in _choices(out))


def _tool_calls(out):
    return [tc for c in _choices(out) for tc in c["delta"].get("tool_calls", [])]


def _finish_reasons(out):
    return [c["finish_reason"] for c in _choices(out) if c.get("finish_reason")]


def test_moonshot_reasoning_chunk_preserves_colocated_content_and_tool_calls(monkeypatch):
    tc = {"index": 0, "id": "call_1", "function": {"name": "read", "arguments": '{"path": "a"}'}}
    out = _moonshot_stream(
        [
            {
                "choices": [{
                    "delta": {
                        "reasoning_content": "plan",
                        "content": "answer",
                        "tool_calls": [tc],
                    },
                    "finish_reason": "tool_calls",
                }]
            }
        ],
        monkeypatch,
    )

    assert not any(c.get("error") for c in out)
    assert _joined(out, "reasoning_content") == "plan"
    assert _joined(out, "content") == "answer"
    assert _tool_calls(out) == [tc]
    assert _finish_reasons(out) == ["tool_calls"]


def test_moonshot_stream_tolerates_null_delta_tool_calls_and_function_fields(monkeypatch):
    tc_null_args = {"index": 0, "id": "call_1", "function": {"name": "read", "arguments": None}}
    tc_null_func = {"index": 1, "id": "call_2", "function": None}
    out = _moonshot_stream(
        [
            None,
            {"choices": [None]},
            {"choices": [{"delta": {"content": "hi", "tool_calls": None}, "finish_reason": None}]},
            {"choices": [{"delta": {"tool_calls": [tc_null_args, tc_null_func, None]}, "finish_reason": None}]},
            {"choices": [{"delta": None, "finish_reason": "stop"}]},
        ],
        monkeypatch,
    )

    assert not any(c.get("error") for c in out), f"unexpected error chunks: {out}"
    assert _joined(out, "content") == "hi"
    assert _tool_calls(out) == [tc_null_args, tc_null_func]
    assert _finish_reasons(out) == ["stop"]


def test_null_tool_function_from_moonshot_is_accepted_by_the_agent(monkeypatch):
    out = _moonshot_stream(
        [
            {"choices": [{"delta": {"tool_calls": [
                {"index": 0, "id": "call_1", "function": {"name": "read", "arguments": '{"path": "a"}'}},
            ]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": None}]}, "finish_reason": "tool_calls"}]},
        ],
        monkeypatch,
    )
    model = SimpleNamespace(model="m", call_stream=lambda request: iter(out))
    executor = AgentStreamExecutor(agent=None, model=model, system_prompt="", tools=[])

    _, tool_calls, _ = executor._call_llm_stream(retry_on_empty=False, max_retries=0)

    assert [(t["name"], t["arguments"]) for t in tool_calls] == [("read", {"path": "a"})]
