# encoding:utf-8
"""A rate-limited embeddings request is retried briefly, alone, and then gives up."""
import os
import sys
from email.utils import formatdate

import pytest
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.memory.embedding import provider as mod
from agent.memory.embedding.provider import DoubaoEmbeddingProvider, OpenAIEmbeddingProvider


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body or {}
        self.headers = headers or {}
        self.text = "quota exceeded"

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)


@pytest.fixture
def server(monkeypatch):
    """Answers each POST from a script; records batch sizes and sleeps."""
    state = {"script": [], "sizes": [], "sleeps": []}

    def post(url, headers=None, json=None, timeout=None):
        state["sizes"].append(len(json["input"]))
        answer = state["script"].pop(0)
        if answer == "ok":
            return FakeResponse(200, {"data": [{"index": i, "embedding": [float(i)]}
                                               for i in range(len(json["input"]))]})
        return answer

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(mod.time, "sleep", state["sleeps"].append)
    return state


def _provider():
    return OpenAIEmbeddingProvider(model="text-embedding-3-small", api_key="k", max_batch_size=64)


def test_only_the_rate_limited_batch_is_retried(server):
    server["script"] = ["ok", FakeResponse(429, headers={"Retry-After": "2"}), "ok"]
    vectors = _provider().embed_batch([f"t{i}" for i in range(76)])
    assert len(vectors) == 76
    assert server["sizes"] == [64, 12, 12]
    assert server["sleeps"] == [2.0]


def test_backoff_without_retry_after_then_gives_up(server):
    server["script"] = [FakeResponse(429)] * 3
    with pytest.raises(ValueError, match="rate limit"):
        _provider().embed_batch(["a"])
    assert server["sizes"] == [1, 1, 1]
    assert len(server["sleeps"]) == 2 and 1 <= server["sleeps"][0] < server["sleeps"][1] < 3


def test_a_long_retry_after_is_not_waited_for(server):
    server["script"] = [FakeResponse(429, headers={"Retry-After": "60"})]
    with pytest.raises(ValueError, match="rate limit"):
        _provider().embed_batch(["a"])
    assert server["sleeps"] == []


@pytest.mark.parametrize("seconds", [3, -1])
def test_retry_after_http_date(server, monkeypatch, seconds):
    now = 1_700_000_000
    monkeypatch.setattr(mod.time, "time", lambda: now)
    deadline = formatdate(now + seconds, usegmt=True)
    server["script"] = [FakeResponse(429, headers={"Retry-After": deadline}), "ok"]
    assert len(_provider().embed_batch(["a"])) == 1
    assert server["sleeps"] == [max(0, seconds)]


def test_long_retry_after_http_date_defers_the_batch(server, monkeypatch):
    now = 1_700_000_000
    monkeypatch.setattr(mod.time, "time", lambda: now)
    deadline = formatdate(now + 60, usegmt=True)
    server["script"] = [FakeResponse(429, headers={"Retry-After": deadline})] * 3
    with pytest.raises(mod.EmbeddingRateLimitError) as exc:
        _provider().embed_batch(["a"])
    assert server["sizes"] == [1]
    assert server["sleeps"] == []
    assert exc.value.retry_after == 60


def _retry_info(delay, wrap=False):
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": []},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay},
    ]}}
    return FakeResponse(429, [body] if wrap else body)


@pytest.mark.parametrize("wrap", [False, True])
def test_google_retry_delay_is_followed(server, wrap):
    server["script"] = [_retry_info("1.5s", wrap), "ok"]
    assert len(_provider().embed_batch(["a"])) == 1
    assert server["sleeps"] == [1.5]


def test_a_google_retry_delay_past_the_budget_defers_to_the_next_sync(server):
    server["script"] = [_retry_info("37s")]
    with pytest.raises(ValueError, match="rate limit"):
        _provider().embed_batch(["a"])
    assert server["sizes"] == [1]
    assert server["sleeps"] == []


@pytest.mark.parametrize("header", ["-1", "NaN", "Infinity", "1e999"])
def test_invalid_retry_after_preserves_google_delay(server, header):
    response = _retry_info("37s", wrap=True)
    response.headers = {"Retry-After": header}
    server["script"] = [response] * 3
    with pytest.raises(mod.EmbeddingRateLimitError) as exc:
        _provider().embed_batch(["a"])
    assert server["sizes"] == [1]
    assert server["sleeps"] == []
    assert exc.value.retry_after == 37


def test_unparsable_retry_after_date_on_old_python(server, monkeypatch):
    def parse(value):
        raise TypeError(value)  # What Python < 3.10 raises.

    monkeypatch.setattr(mod, "parsedate_to_datetime", parse)
    response = _retry_info("1.5s")
    response.headers = {"Retry-After": "-1"}
    server["script"] = [response, "ok"]
    _provider().embed_batch(["a"])
    assert server["sleeps"] == [1.5]


def test_retry_after_header_wins_over_the_body(server):
    response = _retry_info("37s")
    response.headers = {"Retry-After": "1"}
    server["script"] = [response, "ok"]
    _provider().embed_batch(["a"])
    assert server["sleeps"] == [1.0]


def test_other_errors_are_not_retried(server):
    server["script"] = [FakeResponse(401)]
    with pytest.raises(ValueError, match="Invalid embedding API key"):
        _provider().embed_batch(["a"])
    assert server["sizes"] == [1]


def test_doubao_retries_too(server, monkeypatch):
    def post(url, headers=None, json=None, timeout=None):
        answer = server["script"].pop(0)
        return FakeResponse(200, {"data": {"embedding": [0.5]}}) if answer == "ok" else answer

    monkeypatch.setattr(requests, "post", post)
    server["script"] = [FakeResponse(429, headers={"Retry-After": "1"}), "ok"]
    assert DoubaoEmbeddingProvider(model="m", api_key="k").embed("a") == [0.5]
    assert server["sleeps"] == [1.0]
