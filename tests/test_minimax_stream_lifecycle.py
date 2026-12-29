from unittest.mock import Mock
import pytest
from models.minimax.minimax_bot import MinimaxBot


@pytest.mark.parametrize("mode", ["success", "http_error", "early_close", "read_error"])
def test_stream_response_closed(monkeypatch, mode):
    bot = MinimaxBot.__new__(MinimaxBot)
    monkeypatch.setattr(
        "models.minimax.minimax_bot.conf",
        lambda: {"minimax_api_key": "test", "minimax_api_base": "https://test.invalid"},
    )
    response = Mock(status_code=500 if mode == "http_error" else 200, text="failed")
    response.iter_content.return_value = iter([b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'])
    response.iter_lines.return_value = iter([b'data: {"choices":[{"delta":{"content":"hi"}}]}', b"data: [DONE]"])
    if mode == "read_error":
        response.iter_lines.side_effect = RuntimeError("broken read")
        response.iter_content.side_effect = RuntimeError("broken read")
    monkeypatch.setattr("models.minimax.minimax_bot.requests.post", Mock(return_value=response))
    stream = bot._handle_stream_response({})
    if mode == "early_close":
        next(stream)
        stream.close()
    else:
        list(stream)
    response.close.assert_called_once()


def _run_stream(monkeypatch, lines):
    bot = MinimaxBot.__new__(MinimaxBot)
    monkeypatch.setattr(
        "models.minimax.minimax_bot.conf",
        lambda: {"minimax_api_key": "test", "minimax_api_base": "https://test.invalid"},
    )
    response = Mock(status_code=200, text="")
    response.iter_lines.return_value = iter(lines)
    monkeypatch.setattr("models.minimax.minimax_bot.requests.post", Mock(return_value=response))
    return list(bot._handle_stream_response({}))


def test_stream_ignores_null_error_and_null_optional_delta_fields(monkeypatch):
    events = _run_stream(
        monkeypatch,
        [
            b'data: {"choices":[{"delta":{"content":"hello","tool_calls":null,"reasoning_details":null}}],"error":null}',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tc_1","function":{"name":"lookup","arguments":null}}]}}]}',
            b'data: {"choices":[{"delta":null,"finish_reason":"stop"}]}',
            b"data: [DONE]",
        ],
    )
    assert not any(ev.get("error") for ev in events), events
    assert any(ev.get("choices", [{}])[0].get("delta", {}).get("content") == "hello" for ev in events)
    assert events[-1]["choices"][0]["finish_reason"] == "stop"


def test_stream_surfaces_string_error_payload_without_attribute_error(monkeypatch):
    events = _run_stream(
        monkeypatch,
        [b'data: {"error":"rate limit exceeded"}'],
    )
    assert events == [{"error": True, "message": "rate limit exceeded", "status_code": 500}]


def test_stream_handles_sparse_reasoning_details_index(monkeypatch):
    events = _run_stream(
        monkeypatch,
        [
            b'data: {"choices":[{"delta":{"reasoning_details":[{"index":1000000000000,"id":"r-2","text":"step two"}]}}]}',
            b"data: [DONE]",
        ],
    )
    assert not any(ev.get("error") for ev in events), events
    assert any(
        ev.get("choices", [{}])[0].get("delta", {}).get("reasoning_content") == "step two"
        for ev in events
    )
