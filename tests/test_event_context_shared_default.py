# encoding:utf-8
from plugins.event import EventContext


def test_contexts_without_a_dict_do_not_share_one():
    first = EventContext("first")
    second = EventContext("second")

    first["leaked"] = "value"

    assert second.econtext == {}


def test_an_explicit_dict_is_still_used_as_given():
    shared = {"context": "object"}
    assert EventContext("event", shared).econtext is shared
