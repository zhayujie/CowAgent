# encoding:utf-8
from plugins.plugin_manager import PluginManager


def test_register_returns_the_decorated_class():
    manager = PluginManager()
    old = manager.current_plugin_path
    manager.current_plugin_path = "./plugins/test"
    try:
        @manager.register(name="ZZPROBE", desire_priority=7)
        class _Probe:
            pass

        assert _Probe is manager.plugins["ZZPROBE"]
        assert _Probe.priority == 7
    finally:
        manager.plugins.pop("ZZPROBE", None)
        manager.current_plugin_path = old
