# encoding:utf-8
"""A numeric Godcmd password must still let #auth succeed.

``"password": 123456`` in config.json is read back as an int, while the
argument of ``#auth 123456`` is always text, so the two never matched and
the admin could not authenticate at all.
"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import plugins
import plugins.plugin as plugin_module

_old_plugin_path = plugins.instance.current_plugin_path
plugins.instance.current_plugin_path = os.path.join(os.getcwd(), "plugins", "godcmd")
try:
    import plugins.godcmd.godcmd as godcmd
finally:
    plugins.instance.current_plugin_path = _old_plugin_path

Godcmd = plugins.instance.plugins["GODCMD"]


class TestNumericPassword(unittest.TestCase):

    def setUp(self):
        patcher = patch.dict(godcmd.global_config, {"admin_users": []}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _plugin(self, gconf):
        # As read from the "godcmd" section of plugins/config.json.
        with patch.object(plugin_module, "pconf", return_value=dict(gconf)):
            return Godcmd()

    def test_auth_with_a_numeric_password(self):
        plugin = self._plugin({"password": 123456, "admin_users": []})
        ok, msg = plugin.authenticate("alice", ["123456"], False, False)
        self.assertTrue(ok, msg)
        self.assertIn("alice", plugin.admin_users)

    def test_auth_with_a_numeric_password_after_reload(self):
        plugin = self._plugin({"password": "old-password", "admin_users": []})
        with patch.object(godcmd, "pconf", return_value={"password": 654321, "admin_users": []}):
            plugin.reload()
        ok, msg = plugin.authenticate("bob", ["654321"], False, False)
        self.assertTrue(ok, msg)

    def test_a_wrong_password_still_fails(self):
        plugin = self._plugin({"password": 123456, "admin_users": []})
        ok, _ = plugin.authenticate("mallory", ["12345"], False, False)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
