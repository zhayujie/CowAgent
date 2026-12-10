# encoding:utf-8
"""
Unit tests for per-gateway attribution headers in models/openai/openai_http_client.py.

Covers _resolve_attribution_headers():
  - OrcaRouter (api.orcarouter.ai) and Nodecode (api.nodecode.ai) receive
    HTTP-Referer / X-Title, mirroring the existing OpenRouter entry
  - Bare / subdomain hosts of a documented gateway match
  - Non-gateway (user-configured custom proxy) hosts get no attribution headers,
    so app identity is not leaked to arbitrary endpoints
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from models.openai.openai_http_client import (  # noqa: E402
    OpenAIHTTPClient,
    _APP_REFERER,
    _APP_TITLE,
    _resolve_attribution_headers,
)


class TestResolveAttributionHeaders(unittest.TestCase):
    """_resolve_attribution_headers() host-suffix dispatch."""

    def test_orcarouter_main_host(self):
        headers = _resolve_attribution_headers(
            "https://api.orcarouter.ai/v1/chat/completions"
        )
        self.assertEqual(
            headers,
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_orcarouter_bare_host(self):
        self.assertEqual(
            _resolve_attribution_headers("https://orcarouter.ai/v1"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_orcarouter_subdomain(self):
        self.assertEqual(
            _resolve_attribution_headers("https://beta.orcarouter.ai/v1"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_openrouter_still_matches(self):
        """Guard the mirrored OpenRouter entry stays intact."""
        self.assertEqual(
            _resolve_attribution_headers("https://openrouter.ai/api/v1/chat/completions"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_vercel_gateway_still_matches(self):
        self.assertEqual(
            _resolve_attribution_headers("https://ai-gateway.vercel.sh/v1"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_non_gateway_host_gets_no_headers(self):
        """Attribution must not leak to a user's own custom proxy."""
        self.assertEqual(
            _resolve_attribution_headers("https://api.example.com/v1/chat/completions"),
            {},
        )

    def test_nodecode_main_host(self):
        headers = _resolve_attribution_headers(
            "https://api.nodecode.ai/v1/chat/completions"
        )
        self.assertEqual(
            headers,
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_nodecode_bare_host(self):
        self.assertEqual(
            _resolve_attribution_headers("https://nodecode.ai/v1"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_nodecode_subdomain(self):
        self.assertEqual(
            _resolve_attribution_headers("https://eu.nodecode.ai/v1"),
            {"HTTP-Referer": _APP_REFERER, "X-Title": _APP_TITLE},
        )

    def test_nodecode_suffix_spoof_gets_no_headers(self):
        """Host matching must honor dot boundaries."""
        self.assertEqual(
            _resolve_attribution_headers(
                "https://notnodecode.ai/v1/chat/completions"
            ),
            {},
        )

    def test_nodecode_client_build_headers(self):
        client = OpenAIHTTPClient(
            api_key="test-key",
            api_base="https://api.nodecode.ai/v1",
        )
        url = "https://api.nodecode.ai/v1/chat/completions"
        headers = client._build_headers(None, None, url=url)
        self.assertEqual(headers["HTTP-Referer"], _APP_REFERER)
        self.assertEqual(headers["X-Title"], _APP_TITLE)
        overridden = client._build_headers(
            None, {"X-Title": "CustomApp"}, url=url
        )
        self.assertEqual(overridden["X-Title"], "CustomApp")
        self.assertEqual(overridden["HTTP-Referer"], _APP_REFERER)

    def test_unparseable_url_safe(self):
        self.assertEqual(_resolve_attribution_headers("not a url"), {})


if __name__ == "__main__":
    unittest.main()
