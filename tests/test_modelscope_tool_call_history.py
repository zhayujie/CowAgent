# encoding:utf-8
"""ModelScope must send tool-call history in the OpenAI shape.

The agent keeps history as Claude-style blocks: an assistant ``tool_use`` and a
user ``tool_result``. ModelScope speaks the OpenAI protocol, so the next request
has to carry them as assistant ``tool_calls`` plus a ``role: "tool"`` message
with the matching ``tool_call_id``. Flattening them into plain text left the
model with no record that it had called a tool.
"""

import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models.modelscope.modelscope_bot import ModelScopeBot  # noqa: E402


def _bot():
    bot = ModelScopeBot.__new__(ModelScopeBot)
    bot.args = {"model": "Qwen/Qwen3-8B"}
    bot.api_key = "test-key"
    bot.base_url = "https://example.invalid/v1"
    return bot


def _sent_messages(history):
    response = MagicMock(status_code=500, text="stop here")
    with patch("models.modelscope.modelscope_bot.requests.post", return_value=response) as post:
        list(_bot()._handle_stream_response(MagicMock(messages=history), {"model": "Qwen/Qwen3-8B"}))
    return post.call_args.kwargs["json"]["messages"]


HISTORY = [
    {"role": "user", "content": "list the files"},
    {"role": "assistant", "content": [
        {"type": "text", "text": "Let me look."},
        {"type": "tool_use", "id": "call_1", "name": "ls", "input": {"path": "."}},
    ]},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "call_1", "content": "a.txt"},
    ]},
]


def test_tool_use_is_sent_as_assistant_tool_calls():
    assistant = _sent_messages(HISTORY)[1]

    assert assistant["role"] == "assistant"
    assert assistant["content"] == "Let me look."
    assert assistant["tool_calls"] == [{
        "id": "call_1",
        "type": "function",
        "function": {"name": "ls", "arguments": '{"path": "."}'},
    }]


def test_tool_result_is_sent_as_a_tool_message():
    tool = _sent_messages(HISTORY)[2]

    assert tool == {"role": "tool", "tool_call_id": "call_1", "content": "a.txt"}


def test_plain_messages_are_unchanged():
    messages = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hi"}]

    assert _sent_messages(messages) == messages
