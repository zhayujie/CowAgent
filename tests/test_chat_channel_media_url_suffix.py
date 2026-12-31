# encoding:utf-8
"""ChatChannel._extract_and_send_images on media URLs that go on after the file extension.

The Markdown and HTML patterns take the whole link. The bare-URL patterns run
over the same text and used to stop at the extension, so an image with a query
string was sent twice, the second time from a URL without it. For a signed link
that second URL answers 403, and a signed link in plain text had no other URL.
"""
import pytest

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as mod

SIGNED = "https://o.com/1.png?Expires=1798000000&OSSAccessKeyId=LTAI5t&Signature=a%2Fb%3D"
SIGNED_VIDEO = "https://o.com/clip.mp4?Expires=1798000000&Signature=a%2Fb%3D"


@pytest.fixture
def extract(monkeypatch):
    """Run the extraction on a text and return the media replies it sends."""
    ch = mod.ChatChannel.__new__(mod.ChatChannel)
    sent = []
    monkeypatch.setattr(ch, "_send", lambda reply, context, retry_cnt=0: sent.append(reply))
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    def run(text):
        ch._extract_and_send_images(Reply(ReplyType.TEXT, text), Context(ContextType.TEXT, "hi"))
        return [r for r in sent if r.type != ReplyType.TEXT]

    return run


@pytest.mark.parametrize("url", [
    SIGNED,
    "https://i.com/cat.jpeg?auto=compress&cs=tinysrgb&w=1260",
    "https://i.com/cat.png#pic_center",
    # The extension is inside the query, or in a path that goes on.
    "https://i.com/_next/image?url=%2Fcat.png&w=1080&q=75",
    "https://i.com/images/Cat.png/revision/latest?cb=20200101",
    "https://i.com/cat.jpg!small",
    "https://i.com/cat.jpg@!w800",
    # A video in the query doesn't make it one.
    "https://i.com/cover.jpg?video=clip.mp4",
])
@pytest.mark.parametrize("form", ["![cat]({})", '<img src="{}">', "[图片: {}]", "[cat]({})", "看图：{}，如上"])
def test_a_linked_image_is_sent_once_with_its_whole_url(extract, form, url):
    assert [(r.type, r.content) for r in extract(form.format(url))] == [(ReplyType.IMAGE_URL, url)]


@pytest.mark.parametrize("text, expected", [
    # Text right after the URL is not part of it.
    (f"图片{SIGNED}请查收", [SIGNED]),
    ("See https://o.com/1.png?w=8. Or https://o.com/2.png?w=8, not (https://o.com/3.png?w=8)!",
     ["https://o.com/1.png?w=8", "https://o.com/2.png?w=8", "https://o.com/3.png?w=8"]),
    ("**https://o.com/1.png?w=8** `https://o.com/2.png?w=8`",
     ["https://o.com/1.png?w=8", "https://o.com/2.png?w=8"]),
    ("Is it https://o.com/1.png? Or https://o.com/2.png! 给你https://o.com/3.png~",
     ["https://o.com/1.png", "https://o.com/2.png", "https://o.com/3.png"]),
    # Images that differ only in their query are different images.
    ("![1](https://o.com/page.png?n=1) ![2](https://o.com/page.png?n=2)",
     ["https://o.com/page.png?n=1", "https://o.com/page.png?n=2"]),
])
def test_what_follows_the_extension(extract, text, expected):
    assert [r.content for r in extract(text)] == expected


@pytest.mark.parametrize("url", [
    "https://o.com/clip.mp4",
    SIGNED_VIDEO,
    # An image in the query doesn't make it one.
    "https://o.com/clip.mp4?poster=%2Fcover.jpg&t=1",
])
@pytest.mark.parametrize("form", [
    '<video src="{}"></video>', "[视频: {}]", "[clip]({})", "视频：{}。",
    # Markdown has no syntax for videos, so replies use the one for images.
    "![clip]({})", '<img src="{}">',
])
def test_a_linked_video_is_sent_once_and_named_after_its_file(extract, form, url):
    assert [(r.type, r.content, r.file_name) for r in extract(form.format(url))] == [
        (ReplyType.VIDEO_URL, url, "clip.mp4")]


def test_a_local_video_in_image_syntax_is_sent_as_a_video(extract, tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.touch()
    assert [(r.type, r.content, r.file_name) for r in extract(f"![clip]({clip.as_posix()})")] == [
        (ReplyType.VIDEO, f"file://{clip.as_posix()}", "clip.mp4")]


@pytest.mark.parametrize("form", ["[视频: {}]", '<video src="{}"></video>'])
def test_an_image_in_video_syntax_is_sent_once_as_an_image(extract, form):
    url = "https://i.com/cat.gif"
    assert [(r.type, r.content) for r in extract(form.format(url))] == [(ReplyType.IMAGE_URL, url)]


def test_a_link_with_a_video_only_in_its_query_is_sent_as_both(extract):
    # The path doesn't tell whether this is an image or a video, so neither is dropped.
    url = "https://o.com/play?file=clip.mp4&token=1"
    assert [(r.type, r.content) for r in extract(f"![clip]({url})")] == [
        (ReplyType.IMAGE_URL, url), (ReplyType.VIDEO_URL, url)]


FENCE = "```"


@pytest.mark.parametrize("text", [
    f"这样插入图片：\n\n{FENCE}markdown\n![示例](https://example.com/a.jpg)\n{FENCE}\n",
    f'{FENCE}html\n<img src="https://example.com/a.jpg">\n<video src="https://example.com/b.mp4"></video>\n{FENCE}',
    f'{FENCE}json\n{{"cover": "https://example.com/a.jpg"}}\n{FENCE}',
    "~~~sh\ncurl -O https://example.com/a.jpg\n~~~",
    "用 `![示例](https://example.com/a.jpg)` 或 `<img src=\"https://example.com/a.jpg\">` 插入图片",
])
def test_media_in_a_code_example_is_not_sent(extract, text):
    assert extract(text) == []


@pytest.mark.parametrize("text, expected", [
    (f"![a](https://o.com/1.png)\n{FENCE}md\n![b](https://o.com/2.png)\n{FENCE}\n![c](https://o.com/3.png)",
     ["https://o.com/1.png", "https://o.com/3.png"]),
    # A code block or span that is just links is how a link is given to copy.
    (f"图片链接：\n{FENCE}\nhttps://o.com/1.png?w=8\nhttps://o.com/2.png\n{FENCE}",
     ["https://o.com/1.png?w=8", "https://o.com/2.png"]),
    ("图片链接：`https://o.com/1.png`", ["https://o.com/1.png"]),
])
def test_media_around_code_and_bare_links_in_code_are_still_sent(extract, text, expected):
    assert [r.content for r in extract(text)] == expected
