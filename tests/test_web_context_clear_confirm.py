# encoding:utf-8
"""The context card's clear button asks before it drops the context."""

import os
import re

WEB = os.path.join(os.path.dirname(__file__), "..", "channel", "web", "static", "js")


def _read(*parts):
    with open(os.path.join(WEB, *parts), encoding="utf-8") as f:
        return f.read()


def test_context_is_cleared_only_after_confirmation():
    src = _read("chat", "context-usage.js")
    start = src.index("function _ctxDoClear()")
    body = src[start:src.index("\nfunction ", start + 1)]
    confirm = body.index("onConfirm:")
    assert "showConfirmDialog(" in body
    assert "clearContext()" not in body[:confirm]
    assert "clearContext()" in body[confirm:]


def test_confirm_message_exists_in_every_locale():
    assert len(re.findall(r"^\s+ctx_clear_confirm:\s*'", _read("core", "i18n.js"), re.M)) == 3
