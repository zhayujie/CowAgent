import importlib
import json
from unittest.mock import Mock, PropertyMock
import pytest
import requests

PROVIDERS = [
    ("deepseek", "deepseek_bot", "DeepSeekBot"),
    ("mimo", "mimo_bot", "MimoBot"),
    ("moonshot", "moonshot_bot", "MoonshotBot"),
    ("doubao", "doubao_bot", "DoubaoBot"),
]

_PROXY_ENV_VARS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


def _clear_proxy_env(monkeypatch):
    for var in _PROXY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def prepare(monkeypatch, provider, module, clsname, response):
    source = importlib.import_module(f"models.{provider}.{module}")
    cls = getattr(source, clsname)
    bot = cls.__new__(cls)
    bot.args = {}
    monkeypatch.setattr(source, "conf", lambda: {})
    monkeypatch.setattr(source.requests, "post", Mock(return_value=response))
    return bot


@pytest.mark.parametrize("provider,module,clsname", PROVIDERS)
@pytest.mark.parametrize("mode", ["success", "http_error", "early_close", "read_error"])
def test_native_stream_response_lifecycle(monkeypatch, provider, module, clsname, mode):
    response = Mock(status_code=500 if mode == "http_error" else 200, text="failed")
    wire = b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n'
    response.iter_lines.return_value = iter(wire.splitlines())
    response.iter_content.return_value = iter([wire])
    if mode == "read_error":
        response.iter_lines.side_effect = RuntimeError("broken read")
        response.iter_content.side_effect = RuntimeError("broken read")
    bot = prepare(monkeypatch, provider, module, clsname, response)
    stream = bot._handle_stream_response({})
    if mode == "early_close":
        next(stream)
        stream.close()
    else:
        list(stream)
    response.close.assert_called_once()


def _claude_sse_lines(events):
    return [f"data: {json.dumps(event)}".encode("utf-8") for event in events]


