# encoding:utf-8
"""The terminal channel must keep reading input when single_chat_prefix is empty.

startup() added trigger_prefixs[0] to every message without a prefix, so an
empty list raised IndexError (and null a TypeError) on the first message and
the input loop died.
"""
from types import SimpleNamespace

import pytest

import config
from channel.terminal import terminal_channel as mod


class _Stop(Exception):
    pass


@pytest.fixture
def channel(monkeypatch):
    ch = mod.TerminalChannel()
    inputs = iter(["hello"])

    def get_input():
        try:
            return next(inputs)
        except StopIteration:
            raise EOFError

    def shutdown():
        raise _Stop

    composed = []
    produced = []

    def compose(ctype, content, **kwargs):
        composed.append(content)
        return mod.Context(ctype, content)

    # EOF only quits when it comes from a terminal (Ctrl+D).
    monkeypatch.setattr(mod.sys, "stdin", SimpleNamespace(isatty=lambda: True, closed=False))
    monkeypatch.setattr(ch, "get_input", get_input)
    monkeypatch.setattr(ch, "_shutdown", shutdown)
    monkeypatch.setattr(ch, "_silence_console_logging", lambda: None)
    monkeypatch.setattr(ch, "_install_terminal_guard", lambda: None)
    monkeypatch.setattr(ch, "_compose_context", compose)
    monkeypatch.setattr(ch, "produce", produced.append)
    return ch, composed, produced


def _run(ch, monkeypatch, cfg):
    conf = config.Config(cfg)
    monkeypatch.setattr(mod, "conf", lambda: conf)
    with pytest.raises(_Stop):
        ch.startup()


@pytest.mark.parametrize("prefixes", [[], None], ids=["empty-list", "null"])
def test_message_is_sent_without_a_prefix(channel, monkeypatch, prefixes):
    ch, composed, produced = channel

    _run(ch, monkeypatch, {"single_chat_prefix": prefixes})

    assert composed == ["hello"]
    assert len(produced) == 1


def test_configured_prefix_is_still_added(channel, monkeypatch):
    ch, composed, produced = channel

    _run(ch, monkeypatch, {"single_chat_prefix": ["bot"]})

    assert composed == ["bothello"]
    assert len(produced) == 1
