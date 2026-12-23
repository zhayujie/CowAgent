"""TelegramChannel.send() must raise instead of returning silently on missing target or remote media download failure."""
import asyncio
import threading
from unittest.mock import Mock

import pytest

from bridge.reply import Reply, ReplyType
from channel.telegram import telegram_channel as mod
from common import state_dir


@pytest.fixture
def loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _channel(loop, tmp_path, monkeypatch):
    monkeypatch.setattr(state_dir, "tmp_dir", lambda *a, **k: tmp_path)
    cls = mod.TelegramChannel.__wrapped__
    ch = cls.__new__(cls)
    ch._loop = loop
    ch._bot = object()
    ch._async_send = Mock()
    return ch


def test_missing_chat_id_and_receiver_raises(loop, tmp_path, monkeypatch):
    ch = _channel(loop, tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="chat_id"):
        ch.send(Reply(ReplyType.TEXT, "hello"), {})

    ch._async_send.assert_not_called()


@pytest.mark.parametrize("reply_type", [ReplyType.FILE, ReplyType.VIDEO])
def test_remote_media_download_failure_raises_without_leaking_url(loop, tmp_path, monkeypatch, reply_type):
    secret_url = "https://example.test/private/clip.mp4?token=super-secret-value"

    def fail_download(url, path, max_bytes, **kwargs):
        with open(path, "wb") as f:
            f.write(b"partial")
        raise ConnectionError(f"failed to fetch {url}")

    monkeypatch.setattr(mod, "download_to_file", fail_download)
    ch = _channel(loop, tmp_path, monkeypatch)

    with pytest.raises(RuntimeError, match="failed to fetch remote file") as exc_info:
        ch.send(Reply(reply_type, secret_url), {"telegram_chat_id": 42})

    assert "super-secret-value" not in str(exc_info.value)
    assert "example.test" not in str(exc_info.value)
    ch._async_send.assert_not_called()
    assert list(tmp_path.iterdir()) == []
