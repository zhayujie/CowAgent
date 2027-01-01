"""Replies are Markdown; Slack gets them in its own markup."""
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType
from channel.slack.slack_channel import SlackChannel


def _send(text):
    calls = []
    cls = SlackChannel.__wrapped__
    ch = cls.__new__(cls)
    ch._client = SimpleNamespace(chat_postMessage=lambda **kwargs: calls.append(kwargs["text"]))
    ch.send(Reply(ReplyType.TEXT, text), {"receiver": "C1"})
    return calls


@pytest.mark.parametrize("text, expected", [
    ("**Done.** See *this* and ~~that~~", "*Done.* See _this_ and ~that~"),
    ("***both*** and **a *b* c** and **a *b***", "*_both_* and *a _b_ c* and *a _b_*"),
    ("## Summary\n### **R&D** ##\ntext", "*Summary*\n*R&amp;D*\ntext"),
    ("* **one**: a\n  * two\n- three\n> **q**", "• *one*: a\n  • two\n- three\n> *q*"),
    # Slack needs a space next to a marker that touches a letter.
    ("这是**重点**内容", "这是\u200b*重点*\u200b内容"),
])
def test_text_formatting(text, expected):
    assert _send(text) == [expected]


@pytest.mark.parametrize("text, expected", [
    ("[docs](https://example.com/a_b?x=1&y=2)", "<https://example.com/a_b?x=1&amp;y=2|docs>"),
    ('**[the `x` page](https://example.com/f_(y) "title")**', "*<https://example.com/f_(y)|the `x` page>*"),
    ("![chart](https://example.com/c.png)", "<https://example.com/c.png|chart>"),
    ("**https://example.com/a**b**", "*https://example.com/a*\u200bb**"),
    ("[local](notes/a.md)", "[local](notes/a.md)"),
])
def test_links(text, expected):
    assert _send(text) == [expected]


@pytest.mark.parametrize("text, expected", [
    ("```python\n# note\nf(**kw)\n```", "```python\n# note\nf(**kw)\n```"),
    ("~~~\n**a**\n~~~\n**b**", "```\n**a**\n```\n*b*"),
    ("````md\n```\n**a**\n```\n````", "````md\n```\n**a**\n```\n````"),
    ("**cut off**\n```python\n# note **a**", "*cut off*\n```python\n# note **a**"),
    ("use `**kwargs` and `[a](https://b.c)`", "use `**kwargs` and `[a](https://b.c)`"),
])
def test_code_is_left_alone(text, expected):
    assert _send(text) == [expected]


@pytest.mark.parametrize("text", [
    "2 ** 10 and 2 * 3 * 4",
    "call f(*args, **kwargs)",
    "* * *",
    "#hashtag and snake_case_name",
    "*",
])
def test_plain_text_is_left_alone(text):
    assert _send(text) == [text]


def test_long_reply_keeps_code_and_formatting_in_every_part():
    code = "\n".join(f"x{i} = f(**kw)" for i in range(400))
    parts = _send(f"**before**\n```python\n{code}\n```\n**after**")
    assert len(parts) > 1
    assert parts[0].startswith("*before*\n```python\nx0")
    assert parts[-1].endswith("\n```\n*after*")
    for part in parts:
        assert part.count("```") == 2
