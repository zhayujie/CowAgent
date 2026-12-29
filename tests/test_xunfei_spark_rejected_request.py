"""A request Spark rejects must not leave an empty turn in the session.

When Spark answers with a non-zero header code (auditing block, quota,
bad parameters), ``on_message`` closes the socket and ``on_close`` wakes the
reader with an empty end marker. ``reply()`` used to treat that as a normal
answer: it sent the user an empty text reply and saved an empty assistant
message, which then went out with every later request in that session.
"""

import json
import queue
from types import SimpleNamespace

import pytest

from bridge.reply import ReplyType
from models.xunfei import xunfei_spark_bot as xsb


@pytest.fixture(autouse=True)
def _isolate_module_maps():
    xsb.queue_map.clear()
    xsb.reply_map.clear()
    yield
    xsb.queue_map.clear()
    xsb.reply_map.clear()


class _Context:
    def __init__(self, session_id):
        self.type = xsb.ContextType.TEXT
        self._session_id = session_id

    def __getitem__(self, key):
        return self._session_id


class _Socket(SimpleNamespace):
    """websocket-client runs on_close after the on_message callback returns."""

    closed = False

    def close(self):
        self.closed = True


def _deliver(session_id, message):
    ws = _Socket(session_id=session_id)
    xsb.on_message(ws, json.dumps(message))
    if ws.closed:
        xsb.on_close(ws, None, None)


def _spark_rejects(monkeypatch, code=10013):
    def _create(self, prompt, session_id, temperature=0.5):
        xsb.queue_map[session_id] = queue.Queue(1000)
        message = {"header": {"code": code, "message": "rejected"}}
        _deliver(session_id, message)

    monkeypatch.setattr(xsb.XunFeiBot, "create_web_socket", _create)


def _spark_answers(monkeypatch, text):
    def _create(self, prompt, session_id, temperature=0.5):
        xsb.queue_map[session_id] = queue.Queue(1000)
        message = {
            "header": {"code": 0},
            "payload": {
                "choices": {"status": 2, "text": [{"content": text}]},
                "usage": {"text": {"total_tokens": 3}},
            },
        }
        _deliver(session_id, message)

    monkeypatch.setattr(xsb.XunFeiBot, "create_web_socket", _create)


def test_rejected_request_is_an_error_and_leaves_no_turn(monkeypatch):
    bot = xsb.XunFeiBot()
    _spark_rejects(monkeypatch)

    reply = bot.reply("hello", _Context("spark-rejected"))

    assert reply.type == ReplyType.ERROR
    assert reply.content
    messages = bot.sessions.build_session("spark-rejected").messages
    assert [m["role"] for m in messages] == ["system"]


def test_next_request_after_a_rejection_has_no_empty_turn(monkeypatch):
    bot = xsb.XunFeiBot()
    _spark_rejects(monkeypatch)
    bot.reply("hello", _Context("spark-next"))

    _spark_answers(monkeypatch, "hi there")
    reply = bot.reply("hello again", _Context("spark-next"))

    assert reply.type == ReplyType.TEXT
    assert reply.content == "hi there"
    messages = bot.sessions.build_session("spark-next").messages
    assert [(m["role"], m["content"]) for m in messages[1:]] == [
        ("user", "hello again"),
        ("assistant", "hi there"),
    ]
