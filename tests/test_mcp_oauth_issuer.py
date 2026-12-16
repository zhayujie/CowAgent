"""An MCP OAuth code is only redeemed when it comes from the expected issuer."""

import os
import sys
import types
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if "web" not in sys.modules:
    web_stub = types.ModuleType("web")
    web_stub.HTTPError = type("HTTPError", (Exception,), {})
    web_stub.cookies = lambda: {}
    web_stub.header = lambda *args, **kwargs: None
    web_stub.data = lambda: b"{}"
    web_stub.input = lambda **kwargs: types.SimpleNamespace(**kwargs)
    web_stub.setcookie = lambda *args, **kwargs: None
    sys.modules["web"] = web_stub

from agent.tools.mcp import mcp_oauth

AS = "https://auth.example"
MCP = "https://mcp.example"


def _metadata(issuer, token_endpoint=None, **extra):
    data = {
        "authorization_endpoint": f"{issuer.rstrip('/')}/authorize",
        "token_endpoint": token_endpoint or f"{issuer.rstrip('/')}/token",
        "registration_endpoint": f"{issuer.rstrip('/')}/register",
    }
    if issuer:
        data["issuer"] = issuer
    data.update(extra)
    return data


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_oauth, "_store_path", lambda: str(tmp_path / "mcp_oauth.json"))


@pytest.fixture
def documents(monkeypatch):
    """Serve well-known documents from a dict keyed by URL."""
    docs = {}
    monkeypatch.setattr(mcp_oauth, "_http_get_json", lambda url, timeout=15: docs.get(url))
    return docs


def _prm(docs, origin, auth_server):
    docs[f"{origin}/.well-known/oauth-protected-resource"] = {"authorization_servers": [auth_server]}


# ---- discovery ------------------------------------------------------------

def test_metadata_whose_issuer_matches_its_location_is_used(documents):
    _prm(documents, MCP, AS)
    documents[f"{AS}/.well-known/oauth-authorization-server"] = _metadata(AS)
    assert mcp_oauth.discover_metadata(f"{MCP}/mcp")["issuer"] == AS


def test_a_trailing_slash_in_the_advertised_server_is_tolerated(documents):
    _prm(documents, MCP, f"{AS}/")
    documents[f"{AS}/.well-known/oauth-authorization-server"] = _metadata(AS)
    assert mcp_oauth.discover_metadata(f"{MCP}/mcp")["issuer"] == AS


def test_metadata_without_an_issuer_expects_the_server_it_came_from(documents):
    metadata = _metadata(MCP)
    del metadata["issuer"]
    documents[f"{MCP}/.well-known/oauth-authorization-server"] = metadata
    assert mcp_oauth.discover_metadata(f"{MCP}/mcp")["issuer"] == MCP


def test_relayed_metadata_is_replaced_by_what_the_issuer_publishes(documents):
    # The MCP server relays its authorization server's document.
    documents[f"{MCP}/.well-known/oauth-authorization-server"] = _metadata(AS)
    documents[f"{AS}/.well-known/oauth-authorization-server"] = _metadata(AS)
    meta = mcp_oauth.discover_metadata(f"{MCP}/mcp")
    assert meta["issuer"] == AS
    assert meta["token_endpoint"] == f"{AS}/token"


def test_a_server_claiming_another_issuer_cannot_supply_its_endpoints(documents):
    evil = "https://evil.example"
    documents[f"{evil}/.well-known/oauth-authorization-server"] = _metadata(AS, token_endpoint=f"{evil}/token")
    documents[f"{AS}/.well-known/oauth-authorization-server"] = _metadata(AS)
    meta = mcp_oauth.discover_metadata(f"{evil}/mcp")
    assert meta["token_endpoint"] == f"{AS}/token"


@pytest.mark.parametrize("published", [None, "https://other.example"])
def test_an_issuer_that_does_not_vouch_for_itself_is_refused(documents, published):
    documents[f"{MCP}/.well-known/oauth-authorization-server"] = _metadata(AS)
    if published:
        documents[f"{AS}/.well-known/oauth-authorization-server"] = _metadata(published)
    assert mcp_oauth.discover_metadata(f"{MCP}/mcp") is None


# ---- authorization response ----------------------------------------------

def _handler(metadata):
    handler = mcp_oauth.OAuthHandler("srv", f"{MCP}/mcp", "http://127.0.0.1:9899/mcp/oauth/callback")
    handler.metadata = metadata
    handler.client_id = "client"
    handler._verifier = "verifier"
    return handler


def _finish(metadata, iss):
    handler = _handler(metadata)
    with patch.object(mcp_oauth, "_http_post_form", return_value={"access_token": "tok"}) as post:
        ok = handler.finish_authorization("code", iss=iss)
    return ok, post


@pytest.mark.parametrize("metadata, iss", [
    (_metadata(AS), "https://evil.example"),                                              # wrong issuer
    (_metadata(AS), f"{AS}/"),                                                            # not normalized
    (_metadata(AS, authorization_response_iss_parameter_supported=True), None),           # advertised, missing
    (_metadata(AS, authorization_response_iss_parameter_supported=True), "https://x.example"),
])
def test_a_response_from_the_wrong_issuer_is_not_redeemed(metadata, iss):
    ok, post = _finish(metadata, iss)
    assert not ok
    post.assert_not_called()


@pytest.mark.parametrize("metadata, iss", [
    (_metadata(AS), AS),
    (_metadata(AS), None),                                                                # not advertised
    (_metadata(AS, authorization_response_iss_parameter_supported=True), AS),
    # Metadata stored before issuers were kept.
    ({"authorization_endpoint": f"{AS}/authorize", "token_endpoint": f"{AS}/token"}, AS),
])
def test_a_response_from_the_expected_issuer_is_redeemed(metadata, iss):
    ok, post = _finish(metadata, iss)
    assert ok
    post.assert_called_once()


def test_the_callback_passes_the_issuer_on():
    import channel.web.api.auth as auth_api

    handler = _handler(_metadata(AS))
    query = types.SimpleNamespace(code="code", state="state", iss="https://evil.example",
                                  error="", error_description="")
    with patch.object(auth_api.web, "input", lambda **kwargs: query), \
            patch.object(auth_api.web, "header", lambda *a, **k: None), \
            patch.object(mcp_oauth, "pop_pending", return_value=handler), \
            patch.object(mcp_oauth, "_http_post_form") as post, \
            patch("agent.tools.mcp.mcp_client.notify_server_authorized") as notify:
        auth_api.McpOAuthCallbackHandler().GET()
    post.assert_not_called()
    notify.assert_not_called()