@pytest.mark.parametrize(
    "mode",
    ["success", "http_error", "stream_error_event", "early_close", "read_error"],
)
def test_claude_stream_response_lifecycle(monkeypatch, mode):
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {"claude_api_key": "test", "proxy": ""})

    if mode == "http_error":
        response = Mock(status_code=500, text='{"error":{"message":"server down"}}')
    else:
        response = Mock(status_code=200, text="")
        if mode == "stream_error_event":
            events = [
                {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
                {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
            ]
            response.iter_lines.return_value = iter(_claude_sse_lines(events))
        elif mode == "read_error":
            response.iter_lines.side_effect = RuntimeError("broken read")
        else:
            events = [
                {"type": "message_start", "message": {"usage": {"input_tokens": 5}}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hel"}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
                {"type": "message_stop"},
            ]
            response.iter_lines.return_value = iter(_claude_sse_lines(events))

    monkeypatch.setattr(claude_api_bot.requests, "post", Mock(return_value=response))
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    stream = bot._handle_stream_response({"model": "claude-sonnet-4-6", "messages": []})

    if mode == "early_close":
        first = next(stream)
        assert first["choices"][0]["delta"]["content"] == "hel"
        stream.close()
    else:
        chunks = list(stream)
        if mode == "success":
            text = "".join(
                c["choices"][0]["delta"].get("content", "")
                for c in chunks
                if c.get("choices")
            )
            assert text == "hello"
            assert any(
                c["choices"][0].get("finish_reason") == "end_turn"
                for c in chunks
                if c.get("choices")
            )
        elif mode == "http_error":
            assert chunks[0]["error"] is True
            assert chunks[0]["status_code"] == 500
        elif mode == "stream_error_event":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 529
        elif mode == "read_error":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 500

    response.close.assert_called_once()


def test_claude_eager_input_streaming_retry_closes_both_responses(monkeypatch):
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot, EAGER_INPUT_STREAMING

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {"claude_api_key": "test", "proxy": ""})

    first_response = Mock(status_code=400, text=f"unsupported parameter: {EAGER_INPUT_STREAMING}")
    second_response = Mock(status_code=200, text="")
    second_response.iter_lines.return_value = iter(_claude_sse_lines([
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]))

    monkeypatch.setattr(
        claude_api_bot.requests,
        "post",
        Mock(side_effect=[first_response, second_response]),
    )
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    chunks = list(bot._handle_stream_response({
        "model": "claude-sonnet-4-6",
        "messages": [],
        "tools": [{"name": "read", EAGER_INPUT_STREAMING: True}],
    }))

    assert any(
        c["choices"][0]["delta"].get("content") == "ok"
        for c in chunks
        if c.get("choices")
    )
    first_response.close.assert_called_once()
    second_response.close.assert_called_once()


def test_claude_eager_input_streaming_retry_closes_first_when_retry_fails(monkeypatch):
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot, EAGER_INPUT_STREAMING

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {"claude_api_key": "test", "proxy": ""})

    first_response = Mock(status_code=400, text=f"unsupported parameter: {EAGER_INPUT_STREAMING}")
    monkeypatch.setattr(
        claude_api_bot.requests,
        "post",
        Mock(side_effect=[first_response, requests.ConnectionError("retry boom")]),
    )
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    chunks = list(bot._handle_stream_response({
        "model": "claude-sonnet-4-6",
        "messages": [],
        "tools": [{"name": "read", EAGER_INPUT_STREAMING: True}],
    }))

    assert chunks[-1]["error"] is True
    assert chunks[-1]["status_code"] == 0
    first_response.close.assert_called_once()


def test_claude_stall_retry_closes_first_stream_before_second_attempt(monkeypatch):
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {"claude_api_key": "test", "proxy": ""})

    events = []
    first_response = Mock(status_code=200, text="")
    first_response.close.side_effect = lambda: events.append("close_1")
    first_response.iter_lines.return_value = iter(_claude_sse_lines([
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hmm"}},
    ]))

    second_response = Mock(status_code=200, text="")
    second_response.close.side_effect = lambda: events.append("close_2")
    second_response.iter_lines.return_value = iter(_claude_sse_lines([
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]))

    attempt = {"n": 0}

    class _FakeWatchdog:
        def __init__(self, response):
            attempt["n"] += 1
            self.tripped = attempt["n"] == 1

        def beat(self):
            pass

        def stop(self):
            pass

    def fake_post(*args, **kwargs):
        if len(events) == 0:
            events.append("post_1")
            return first_response
        events.append("post_2")
        return second_response

    monkeypatch.setattr(claude_api_bot, "_StallWatchdog", _FakeWatchdog)
    monkeypatch.setattr(claude_api_bot.requests, "post", fake_post)
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    chunks = list(bot._handle_stream_response({
        "model": "claude-sonnet-4-6",
        "messages": [],
        "thinking": {"type": "adaptive", "display": "summarized"},
        "output_config": {"effort": "high"},
    }))

    assert any(
        c["choices"][0]["delta"].get("content") == "done"
        for c in chunks
        if c.get("choices")
    )
    assert events == ["post_1", "close_1", "post_2", "close_2"]


def test_claude_stall_without_retry_closes_response_before_yielding_error(monkeypatch):
    from models.claudeapi import claude_api_bot
    from models.claudeapi.claude_api_bot import ClaudeAPIBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(claude_api_bot, "conf", lambda: {"claude_api_key": "test", "proxy": ""})

    response = Mock(status_code=200, text="")
    response.iter_lines.return_value = iter([])

    class _TrippedWatchdog:
        def __init__(self, resp):
            self.tripped = True

        def beat(self):
            pass

        def stop(self):
            pass

    monkeypatch.setattr(claude_api_bot, "_StallWatchdog", _TrippedWatchdog)
    monkeypatch.setattr(claude_api_bot.requests, "post", Mock(return_value=response))
    bot = ClaudeAPIBot.__new__(ClaudeAPIBot)
    stream = bot._handle_stream_response({"model": "claude-sonnet-4-6", "messages": []})

    error_chunk = next(stream)
    assert error_chunk["error"] is True
    assert error_chunk["stalled"] is True
    # Inner _stream_once must already be closed when _handle_stream_response breaks out.
    response.close.assert_called_once()
    stream.close()
    response.close.assert_called_once()


