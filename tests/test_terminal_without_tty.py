# encoding:utf-8
"""A terminal channel without a terminal, or a web instance record, must not
disturb the rest of the service."""
import io
import logging
import unittest
from unittest.mock import patch

import app
from channel.channel_instances import ChannelInstance
from channel.terminal import terminal_channel as mod


class _Exit(Exception):
    pass


class _Stdin(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


class TerminalStdinTest(unittest.TestCase):

    def _start(self, stdin, error=EOFError):
        ch = mod.TerminalChannel()
        with patch.object(mod.sys, "stdin", stdin), \
                patch.object(ch, "_install_terminal_guard"), \
                patch.object(ch, "get_input", side_effect=error), \
                patch.object(ch, "_shutdown", side_effect=_Exit):
            ch.startup()
        return ch

    def test_no_terminal_ends_only_the_channel(self):
        handler = logging.StreamHandler(io.StringIO())
        log = logging.getLogger("log")
        log.addHandler(handler)
        self.addCleanup(log.removeHandler, handler)
        for name, stdin in (("eof", _Stdin(tty=False)), ("no stdin", None)):
            with self.subTest(name):
                ch = self._start(stdin)
                self.assertFalse(ch.wait_startup(timeout=0)[0])
                self.assertEqual(handler.level, logging.NOTSET)

    def test_ctrl_c_and_ctrl_d_still_exit(self):
        for name, tty, error in (("ctrl+d", True, EOFError),
                                 ("ctrl+c", True, KeyboardInterrupt),
                                 ("ctrl+c piped", False, KeyboardInterrupt)):
            with self.subTest(name), self.assertRaises(_Exit):
                self._start(_Stdin(tty), error)


class WebInstanceTest(unittest.TestCase):

    def test_web_instance_is_skipped(self):
        record = ChannelInstance(instance_id="web-1", channel_type="web")
        self.assertFalse(app._has_web_entry([record]))
        mgr = app.ChannelManager()
        with patch.object(app.channel_factory, "create_channel") as create:
            mgr.start([record])
            mgr.add_channel(record)
        create.assert_not_called()
        self.assertIsNone(mgr.get_channel("web-1"))


if __name__ == "__main__":
    unittest.main()
