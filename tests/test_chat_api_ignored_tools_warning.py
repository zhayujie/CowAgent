# encoding:utf-8
"""A caller that supplies `tools` is told they were ignored: the Agent answers
with its own tools, and a silent plain-text reply reads as "this model cannot
call tools"."""
import json
import sys
import types

from channel.web.api import openai_compat


def test_tools_produce_a_warning():
    message = openai_compat._ignored_tools_warning(
        {"tools": [{"type": "function", "function": {"name": "read_file"}}]}
    )
    assert "ignored" in message
    assert "'tools'" in message


def test_a_request_without_tools_gets_no_warning():
    assert openai_compat._ignored_tools_warning({}) == ""
    assert openai_compat._ignored_tools_warning({"tools": []}) == ""
    assert openai_compat._ignored_tools_warning({"tools": None}) == ""


def test_a_malformed_tools_value_is_left_to_the_parser():
    assert openai_compat._ignored_tools_warning({"tools": "auto"}) == ""


def test_the_handler_sends_the_warning_as_a_header(monkeypatch):
    headers = {}
    logged = []

    body = {
        "messages": [{"role": "user", "content": "hi"}],
        "tools": [{"type": "function", "function": {"name": "read_file"}}],
    }
    fake_web = types.SimpleNamespace(
        data=lambda: json.dumps(body).encode(),
        header=lambda key, value: headers.__setitem__(key, value),
        ctx=types.SimpleNamespace(env={}, status=""),
    )
    monkeypatch.setitem(sys.modules, "web", fake_web)
    monkeypatch.setattr(openai_compat, "_served_token", lambda: "token")
    monkeypatch.setattr(
        openai_compat, "handle_chat_completions", lambda *a, **k: {"id": "chatcmpl-1"}
    )
    monkeypatch.setattr(openai_compat, "logger", types.SimpleNamespace(
        info=lambda msg: logged.append(("info", msg)),
        warning=lambda msg: logged.append(("warning", msg)),
    ))

    result = openai_compat.OpenAIChatCompletionsHandler().POST()

    assert json.loads(result) == {"id": "chatcmpl-1"}
    assert "ignored" in headers["X-CowAgent-Warning"]
    # Browser callers can only read a custom response header that CORS exposes.
    assert "X-CowAgent-Warning" in headers["Access-Control-Expose-Headers"]
    # Agent clients send tools on every request, so this must not be a warning.
    assert [level for level, _ in logged] == ["info"]


def test_the_handler_sends_no_header_without_tools(monkeypatch):
    headers = {}

    fake_web = types.SimpleNamespace(
        data=lambda: json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode(),
        header=lambda key, value: headers.__setitem__(key, value),
        ctx=types.SimpleNamespace(env={}, status=""),
    )
    monkeypatch.setitem(sys.modules, "web", fake_web)
    monkeypatch.setattr(openai_compat, "_cors", lambda: None)
    monkeypatch.setattr(openai_compat, "_served_token", lambda: "token")
    monkeypatch.setattr(
        openai_compat, "handle_chat_completions", lambda *a, **k: {"id": "chatcmpl-2"}
    )

    openai_compat.OpenAIChatCompletionsHandler().POST()

    assert "X-CowAgent-Warning" not in headers