@pytest.mark.parametrize(
    "mode",
    ["success", "http_error", "early_close", "read_error", "keepalive_timeout"],
)
def test_gemini_stream_response_lifecycle(monkeypatch, mode):
    from models.gemini import google_gemini_bot
    from models.gemini.google_gemini_bot import GoogleGeminiBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(google_gemini_bot, "conf", lambda: {"gemini_api_key": "test"})

    if mode == "http_error":
        response = Mock(status_code=500, text="backend down")
    else:
        response = Mock(status_code=200, text="")
        if mode == "read_error":
            response.iter_lines.side_effect = RuntimeError("broken read")
        elif mode == "keepalive_timeout":
            clock = {"now": 1000.0}

            class _Clock:
                def time(self):
                    return clock["now"]

                def monotonic(self):
                    return clock["now"]

            monkeypatch.setattr(google_gemini_bot, "time", _Clock())

            def _keepalive_lines():
                for _ in range(12):
                    clock["now"] += 20.0
                    yield b": keep-alive"

            response.iter_lines.side_effect = _keepalive_lines
        else:
            response.iter_lines.return_value = iter([
                b'data: {"candidates":[{"content":{"parts":[{"text":"hel"}]}}]}',
                b'data: {"candidates":[{"content":{"parts":[{"text":"lo"}]},"finishReason":"STOP"}]}',
            ])

    monkeypatch.setattr(google_gemini_bot.requests, "post", Mock(return_value=response))
    bot = GoogleGeminiBot.__new__(GoogleGeminiBot)
    stream = bot.call_with_tools(
        [{"role": "user", "content": "hi"}],
        model="gemini-2.5-flash",
        stream=True,
    )

    if mode == "http_error":
        # Non-200 streaming responses must be released before returning error_generator.
        response.close.assert_called_once()
        chunks = list(stream)
        assert chunks[0]["error"] is True
        assert chunks[0]["status_code"] == 500
    elif mode == "early_close":
        first = next(stream)
        assert first["choices"][0]["delta"]["content"] == "hel"
        stream.close()
    else:
        chunks = list(stream)
        if mode == "success":
            text = "".join(
                c["choices"][0]["delta"].get("content", "")
                for c in chunks
                if c.get("choices")
            )
            assert text == "hello"
            assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
        elif mode == "read_error":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 500
        elif mode == "keepalive_timeout":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 504

    response.close.assert_called_once()


def test_gemini_http_error_closes_response_if_body_read_fails(monkeypatch):
    from models.gemini import google_gemini_bot
    from models.gemini.google_gemini_bot import GoogleGeminiBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(google_gemini_bot, "conf", lambda: {"gemini_api_key": "test"})

    response = Mock(status_code=502)
    type(response).text = PropertyMock(side_effect=RuntimeError("broken error body"))
    monkeypatch.setattr(google_gemini_bot.requests, "post", Mock(return_value=response))

    bot = GoogleGeminiBot.__new__(GoogleGeminiBot)
    chunks = list(bot.call_with_tools(
        [{"role": "user", "content": "hi"}],
        model="gemini-2.5-flash",
        stream=True,
    ))

    assert chunks[0]["error"] is True
    assert "broken error body" in chunks[0]["message"]
    response.close.assert_called_once()


