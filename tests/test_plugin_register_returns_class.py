# encoding:utf-8
"""`@plugins.register` must behave like a decorator: return the class.

`wrapper` stamped the attributes and stored the class in the manager, but
returned nothing, so the decorated name was bound to `None` in every plugin
module. Nothing in the loader noticed (it reads the class from
`manager.plugins`), but a plugin could not refer to its own class by name.
"""
import os

from plugins.plugin_manager import PluginManager


def _with_path(path):
    """Run a registration with the loader pointing at *path*."""
    manager = PluginManager()
    old = manager.current_plugin_path
    manager.current_plugin_path = path
    return manager, old


def test_register_returns_the_decorated_class():
    manager, old = _with_path("./plugins/test")
    try:
        @manager.register(name="ZZPROBE", desire_priority=7)
        class _Probe:
            pass

        assert _Probe is not None, "the decorated name must not be None"
        assert _Probe.name == "ZZPROBE"
        assert _Probe.priority == 7
        assert manager.plugins["ZZPROBE"] is _Probe
    finally:
        manager.plugins.pop("ZZPROBE", None)
        manager.current_plugin_path = old


def test_a_registered_plugin_module_keeps_its_class_name():
    """The real case: `plugins/hello/hello.py` defines `class Hello`."""
    manager, old = _with_path(os.path.join(os.getcwd(), "plugins", "hello"))
    try:
        from plugins.hello import hello as mod

        assert mod.Hello is not None
        assert mod.Hello is manager.plugins["HELLO"]
    finally:
        manager.current_plugin_path = old


def test_registration_still_rejects_a_missing_path():
    manager = PluginManager()
    old = manager.current_plugin_path
    manager.current_plugin_path = None
    try:
        try:
            @manager.register(name="ZZNOPATH")
            class _Probe:
                pass
        except RuntimeError as e:
            assert "Plugin path not set" in str(e)
        else:
            raise AssertionError("registering without a path must raise")
    finally:
        manager.current_plugin_path = old
        manager.plugins.pop("ZZNOPATH", None)
