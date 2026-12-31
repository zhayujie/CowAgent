# encoding:utf-8
"""Numeric ids in Godcmd's admin_users must still make the sender an admin.

Channels report sender ids as text (Telegram and Discord turn their numeric
user ids into strings), so ``"admin_users": [123456789]`` in config.json,
read back as ints, never matched and the admin was treated as a normal user.
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import plugins
import plugins.plugin as plugin_module
from bridge.context import Context, ContextType
from plugins import Event, EventContext

_old_plugin_path = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "godcmd")
try:
    import plugins.godcmd.godcmd as godcmd
finally:
    plugins.instance.current_plugin_path = _old_plugin_path

Godcmd = plugins.instance.plugins["GODCMD"]


class TestNumericAdminUsers(unittest.TestCase):

    def setUp(self):
        patcher = patch.dict(godcmd.global_config, {"admin_users": []}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _plugin(self, gconf):
        # As read from the "godcmd" section of plugins/config.json.
        with patch.object(plugin_module, "pconf", return_value=dict(gconf)):
            return Godcmd()

    def _run(self, plugin, content, receiver):
        ctx = Context(ContextType.TEXT, content)
        ctx["receiver"] = receiver
        ctx["session_id"] = receiver
        event = EventContext(
            Event.ON_HANDLE_CONTEXT,
            {"context": ctx, "reply": None, "channel": object()},
        )
        with patch.object(godcmd, "Bridge"):
            plugin.on_handle_context(event)
        return event["reply"]

    def test_numeric_admin_id_runs_admin_commands(self):
        plugin = self._plugin({"password": "pw", "admin_users": [123456789]})
        reply = self._run(plugin, "#stop", "123456789")
        self.assertEqual(reply.content, "服务已暂停")
        self.assertFalse(plugin.isrunning)

    def test_numeric_admin_id_after_reload(self):
        plugin = self._plugin({"password": "pw", "admin_users": []})
        with patch.object(godcmd, "pconf", return_value={"password": "pw", "admin_users": [987654321]}):
            plugin.reload()
        reply = self._run(plugin, "#stop", "987654321")
        self.assertEqual(reply.content, "服务已暂停")

    def test_other_users_are_still_not_admins(self):
        plugin = self._plugin({"password": "pw", "admin_users": [123456789]})
        reply = self._run(plugin, "#stop", "12345678")
        self.assertEqual(reply.content, "需要管理员权限才能执行该指令")
        self.assertTrue(plugin.isrunning)


if __name__ == "__main__":
    unittest.main()
