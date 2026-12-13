"""Scheduled DingTalk direct messages need the selected contact's staff ID."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from agent.guest import contacts, store
from agent.tools.scheduler import integration
from channel.dingtalk.dingtalk_channel import DingTalkChanel


@pytest.fixture
def channel(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "data_dir", lambda: str(tmp_path))
    cls = DingTalkChanel.__wrapped__
    ch = cls.__new__(cls)
    ch.instance_id = "bot"
    ch._creds = {}
    ch._robot_code = "robot"
    ch.send_single_message = Mock(return_value=True)
    ch.send_group_message = Mock(return_value=True)
    return ch


def _record(instance, staff_id, group=False):
    msg = SimpleNamespace(sender_staff_id=staff_id)
    ctx = {"receiver": "conversation", "session_id": "session", "msg": msg}
    contacts._record(ctx, DingTalkChanel.__wrapped__.__new__(DingTalkChanel.__wrapped__),
                     "dingtalk", instance, "sender", "Sam", group)


def _deliver(channel, **kwargs):
    action = dict(type="send_message", content="Meeting", channel_type="dingtalk",
                  instance_id="bot", receiver="conversation", **kwargs)
    with patch.object(integration, "_resolve_delivery_channel", return_value=channel), \
            patch.object(integration, "_remember_delivered_output") as remember:
        delivered = integration._execute_send_message({"id": "task", "action": action}, None)
    assert remember.called == delivered
    return delivered


def test_directory_recipient_resolves_within_the_selected_instance(channel, tmp_path):
    _record("bot", "staff-1")
    _record("other", "staff-2")
    directory = contacts.ContactRecipients(str(tmp_path / "legacy.json"))
    directory.remember("dingtalk", "conversation", instance_id="bot")
    assert "user_id" not in directory.get("bot", "conversation")
    assert all("user_id" not in entry for entry in directory.list())
    assert _deliver(channel)
    channel.send_single_message.assert_called_once_with("staff-1", "Meeting", "robot")


def test_current_contact_takes_precedence_over_a_stale_task_id(channel):
    _record("bot", "current")
    assert _deliver(channel, dingtalk_sender_staff_id="previous")
    channel.send_single_message.assert_called_once_with("current", "Meeting", "robot")


def test_legacy_chat_task_keeps_its_saved_id(channel):
    assert _deliver(channel, dingtalk_sender_staff_id="saved")
    channel.send_single_message.assert_called_once_with("saved", "Meeting", "robot")


def test_missing_staff_id_does_not_count_as_delivery(channel):
    _record("other", "other-staff")
    assert not _deliver(channel)
    channel.send_single_message.assert_not_called()


def test_group_delivery_uses_the_conversation(channel):
    _record("bot", "group-sender", group=True)
    assert not store.get_contact("bot", "sender")["user_id"]
    assert _deliver(channel, is_group=True)
    channel.send_group_message.assert_called_once_with("conversation", "Meeting", "robot")
    channel.send_single_message.assert_not_called()


def test_rejected_push_does_not_count_as_delivery(channel):
    channel.send_single_message.return_value = False
    assert not _deliver(channel, dingtalk_sender_staff_id="saved")
    channel.send_single_message.assert_called_once()


def test_missing_robot_code_does_not_count_as_delivery(channel):
    channel._robot_code = None
    channel.cfg = Mock(return_value=None)
    assert not _deliver(channel, dingtalk_sender_staff_id="saved")
    channel.send_single_message.assert_not_called()
