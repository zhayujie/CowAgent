"""Offline tests through WebFetch and the Requests transport, with no real DNS or API."""

import io
import json
import os
import socket
from unittest.mock import Mock, patch

import pytest
import requests

from agent.tools.utils.url_safety import strict_url_guard
from agent.tools.web_fetch import context, web_fetch

KEY = "fixture-context-secret"
URL = "https://93.184.216.34/article"
OK = {"markdown": {"status": "success", "data": "# Tea"}}


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    config = {"tools": {"web_fetch": {"provider": "context"}, "web_search": {}}}
    monkeypatch.setattr(web_fetch, "conf", lambda: config)
    monkeypatch.setattr(socket, "getaddrinfo", Mock(side_effect=AssertionError("unexpected DNS")))
    monkeypatch.setattr(web_fetch.WebFetch, "_fetch_webpage", Mock(side_effect=AssertionError("fallback")))
    with patch.dict(os.environ, {"CONTEXT_DEV_API_KEY": KEY, "WEB_SECURITY_SSRF_PROTECTION": "false"}, clear=True):
        yield config["tools"]


@pytest.fixture(autouse=True)
def send(monkeypatch):
    transport = Mock(side_effect=AssertionError("unexpected HTTP"))
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", transport)
    return transport


def respond(send, payload=OK, status=200):
    response = requests.Response()
    response.status_code = status
    response.raw = io.BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
    send.side_effect = None
    send.return_value = response
    return response


def run(url=URL):
    return web_fetch.WebFetch().execute({"url": url})


@pytest.mark.parametrize("saved", [None, "  saved-secret  "])
def test_contract(cfg, send, saved):
    cfg["web_search"]["context_api_key"] = saved
    key = saved.strip() if saved else KEY
    cfg["web_fetch"].update(provider=" Context ", base_url="https://ignored.invalid")
    respond(send, {**OK, "metadata": {"title": "Tea"}})
    result = run()
    assert result.status == "success"
    assert result.result == "Title: Tea\n\nContent:\n# Tea"
    send.assert_called_once()
    request = send.call_args.args[0]
    assert request.method == "POST" and request.url == "https://api.context.dev/v1/web/scrape"
    assert request.headers["Authorization"] == "Bearer " + key
    assert json.loads(request.body) == {"url": URL, "formats": {"markdown": True}}
    assert send.call_args.kwargs["stream"] and send.call_args.kwargs["timeout"] == (10, 30)


def test_key_alone_does_not_select_context(cfg):
    cfg.pop("web_fetch")
    with patch.object(web_fetch.WebFetch, "_fetch_webpage") as direct:
        run()
        direct.assert_called_once_with(URL)


def test_document_stays_local():
    with patch.object(web_fetch.WebFetch, "_fetch_document") as document:
        run(URL + ".pdf")
        document.assert_called_once_with(URL + ".pdf")


@pytest.mark.parametrize("key", ["", "   ", "bad\r\nheader"])
def test_no_anonymous_access(key):
    os.environ["CONTEXT_DEV_API_KEY"] = key
    assert "CONTEXT_DEV_API_KEY" in run("https://example.org").result


@pytest.mark.parametrize("url", [
    "http://localhost", "https://server.internal", "http://127.0.0.1", "http://[::1]", "http://169.254.169.254/", "http://10.0.0.1/a.pdf",
    "https://user:secret@93.184.216.34/", "https://[broken", "https://93.184.216.34:99999",
    URL + "?token=secret", URL + "#secret", URL + "/%74oken/secret", URL + "/" + KEY,
    URL + "%3Fsignature%3Dsecret", "https://127.0.0.1\\@93.184.216.34/",
])
def test_reject_before_disclosure(url):
    result = run(url)
    assert result.status == "error" and "fixture-context" not in result.result and url not in result.result


def test_respects_allowlist_and_rejects_mixed_dns():
    with strict_url_guard(["example.org"]):
        assert run().status == "error"
        socket.getaddrinfo.side_effect = None
        socket.getaddrinfo.return_value = [(2, 1, 6, "", (ip, 0)) for ip in ("8.8.8.8", "10.0.0.1")]
        assert run("https://example.org").status == "error"


