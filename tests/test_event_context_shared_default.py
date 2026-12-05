# encoding:utf-8
"""Two EventContexts must not share one dict.

`econtext=dict()` was evaluated once when the class was defined, so every
context built without an explicit dict used the same object. A plugin that wrote
`e_context["foo"] = ...` would then hand that value to every later event in the
process - the classic mutable-default leak.
"""
from plugins.event import EventAction, EventContext


def test_contexts_without_a_dict_do_not_share_one():
    first = EventContext("first")
    second = EventContext("second")

    first["leaked"] = "value"

    assert second.econtext == {}
    assert "leaked" not in second.econtext


def test_an_explicit_dict_is_still_used_as_given():
    shared = {"context": "object"}
    context = EventContext("event", shared)

    assert context.econtext is shared
    context["extra"] = 1
    assert shared["extra"] == 1


def test_a_new_context_starts_clean():
    assert EventContext("a").econtext == {}
    assert EventContext("b").econtext == {}


def test_the_action_still_defaults_to_continue():
    context = EventContext("event")
    assert context.action == EventAction.CONTINUE
    assert context.is_break() is False
    assert context.is_pass() is False
