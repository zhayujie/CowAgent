# encoding:utf-8
"""ChatChannel._extract_and_send_images on bare media URLs inside CJK text.

Chinese replies put no space after a URL: "图1：https://a.com/1.png，图2：
https://a.com/2.png". The bare-URL pattern used [^\\s]+, so the fullwidth comma
and the second URL were captured into the first one: a broken URL was sent and
the second image was lost.
"""
import pytest

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as mod


@pytest.fixture
def sent(monkeypatch):
    ch = mod.ChatChannel.__new__(mod.ChatChannel)
    out = []
    monkeypatch.setattr(ch, "_send", lambda reply, context, retry_cnt=0: out.append(reply))
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    ch._out = out
    return ch


def _media_urls(ch, text):
    ch._extract_and_send_images(Reply(ReplyType.TEXT, text), Context(ContextType.TEXT, "hi"))
    return [r.content for r in ch._out if r.type in (ReplyType.IMAGE_URL, ReplyType.VIDEO_URL)]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("图1：https://a.com/1.png，图2：https://a.com/2.png",
         ["https://a.com/1.png", "https://a.com/2.png"]),
        ("看这张https://a.com/1.jpg。再看https://a.com/2.webp。",
         ["https://a.com/1.jpg", "https://a.com/2.webp"]),
        ("（https://a.com/1.png）和（https://a.com/2.gif）",
         ["https://a.com/1.png", "https://a.com/2.gif"]),
        ("الصورة https://a.com/1.png، والثانية https://a.com/2.png",
         ["https://a.com/1.png", "https://a.com/2.png"]),
        ("视频：https://a.com/v.mp4，封面：https://a.com/c.jpg",
         ["https://a.com/c.jpg", "https://a.com/v.mp4"]),
        # Letters and digits in the fullwidth/CJK blocks stay part of the name.
        ("https://a.com/１月.png", ["https://a.com/１月.png"]),
        ("https://a.com/ﾃｽﾄ.png", ["https://a.com/ﾃｽﾄ.png"]),
        ("https://a.com/人々.png", ["https://a.com/人々.png"]),
        # Curly quotes and the ellipsis also end a URL.
        ("https://a.com/1.png\u201c和\u201dhttps://a.com/2.png",
         ["https://a.com/1.png", "https://a.com/2.png"]),
        ("https://a.com/1.png\u2026https://a.com/2.png",
         ["https://a.com/1.png", "https://a.com/2.png"]),

    ],
)
def test_bare_media_urls_stop_at_cjk_punctuation(sent, text, expected):
    assert sorted(_media_urls(sent, text)) == sorted(expected)
