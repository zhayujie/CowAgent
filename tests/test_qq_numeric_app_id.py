"""A numeric qq_app_id must still be sent to QQ as a string.

QQ AppIDs are all digits, so the value often arrives as an int: written as a
JSON number in config.json, or set through QQ_APP_ID, which load_config()
parses with ast.literal_eval. getAppAccessToken only accepts a string appId:
a number gets HTTP 400 ("internal err"), so the channel never gets a token
and does not start.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from channel.qq import qq_channel  # noqa: E402
from channel.qq.qq_channel import QQChannel  # noqa: E402


class _Resp:
    text = '{"access_token": "tok", "expires_in": 7200}'

    def raise_for_status(self):
        pass

    def json(self):
        return {"access_token": "tok", "expires_in": 7200}


def test_numeric_app_id_is_sent_as_a_string(monkeypatch):
    cls = QQChannel.__wrapped__  # undo @singleton
    ch = cls()
    ch._creds = {"qq_app_id": 102000001, "qq_app_secret": "secret"}

    sent = []

    def fake_post(url, json=None, timeout=None):
        sent.append(json)
        return _Resp()

    monkeypatch.setattr(qq_channel.requests, "post", fake_post)
    monkeypatch.setattr(ch, "_start_ws", lambda: None)

    ch.startup()

    assert sent == [{"appId": "102000001", "clientSecret": "secret"}]
    assert ch._access_token == "tok"
