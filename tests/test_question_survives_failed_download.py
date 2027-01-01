# encoding:utf-8
"""A question sent with a file is answered even when the file cannot be loaded.

Telegram, Slack and Discord dropped the whole message, text included, so the user
got no reply at all. The agent now gets the text and is told which file is missing,
as on Feishu and QQ.
"""
import asyncio
from types import SimpleNamespace

import pytest

from channel.discord.discord_channel import DiscordChannel
from channel.file_cache import get_file_cache
from channel.slack.slack_channel import SlackChannel
from channel.telegram.telegram_channel import TelegramChannel
from common.expired_dict import ExpiredDict
from common.media_download import MAX_FILE_BYTES


def _bare(cls):
    channel = cls.__wrapped__.__new__(cls.__wrapped__)
    channel._received_msgs = ExpiredDict(60)
    channel.sent = []
    channel._compose_context = lambda ctype, content, **kwargs: channel.sent.append(content)
    return channel


def _slack(text, files, is_group=False):
    channel = _bare(SlackChannel)
    channel.bot_user_id = "UBOT"
    channel._bot_threads = ExpiredDict(60)
    lost = {name for name, ok in files if not ok}
    channel._download_file = lambda url, name: None if name in lost else f"/tmp/{name}"
    event = {
        "channel": "C1", "ts": "1.1", "user": "U1", "text": text.replace("@bot", "<@UBOT>"),
        "files": [{"name": name, "url_private": f"https://files.slack.test/{name}",
                   "mimetype": "application/pdf"} for name, _ in files],
    }
    channel._handle_event(event, is_group=is_group)
    return channel.sent


def _discord(text, files, is_group=False):
    channel = _bare(DiscordChannel)
    bot = SimpleNamespace(id=1)
    channel._client = SimpleNamespace(user=bot)
    channel.bot_user_id = "1"

    async def download(attachment, name):
        return f"/tmp/{name}"

    channel._download_attachment = download
    message = SimpleNamespace(
        id=10, channel=SimpleNamespace(id=3), guild=SimpleNamespace(id=4) if is_group else None,
        author=SimpleNamespace(id=2, bot=False, name="u", display_name="u"),
        content=text.replace("@bot", "<@1>"), mentions=[bot], reference=None, created_at=None,
        attachments=[SimpleNamespace(id=i, filename=name, content_type="application/pdf",
                                     size=1 if ok else MAX_FILE_BYTES + 1)
                     for i, (name, ok) in enumerate(files)],
    )
    asyncio.run(channel._on_message(message))
    return channel.sent


def _telegram(text, files, is_group=False):
    channel = _bare(TelegramChannel)
    channel.bot_username = "bot"
    (name, ok), = files

    class Bot:
        async def get_file(self, file_id):
            if not ok:
                raise RuntimeError("File is too big")

            async def download_to_drive(custom_path):
                pass

            return SimpleNamespace(download_to_drive=download_to_drive)

    channel._bot = Bot()
    message = SimpleNamespace(
        message_id=5, date=None, text=None, caption=text, photo=None, voice=None, audio=None,
        video=None, video_note=None, reply_to_message=None, entities=None,
        caption_entities=None,
        document=SimpleNamespace(file_id="F1", file_name=name, mime_type="application/pdf"),
    )
    user = SimpleNamespace(id=2, full_name="u", username="u")
    update = SimpleNamespace(
        effective_message=message, effective_user=user,
        effective_chat=SimpleNamespace(id=3, type="group" if is_group else "private", title="g"),
    )
    channel._is_mentioned = lambda *_: True
    asyncio.run(channel._on_message(update, None))
    return channel.sent


@pytest.fixture(autouse=True)
def _empty_cache():
    yield
    for session_id in ("slack_user_U1", "slack_channel_C1", "discord_user_2", "discord_channel_3"):
        get_file_cache().clear(session_id)


every_channel = pytest.mark.parametrize("deliver", [_slack, _discord, _telegram],
                                        ids=["slack", "discord", "telegram"])


@every_channel
def test_text_reaches_the_agent_without_its_file(deliver):
    assert deliver("summarise this", [("big.pdf", False)]) == [
        "summarise this\n[file download failed: big.pdf]"]


@every_channel
def test_mention_is_still_stripped_in_a_group(deliver):
    assert deliver("@bot summarise this", [("big.pdf", False)], is_group=True) == [
        "summarise this\n[file download failed: big.pdf]"]


@pytest.mark.parametrize("deliver", [_slack, _discord], ids=["slack", "discord"])
def test_missing_file_is_named_next_to_the_others(deliver):
    assert deliver("compare these", [("a.pdf", True), ("big.pdf", False)]) == [
        "compare these\n[file: /tmp/a.pdf]\n[file download failed: big.pdf]"]


@every_channel
def test_file_without_text_stays_silent(deliver):
    assert deliver("", [("big.pdf", False)]) == []
