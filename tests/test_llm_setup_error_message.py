"""A model call that fails for good reads as "Model call failed: <reason>".

The raw provider reply ("Authentication Fails, Your api key: ****3123 is
invalid (Status: 401, Code: , Type: )") left users guessing which setting was
wrong. A wrong key, address or model, or an empty balance, now says where to
look, and the raw reply rides along as detail (credentials masked) for the
channels to fold away or append.
"""

import pytest

from agent.protocol.agent_stream import (
    AgentStreamExecutor,
    ModelCallError,
    _model_call_error,
    _setup_error_reason,
    model_error_text,
)
from tests.sleep_stub import stub_sleep

BAD_KEY = "Authentication Fails, Your api key: ****3123 is invalid (Status: 401, Code: , Type: )"
NO_BALANCE = "Insufficient Balance (Status: 402, Code: invalid_request_error, Type: unknown_error)"
BAD_BASE = "404 page not found (Status: 404, Code: , Type: )"
SDK_STYLE = "Error code: 401 - {'error': {'message': 'Incorrect API key provided'}}"
KEY_NOT_VALID_400 = "API key not valid. Please pass a valid API key. (Status: 400, Code: 400, Type: INVALID_ARGUMENT)"
BAD_MODEL = "The model `gpt-9` does not exist (Status: N/A, Code: model_not_found, Type: invalid_request_error)"


@pytest.mark.parametrize("error, status", [
    (BAD_KEY, "401"), (NO_BALANCE, "402"), (BAD_BASE, "404"), (SDK_STYLE, "401"), (KEY_NOT_VALID_400, "400"),
])
def test_setup_errors_get_a_readable_reason(error, status):
    reason = _setup_error_reason(error)
    assert reason and f"HTTP {status}" in reason


def test_a_model_named_wrong_without_status_still_maps():
    assert _setup_error_reason(BAD_MODEL)


@pytest.mark.parametrize("error", [
    "Internal server error (Status: 500, Code: , Type: )",
    "Read timed out. (read timeout=60)",
    "prompt has 4010 tokens (Status: 400, Code: , Type: )",
])
def test_other_errors_have_no_setup_reason(error):
    assert _setup_error_reason(error) is None


TOP_UP_NOTE = "Credit is used up. Top up at https://example.com/billing."


def test_a_balance_error_adds_the_providers_own_message():
    reason = _setup_error_reason(NO_BALANCE, TOP_UP_NOTE)
    first, second = reason.split("\n")
    assert "HTTP 402" in first
    assert second.endswith(TOP_UP_NOTE)


@pytest.mark.parametrize("provider_message", [
    "",
    "   ",
    "x" * 201,
    "line one\nline two",
    "upstream: {'error': {'message': 'no money'}}",
    "<html><body>Payment Required</body></html>",
    "[402] payment required",
    "Traceback (most recent call last): boom",
])
def test_a_provider_message_that_cant_be_shown_as_is_is_left_out(provider_message):
    assert _setup_error_reason(NO_BALANCE, provider_message) == _setup_error_reason(NO_BALANCE)


def test_the_provider_message_is_only_added_to_balance_errors():
    assert _setup_error_reason(BAD_KEY, TOP_UP_NOTE) == _setup_error_reason(BAD_KEY)


def test_a_provider_message_has_its_credentials_masked():
    reason = _setup_error_reason(NO_BALANCE, "key sk-proj-ABCDEFGHIJKLMNOP has no credit left")
    assert "ABCDEFGHIJKLMNOP" not in reason
    assert "sk-***" in reason


def test_a_known_failure_keeps_the_raw_reply_as_detail():
    err = _model_call_error(BAD_KEY, _setup_error_reason(BAD_KEY))
    assert str(err).startswith(("模型调用失败：", "Model call failed: "))
    assert BAD_KEY not in str(err)
    assert err.detail == BAD_KEY


