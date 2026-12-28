"""Spark requests must carry the `temperature` from config.json."""

import json

from models.xunfei import xunfei_spark_bot as xsb


class _FakeWebSocketApp:
    sent = []

    def __init__(self, url, **callbacks):
        self.url = url

    def run_forever(self, **kwargs):
        xsb.run(self)

    def send(self, data):
        _FakeWebSocketApp.sent.append(json.loads(data))


def _sent_temperature(monkeypatch, config):
    _FakeWebSocketApp.sent = []
    monkeypatch.setattr(xsb, "conf", lambda: config)
    monkeypatch.setattr(xsb.websocket, "WebSocketApp", _FakeWebSocketApp)
    bot = xsb.XunFeiBot.__new__(xsb.XunFeiBot)
    bot.app_id = "app"
    bot.domain = "generalv3.5"
    monkeypatch.setattr(xsb.XunFeiBot, "create_url", lambda self: "wss://spark.example/chat")
    bot.create_web_socket([{"role": "user", "content": "hi"}], "req-1")
    xsb.queue_map.pop("req-1", None)
    assert len(_FakeWebSocketApp.sent) == 1
    return _FakeWebSocketApp.sent[0]["parameter"]["chat"]["temperature"]


def test_configured_temperature_is_sent(monkeypatch):
    assert _sent_temperature(monkeypatch, {"temperature": 0.2}) == 0.2


def test_default_temperature_without_config(monkeypatch):
    assert _sent_temperature(monkeypatch, {}) == 0.5
