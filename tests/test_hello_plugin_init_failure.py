# encoding:utf-8
"""A failed Hello init must raise an exception, not a string.

`raise "..."` is a TypeError - "exceptions must derive from BaseException" - so
the plugin's own message never reached the loader's log, which reported the
Python wording instead. The loader disables any plugin whose init raises, so the
failure stays a failure; only the reason becomes readable.
"""
import os

import pytest

import plugins

# `@plugins.register` runs at import time and needs the loader's current folder.
_old_plugin_path = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "hello")
from plugins.hello import hello as mod  # noqa: E402

plugins.instance.current_plugin_path = _old_plugin_path

# `register` stores the class in the manager and returns nothing, so the module
# name is None; the registry is where the loader itself reads it from.
Hello = plugins.instance.plugins["HELLO"]


def _unreadable_template():
    raise OSError("template unreadable")


def test_a_broken_config_raises_a_real_exception_with_the_plugin_message(monkeypatch):
    monkeypatch.setattr(mod.Plugin, "load_config", lambda self: {})
    monkeypatch.setattr(Hello, "_load_config_template", staticmethod(_unreadable_template))

    with pytest.raises(Exception) as raised:
        Hello()

    assert not isinstance(raised.value, TypeError)
    assert str(raised.value) == "[Hello] init failed, ignore"
    # The original failure is still reachable for anyone debugging it.
    assert isinstance(raised.value.__cause__, OSError)


def test_a_loadable_config_still_initialises(monkeypatch):
    monkeypatch.setattr(mod.Plugin, "load_config", lambda self: {"group_welc_fixed_msg": {}})
    plugin = Hello()
    assert plugin.handlers
