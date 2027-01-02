# encoding: utf-8
"""The Weixin QR-login timeout and pending-media wait are durations, not wall-clock times."""

import sys
import time as real_time
import types
from unittest.mock import patch

if "linkai" not in sys.modules:
    _linkai = types.ModuleType("linkai")
    _linkai.LinkAIClient = type("LinkAIClient", (), {"__init__": lambda self, *a, **k: None})
    _linkai.PushMsg = type("PushMsg", (), {})
    sys.modules["linkai"] = _linkai

from channel.weixin import weixin_channel as wx  # noqa: E402


class ForwardJumpClock:
    """Wall clock jumping an hour forward per read; monotonic advancing a millisecond per read."""

    def __init__(self):
        self._wall = 1_000.0
        self._monotonic = 0.0

    def time(self):
        self._wall += 3_600.0
        return self._wall

    def monotonic(self):
        self._monotonic += 0.001
        return self._monotonic

    def sleep(self, seconds):
        pass

    def __getattr__(self, name):
        return getattr(real_time, name)


class _Stop:
    def is_set(self):
        return False

    def wait(self, timeout=None):
        return False


class _Api:
    def __init__(self, statuses):
        self.statuses = list(statuses)

    def fetch_qr_code(self):
        return {"qrcode": "QR_abc", "qrcode_img_content": "https://x/y.png"}

    def poll_qr_status(self, qrcode, timeout=None):
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]


def _channel(tmp_path):
    cls = wx.WeixinChannel.__wrapped__
    ch = cls.__new__(cls)
    ch._stop_event = _Stop()
    ch._current_qr_url = ""
    ch._login_error = ""
    ch._credentials_path = str(tmp_path / "creds.json")
    ch.cloud_mode = False
    ch._pending_media_lock = __import__("threading").Lock()
    ch._pending_media = {}
    return ch


def test_qr_login_does_not_time_out_on_a_wall_clock_jump(tmp_path, monkeypatch):
    ch = _channel(tmp_path)
    api = _Api([
        {"status": "wait"},
        {"status": "confirmed", "bot_token": "tok", "ilink_bot_id": "bot", "ilink_user_id": "u"},
    ])
    monkeypatch.setattr(wx, "time", ForwardJumpClock())

    with patch.object(wx, "WeixinApi", return_value=api), \
            patch.object(ch, "_print_qr", lambda url: None), \
            patch.object(ch, "_notify_cloud_qrcode", lambda url: None), \
            patch.object(ch, "_notify_cloud_connected", lambda: None):
        result = ch._qr_login(base_url="https://origin.test")

    assert result == {"token": "tok", "base_url": "https://origin.test"}, ch._login_error


def test_pending_media_wait_survives_a_wall_clock_jump(tmp_path, monkeypatch):
    ch = _channel(tmp_path)
    monkeypatch.setattr(wx, "time", ForwardJumpClock())

    class _Cache:
        def __init__(self):
            self.calls = 0

        def get(self, session_id):
            self.calls += 1
            return "media" if self.calls >= 2 else None

    cache = _Cache()
    ch._mark_pending_media("sid")
    ch._wait_for_pending_media("sid", cache)

    assert cache.calls >= 2, "the wait gave up before the media arrived after a clock jump"
