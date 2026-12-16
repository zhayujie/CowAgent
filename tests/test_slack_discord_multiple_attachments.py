# encoding:utf-8
"""Every file of a multi-file Slack or Discord message reaches the agent.

Both channels parsed only the first attachment, so the other files of the same
message were silently dropped, with or without a caption.
"""
import asyncio
from types import SimpleNamespace

import pytest

from channel.discord.discord_channel import DiscordChannel
from channel.file_cache import get_file_cache
from channel.slack.slack_channel import SlackChannel
from common.expired_dict import ExpiredDict


def _bare(cls):
    channel = cls.__wrapped__.__new__(cls.__wrapped__)
    channel._received_msgs = ExpiredDict(60)
    channel.sent = []
    channel._compose_context = lambda ctype, content, **kwargs: channel.sent.append(content)
    return channel


def _slack(caption, names):
    channel = _bare(SlackChannel)
    channel.bot_user_id = "UBOT"
    channel._download_file = lambda url, name: f"/tmp/{name}"
    session_id = "slack_user_U1"
    files = [
        {"name": n, "url_private": f"https://files.slack.test/{n}",
         "mimetype": "image/png" if n.endswith(".png") else "application/pdf"}
        for n in names
    ]
    event = {"channel": "D1", "ts": f"1.{len(caption)}", "user": "U1", "text": caption, "files": files}
    return channel, session_id, lambda: channel._handle_event(event, is_group=False)


def _discord(caption, names):
    channel = _bare(DiscordChannel)
    channel._client = None
    channel.bot_user_id = "1"

    async def download(attachment, name):
        return f"/tmp/{name}"

    channel._download_attachment = download
    author = SimpleNamespace(id=2, bot=False, name="u", display_name="u")
    attachments = [
        SimpleNamespace(id=i, filename=n, size=1,
                        content_type="image/png" if n.endswith(".png") else "application/pdf")
        for i, n in enumerate(names)
    ]
    message = SimpleNamespace(
        id=10 + len(caption), channel=SimpleNamespace(id=3), author=author, guild=None,
        content=caption, attachments=attachments, created_at=None,
    )
    return channel, "discord_user_2", lambda: asyncio.run(channel._on_message(message))


@pytest.fixture(params=[_slack, _discord], ids=["slack", "discord"])
def build(request):
    yield request.param
    for session_id in ("slack_user_U1", "discord_user_2"):
        get_file_cache().clear(session_id)


def test_captioned_message_lists_every_file(build):
    channel, _, deliver = build("compare these", ["a.png", "b.pdf", "c.png"])

    deliver()

    assert channel.sent == ["compare these\n[image: /tmp/a.png]\n[file: /tmp/b.pdf]\n[image: /tmp/c.png]"]


def test_uncaptioned_message_caches_every_file(build):
    channel, session_id, deliver = build("", ["a.png", "b.pdf"])

    deliver()

    assert channel.sent == []
    assert get_file_cache().get(session_id) == [
        {"path": "/tmp/a.png", "type": "image"},
        {"path": "/tmp/b.pdf", "type": "file"},
    ]
