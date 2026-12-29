"""Replies reach Slack with &, < and > escaped, so they show as written."""
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.slack.slack_channel import SlackChannel


def _send(reply):
    calls = []
    cls = SlackChannel.__wrapped__
    ch = cls.__new__(cls)
    ch._client = SimpleNamespace(
        chat_postMessage=lambda **kwargs: calls.append(kwargs["text"]),
        files_upload_v2=lambda **kwargs: calls.append(kwargs["initial_comment"]),
    )
    ch.send(reply, {"receiver": "C1"})
    return calls


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Use List<String> if a < b && b > c", "Use List&lt;String&gt; if a &lt; b &amp;&amp; b &gt; c"),
        ("```\n<!DOCTYPE html>\n<#include>\n```", "```\n&lt;!DOCTYPE html&gt;\n&lt;#include&gt;\n```"),
        ("std::vector<std::string>", "std::vector&lt;std::string&gt;"),
        ("Write &lt; for <", "Write &amp;lt; for &lt;"),
        ("https://example.com/?a=1&b=2", "https://example.com/?a=1&amp;b=2"),
    ],
)
def test_reply_text_is_escaped(text, expected):
    assert _send(Reply(ReplyType.TEXT, text)) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "Thanks <@U012AB3CD>, see <#C123ABC456|general>",
        "<!here> <!subteam^SAZ94GDB8> <!date^1392734382^{date}|today>",
        "<https://example.com/?a=1&b=2|the report> <mailto:bob@example.com|Bob>",
        "> quoted\n>> nested",
    ],
)
def test_slack_markup_is_kept(text):
    assert _send(Reply(ReplyType.TEXT, text)) == [text]


def test_file_caption_is_escaped():
    reply = Reply(ReplyType.FILE, "file:///tmp/report.txt")
    reply.text_content = "R&D <draft>"
    assert _send(reply) == ["R&amp;D &lt;draft&gt;"]
