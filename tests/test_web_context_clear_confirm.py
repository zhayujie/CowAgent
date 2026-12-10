# encoding:utf-8
"""Clearing the context has to be a decision, not a mis-click.

The context-usage card is a hover popover, and until now its trash button
called `clearContext()` on the first click: no confirmation, and nothing on the
server side to undo it with. The turn boundary moves to the last message, so
every earlier turn leaves the model's view in one stray click -- and the divider
the chat renders afterwards says only "context cleared", which reads like the
history was deleted. It is not (the rows stay in the conversation store), but a
user who has just lost a long session has no way to know that.

So the action is gated behind the console's danger confirm dialog, and the
labels have to say what actually happens instead of leaning on "undoable"
wording -- the messages are kept on disk; the model just stops remembering
them. These are the invariants that keep it that way.
"""

import os
import re

WEB = os.path.join(os.path.dirname(__file__), "..", "channel", "web", "static", "js")
USAGE = os.path.join(WEB, "chat", "context-usage.js")
I18N = os.path.join(WEB, "core", "i18n.js")

LOCALES = ("zh", "zh-Hant", "en")
KEYS = ("ctx_clear_confirm_title", "ctx_clear_confirm_msg", "ctx_clear_confirm_ok")


def _usage():
    return open(USAGE, encoding="utf-8").read()


def _do_clear_body():
    """The _ctxDoClear function, up to the next top-level function."""
    src = _usage()
    start = src.index("function _ctxDoClear()")
    end = src.index("\nfunction ", start + 1)
    return src[start:end]


def test_clearing_asks_before_it_fires():
    body = _do_clear_body()
    assert "showConfirmDialog(" in body, "the clear button fires without asking"
    assert "tone: 'danger'" in body, "a destructive action should read as destructive"


def test_the_request_only_happens_after_confirmation():
    """`clearContext()` has to sit inside onConfirm, not beside the dialog.

    Called before the dialog opens, the confirm would only decorate a wipe that
    already happened.
    """
    body = _do_clear_body()
    assert body.count("clearContext()") == 1, "clearContext() should fire from one place"
    on_confirm = body[body.index("onConfirm:"):]
    assert "clearContext()" in on_confirm
    assert "clearContext()" not in body[:body.index("onConfirm:")]


def test_the_running_turn_guard_survives_the_dialog():
    """The pre-dialog guards stay, and are re-checked on confirm: a reply can
    start, finish or begin compacting while the dialog is on screen."""
    body = _do_clear_body()
    for guard in ("_ctxCompacting", "_ctxTurnActive()"):
        assert body.count(guard) >= 2, f"{guard} is no longer re-checked on confirm"


def test_every_label_exists_in_every_locale():
    """`t()` falls back to the key, so a missing label would print
    `ctx_clear_confirm_msg` in the middle of a warning about lost history."""
    src = open(I18N, encoding="utf-8").read()
    starts = [(m.start(), m.group(1)) for m in
              re.finditer(r"^\s{4}'?([\w-]+)'?:\s*\{\s*$", src, re.M)]
    starts.append((len(src), None))
    blocks = {}
    for i, (pos, name) in enumerate(starts[:-1]):
        blocks[name] = src[pos:starts[i + 1][0]]

    for locale in LOCALES:
        assert locale in blocks, f"locale {locale} not found"
        for key in KEYS:
            assert re.search(r"\b%s\s*:" % key, blocks[locale]), f"{locale} is missing {key}"


def test_the_warning_does_not_claim_the_history_is_gone():
    """The messages stay on disk, so the dialog must not say otherwise.

    A confirm that overstates the damage trains users to believe a cleared
    context is a deleted conversation, which is the opposite of what the store
    does -- and what the undo path will eventually need them to trust.
    """
    src = open(I18N, encoding="utf-8").read()
    sentences = re.findall(r"ctx_clear_confirm_msg:\s*'([^']*)'", src)
    assert len(sentences) == len(LOCALES), (
        "expected one wording per locale, found %d" % len(sentences)
    )
    for sentence in sentences:
        assert "on disk" in sentence or "磁盘" in sentence or "磁碟" in sentence, (
            "the dialog should say the messages are kept: %r" % sentence
        )
        for scary in ("cannot be undone", "不可撤销", "不可撤銷"):
            assert scary not in sentence, f"overstated wording: {scary!r}"
