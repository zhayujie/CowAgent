"""A long passive reply must continue before any media queued after it.

The passive replier can only answer one WeChat request with one message. When
the drained text is longer than ``MAX_UTF8_LEN`` it sends the first part with a
"reply anything to continue" hint and keeps the rest for the next request. The
rest was appended to the end of the cache, so when the agent had already queued
an image (or voice/video) after that text, the user's "continue" got the image
and the second half of the text only arrived one request later.
"""

import asyncio
import importlib
import sys
import types
from collections import defaultdict

import pytest

TEXT_XML = (
    b"<xml>"
    b"<ToUserName><![CDATA[gh_test]]></ToUserName>"
    b"<FromUserName><![CDATA[oUser1]]></FromUserName>"
    b"<CreateTime>1700000000</CreateTime>"
    b"<MsgType><![CDATA[text]]></MsgType>"
    b"<Content><![CDATA[hi]]></Content>"
    b"<MsgId>1234567890</MsgId>"
    b"</xml>"
)

FROM_USER = "oUser1"
MEDIA_ID = "MEDIA-IMAGE-1"


class _Args(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


@pytest.fixture
def web_stub(monkeypatch):
    stub = types.ModuleType("web")
    stub.ctx = types.SimpleNamespace(env={})
    stub.data = lambda: TEXT_XML
    stub.input = lambda **kwargs: _Args(signature="sig", timestamp="1", nonce="n")
    stub.Forbidden = type("Forbidden", (Exception,), {})
    monkeypatch.setitem(sys.modules, "web", stub)
    return stub


@pytest.fixture
def passive_reply(web_stub, monkeypatch):
    # Same import dance as test_wechatmp_passive_video_reply.py.
    sys.modules.pop("channel.wechatmp.passive_reply", None)
    module = importlib.import_module("channel.wechatmp.passive_reply")
    monkeypatch.setattr(module, "web", web_stub, raising=False)
    yield module
    sys.modules.pop("channel.wechatmp.passive_reply", None)


class FakeChannel:
    def __init__(self, segments):
        self.crypto = None
        self.cache_dict = defaultdict(list)
        self.cache_dict[FROM_USER].extend(segments)
        self.running = set()
        self.request_cnt = {}
        self.client = object()
        self.delete_media_loop = object()

    async def delete_media(self, media_id):
        pass


def _post(module, monkeypatch, channel):
    drain = asyncio.new_event_loop()
    try:
        monkeypatch.setattr(
            module.asyncio, "run_coroutine_threadsafe",
            lambda coro, loop: drain.run_until_complete(coro),
        )
        monkeypatch.setattr(module, "WechatMPChannel", lambda: channel)
        monkeypatch.setattr(module, "verify_server", lambda args: "ok")
        result = module.Query().POST()
    finally:
        drain.close()
    assert not isinstance(result, Exception), "POST raised: %r" % (result,)
    return result


def test_rest_of_a_long_text_comes_before_a_queued_image(passive_reply, monkeypatch):
    head = "a" * passive_reply.MAX_UTF8_LEN
    tail = "TAIL-OF-THE-ANSWER"
    channel = FakeChannel([("text", head + tail), ("image", MEDIA_ID)])

    first = _post(passive_reply, monkeypatch, channel)
    assert "<MsgType><![CDATA[text]]></MsgType>" in first
    assert tail not in first

    second = _post(passive_reply, monkeypatch, channel)
    assert "<MsgType><![CDATA[text]]></MsgType>" in second, "the image jumped ahead of the rest of the text"
    assert tail in second

    third = _post(passive_reply, monkeypatch, channel)
    assert "<MsgType><![CDATA[image]]></MsgType>" in third
    assert "<MediaId><![CDATA[%s]]></MediaId>" % MEDIA_ID in third
    assert FROM_USER not in channel.cache_dict


def test_a_long_text_alone_still_continues_on_the_next_request(passive_reply, monkeypatch):
    head = "a" * passive_reply.MAX_UTF8_LEN
    tail = "TAIL-OF-THE-ANSWER"
    channel = FakeChannel([("text", head + tail)])

    first = _post(passive_reply, monkeypatch, channel)
    assert tail not in first

    second = _post(passive_reply, monkeypatch, channel)
    assert tail in second
    assert FROM_USER not in channel.cache_dict
