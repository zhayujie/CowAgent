"""Replacing a plugin must discard subscriptions its new instance no longer has."""

import pytest

from plugins.event import Event, EventContext
from plugins.plugin_manager import PluginManager


@pytest.mark.parametrize("replacement_events", [(), (Event.ON_DECORATE_REPLY,)])
def test_reactivation_replaces_stale_subscriptions(replacement_events):
    manager = PluginManager.new_instance()
    calls = []

    class Plugin:
        name = "P"
        enabled = True
        priority = 0
        events = (Event.ON_HANDLE_CONTEXT, Event.ON_SEND_REPLY)

        def __init__(self):
            self.handlers = {event: self.handle for event in self.events}

        def handle(self, context):
            calls.append((self.name, context.event))

    class Godcmd(Plugin):
        name = "GODCMD"

    manager.plugins[Plugin.name] = Plugin
    manager.plugins[Godcmd.name] = Godcmd
    assert manager.activate_plugins() == []
    original = manager.instances[Plugin.name]
    manager.emit_event(EventContext(Event.ON_HANDLE_CONTEXT, {}))
    assert calls == [("P", Event.ON_HANDLE_CONTEXT), ("GODCMD", Event.ON_HANDLE_CONTEXT)]
    calls.clear()

    Plugin.events = replacement_events
    assert manager.activate_plugins() == []
    assert manager.instances[Plugin.name] is not original

    for event in (Event.ON_HANDLE_CONTEXT, Event.ON_SEND_REPLY):
        manager.emit_event(EventContext(event, {}))
        assert manager.listening_plugins[event] == ["GODCMD"]
    assert calls == [("GODCMD", Event.ON_HANDLE_CONTEXT), ("GODCMD", Event.ON_SEND_REPLY)]

    calls.clear()
    for event in replacement_events:
        manager.emit_event(EventContext(event, {}))
        assert manager.listening_plugins[event] == ["P"]
    assert calls == [("P", event) for event in replacement_events]
