"""External chat members' names come from the chat's member list.

Feishu's contact API answers 41050 for a user of another tenant, so the
contact directory names them from im/v1/chats/{chat_id}/members instead.
The list is fetched once per chat window, follows pagination, and a direct
message keeps its chat_id so the same look-up works there too.
"""

from channel.feishu.feishu_channel import FeiShuChanel
from channel.feishu.feishu_message import FeishuMessage


def _channel():
    cls = getattr(FeiShuChanel, "__wrapped__", FeiShuChanel)
    ch = cls.__new__(cls)
    ch._chat_member_names = {}
    return ch


def test_chat_member_names_paginate_and_are_cached_per_chat():
    ch = _channel()
    calls = []
    pages = {
        "": {"items": [{"member_id": "ou_a", "name": "常志辰"}, {"member_id": "cli_bot", "name": ""}],
             "has_more": True, "page_token": "p2"},
        "p2": {"items": [{"member_id": "ou_b", "name": "史钰雷"}], "has_more": False},
    }

    def fake_open_api_get(path, params):
        calls.append((path, dict(params)))
        return pages.get(params.get("page_token", ""), {})

    ch._open_api_get = fake_open_api_get
    names = ch.chat_member_names("oc_chat")
    assert names == {"ou_a": "常志辰", "ou_b": "史钰雷"}
    assert [c[0] for c in calls] == ["/open-apis/im/v1/chats/oc_chat/members"] * 2
    assert calls[0][1]["member_id_type"] == "open_id"
    assert calls[1][1]["page_token"] == "p2"

    # Within the window the cached names are served without another request.
    assert ch.chat_member_names("oc_chat") == names
    assert len(calls) == 2

    # Another chat is asked on its own (the fake serves the same two pages).
    ch.chat_member_names("oc_other")
    assert len(calls) == 4
    assert calls[-2][0] == "/open-apis/im/v1/chats/oc_other/members"


def test_a_refused_or_empty_chat_is_asked_once_per_window():
    ch = _channel()
    calls = []

    def fake_open_api_get(path, params):
        calls.append(path)
        return {}

    ch._open_api_get = fake_open_api_get
    assert ch.chat_member_names("oc_refused") == {}
    assert ch.chat_member_names("oc_refused") == {}
    assert len(calls) == 1


def test_a_direct_message_keeps_its_chat_id_for_name_lookups():
    event = {
        "message": {"message_id": "m1", "create_time": "1", "chat_id": "oc_direct",
                    "message_type": "text", "content": '{"text": "hi"}'},
        "sender": {"sender_id": {"open_id": "ou_ext"}},
    }
    msg = FeishuMessage(event, is_group=False)
    assert msg.chat_id == "oc_direct"
    assert msg.other_user_id == "ou_ext"

    group_event = dict(event, message=dict(event["message"], chat_id="oc_group"))
    group_msg = FeishuMessage(group_event, is_group=True)
    assert group_msg.chat_id == "oc_group"
    assert group_msg.other_user_id == "oc_group"
