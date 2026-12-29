# encoding:utf-8
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _call_and_capture(monkeypatch, stream=False, **kwargs):
    from config import conf
    from models.linkai.link_ai_bot import LinkAIBot

    captured = {}
    bot = LinkAIBot.__new__(LinkAIBot)

    monkeypatch.setitem(conf(), "model", "gpt-5.4")
    monkeypatch.setitem(conf(), "linkai_api_key", "test-key")
    handler = "_handle_linkai_stream_response" if stream else "_handle_linkai_sync_response"
    monkeypatch.setattr(
        bot,
        handler,
        lambda base_url, headers, body: captured.setdefault("body", body),
    )

    bot.call_with_tools(
        [{"role": "user", "content": "hi"}],
        tools=[],
        stream=stream,
        model="gpt-5.4",
        **kwargs,
    )
    return captured["body"]


def test_linkai_forwards_max_tokens(monkeypatch):
    body = _call_and_capture(monkeypatch, max_tokens=4096)
    assert body["max_tokens"] == 4096


def test_linkai_stream_forwards_max_tokens(monkeypatch):
    body = _call_and_capture(monkeypatch, stream=True, max_tokens=4096)
    assert body["max_tokens"] == 4096


def test_linkai_omits_max_tokens_when_not_set(monkeypatch):
    body = _call_and_capture(monkeypatch)
    assert "max_tokens" not in body
