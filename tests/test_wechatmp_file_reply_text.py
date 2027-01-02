"""A file reply's text must still reach a WeChat Official Account user.

When the agent sends a document, ``AgentBridge._create_file_reply`` returns a
``FILE`` reply with the agent's answer in ``text_content``. The Official
Account API cannot push a file, and ``WechatMPChannel.send`` had no ``FILE``
branch, so the whole reply -- text included -- was dropped without a log line
and the user got nothing back.
"""

from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import Mock

from bridge.reply import Reply, ReplyType
from channel.wechatmp import wechatmp_channel


def _make_channel(passive):
    channel = wechatmp_channel.WechatMPChannel.__wrapped__.__new__(
        wechatmp_channel.WechatMPChannel.__wrapped__
    )
    channel.passive_reply = passive
    channel.cache_dict = defaultdict(list)
    channel.client = Mock()
    return channel


def _file_reply(text="Here is the report you asked for."):
    reply = Reply(ReplyType.FILE, "file:///tmp/report.pdf")
    reply.file_type = "document"
    reply.file_name = "report.pdf"
    reply.text_content = text
    return reply


def _context():
    return {"receiver": "user-1", "msg": SimpleNamespace(msg_id="msg-1")}


def test_passive_file_reply_caches_its_text():
    channel = _make_channel(passive=True)

    channel.send(_file_reply(), _context())

    assert channel.cache_dict["user-1"] == [("text", "Here is the report you asked for.")]


def test_active_file_reply_sends_its_text():
    channel = _make_channel(passive=False)

    channel.send(_file_reply(), _context())

    channel.client.message.send_text.assert_called_once_with(
        "user-1", "Here is the report you asked for."
    )


def test_file_reply_without_text_sends_nothing():
    channel = _make_channel(passive=True)

    channel.send(_file_reply(text=None), _context())

    assert channel.cache_dict.get("user-1", []) == []
