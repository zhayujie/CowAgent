"""The stream parser must accept every common reasoning field name."""
# encoding:utf-8
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.step_writer import StepWriter
from agent.memory.conversation_store import ConversationStore


def _make_executor(chunks, events, thinking_enabled=True, **options):
    class _Model:
        model = "test-model"

        def call_stream(self, request):
            for chunk in chunks:
                yield chunk

    class _Exec(AgentStreamExecutor):
        def _is_thinking_enabled(self):
            return thinking_enabled

        def _trim_messages(self):
            return None

        def _validate_and_fix_messages(self):
            return None

        def _catalog_max_output_tokens(self):
            return 16

        def _filter_think_tags(self, text):
            return text

    return _Exec(
        agent=SimpleNamespace(),
        model=_Model(),
        system_prompt="",
        tools=[],
        max_turns=2,
        messages=[],
        on_event=events.append,
        **options,
    )


@pytest.mark.parametrize(("finish_reason", "show_notice", "expect_notice"), [
    ("length", True, True),
    ("max_tokens", True, True),
    ("stop", True, False),
    ("length", False, False),
])
def test_output_limit_notice_is_visible_only_in_chat(
    monkeypatch, tmp_path, finish_reason, show_notice, expect_notice,
):
    monkeypatch.setattr("agent.protocol.agent_stream._t", lambda zh, en: en)
    text = "The first two items are"
    notice = "\n\n[The reply reached the model's output limit and is incomplete.]"
    events = []
    store = ConversationStore(tmp_path / "history.db")
    writer = StepWriter(lambda messages: store.append_messages("session", messages))

    def on_event(event):
        if event["type"] == "turn_end":
            writer.step()
        events.append(event)

    executor = _make_executor([
        {"choices": [{"delta": {"content": text}}]},
        {"choices": [{"delta": {}, "finish_reason": finish_reason}]},
    ], events, show_output_limit_notice=show_notice)
    executor.on_event = on_event
    writer.bind(executor)

    expected = text + notice if expect_notice else text
    assert executor.run_stream("List the items.") == expected
    assert "".join(
        event["data"]["delta"] for event in events if event["type"] == "message_update"
    ) == expected
    assert events[-1]["type"] == "agent_end"
    assert events[-1]["data"]["final_response"] == expected
    truncated = finish_reason in ("length", "max_tokens")
    assert events[-1]["data"]["output_truncated"] is truncated
    assert "extras" not in executor.messages[-1]
    assert executor.messages[-1]["content"] == [{"type": "text", "text": text}]
    reply = store.load_history_page("session")["messages"][-1]
    assert reply["content"] == text
    assert reply.get("extras", {}).get("output_truncated", False) is truncated


def _reasoning_updates(events):
    return [
        e["data"]["delta"]
        for e in events
        if e.get("type") == "reasoning_update"
    ]


def test_reasoning_field_is_routed_to_the_thinking_channel():
    events = []
    executor = _make_executor(
        [
            {"choices": [{"delta": {"reasoning": "let me "}}]},
            {"choices": [{"delta": {"reasoning": "count"}}]},
            {"choices": [{"delta": {"content": "42"}}]},
        ],
        events,
    )

    text, tool_calls, _ = executor._call_llm_stream(retry_on_empty=False)

    assert text == "42"
    assert tool_calls == []
    assert _reasoning_updates(events) == ["let me ", "count"]

    assistant = executor.messages[-1]
    thinking = [b for b in assistant["content"] if b["type"] == "thinking"]
    assert thinking and thinking[0]["thinking"] == "let me count"
    visible = [b["text"] for b in assistant["content"] if b["type"] == "text"]
    assert visible == ["42"]


def test_reasoning_content_still_wins_over_reasoning():
    events = []
    executor = _make_executor(
        [
            {"choices": [{"delta": {
                "reasoning_content": "preferred",
                "reasoning": "ignored",
            }}]},
            {"choices": [{"delta": {"content": "ok"}}]},
        ],
        events,
    )

    executor._call_llm_stream(retry_on_empty=False)

    assert _reasoning_updates(events) == ["preferred"]


def test_thinking_field_is_also_accepted():
    events = []
    executor = _make_executor(
        [
            {"choices": [{"delta": {"thinking": "hmm"}}]},
            {"choices": [{"delta": {"content": "done"}}]},
        ],
        events,
    )

    executor._call_llm_stream(retry_on_empty=False)

    assert _reasoning_updates(events) == ["hmm"]


def test_list_shaped_reasoning_does_not_crash():
    events = []
    executor = _make_executor(
        [
            {"choices": [{"delta": {"reasoning": [
                {"type": "reasoning", "reasoning": "block one"},
                {"type": "reasoning", "reasoning": " block two"},
            ]}}]},
            {"choices": [{"delta": {"content": "answer"}}]},
        ],
        events,
    )

    text, _, _ = executor._call_llm_stream(retry_on_empty=False)

    assert text == "answer"
    assert _reasoning_updates(events) == ["block one block two"]

def test_non_string_reasoning_is_ignored():
    events = []
    executor = _make_executor(
        [
            {"choices": [{"delta": {"thinking": {"type": "enabled"}}}]},
            {"choices": [{"delta": {"content": "answer"}}]},
        ],
        events,
    )

    text, _, _ = executor._call_llm_stream(retry_on_empty=False)

    assert text == "answer"
    assert _reasoning_updates(events) == []
