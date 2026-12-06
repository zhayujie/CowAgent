# encoding:utf-8
from plugins.event import EventContext


def test_membership_answers_instead_of_raising():
    context = EventContext("event", {"reply": "text"})

    assert "reply" in context
    assert "absent" not in context
