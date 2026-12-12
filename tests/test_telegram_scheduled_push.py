"""An unavailable Telegram bot must not consume a reminder."""
from unittest.mock import Mock, patch

import pytest

from agent.tools.scheduler import integration
from bridge.reply import Reply, ReplyType
from channel.telegram.telegram_channel import TelegramChannel


@pytest.fixture
def channel():
    cls = TelegramChannel.__wrapped__
    instance = cls.__new__(cls)
    instance._loop = Mock()
    instance._loop.is_running.return_value = True
    instance._bot = object()
    instance._async_send = Mock()
    return instance


def _run(channel):
    action = {"type": "send_message", "content": "Meeting", "channel_type": "telegram",
              "receiver": "-10042", "instance_id": "bot-b"}
    with patch.object(integration, "_resolve_delivery_channel", return_value=channel) as resolve, \
            patch.object(integration, "_record_scheduler_run", return_value=None) as record, \
            patch.object(integration, "_execute_send_message", return_value=True) as send:
        result = integration._run_scheduled_task({"id": "task", "action": action}, None, "agent")
    resolve.assert_called_once_with("telegram", "bot-b", "-10042")
    return result, record.call_count, send.call_count


@pytest.mark.parametrize("missing", ["_bot", "_loop"])
def test_startup_defers_without_opening_a_run_and_recovers(channel, missing):
    ready = getattr(channel, missing)
    setattr(channel, missing, None)
    assert _run(channel) == (False, 0, 0)
    setattr(channel, missing, ready)
    assert _run(channel) == (True, 1, 1)


def test_stopped_event_loop_defers_delivery(channel):
    channel._loop.is_running.return_value = False
    assert _run(channel) == (False, 0, 0)


def test_bot_unavailable_after_readiness_check_cannot_report_success(channel):
    assert channel.is_ready_for_delivery()
    channel._bot = None
    with pytest.raises(RuntimeError, match="not ready"):
        channel.send(Reply(ReplyType.TEXT, "Meeting"), {"telegram_chat_id": 42})
    channel._async_send.assert_not_called()
