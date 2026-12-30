"""MCP OAuth discovery follows RFC 9728 and RFC 8414 path-insertion rules."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.mcp import mcp_oauth

ORIGIN = "https://auth.example"
ISSUER = f"{ORIGIN}/realms/myrealm"
MCP = "https://mcp.example"


def _metadata(issuer):
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer.rstrip('/')}/authorize",
        "token_endpoint": f"{issuer.rstrip('/')}/token",
        "registration_endpoint": f"{issuer.rstrip('/')}/register",
    }


@pytest.fixture
def documents(monkeypatch):
    """Serve well-known documents from a dict and record requested URLs."""
    docs = {}
    requested = []

    def fake_get(url, timeout=15):
        requested.append(url)
        return docs.get(url)

    monkeypatch.setattr(mcp_oauth, "_http_get_json", fake_get)
    return docs, requested


def test_as_metadata_uses_rfc8414_path_insertion(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [ISSUER]}
    docs[f"{ORIGIN}/.well-known/oauth-authorization-server/realms/myrealm"] = _metadata(ISSUER)

    meta = mcp_oauth.discover_metadata(f"{MCP}/mcp")
    assert meta is not None
    assert meta["issuer"] == ISSUER
    assert meta["token_endpoint"] == f"{ISSUER}/token"
    assert f"{ORIGIN}/.well-known/oauth-authorization-server/realms/myrealm" in requested


def test_as_metadata_falls_back_to_oidc_path_insertion_then_appending(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [ISSUER]}
    docs[f"{ORIGIN}/.well-known/openid-configuration/realms/myrealm"] = _metadata(ISSUER)

    meta = mcp_oauth.discover_metadata(f"{MCP}/mcp")
    assert meta is not None
    assert meta["issuer"] == ISSUER
    assert requested[-2:] == [
        f"{ORIGIN}/.well-known/oauth-authorization-server/realms/myrealm",
        f"{ORIGIN}/.well-known/openid-configuration/realms/myrealm",
    ]


def test_as_metadata_falls_back_to_oidc_appended_path(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [f"{ISSUER}/"]}
    docs[f"{ISSUER}/.well-known/openid-configuration"] = _metadata(ISSUER)

    meta = mcp_oauth.discover_metadata(f"{MCP}/mcp")
    assert meta is not None
    assert meta["issuer"] == ISSUER
    assert requested[-3:] == [
        f"{ORIGIN}/.well-known/oauth-authorization-server/realms/myrealm",
        f"{ORIGIN}/.well-known/openid-configuration/realms/myrealm",
        f"{ISSUER}/.well-known/openid-configuration",
    ]


def test_as_metadata_still_finds_the_appended_oauth_url(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [ISSUER]}
    docs[f"{ISSUER}/.well-known/oauth-authorization-server"] = _metadata(ISSUER)

    meta = mcp_oauth.discover_metadata(f"{MCP}/mcp")
    assert meta is not None
    assert meta["issuer"] == ISSUER
    assert requested[-1] == f"{ISSUER}/.well-known/oauth-authorization-server"


def test_protected_resource_metadata_prefers_rfc9728_path_scoped_url(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource/v1/mcp"] = {
        "authorization_servers": [ISSUER],
        "scopes_supported": ["mcp:read"],
    }
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {
        "authorization_servers": ["https://wrong.example"],
    }
    docs[f"{ORIGIN}/.well-known/oauth-authorization-server/realms/myrealm"] = _metadata(ISSUER)

    meta = mcp_oauth.discover_metadata(f"{MCP}/v1/mcp?tenant=abc")
    assert meta is not None
    assert meta["issuer"] == ISSUER
    assert meta["_discovered_scope"] == "mcp:read"
    assert requested[0] == f"{MCP}/.well-known/oauth-protected-resource/v1/mcp"


def test_protected_resource_metadata_falls_back_to_origin_root(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [ORIGIN]}
    docs[f"{ORIGIN}/.well-known/oauth-authorization-server"] = _metadata(ORIGIN)

    meta = mcp_oauth.discover_metadata(f"{MCP}/v1/mcp")
    assert meta is not None
    assert meta["issuer"] == ORIGIN
    assert requested[:2] == [
        f"{MCP}/.well-known/oauth-protected-resource/v1/mcp",
        f"{MCP}/.well-known/oauth-protected-resource",
    ]


def test_root_resource_and_issuer_do_not_duplicate_requests(documents):
    docs, requested = documents
    docs[f"{MCP}/.well-known/oauth-protected-resource"] = {"authorization_servers": [f"{ORIGIN}/"]}
    docs[f"{ORIGIN}/.well-known/oauth-authorization-server"] = _metadata(ORIGIN)

    meta = mcp_oauth.discover_metadata(f"{MCP}/")
    assert meta is not None
    assert requested == [
        f"{MCP}/.well-known/oauth-protected-resource",
        f"{ORIGIN}/.well-known/oauth-authorization-server",
    ]
