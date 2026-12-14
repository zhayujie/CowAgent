"""Offline contract tests for the TinyFish backends behind web_search and web_fetch."""

import io
import json
import os
import socket
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from urllib3 import connection

from agent.tools.utils.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES
from agent.tools.web_fetch import web_fetch as fetch
from agent.tools.web_search import web_search as search
from channel.web.api import models


KEY = "fixture-secret-not-a-real-key"
URL = "https://93.184.216.34/article"


@pytest.fixture
def cfg(monkeypatch):
    config = {"tools": {"web_fetch": {"provider": "tinyfish"}, "web_search": {}}}
    for module in (search, fetch, models):
        monkeypatch.setattr(module, "conf", lambda: config)
    monkeypatch.setattr("models.cowagent_provider.resolve_cowagent_credentials", lambda: ("", ""))
    monkeypatch.setattr(socket, "getaddrinfo", Mock(side_effect=AssertionError("unexpected DNS lookup")))
    with patch.dict(os.environ, {
        "TINYFISH_API_KEY": KEY, "WEB_SECURITY_SSRF_PROTECTION": "true", "NO_PROXY": "*",
    }, clear=True):
        yield config


@pytest.fixture
def http(monkeypatch):
    wire = Mock()

    def connect(conn):
        wire.connect(conn.host, conn.port, conn.timeout)
        conn.sock = wire
        conn.is_verified = True

    monkeypatch.setattr(connection.HTTPSConnection, "connect", connect)

    def respond(payload=None, status=200, raw=None, headers=b""):
        body = raw if raw is not None else json.dumps(payload).encode()
        reply = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)}\r\n".encode() + headers + b"\r\n" + body
        wire.makefile.side_effect = lambda *args: io.BytesIO(reply)
        return wire

    return respond


def sent_request(wire):
    """Return (host, method, path, headers, body) of the single request on the wire."""
    wire.connect.assert_called_once()
    host = wire.connect.call_args.args[0]
    data = b"".join(call.args[0] for call in wire.sendall.call_args_list)
    assert data.count(b" HTTP/1.1\r\n") == 1
    head, _, body = data.partition(b"\r\n\r\n")
    request_line, *header_lines = head.decode().split("\r\n")
    method, path, _ = request_line.split()
    headers = {k.lower(): v.strip() for k, _, v in (line.partition(":") for line in header_lines)}
    return host, method, path, headers, body


def run_search(count=10, freshness=None):
    args = {"provider": "tinyfish", "query": "tea & coffee", "count": count}
    if freshness is not None:
        args["freshness"] = freshness
    return search.WebSearch().execute(args)


def run_fetch(url=URL):
    return fetch.WebFetch().execute({"url": url})


ROW = {"position": 1, "site_name": "example.com", "title": "Tea", "url": URL,
       "snippet": "Text", "date": "May 20, 2026"}


@pytest.mark.parametrize("count,expected", [(2, 2), (50, 10)])
def test_search_contract(cfg, http, count, expected):
    cfg["tools"]["web_search"]["tinyfish_api_key"] = " saved-key "
    conn = http({"query": "tea & coffee", "page": 0, "total_results": 14,
                 "results": [None, {"url": "javascript:void(0)"}] + [ROW] * 12})
    result = run_search(count)
    assert result.status == "success"
    assert result.result == {
        "query": "tea & coffee", "backend": "tinyfish", "total": expected, "count": expected,
        "results": [{"title": "Tea", "url": URL, "snippet": "Text",
                     "siteName": "example.com", "datePublished": "May 20, 2026"}] * expected,
    }
    host, method, path, headers, _ = sent_request(conn)
    assert (host, method, urlsplit(path).path) == ("api.search.tinyfish.ai", "GET", "/")
    assert parse_qs(urlsplit(path).query) == {"query": ["tea & coffee"]}
    # The key travels only in the X-API-Key header, never in the URL.
    assert headers["x-api-key"] == "saved-key" and "authorization" not in headers
    assert headers["x-tf-client-name"] == "cowagent"
    assert "saved-key" not in path


@pytest.mark.parametrize("freshness,expected", [
    ("noLimit", {}),
    ("oneDay", {"recency_minutes": ["1440"]}),
    ("oneWeek", {"recency_minutes": ["10080"]}),
    ("2025-01-01..2025-02-01", {"after_date": ["2025-01-01"], "before_date": ["2025-02-01"]}),
    ("2025-02-01..2025-01-01", {}),
    ("2025-1-1..soon", {}),
    ("lastCentury", {}),
])
def test_search_freshness(cfg, http, freshness, expected):
    conn = http({"results": []})
    assert run_search(freshness=freshness).status == "success"
    _, _, path, _, _ = sent_request(conn)
    params = parse_qs(urlsplit(path).query)
    params.pop("query")
    assert params == expected


def test_search_rejects_malformed_results(cfg, http):
    http({"results": {}})
    assert run_search().status == "error"


def test_fetch_contract(cfg, http):
    conn = http({"results": [{"url": URL, "final_url": URL, "title": " Drinks ", "text": "# Tea\n\n* Coffee",
                              "format": "markdown"}], "errors": []})
    result = run_fetch()
    assert result.status == "success"
    assert result.result == "Title: Drinks\n\nContent:\n# Tea\n\n* Coffee"
    host, method, path, headers, body = sent_request(conn)
    assert (host, method, path) == ("api.fetch.tinyfish.ai", "POST", "/")
    assert headers["x-api-key"] == KEY and "authorization" not in headers
    assert headers["x-tf-client-name"] == "cowagent"
    assert json.loads(body) == {"urls": [URL], "format": "markdown",
                                "per_url_timeout_ms": fetch.TINYFISH_PAGE_TIMEOUT_MS}
    conn.settimeout.assert_called_with(fetch.TINYFISH_READ_TIMEOUT)