@pytest.mark.parametrize("status", [302, 307, 401, 402, 403, 429, 500])
def test_http_error_never_reads_body_or_follows_redirect(send, status):
    response = respond(send, KEY, status)
    response.headers["Location"] = "https://example.org/" + KEY
    response.raw.read = Mock(side_effect=AssertionError("read error body"))
    result = run()
    assert result.status == "error" and KEY not in result.result and str(status) in result.result
    assert response.raw.closed
    send.assert_called_once()


@pytest.mark.parametrize("payload", [
    b"invalid", [], {}, {"markdown": KEY}, {"markdown": {"data": KEY}},
    {"markdown": {"status": "failed", "data": KEY}},
    {"markdown": {"status": "success", "data": "  "}},
    {"markdown": {"status": "success", "data": [KEY]}},
    {**OK, "success": False}, {**OK, "finalUrl": "http://10.0.0.1/"},
    {**OK, "metadata": {"final_url": "http://127.0.0.1/"}},
])
def test_invalid_payload(send, payload):
    respond(send, payload)
    result = run()
    assert result.status == "error" and KEY not in result.result and "# Tea" not in result.result


@pytest.mark.parametrize("error", [requests.Timeout(KEY), requests.ConnectionError(KEY)])
def test_transport_failure(send, error):
    send.side_effect = error
    result = run()
    assert result.status == "error" and KEY not in result.result


def test_download_limit(monkeypatch, send):
    monkeypatch.setattr(context, "MAX_RESPONSE_BYTES", 10)
    response = respond(send)
    assert "limit" in run().result
    assert response.raw.closed


@pytest.mark.parametrize("text", ["茶" * 60000, "tea\n" * 10000])
def test_output_limits_and_redaction(send, text):
    respond(send, {"title": KEY, "markdown": {"status": "success", "data": KEY + text}})
    result = run()
    assert result.status == "success" and KEY not in result.result
    assert result.result.endswith("[Content truncated]")
    assert len(result.result.encode()) <= web_fetch.DEFAULT_MAX_BYTES
    assert len(result.result.splitlines()) <= web_fetch.DEFAULT_MAX_LINES


def test_document_redirect_is_still_guarded(tmp_path):
    redirect = requests.Response()
    redirect.status_code = 302
    redirect.headers["Location"] = "http://127.0.0.1/private"
    redirect.raw = io.BytesIO()
    with patch.object(web_fetch.WebFetch, "_ensure_tmp_dir", return_value=str(tmp_path)), \
            patch("agent.tools.utils.url_safety._get", return_value=redirect) as get:
        assert run(URL + ".pdf").status == "error"
        get.assert_called_once()
        assert redirect.raw.closed


def test_read_deadline(send):
    response = respond(send)
    with patch("common.media_download.time.monotonic", side_effect=[0, 61]):
        assert "timed out" in run().result
    assert response.raw.closed


def test_public_dns_and_success_flag(send):
    socket.getaddrinfo.side_effect = None
    socket.getaddrinfo.return_value = [(2, 1, 6, "", ("93.184.216.34", 0))]
    respond(send, {"markdown": {"success": True, "data": "# Example"}})
    assert run("https://example.org").status == "success"
    socket.getaddrinfo.assert_called_once()


def test_unresolved_host_is_rejected():
    socket.getaddrinfo.side_effect = socket.gaierror(KEY)
    result = run("https://example.org")
    assert result.status == "error" and KEY not in result.result


@pytest.mark.parametrize("change", ["", "replacement"])
def test_discard_response_when_key_changes(send, change):
    reply = respond(send)

    def rotate(*args, **kwargs):
        os.environ["CONTEXT_DEV_API_KEY"] = change
        return reply

    send.side_effect = rotate
    result = run()
    assert result.status == "error" and "# Tea" not in result.result
    send.assert_called_once()


@pytest.mark.parametrize("payload", [
    {**OK, "partial": True},
    {"markdown": {"requested": False, "success": True, "data": "# Tea"}},
    {"markdown": {"success": True, "data": "bad\x00text"}},
])
def test_reject_inconsistent_response(send, payload):
    respond(send, payload)
    assert run().status == "error"


def test_key_removal_before_repeated_lookup(send):
    respond(send)
    assert run().status == "success"
    os.environ.pop("CONTEXT_DEV_API_KEY")
    assert run().status == "error"
    send.assert_called_once()
