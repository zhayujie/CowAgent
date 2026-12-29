"""Passive reply fallback must not crash when single_chat_prefix is empty or null."""

import importlib
import sys
import types
from collections import defaultdict

import pytest

import config


def _text_xml(content: str) -> bytes:
    return (
        "<xml>"
        "<ToUserName><![CDATA[gh_test]]></ToUserName>"
        "<FromUserName><![CDATA[oUser1]]></FromUserName>"
        "<CreateTime>1700000000</CreateTime>"
        "<MsgType><![CDATA[text]]></MsgType>"
        f"<Content><![CDATA[{content}]]></Content>"
        "<MsgId>1234567890</MsgId>"
        "</xml>"
    ).encode("utf-8")


class _Args(dict):
    """Mapping matching web.input(), which supports both dict and attribute access."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


class _FakeChannel:
    """Minimal WechatMPChannel stand-in for testing Query.POST fallback replies."""

    def __init__(self, context=None):
        self.crypto = None
        self.cache_dict = defaultdict(list)
        self.running = set()
        self.request_cnt = {}
        self.client = object()
        self._context = context
        self.produced = []

    def _compose_context(self, ctype, content, **kwargs):
        return self._context

    def produce(self, context):
        self.produced.append(context)


@pytest.fixture
def passive_reply_env(monkeypatch):
    try:
        importlib.import_module("web")
    except ImportError:
        stub = types.ModuleType("web")
        stub.ctx = types.SimpleNamespace(env={})
        stub.data = lambda: b""
        stub.input = lambda **kwargs: _Args()
        stub.Forbidden = type("Forbidden", (Exception,), {})
        monkeypatch.setitem(sys.modules, "web", stub)

    module = importlib.import_module("channel.wechatmp.passive_reply")
    web_stub = types.ModuleType("web")
    web_stub.ctx = types.SimpleNamespace(env={})
    web_stub.data = lambda: b""
    web_stub.input = lambda **kwargs: _Args(signature="sig", timestamp="1", nonce="n")
    web_stub.Forbidden = type("Forbidden", (Exception,), {})
    monkeypatch.setattr(module, "web", web_stub, raising=False)
    monkeypatch.setattr(module, "verify_server", lambda args: "ok")
    return module, web_stub


def _post(passive_reply_env, monkeypatch, content, cfg, context=None):
    module, web_stub = passive_reply_env
    channel = _FakeChannel(context=context)
    web_stub.data = lambda: _text_xml(content)
    monkeypatch.setattr(module, "WechatMPChannel", lambda: channel)
    monkeypatch.setattr(config, "config", cfg)
    return module.Query().POST(), channel


@pytest.mark.parametrize("prefixes", [[], None])
def test_empty_prefix_unsupported_message_returns_fallback_xml(passive_reply_env, monkeypatch, prefixes):
    result, channel = _post(
        passive_reply_env,
        monkeypatch,
        content="【收到不支持的消息类型，暂无法显示】",
        cfg={"single_chat_prefix": prefixes},
        context=object(),
    )

    assert not isinstance(result, Exception), f"Query.POST returned exception: {result!r}"
    assert "<MsgType><![CDATA[text]]></MsgType>" in result
    assert "你好，很高兴见到你。\n请跟我说话吧。" in result
    assert channel.produced == []
    assert channel.running == set()


@pytest.mark.parametrize("prefixes", [[], None])
def test_empty_prefix_none_context_returns_unknown_error_xml(passive_reply_env, monkeypatch, prefixes):
    result, channel = _post(
        passive_reply_env,
        monkeypatch,
        content="hello",
        cfg={"single_chat_prefix": prefixes},
        context=None,
    )

    assert not isinstance(result, Exception), f"Query.POST returned exception: {result!r}"
    assert "<MsgType><![CDATA[text]]></MsgType>" in result
    assert "未知错误，请稍后再试" in result
    assert channel.produced == []
    assert channel.running == set()


@pytest.mark.parametrize(
    ("content", "context"),
    [
        ("hello", None),
        ("【收到不支持的消息类型，暂无法显示】", object()),
    ],
)
def test_configured_prefix_still_prompts_with_first_prefix(passive_reply_env, monkeypatch, content, context):
    result, channel = _post(
        passive_reply_env,
        monkeypatch,
        content=content,
        cfg={"single_chat_prefix": ["cow", "other"]},
        context=context,
    )

    assert not isinstance(result, Exception), f"Query.POST returned exception: {result!r}"
    assert "<MsgType><![CDATA[text]]></MsgType>" in result
    assert "请输入'cow'接你想说的话跟我说话。" in result
    assert "cow你好，很高兴见到你。" in result
    assert channel.produced == []
    assert channel.running == set()


def test_missing_prefix_key_preserves_fallback_behavior(passive_reply_env, monkeypatch):
    unsupported_result, _ = _post(
        passive_reply_env,
        monkeypatch,
        content="【收到不支持的消息类型，暂无法显示】",
        cfg={},
        context=object(),
    )
    assert not isinstance(unsupported_result, Exception), f"Query.POST returned exception: {unsupported_result!r}"
    assert "你好，很高兴见到你。\n请跟我说话吧。" in unsupported_result

    none_ctx_result, _ = _post(
        passive_reply_env,
        monkeypatch,
        content="hello",
        cfg={},
        context=None,
    )
    assert not isinstance(none_ctx_result, Exception), f"Query.POST returned exception: {none_ctx_result!r}"
    assert "未知错误，请稍后再试" in none_ctx_result
