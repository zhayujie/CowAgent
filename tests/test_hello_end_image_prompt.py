# encoding:utf-8
"""The Hello plugin turns "End" into an image request for "The World".

It switched the context type to IMAGE_CREATE but assigned the new prompt to a
local variable, so the image was drawn for the literal text "End".
"""

from types import SimpleNamespace

import plugins
from bridge.context import Context, ContextType
from plugins import Event, EventAction, EventContext

plugins.instance.current_plugin_path = "./plugins/hello"
from plugins.hello import hello as hello_module  # noqa: E402,F401

plugins.instance.current_plugin_path = None


def _hello_plugin():
    cls = plugins.instance.plugins["HELLO"]
    return cls()


def _event(content):
    msg = SimpleNamespace(from_user_nickname="alice", actual_user_nickname="alice")
    context = Context(ContextType.TEXT, content)
    context["msg"] = msg
    context["isgroup"] = False
    return EventContext(Event.ON_HANDLE_CONTEXT, {"channel": None, "context": context, "reply": None})


def test_end_becomes_an_image_request_for_the_world():
    e_context = _event("End")

    _hello_plugin().on_handle_context(e_context)

    assert e_context["context"].type == ContextType.IMAGE_CREATE
    assert e_context["context"].content == "The World"
    assert e_context.action == EventAction.CONTINUE


def test_other_text_is_left_alone():
    e_context = _event("draw a cat")

    _hello_plugin().on_handle_context(e_context)

    assert e_context["context"].type == ContextType.TEXT
    assert e_context["context"].content == "draw a cat"
