"""A reply that is only thinking must not be sent back to the model.

A thinking model can spend its whole output budget on reasoning, or stop after
it. The history keeps that reply so its thinking can be shown, but a provider
receives it as an assistant message without content. Kimi, for one, rejects
the request, and with the reply in the history every later one as well.
"""

import copy
from types import SimpleNamespace

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from models.chatgpt.chat_gpt_bot import ChatGPTBot
from models.claudeapi.claude_api_bot import ClaudeAPIBot
from models.deepseek.deepseek_bot import DeepSeekBot
from models.moonshot.moonshot_bot import MoonshotBot

THINK = {"reasoning_content": "hm"}
SIGNED_THINK = {"_claude_content_blocks": [{"type": "thinking", "thinking": "hm", "signature": "sig"}]}
BLANK = {"reasoning_content": "hm", "content": "\n\n"}
CALL = {"reasoning_content": "look it up", "tool_calls": [
    {"index": 0, "id": "call-1", "function": {"name": "check", "arguments": "{}"}}]}


class _Model:
    model = "test"

    def __init__(self, *deltas):
        self.deltas = list(deltas)
        self.requests = []

    def call_stream(self, request):
        self.requests.append(copy.deepcopy(request.messages))
        delta = self.deltas.pop(0)
        yield {"choices": [{"delta": delta, "finish_reason": "tool_calls" if "tool_calls" in delta else "stop"}]}


@pytest.fixture
def ask(monkeypatch):
    monkeypatch.setattr("agent.tools.ToolManager", lambda: None)
    monkeypatch.setattr("agent.plugin.sync_tools_into_agent", lambda *a, **k: None)
    monkeypatch.setattr(AgentStreamExecutor, "_trim_messages", lambda self: None)
    history = []

    def run(model, text):
        agent = SimpleNamespace(name="a", messages=history, tools=[], memory_manager=None)
        executor = AgentStreamExecutor(agent=agent, model=model, system_prompt="", tools=[], messages=history)
        monkeypatch.setattr(executor, "_execute_tool", lambda call: {
            "status": "success", "result": "ok", "execution_time": 0})
        answer = executor.run_stream(text)
        history[:] = executor.messages
        return answer
    run.history = history
    return run


def _user(text):
    return {"role": "user", "content": [{"type": "text", "text": text}]}


def _kinds(messages):
    return [(m["role"], [b["type"] for b in m["content"]]) for m in messages]


@pytest.mark.parametrize("empty, attempts", [(THINK, 2), (SIGNED_THINK, 2), (BLANK, 1)])
def test_the_next_message_is_sent_without_the_empty_reply(ask, empty, attempts):
    ask(_Model(*[empty] * attempts), "hard question")
    model = _Model({"content": "hello"})

    assert ask(model, "hi") == "hello"
    assert model.requests == [[_user("hard question"), _user("hi")]]


def test_the_history_keeps_the_thinking(ask):
    ask(_Model(THINK, THINK), "hard question")
    ask(_Model({"content": "hello"}), "hi")

    assert ask.history[1] == {"role": "assistant", "content": [{"type": "thinking", "thinking": "hm"}]}


def test_the_request_for_an_answer_after_tools_leaves_it_out(ask):
    model = _Model(CALL, THINK, THINK, {"content": "done"})

    assert ask(model, "check it") == "done"
    assert _kinds(model.requests[-1]) == [
        ("user", ["text"]), ("assistant", ["thinking", "tool_use"]), ("user", ["tool_result"]), ("user", ["text"])]


def test_thinking_next_to_text_or_a_tool_call_is_still_sent(ask):
    ask(_Model(CALL, {"reasoning_content": "easy", "content": "done"}), "check it")
    model = _Model({"content": "hello"})
    ask(model, "hi")

    assert _kinds(model.requests[0]) == [
        ("user", ["text"]), ("assistant", ["thinking", "tool_use"]), ("user", ["tool_result"]),
        ("assistant", ["thinking", "text"]), ("user", ["text"])]


@pytest.mark.parametrize("convert", [
    lambda messages: MoonshotBot._convert_messages_to_openai_format(None, messages),
    lambda messages: DeepSeekBot._convert_messages_to_openai_format(None, messages),
    lambda messages: ChatGPTBot._convert_messages_to_openai_format(None, messages),
    lambda messages: [ClaudeAPIBot._sanitize_message(m) for m in messages],
], ids=["moonshot", "deepseek", "openai", "claude"])
def test_no_provider_gets_an_empty_assistant_message(ask, convert):
    ask(_Model(THINK, THINK), "hard question")
    model = _Model({"content": "hello"})
    ask(model, "hi")

    assert all(m.get("content") or m.get("tool_calls") for m in convert(model.requests[0]))