@pytest.mark.parametrize(
    "mode",
    ["success", "http_error", "stream_error", "keepalive_timeout", "early_close", "read_error"],
)
def test_linkai_stream_response_lifecycle(monkeypatch, mode):
    from models.linkai import link_ai_bot
    from models.linkai.link_ai_bot import LinkAIBot

    _clear_proxy_env(monkeypatch)
    monkeypatch.setattr(link_ai_bot, "conf", lambda: {})

    if mode == "http_error":
        response = Mock(status_code=500, text='{"error":{"message":"server down"}}')
    else:
        response = Mock(status_code=200, text="")
        if mode == "stream_error":
            response.iter_lines.return_value = iter([
                b'data: {"type":"error","error":{"message":"Overloaded","http_code":"429"}}',
            ])
        elif mode == "read_error":
            response.iter_lines.side_effect = RuntimeError("broken read")
        elif mode == "keepalive_timeout":
            clock = {"now": 0.0}

            class _Clock:
                @staticmethod
                def monotonic():
                    return clock["now"]

            monkeypatch.setattr(link_ai_bot, "time", _Clock())

            def _keepalive_lines():
                for _ in range(12):
                    clock["now"] += 20.0
                    yield b": keep-alive"

            response.iter_lines.side_effect = _keepalive_lines
        else:
            response.iter_lines.return_value = iter([
                b'data: {"choices":[{"delta":{"content":"hel"}}]}',
                b'data: {"choices":[{"delta":{"content":"lo"}}]}',
                b"data: [DONE]",
            ])

    monkeypatch.setattr(link_ai_bot.requests, "post", Mock(return_value=response))
    bot = LinkAIBot.__new__(LinkAIBot)
    stream = bot._handle_linkai_stream_response("https://api.link-ai.tech", {}, {"stream": True})

    if mode == "early_close":
        first = next(stream)
        assert first["choices"][0]["delta"]["content"] == "hel"
        stream.close()
    else:
        chunks = list(stream)
        if mode == "success":
            text = "".join(
                c["choices"][0]["delta"].get("content", "")
                for c in chunks
                if c.get("choices")
            )
            assert text == "hello"
        elif mode == "http_error":
            assert chunks[0]["error"] is True
            assert chunks[0]["status_code"] == 500
        elif mode == "stream_error":
            assert chunks[0]["error"] is True
            assert chunks[0]["status_code"] == 429
        elif mode == "keepalive_timeout":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 504
        elif mode == "read_error":
            assert chunks[-1]["error"] is True
            assert chunks[-1]["status_code"] == 500

    response.close.assert_called_once()


def test_deepseek_stream_guards_null_and_non_dict_fields(monkeypatch):
    wire_lines = [
        b"data: null",
        b'data: {"choices": [null]}',
        b'data: {"choices": [{"delta": {"reasoning_content": "plan"}}]}',
        b'data: {"choices": [{"delta": {"content": "hi"}}]}',
        b'data: {"choices": [{"delta": {"tool_calls": [null, {"index": 0, "id": "call_1", "function": null}]}}]}',
        b'data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "read", "arguments": null}}]}}]}',
        b'data: {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}}]}',
        b'data: {"choices": [{"delta": null, "finish_reason": "tool_calls"}]}',
        b'data: {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 5}}',
        b"data: [DONE]",
    ]
    response = Mock(status_code=200, text="")
    response.iter_lines.return_value = iter(wire_lines)
    bot = prepare(monkeypatch, "deepseek", "deepseek_bot", "DeepSeekBot", response)

    chunks = list(bot._handle_stream_response({"model": "deepseek-chat", "messages": []}))

    assert not any(c.get("error") for c in chunks)
    reasoning = [
        c["choices"][0]["delta"]["reasoning_content"]
        for c in chunks
        if c.get("choices") and c["choices"][0]["delta"].get("reasoning_content")
    ]
    content = [
        c["choices"][0]["delta"]["content"]
        for c in chunks
        if c.get("choices") and c["choices"][0]["delta"].get("content")
    ]
    tool_deltas = [
        c["choices"][0]["delta"]["tool_calls"][0]
        for c in chunks
        if c.get("choices") and c["choices"][0]["delta"].get("tool_calls")
    ]
    assert reasoning == ["plan"]
    assert content == ["hi"]
    assert len(tool_deltas) == 3
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
    assert chunks[-1]["usage"] == {"prompt_tokens": 3, "completion_tokens": 5}
    response.close.assert_called_once()