def test_an_unknown_failure_shows_the_raw_reply_without_repeating_it():
    raw = "Internal server error (Status: 500, Code: , Type: )"
    err = _model_call_error(raw)
    assert raw in str(err)
    assert err.detail == ""


def test_a_long_unknown_failure_is_cut_short_with_the_whole_reply_as_detail():
    raw = "upstream said: " + "x" * 1000
    err = _model_call_error(raw)
    assert len(str(err)) < 400
    assert err.detail == raw


@pytest.mark.parametrize("raw, secret", [
    ("Max retries exceeded with url: /v1beta/models/m:stream?alt=sse&key=AIzaSyDUMMYDUMMYDUMMY (Status: 500)", "AIzaSyDUMMYDUMMYDUMMY"),
    ("sent header Authorization: Bearer abc.def-123 and got 401", "abc.def-123"),
    ("key sk-proj-ABCDEFGHIJKLMNOP rejected (Status: 401)", "ABCDEFGHIJKLMNOP"),
])
def test_credentials_never_reach_the_message_or_detail(raw, secret):
    err = _model_call_error(raw, _setup_error_reason(raw))
    assert secret not in str(err)
    assert secret not in err.detail


def test_plain_text_channels_append_the_detail_cut_short():
    assert model_error_text("failed") == "failed"
    text = model_error_text("failed", "y" * 1000)
    assert text.startswith("failed\n\n")
    assert len(text) < 400


class _Model:
    model = "primary-model"

    def __init__(self, error, chain=()):
        self.error = error
        self.chain = list(chain)
        self.calls = []

    def fallback_available(self):
        return bool(self.chain)

    def use_fallback(self):
        if not self.chain:
            return False
        self.model = self.chain.pop(0)
        return True

    def call_stream(self, request):
        self.calls.append(self.model)
        raise Exception(self.error)


def _executor(model, monkeypatch):
    executor = AgentStreamExecutor.__new__(AgentStreamExecutor)
    executor.model = model
    executor.agent = None
    executor.messages = []
    executor.tools = {}
    executor.system_prompt = ""
    monkeypatch.setattr(executor, "_validate_and_fix_messages", lambda: None)
    monkeypatch.setattr(executor, "_prepare_messages", lambda: [])
    monkeypatch.setattr(executor, "_identify_complete_turns", lambda: [])
    monkeypatch.setattr(executor, "_emit_event", lambda *a, **k: None)
    monkeypatch.setattr(executor, "_is_thinking_enabled", lambda: False)
    stub_sleep(monkeypatch)
    return executor


def test_a_rejected_key_fails_once_with_the_readable_reason(monkeypatch):
    model = _Model(BAD_KEY)
    executor = _executor(model, monkeypatch)

    with pytest.raises(ModelCallError) as caught:
        executor._call_llm_stream(retry_on_empty=False)

    assert model.calls == ["primary-model"]
    assert str(caught.value) == str(_model_call_error(BAD_KEY, _setup_error_reason(BAD_KEY)))
    assert caught.value.detail == BAD_KEY


class _StreamErrorModel(_Model):
    """Reports the failure as an error chunk in the stream, as OpenAI-compatible bots do."""

    def call_stream(self, request):
        self.calls.append(self.model)
        yield {
            "error": {"message": TOP_UP_NOTE, "type": "insufficient_quota", "code": "insufficient_balance"},
            "message": TOP_UP_NOTE,
            "status_code": 402,
        }


def test_an_empty_balance_in_the_stream_shows_the_providers_message(monkeypatch):
    model = _StreamErrorModel("")
    executor = _executor(model, monkeypatch)

    with pytest.raises(ModelCallError) as caught:
        executor._call_llm_stream(retry_on_empty=False)

    assert model.calls == ["primary-model"]
    message = str(caught.value)
    assert "HTTP 402" in message
    assert message.endswith(TOP_UP_NOTE)
    assert TOP_UP_NOTE in caught.value.detail