def test_fetch_per_url_error_inside_a_200(cfg, http):
    http({"results": [], "errors": [{"url": URL, "error": "page_not_found", "status": 404}]})
    result = run_fetch()
    assert result.status == "error" and "page_not_found" in result.result


@pytest.mark.parametrize("payload", [{"results": [], "errors": []}, {"results": [{"text": "  "}]},
                                     {"results": [{"text": None}]}, {}])
def test_fetch_rejects_missing_content(cfg, http, payload):
    http(payload)
    assert run_fetch().status == "error"


def test_fetch_rejects_blocked_final_url(cfg, http):
    http({"results": [{"url": URL, "final_url": "http://127.0.0.1/", "text": "redirected"}]})
    result = run_fetch()
    assert result.status == "error" and "redirected" not in result.result


def test_fetch_output_limit(cfg, http):
    http({"results": [{"text": "line\n" * DEFAULT_MAX_LINES + "last-line"}]})
    result = run_fetch()
    assert result.status == "success" and "truncated" in result.result.lower()
    assert "last-line" not in result.result and len(result.result.encode()) <= DEFAULT_MAX_BYTES


@pytest.mark.parametrize("run", [run_search, run_fetch])
@pytest.mark.parametrize("payload,status,raw,expected", [
    (None, 200, b"<not JSON>", "Invalid TinyFish response"),
    ([], 200, None, "Invalid TinyFish response"),
    ({"error": KEY}, 401, None, "Invalid TinyFish API key"),
    ({"error": KEY}, 402, None, "HTTP 402 (INSUFFICIENT_CREDITS)"),
    ({"error": KEY}, 429, None, "HTTP 429 (RATE_LIMIT_EXCEEDED)"),
    ({"error": KEY}, 500, None, "HTTP 500"),
    (None, 302, b"", "HTTP 302"),
])
def test_failures_never_echo_key(cfg, http, run, payload, status, raw, expected, caplog):
    conn = http(payload, status, raw, headers=b"Location: https://other.invalid/\r\n" if status == 302 else b"")
    result = run()
    assert result.status == "error" and expected in result.result
    assert KEY not in result.result + caplog.text
    # Redirects are not followed, so the key never reaches another host.
    assert sent_request(conn)[0] in ("api.search.tinyfish.ai", "api.fetch.tinyfish.ai")


@pytest.mark.parametrize("run", [run_search, run_fetch])
def test_connection_errors_are_sanitized(cfg, run, monkeypatch, caplog):
    error = requests.ConnectionError(f"could not reach host with X-API-Key {KEY}")
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", Mock(side_effect=error))
    result = run()
    assert result.status == "error" and "Failed to connect" in result.result
    assert KEY not in result.result + caplog.text


def test_redacts_echoes_even_on_success(cfg, http):
    http({"results": [{"url": URL, "snippet": KEY}]})
    results = run_search().result["results"]
    http({"results": [{"text": KEY}]})
    result = run_fetch()
    assert result.status == "success" and result.result.startswith("Title: Untitled\n")
    assert KEY not in str(results) + result.result


def test_missing_key_and_blocked_urls_are_local(cfg, http, monkeypatch):
    conn = http({})
    for url in ("file:///etc/hosts", "http://127.0.0.1/", "http://169.254.169.254/latest"):
        assert run_fetch(url).status == "error"
    monkeypatch.delenv("TINYFISH_API_KEY")
    assert "tinyfish" not in search.configured_providers()
    result = run_fetch()
    assert result.status == "error" and "TINYFISH_API_KEY" in result.result
    conn.connect.assert_not_called()


def test_existing_routes_win(cfg, http, monkeypatch):
    del cfg["tools"]["web_fetch"]["provider"]
    cfg["tools"]["web_search"]["keenable_anonymous"] = True
    monkeypatch.setattr(fetch.WebFetch, "_fetch_webpage", lambda self, url: "direct")
    monkeypatch.setattr(fetch.WebFetch, "_fetch_document", lambda self, url: "document")
    conn = http({})
    assert search.WebSearch()._resolve_provider(None) != "tinyfish"
    assert search.WebSearch()._resolve_provider("tinyfish") == "tinyfish"
    assert run_fetch() == "direct"
    cfg["tools"]["web_fetch"]["provider"] = "tinyfish"
    assert run_fetch(URL + ".pdf") == "document"
    conn.connect.assert_not_called()


def test_settings_save_mask_and_disable(cfg, monkeypatch):
    handler = models.ModelsHandler()
    write = Mock()
    monkeypatch.setattr(handler, "_read_file_config", lambda: {})
    monkeypatch.setattr(handler, "_write_file_config", write)
    saved = KEY + "-saved"
    reply = handler._handle_set_search_credential({"provider": "tinyfish", "api_key": saved})
    assert json.loads(reply)["status"] == "success"
    assert write.call_args.args[0]["tools"]["web_search"]["tinyfish_api_key"] == saved
    assert search._get_api_key("tinyfish") == saved
    entry = next(p for p in handler._search_capability(cfg)["providers"] if p["id"] == "tinyfish")
    assert entry["configured"] and entry["needs_dedicated_key"] and entry["api_key_masked"]
    assert saved not in str(entry) + reply
    cfg["tools"]["web_search"]["disabled_providers"] = ["tinyfish"]
    assert "tinyfish" not in search.configured_providers()
