# encoding:utf-8
"""Feishu streaming must clear the streamed flag when nothing was delivered.

The streamed flag makes chat_channel skip its plain send(). But the agent_end
handler can still return without delivering the answer:

- the bot lacks cardkit:card:write (or the network fails), the card is
  created only at agent_end (very fast replies never send a message_update),
  and _create_and_send_card marks the run disabled — the docstring promises
  "创建卡片实体失败 → 不设置 feishu_streamed 标记，让 chat_channel 走普通文本
  回复路径", but the flag was already set, so the user got NOTHING.

- a detailed card was sent as a placeholder, but both updates carrying
  the answer were rejected.
"""
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.feishu.feishu_channel import FeiShuChanel


def _channel():
    cls = FeiShuChanel.__wrapped__ if hasattr(FeiShuChanel, "__wrapped__") else FeiShuChanel
    ch = cls.__new__(cls)
    ch.feishu_domain = "https://open.feishu.cn"
    return ch


def _context():
    return {"receiver": "ou_1", "isgroup": False, "receive_id_type": "open_id"}


def _ok_card_response():
    res = MagicMock()
    res.json.return_value = {"code": 0, "data": {"card_id": "card_1", "message_id": "msg_1"}}
    return res


def _denied_card_response():
    res = MagicMock()
    res.json.return_value = {"code": 99991672, "msg": "no cardkit permission"}
    return res


@pytest.mark.parametrize("text_ok, card_ok", [
    (False, False), (True, False), (False, True), (True, True),
])
def test_detailed_card_falls_back_only_if_neither_update_delivers(text_ok, card_ok):
    channel = _channel()
    context = Context(ContextType.TEXT, "question", _context())
    context["msg"] = MagicMock(access_token="token")
    answer = "**Final answer**"
    on_event = channel._make_feishu_stream_callback_progress(context, "token")
    updates = [_ok_card_response() if ok else _denied_card_response() for ok in (text_ok, card_ok)]

    with patch("channel.feishu.feishu_channel.requests.post", return_value=_ok_card_response()) as post, \
            patch("channel.feishu.feishu_channel.requests.put", side_effect=updates) as put:
        on_event({"type": "agent_start", "data": {}})
        on_event({"type": "agent_end", "data": {"final_response": answer}})
        channel.send(Reply(ReplyType.TEXT, answer), context)

    assert answer not in post.call_args_list[0][1]["json"]["data"]
    assert put.call_count == 2
    assert put.call_args_list[0][1]["json"]["content"] == answer
    assert answer in put.call_args_list[1][1]["json"]["card"]["data"]
    if text_ok or card_ok:
        assert post.call_count == 2
    else:
        assert post.call_count == 3
        message = post.call_args[1]["json"]
        assert message["msg_type"] == "text"
        assert json.loads(message["content"]) == {"text": answer}


@pytest.mark.parametrize("first_event, text, delivered", [
    ("agent_start", "", False),
    ("message_update", "hel", False),
    ("message_update", "hello", True),
    ("message_update", "\n\nhello\n", True),
    ("agent_end", "", True),
])
def test_detailed_card_counts_only_an_already_delivered_answer(first_event, text, delivered):
    context = _context()
    on_event = _channel()._make_feishu_stream_callback_progress(context, "token")
    updates = [_denied_card_response(), _denied_card_response()]
    if first_event == "message_update":
        updates.insert(0, _ok_card_response())
    with patch("channel.feishu.feishu_channel.requests.post", return_value=_ok_card_response()), \
            patch("channel.feishu.feishu_channel.requests.put", side_effect=updates):
        if first_event != "agent_end":
            on_event({"type": first_event, "data": {"delta": text}})
        on_event({"type": "agent_end", "data": {"final_response": "hello"}})

    assert context["feishu_streamed"] is delivered


class TestStreamedFlagFallback(unittest.TestCase):

    def _callback(self, context):
        return self._channel_obj._make_feishu_stream_callback_plain(context, "token")

    def setUp(self):
        self._channel_obj = _channel()

    def test_card_creation_failure_at_agent_end_undoes_the_flag(self):
        context = _context()
        on_event = self._callback(context)

        with patch("channel.feishu.feishu_channel.requests.post",
                   return_value=_denied_card_response()), \
                patch("channel.feishu.feishu_channel.logger"):
            on_event({"type": "agent_end", "data": {"final_response": "hello"}})

        self.assertFalse(context.get("feishu_streamed"),
                         "the text fallback must stay enabled when no card was delivered")

    def test_cancelled_without_a_card_keeps_the_flag(self):
        # A tool turn's card was already finalized (and delivered) in
        # message_end, so has_card is False here while the
        # intermediate text HAS been shown. Clearing the flag would make
        # send() deliver final_response — that same text — a second time.
        context = _context()
        on_event = self._callback(context)

        with patch("channel.feishu.feishu_channel.logger"):
            on_event({"type": "agent_cancelled", "data": {}})
            on_event({"type": "agent_end", "data": {"final_response": "partial"}})

        self.assertTrue(context.get("feishu_streamed"))

    def test_successful_delivery_keeps_the_flag(self):
        context = _context()
        on_event = self._callback(context)

        with patch("channel.feishu.feishu_channel.requests.post",
                   return_value=_ok_card_response()), \
                patch("channel.feishu.feishu_channel.requests.put") as put, \
                patch("channel.feishu.feishu_channel.requests.patch"), \
                patch("channel.feishu.feishu_channel.resolve_markdown_images",
                      side_effect=lambda text, fn: text), \
                patch("channel.feishu.feishu_channel.logger"):
            on_event({"type": "message_update", "data": {"delta": "hel"}})
            on_event({"type": "agent_end", "data": {"final_response": "hello"}})

        self.assertTrue(context.get("feishu_streamed"))
        self.assertTrue(put.called)


if __name__ == "__main__":
    unittest.main()
