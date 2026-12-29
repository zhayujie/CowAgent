# encoding:utf-8
"""A private chat must not be dropped when single_chat_prefix is empty or null.

The web channel only prepends a trigger prefix when one is configured, so with
"single_chat_prefix": [] (or null) the message reached _compose_context as is,
where an empty prefix list never matched and every message was filtered.
"""
import types

import pytest

import config
from bridge.context import ContextType
from channel import chat_channel as mod


class _PassThroughPlugins:
    def emit_event(self, e_context):
        return e_context


@pytest.fixture
def channel(monkeypatch):
    monkeypatch.setattr(mod, "PluginManager", _PassThroughPlugins)
    # Skip __init__: it starts the consumer thread, which this test does not need.
    ch = mod.ChatChannel.__new__(mod.ChatChannel)
    ch.channel_type = "web"
    ch.user_id = "bot"
    ch.NOT_SUPPORT_REPLYTYPE = []
    return ch


def _private_msg():
    return types.SimpleNamespace(
        from_user_id="user1",
        other_user_id="user1",
        from_user_nickname="",
    )


def _compose(channel, monkeypatch, cfg, text):
    conf = config.Config(cfg)
    monkeypatch.setattr(mod, "conf", lambda: conf)
    return channel._compose_context(ContextType.TEXT, text, msg=_private_msg(), isgroup=False)


@pytest.mark.parametrize("prefixes", [[], None], ids=["empty-list", "null"])
def test_private_chat_without_prefix_is_answered(channel, monkeypatch, prefixes):
    context = _compose(channel, monkeypatch, {"single_chat_prefix": prefixes}, "hello")

    assert context is not None
    assert context.type == ContextType.TEXT
    assert context.content == "hello"


def test_configured_prefix_still_required(channel, monkeypatch):
    cfg = {"single_chat_prefix": ["bot"]}

    assert _compose(channel, monkeypatch, cfg, "hello") is None
    context = _compose(channel, monkeypatch, cfg, "bot hello")
    assert context is not None
    assert context.content == "hello"
