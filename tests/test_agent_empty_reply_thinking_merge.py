# encoding:utf-8
"""An empty reply must not end up right before the reply that replaced it.

After a tool turn, an empty reply triggers the explicit-response prompt and one
more model call; the prompt is removed afterwards. On Claude the empty reply
still carries a signed thinking block, so removing the prompt alone left two
adjacent assistant messages. Claude merges them, and on the next user message
rejects the merged latest assistant message with "thinking blocks in the
latest assistant message cannot be modified" - on every later run of that
session, since the history stays as it is.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tests.test_agent_stream_max_turns import _CountingExecutor

RAISE = ("__raise__", [])


class _ThinkingExecutor(_CountingExecutor):
    """Every reply starts with signed thinking; a reply with nothing at all is
    not appended, the way the real stream handler behaves."""

    def _call_llm_stream(self, retry_on_empty=True):
        self.calls += 1
        text, names = self.script.pop(0)
        if text == RAISE[0]:
            raise RuntimeError("provider 401")
        calls = [{"id": f"call-{self.calls}-{n}", "name": n, "arguments": {}} for n in names]
        content = [{"type": "thinking", "thinking": f"step {self.calls}", "signature": "sig"}]
        if text:
            content.append({"type": "text", "text": text})
        content += [
            {"type": "tool_use", "id": c["id"], "name": c["name"], "input": {}} for c in calls
        ]
        self.messages.append({"role": "assistant", "content": content})
        return text, calls, "end_turn"


def _adjacent_assistants(messages):
    return [
        i for i in range(1, len(messages))
        if messages[i].get("role") == "assistant" and messages[i - 1].get("role") == "assistant"
    ]


def _has_text(message, text):
    return any(
        isinstance(b, dict) and b.get("type") == "text" and b.get("text") == text
        for b in message.get("content") or []
    )


class EmptyReplyThinkingMergeTest(unittest.TestCase):

    def test_the_empty_reply_is_dropped_once_an_answer_follows(self):
        executor = _ThinkingExecutor(
            script=[("", ["check"]), ("", []), ("no new mail", [])],
            max_turns=5,
        )

        response = executor.run_stream("check the inbox")

        self.assertEqual(response, "no new mail")
        messages = executor.agent.messages
        self.assertEqual(_adjacent_assistants(messages), [])
        self.assertTrue(_has_text(messages[-1], "no new mail"))
        # user query, tool_use, tool_result, answer
        self.assertEqual(len(messages), 4)

    def test_the_empty_reply_is_dropped_when_tools_follow(self):
        executor = _ThinkingExecutor(
            script=[("", ["check"]), ("", []), ("", ["check"]), ("done", [])],
            max_turns=5,
        )

        executor.run_stream("check the inbox")

        self.assertEqual(_adjacent_assistants(executor.agent.messages), [])

    def test_the_empty_reply_stays_when_nothing_follows_it(self):
        executor = _ThinkingExecutor(
            script=[("", ["check"]), ("", []), RAISE],
            max_turns=5,
        )

        with self.assertRaises(RuntimeError):
            executor.run_stream("check the inbox")

        messages = executor.agent.messages
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertEqual(messages[-1]["content"][0]["type"], "thinking")
        self.assertEqual(_adjacent_assistants(messages), [])

    def test_a_reply_with_text_is_never_dropped(self):
        executor = _ThinkingExecutor(
            script=[("", ["check"]), ("all good", [])],
            max_turns=5,
        )

        executor.run_stream("check the inbox")

        self.assertTrue(_has_text(executor.agent.messages[-1], "all good"))
        self.assertEqual(executor.calls, 2)


if __name__ == "__main__":
    unittest.main()
