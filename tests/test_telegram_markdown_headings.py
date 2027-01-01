import asyncio
from unittest.mock import AsyncMock

import pytest

from channel.telegram.telegram_channel import TelegramChannel
from channel.telegram.telegram_markdown import to_telegram_html


@pytest.mark.parametrize(
    "markdown, expected",
    [
        ("## Summary ###", "<b>Summary</b>"),
        ("# **Update**\t##  \r\nNext", "<b><b>Update</b></b>\nNext"),
        ("## C# ##", "<b>C#</b>"),
        ("## ##", ""),
        ("## C#", "<b>C#</b>"),
        ("## Issue #42", "<b>Issue #42</b>"),
        ("## Use `##`", "<b>Use <code>##</code></b>"),
        ("## A # B", "<b>A # B</b>"),
        ("## Title # #", "<b>Title #</b>"),
        ("## Text\u00a0##", "<b>Text\u00a0##</b>"),
        ("##\u00a0##", "<b>##</b>"),
        (r"## Keep \##", r"<b>Keep \##</b>"),
        ("#\u00a0Heading ##", "<b>Heading ##</b>"),
        ("##\u00a0 ##", "<b>##</b>"),
        ("\t# ##", "<b>##</b>"),
        ("   ###\tTitle ###", "<b>Title</b>"),
        ("Plain text ##", "Plain text ##"),
    ],
)
def test_heading_closing_markers(markdown, expected):
    assert to_telegram_html(markdown) == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("# " + "x" * 3996 + " #42", ["<b>" + "x" * 3996 + " #</b>", "42"]),
        ("x" * 4000 + "# ##", ["x" * 4000, "<b>##</b>"]),
        ("Intro\n# " + "x" * 3996 + " #", ["Intro", "<b>" + "x" * 3996 + "</b>"]),
    ],
    ids=["split-issue-number", "split-before-hashes", "complete-final-line"],
)
def test_heading_markers_at_message_boundaries(text, expected):
    channel_cls = TelegramChannel.__wrapped__
    channel = channel_cls.__new__(channel_cls)
    channel._bot = AsyncMock()

    asyncio.run(channel._send_text(text, 42, None))

    sent = channel._bot.send_message.await_args_list
    assert [call.kwargs["text"] for call in sent] == expected
