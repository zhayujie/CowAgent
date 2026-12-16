"""A guarded fetch connects to the address it validated, not a second DNS answer."""

import http.server
import io
import socket
import threading
import urllib.request
from unittest.mock import patch

import pytest
import requests
import urllib3.util.connection

from agent.tools.utils import url_safety

PUBLIC = "93.184.216.34"
PRIVATE = "10.0.0.5"


def _gai(*addresses):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, 0)) for a in addresses]


class _Dialled(Exception):
    pass


@pytest.fixture
def dialled(monkeypatch):
    """Record the host each new connection dials, then fail it."""
    hosts = []

    def create_connection(address, *args, **kwargs):
        hosts.append(address[0])
        raise _Dialled(address[0])

    monkeypatch.setattr(urllib3.util.connection, "create_connection", create_connection)
    # Only the environment may configure a proxy here, not the machine's settings.
    monkeypatch.setattr(requests.utils, "getproxies", urllib.request.getproxies_environment)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    return hosts


def _fetch(url):
    with pytest.raises((_Dialled, requests.exceptions.ConnectionError)):
        url_safety.safe_get(url, timeout=1)


@pytest.mark.parametrize("url", ["http://rebind.example/", "https://rebind.example/"])
def test_the_validated_address_is_the_one_dialled(dialled, url):
    # The first answer is public; a resolver asked again would say private.
    answers = iter([_gai(PUBLIC), _gai(PRIVATE)])
    with url_safety.strict_url_guard(), \
            patch.object(url_safety.socket, "getaddrinfo", side_effect=lambda *a, **k: next(answers)):
        _fetch(url)
    assert dialled == [PUBLIC]


def test_an_unreachable_address_falls_back_to_the_next_vetted_one(monkeypatch):
    hosts = []

    def create_connection(address, *args, **kwargs):
        hosts.append(address[0])
        if len(hosts) == 1:
            raise OSError("network unreachable")
        raise _Dialled(address[0])

    monkeypatch.setattr(urllib3.util.connection, "create_connection", create_connection)
    monkeypatch.setattr(requests.utils, "getproxies", lambda: {})
    v6 = "2606:2800:220:1:248:1893:25c8:1946"
    answers = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", (v6, 0, 0, 0))] + _gai(PUBLIC)
    with url_safety.strict_url_guard(), \
            patch.object(url_safety.socket, "getaddrinfo", return_value=answers):
        _fetch("http://dual.example/")
    assert hosts == [v6, PUBLIC]


def test_a_pinned_request_still_names_the_host():
    seen = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["host"] = self.headers.get("Host")
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        response = url_safety._get(f"http://pinned.test:{port}/", ("127.0.0.1",), timeout=5,
                                   proxies={"http": None, "https": None})
    finally:
        server.shutdown()
        server.server_close()
    assert response.status_code == 204
    assert seen["host"] == f"pinned.test:{port}"


def test_without_protection_the_host_is_resolved_as_before(dialled, monkeypatch):
    monkeypatch.setattr(url_safety, "_ssrf_protection_enabled", lambda: False)
    _fetch("http://plain.example/")
    assert dialled == ["plain.example"]


def test_through_a_proxy_the_proxy_resolves(dialled, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    with url_safety.strict_url_guard(), \
            patch.object(url_safety.socket, "getaddrinfo", return_value=_gai(PUBLIC)):
        _fetch("http://site.example/")
    assert dialled == ["proxy.example"]


def test_an_allowlisted_host_is_trusted_by_name(dialled):
    with url_safety.strict_url_guard(["site.example"]), \
            patch.object(url_safety.socket, "getaddrinfo") as gai:
        _fetch("http://site.example/")
    gai.assert_not_called()
    assert dialled == ["site.example"]


def test_a_redirect_hop_is_pinned_too(monkeypatch):
    seen = []

    def get(url, addresses, **kwargs):
        seen.append((url, addresses))
        response = requests.models.Response()
        response.status_code = 302 if len(seen) == 1 else 200
        response.headers["Location"] = "http://next.example/"
        response.raw = io.BytesIO(b"")
        return response

    monkeypatch.setattr(url_safety, "_get", get)
    monkeypatch.setattr(url_safety.requests.utils, "get_environ_proxies", lambda url: {})
    answers = {"first.example": _gai(PUBLIC), "next.example": _gai("93.184.216.35")}
    with url_safety.strict_url_guard(), \
            patch.object(url_safety.socket, "getaddrinfo", side_effect=lambda host, *a, **k: answers[host]):
        url_safety.safe_get("http://first.example/")
    assert seen == [("http://first.example/", (PUBLIC,)), ("http://next.example/", ("93.184.216.35",))]
