# encoding:utf-8
"""`key in e_context` must answer, not raise.

`EventContext` defines `__getitem__` but neither `__contains__` nor
`__iter__`, so `in` fell back to the legacy iteration protocol: it called
`e_context[0]`, which on a context holding only named keys raised
`KeyError: 0`. A plugin writing the natural guard first — `if "reply" in
e_context:` — crashed instead of getting False.
"""
import pytest

from plugins.event import EventContext


def test_a_present_key_is_found():
    context = EventContext("event", {"reply": "text"})
    assert "reply" in context


def test_a_missing_key_answers_false_instead_of_raising():
    context = EventContext("event", {"reply": "text"})
    with pytest.raises(KeyError):
        context["absent"]          # indexing still raises, as a dict does
    assert ("absent" in context) is False
    assert ("reply" not in context) is False


def test_membership_follows_writes_and_deletes():
    context = EventContext("event", {})
    assert "x" not in context
    context["x"] = 1
    assert "x" in context
    del context["x"]
    assert "x" not in context


def test_an_empty_context_answers_false():
    assert ("anything" in EventContext("event")) is False
