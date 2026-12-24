"""A model call that breaks mid-answer is retried from the start.

The channels must drop the text of the failed attempt, or the user sees it twice.
"""
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.protocol import agent_stream
from agent.protocol.agent import Agent
from agent.protocol.models import LLMModel
from agent.tools.base_tool import BaseTool, ToolResult
from bridge.agent_event_handler import AgentEventHandler
from bridge.context import Context, ContextType
from channel.dingtalk.dingtalk_stream_card import DingTalkCardStreamer
from channel.feishu.feishu_channel import FeiShuChanel
from channel.feishu.feishu_progress_card import FeishuProgressState
from channel.wecom_bot.wecom_bot_channel import WecomBotChannel

ANSWER = "Let me check the clock."


def _text(text):
    return {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]}


CALL = {"choices": [{"index": 0, "delta": {"tool_calls": [{
    "index": 0, "id": "c1", "type": "function", "function": {"name": "clock", "arguments": "{}"},
}]}, "finish_reason": "tool_calls"}]}


class _Model(LLMModel):
    """Breaks after a few words, then answers with a tool call, then finishes."""

    def __init__(self):
        super().__init__(model="fake")
        self.calls = [
            [_text("Let me check "), ConnectionError("Connection reset by peer")],
            [_text(ANSWER), CALL],
            [_text("12:00")],
        ]

    def call_stream(self, request):
        for chunk in self.calls.pop(0):
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk


class _Clock(BaseTool):
    name = "clock"
    description = "now"
    params = {"type": "object", "properties": {}}

    def execute(self, params):
        return ToolResult.success("12:00")


def _run(monkeypatch, on_event):
    monkeypatch.setattr(agent_stream, "time", SimpleNamespace(
        **{**vars(agent_stream.time), "sleep": lambda seconds: None}))
    agent = Agent(system_prompt="s", description="d", model=_Model(), tools=[_Clock()], max_steps=5)
    agent.get_full_system_prompt = lambda skill_filter=None: "s"
    assert agent.run_stream("time?", on_event=on_event) == "12:00"


def _wecom():
    cls = WecomBotChannel.__wrapped__
    channel = cls.__new__(cls)
    channel._stream_states = {}
    channel._callback_streams = {}
    channel._callback_lock = threading.RLock()
    channel._ws_send = lambda data: None
    channel._gen_req_id = lambda: "stream"
    return channel


def test_wecom_websocket(monkeypatch):
    channel = _wecom()
    _run(monkeypatch, channel._make_stream_callback("req"))
    assert channel._stream_states["req"]["committed"] == f"{ANSWER}\n\n---\n\n12:00"


def test_wecom_callback(monkeypatch):
    channel = _wecom()
    channel._callback_get_or_create_state("s1")
    _run(monkeypatch, channel._make_callback_stream_callback("s1"))
    assert channel._callback_streams["s1"]["committed"] == f"{ANSWER}\n\n---\n\n12:00"


def test_text_sent_before_a_tool_call(monkeypatch):
    sent = []
    channel = SimpleNamespace(_send=lambda reply, context: sent.append(reply.content))
    context = Context(ContextType.TEXT, "time?", {"channel": channel, "channel_type": "telegram"})
    _run(monkeypatch, AgentEventHandler(context=context).handle_event)
    assert sent == [ANSWER]


def test_feishu_progress_card(monkeypatch):
    state = FeishuProgressState()
    _run(monkeypatch, state.consume)
    assert state.display_text == f"{ANSWER}\n\n---\n\n12:00"


@pytest.mark.parametrize("style", ["progress", "plain"])
def test_feishu_channel(monkeypatch, style):
    cls = FeiShuChanel.__wrapped__
    channel = cls.__new__(cls)
    channel.feishu_domain = "https://open.feishu.cn"
    ok = MagicMock()
    ok.json.return_value = {"code": 0, "data": {"card_id": "card", "message_id": "msg"}}
    make = getattr(channel, f"_make_feishu_stream_callback_{style}")
    with patch("channel.feishu.feishu_channel.requests") as requests:
        requests.post.return_value = requests.put.return_value = requests.patch.return_value = ok
        _run(monkeypatch, make({"receiver": "ou_1", "receive_id_type": "open_id"}, "token"))
        sent = json.dumps([str(c) for c in requests.mock_calls], ensure_ascii=False)
    assert ANSWER in sent
    assert "Let me check Let me check" not in sent


def _dingtalk():
    return DingTalkCardStreamer(start_card=lambda: None, context={})


def test_dingtalk_card(monkeypatch):
    streamer = _dingtalk()
    monkeypatch.setattr(streamer, "_ensure_card", lambda: object())
    monkeypatch.setattr(streamer, "_enqueue_stream", lambda force: None)
    monkeypatch.setattr(streamer, "_submit", lambda *args, **kwargs: True)
    _run(monkeypatch, streamer.handle_event)
    assert streamer.committed == f"{ANSWER}\n\n---\n\n"


def test_retry_keeps_text_of_finished_messages(monkeypatch):
    """A steered reply ends its message early; a later retry must not wipe it."""
    streamer = _dingtalk()
    monkeypatch.setattr(streamer, "_ensure_card", lambda: object())
    monkeypatch.setattr(streamer, "_enqueue_stream", lambda force: None)
    state = FeishuProgressState()
    for kind, data in [
        ("message_start", {}), ("message_update", {"delta": "First. "}), ("message_end", {"steered": True}),
        ("message_start", {}), ("message_update", {"delta": "Sec"}),
        ("message_start", {}), ("message_update", {"delta": "Second."}),
    ]:
        streamer.handle_event({"type": kind, "data": data})
        state.consume({"type": kind, "data": data})
    assert streamer.current == state.current_text == "First. Second."
