# encoding:utf-8
"""
Unit tests for the web_search tool, focused on the AnySearch, Serply,
Keenable and SearchApi backends.

Covers key resolution (config file + environment fallback), the canonical
provider fallback order, result normalization into the unified output shape,
the AnySearch-specific count clamp (the shared tool schema allows 1-50 while
the API accepts 1-10), HTTP and business-level error mapping, and the
anonymous mode contract (no Authorization header without a key), and the
keyless contract of Keenable (opt-in via ``keenable_anonymous``, mirroring
``anysearch_anonymous``; public endpoint plus the ``X-Keenable-Title`` header
without a key, ``X-API-Key`` with one).

No real network is used: ``requests.post`` / ``requests.get`` are stubbed
throughout.
"""
import json
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.web_search import WebSearch
from agent.tools.web_search import web_search as web_search_module


def _fake_response(status_code=200, payload=None, headers=None):
    """Build a minimal stand-in for a requests Response."""
    resp = MagicMock()
    resp.status_code = status_code
    body = payload if payload is not None else {}
    resp.json = lambda: body
    resp.text = json.dumps(body)
    # A real dict so .get("X-Request-ID") returns None rather than a MagicMock.
    resp.headers = headers if headers is not None else {}
    return resp


def _anysearch_payload(results, total=None, code=0, message="success"):
    """Build an AnySearch /v1/search response body in the documented shape."""
    return {
        "code": code,
        "message": message,
        "request_id": "req-test",
        "data": {
            "results": results,
            "metadata": {"total_results": total if total is not None else len(results)},
        },
    }


class TestAnySearchKeyResolution(unittest.TestCase):
    """The anysearch key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("ANYSEARCH_API_KEY")
        os.environ.pop("ANYSEARCH_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("ANYSEARCH_API_KEY", None)
        else:
            os.environ["ANYSEARCH_API_KEY"] = self._prev_env

    def test_anysearch_key_from_tools_config(self):
        """tools.web_search.anysearch_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"anysearch_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("anysearch"), "test-key-123")
            with patch.dict(os.environ, {"ANYSEARCH_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("anysearch"), "test-key-123")

    def test_anysearch_key_env_fallback(self):
        """Without a config value, ANYSEARCH_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"ANYSEARCH_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("anysearch"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("anysearch"), "")


class TestProviderOrder(unittest.TestCase):
    """New backends must not displace previously configured providers."""

    def test_provider_order(self):
        self.assertEqual(
            web_search_module.PROVIDER_ORDER,
            ("deepseek", "bocha", "qianfan", "zhipu", "cowagent", "linkai", "anysearch", "serply", "tavily", "outcrawl", "firecrawl", "context",
             "specstream", "olostep", "searchapi", "searxng", "keenable", "serpapi", "tinyfish", "seltz", "automatio"),
        )

    def test_web_console_provider_list_stays_in_sync(self):
        """The web console keeps its own copy of the provider order plus the
        set of providers that hold a dedicated key under tools.web_search.
        Both must track the tool module so a new backend shows up in the
        Search panel with the right credential editor."""
        from channel.web.api.models import ModelsHandler

        self.assertEqual(ModelsHandler._SEARCH_PROVIDERS, web_search_module.PROVIDER_ORDER)
        for pid in web_search_module.PROVIDER_ORDER:
            self.assertIn(pid, ModelsHandler._SEARCH_PROVIDER_LABELS)

        cfg = {"tools": {"web_search": {"serply_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("serply", cfg), "console-key")
        with patch.dict(os.environ, {"SERPLY_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("serply", {}), "env-key")
        with patch.dict(os.environ, {"SERPLY_API_KEY": ""}):
            self.assertEqual(ModelsHandler._search_provider_key("serply", {}), "")

        cfg = {"tools": {"web_search": {"keenable_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("keenable", cfg), "console-key")
        with patch.dict(os.environ, {"KEENABLE_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("keenable", {}), "env-key")

        cfg = {"tools": {"web_search": {"outcrawl_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("outcrawl", cfg), "console-key")
        with patch.dict(os.environ, {"OUTCRAWL_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("outcrawl", {}), "env-key")

        cfg = {"tools": {"web_search": {"firecrawl_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("firecrawl", cfg), "console-key")
        with patch.dict(os.environ, {"FIRECRAWL_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("firecrawl", {}), "env-key")

        cfg = {"tools": {"web_search": {"specstream_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("specstream", cfg), "console-key")
        with patch.dict(os.environ, {"SPECSTREAM_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("specstream", {}), "env-key")

        cfg = {"tools": {"web_search": {"olostep_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("olostep", cfg), "console-key")
        with patch.dict(os.environ, {"OLOSTEP_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("olostep", {}), "env-key")
        cfg = {"tools": {"web_search": {"searchapi_api_key": "console-key"}}}
        self.assertEqual(ModelsHandler._search_provider_key("searchapi", cfg), "console-key")
        with patch.dict(os.environ, {"SEARCHAPI_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("searchapi", {}), "env-key")
        with patch.dict(os.environ, {"SEARCHAPI_API_KEY": ""}):
            self.assertEqual(ModelsHandler._search_provider_key("searchapi", {}), "")

    def test_web_console_mirrors_keenable_opt_in(self):
        """The Search panel agrees with the tool: keenable is not configured
        on a fresh install, shows as configured and badged anonymous once
        keenable_anonymous is on, and as configured (no badge) with a key."""
        from channel.web.api.models import ModelsHandler

        with patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            fresh = ModelsHandler._search_capability({})
            anon = ModelsHandler._search_capability(
                {"tools": {"web_search": {"keenable_anonymous": True}}})
            keyed = ModelsHandler._search_capability(
                {"tools": {"web_search": {"keenable_api_key": "sk-test-key"}}})

        fresh_k = {p["id"]: p for p in fresh["providers"]}["keenable"]
        self.assertFalse(fresh_k["configured"])
        self.assertFalse(fresh_k["anonymous"])
        self.assertTrue(fresh_k["needs_dedicated_key"])
        self.assertNotEqual(fresh["current_provider"], "keenable")

        anon_k = {p["id"]: p for p in anon["providers"]}["keenable"]
        self.assertTrue(anon_k["configured"])
        self.assertTrue(anon_k["anonymous"])
        self.assertEqual(anon_k["api_key_masked"], "")
        self.assertEqual(anon["current_provider"], "keenable")

        keyed_k = {p["id"]: p for p in keyed["providers"]}["keenable"]
        self.assertTrue(keyed_k["configured"])
        self.assertFalse(keyed_k["anonymous"])
        self.assertNotEqual(keyed_k["api_key_masked"], "")


_ALL_SEARCH_ENV = (
    "BOCHA_API_KEY", "ZHIPUAI_API_KEY", "QIANFAN_API_KEY", "LINKAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "ANYSEARCH_API_KEY", "SERPLY_API_KEY", "SEARCHAPI_API_KEY", "KEENABLE_API_KEY", "SERPAPI_API_KEY", "TINYFISH_API_KEY", "SELTZ_API_KEY", "AUTOMATIO_API_KEY",
)


class TestKeenableOptIn(unittest.TestCase):
    """Keenable's keyless tier is opt-in, mirroring anysearch_anonymous: a
    fresh install configures nothing and the tool is not registered; with
    keenable_anonymous (or a key) keenable is configured."""

    def test_fresh_install_leaves_keenable_unconfigured(self):
        with patch.object(web_search_module, "conf", lambda: {}), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), [])
            self.assertFalse(web_search_module.WebSearch.is_available())
            self.assertFalse(web_search_module.WebSearch()._resolve_provider(None))

    def test_anysearch_opt_in_does_not_enable_keenable(self):
        cfg = {"tools": {"web_search": {"anysearch_anonymous": True}}}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), ["anysearch"])

    def test_anonymous_opt_in_configures_keenable(self):
        cfg = {"tools": {"web_search": {"keenable_anonymous": True}}}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), ["keenable"])
            self.assertTrue(web_search_module.WebSearch.is_available())
            self.assertEqual(web_search_module.WebSearch()._resolve_provider(None), "keenable")

    def test_key_configures_keenable_without_opt_in(self):
        cfg = {"tools": {"web_search": {"keenable_api_key": "sk-test"}}}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), ["keenable"])
            self.assertTrue(web_search_module.WebSearch.is_available())

    def test_keyed_provider_wins_over_keenable(self):
        cfg = {"tools": {"web_search": {"serply_api_key": "k", "keenable_anonymous": True}}}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), ["serply", "keenable"])
            self.assertEqual(web_search_module.WebSearch()._resolve_provider(None), "serply")
            self.assertEqual(web_search_module.WebSearch()._resolve_provider("keenable"), "keenable")


class TestConsoleSearchCredential(unittest.TestCase):
    """The console's save path writes keenable_anonymous the same way it does
    anysearch_anonymous: an empty key with anonymous=true turns the tier on,
    a real key turns it off, and clearing the key turns it off again."""

    def _save(self, payload):
        from channel.web.api.models import ModelsHandler

        with patch("channel.web.api.models.conf", return_value={}), \
                patch.object(ModelsHandler, "_read_file_config", return_value={}), \
                patch.object(ModelsHandler, "_write_file_config") as write:
            out = json.loads(ModelsHandler()._handle_set_search_credential(payload))
        self.assertEqual(out["status"], "success")
        write.assert_called_once()
        return write.call_args[0][0]["tools"]["web_search"]

    def test_empty_key_with_anonymous_enables_keenable(self):
        ws = self._save({"provider": "keenable", "api_key": "", "anonymous": True})
        self.assertEqual(ws, {"keenable_api_key": "", "keenable_anonymous": True})

    def test_key_disables_anonymous(self):
        ws = self._save({"provider": "keenable", "api_key": "sk-test", "anonymous": True})
        self.assertEqual(ws, {"keenable_api_key": "sk-test", "keenable_anonymous": False})

    def test_clear_disables_anonymous(self):
        ws = self._save({"provider": "keenable", "api_key": ""})
        self.assertEqual(ws, {"keenable_api_key": "", "keenable_anonymous": False})


class TestAnySearchBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_anysearch with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = WebSearch()

    def test_search_anysearch_maps_results(self):
        """Results under data.results map to the unified output shape.

        `total` comes from metadata.total_results; a missing snippet falls
        back to content, truncated to 200 chars. With a key configured, the
        Authorization header is sent.
        """
        long_content = "x" * 300
        payload = _anysearch_payload(
            [
                {"title": "T1", "url": "https://a.example/1", "snippet": "s1", "content": "c1"},
                {"title": "T2", "url": "https://a.example/2", "content": long_content},
            ],
            total=123,
        )
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_anysearch("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "anysearch")
        self.assertEqual(result.result["total"], 123)
        self.assertEqual(result.result["count"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {"title": "T1", "url": "https://a.example/1", "snippet": "s1"})
        self.assertEqual(second["snippet"], long_content[:200])
        headers = mock_post.call_args[1]["headers"]
        self.assertEqual(headers.get("Authorization"), "Bearer test-key-123")

    def test_search_anysearch_clamps_count(self):
        """count is clamped into AnySearch's documented 1-10 range.

        A falsy count falls back to the default of 10, matching the
        `count or 10` idiom used by the zhipu/qianfan backends (execute()
        already normalizes out-of-range values to 10 before dispatch).
        """
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            for count, expected in ((50, 10), (0, 10), (None, 10), (10, 10)):
                with self.subTest(count=count):
                    self.tool._search_anysearch("q", count)
                    self.assertEqual(mock_post.call_args[1]["json"]["max_results"], expected)

    def test_search_anysearch_error_status_mapping(self):
        """401/402/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid AnySearch API key",
            402: "quota exhausted",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)

    def test_search_anysearch_business_error(self):
        """HTTP 200 with a non-zero business code is surfaced as an error."""
        payload = {"code": 40001, "message": "invalid api key", "request_id": "req-test"}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("code=40001", result.result)
        self.assertIn("invalid api key", result.result)

    def test_search_anysearch_omits_auth_header_without_key(self):
        """Anonymous mode: without a key, no Authorization header is sent."""
        with patch.object(web_search_module, "_get_api_key", return_value=""), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        headers = mock_post.call_args[1]["headers"]
        self.assertNotIn("Authorization", headers)

    def test_search_anysearch_ignores_freshness_with_warning(self):
        """freshness='oneWeek' logs a warning and is not sent in the payload."""
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module, "logger") as mock_logger, \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            result = self.tool._search_anysearch("q", 10, freshness="oneWeek")

        self.assertEqual(result.status, "success")
        mock_logger.warning.assert_called_once_with(
            "[WebSearch] anysearch does not support freshness ('oneWeek'); ignoring"
        )
        sent = mock_post.call_args[1]["json"]
        self.assertNotIn("freshness", sent)
        self.assertEqual(sent, {"query": "q", "max_results": 10, "format": "json"})

    def test_search_anysearch_ignores_summary_with_warning(self):
        """summary=True logs a warning; the request payload keeps its plain shape."""
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module, "logger") as mock_logger, \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            result = self.tool._search_anysearch("q", 10, summary=True)

        self.assertEqual(result.status, "success")
        mock_logger.warning.assert_called_once_with(
            "[WebSearch] anysearch does not support summary; ignoring"
        )
        self.assertNotIn("summary", mock_post.call_args[1]["json"])

    def test_search_anysearch_forwards_zone_and_language(self):
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module, "_tools_web_search_conf",
                             return_value={"anysearch_zone": "cn",
                                           "anysearch_language": "zh-CN"}), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            result = self.tool._search_anysearch("q", 10)

        self.assertEqual(result.status, "success")
        sent = mock_post.call_args[1]["json"]
        self.assertEqual(sent["zone"], "cn")
        self.assertEqual(sent["language"], "zh-CN")

    def test_search_anysearch_drops_invalid_zone_but_forwards_language(self):
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module, "_tools_web_search_conf",
                             return_value={"anysearch_zone": "eu",
                                           "anysearch_language": "fr"}), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
            result = self.tool._search_anysearch("q", 10)

        self.assertEqual(result.status, "success")
        sent = mock_post.call_args[1]["json"]
        self.assertNotIn("zone", sent)
        # An unknown zone is still whitelisted out; language is now forwarded.
        self.assertEqual(sent["language"], "fr")

    def test_search_anysearch_forwards_any_configured_language(self):
        # Any non-empty language is forwarded; the old zh-CN/en whitelist
        # silently dropped every other language the user configured.
        for language in ("ja", "fr", "de", "zh-TW"):
            with self.subTest(language=language):
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module, "_tools_web_search_conf",
                                     return_value={"anysearch_language": language}), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(200, _anysearch_payload([]))) as mock_post:
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "success")
                self.assertEqual(mock_post.call_args[1]["json"]["language"], language)

    def test_search_anysearch_empty_object_body_is_error(self):
        # HTTP 200 with {} used to read as an empty result set; a missing
        # 'code' is now a malformed-response error.
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {})):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("malformed", result.result)

    def test_search_anysearch_null_data_is_error(self):
        # code=0 but data:null is malformed, not an empty result set.
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"code": 0, "data": None})):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("malformed", result.result)

    def test_search_anysearch_non_object_body_is_error(self):
        # A JSON array instead of the documented object envelope is malformed.
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, ["unexpected"])):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("malformed", result.result)

    def test_search_anysearch_non_json_body_is_error(self):
        # A 200 whose body is not JSON must not crash or read as empty results.
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {}

        def _raise():
            raise ValueError("no json")

        resp.json = _raise
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post", return_value=resp):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("non-JSON", result.result)

    def test_search_anysearch_false_code_is_error(self):
        # bool is an int subclass; code=false must not pass the code==0 check.
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"code": False, "data": {"results": []}})):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("malformed", result.result)

    def test_search_anysearch_results_not_list_is_error(self):
        # data.results must be a list; a dict there is malformed.
        payload = {"code": 0, "data": {"results": {"unexpected": "shape"}}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("malformed", result.result)

    def test_search_anysearch_error_preserves_request_id(self):
        # request_id from the body (401) and from the header (429) is attached
        # to the failure for support/log correlation.
        body = {"code": -1, "message": "bad key", "request_id": "req-401"}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(401, body)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("req-401", result.result)
        self.assertEqual(result.ext_data.get("request_id"), "req-401")

        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(429, {}, headers={"X-Request-ID": "hdr-429"})):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("hdr-429", result.result)
        self.assertEqual(result.ext_data.get("request_id"), "hdr-429")

    def test_search_anysearch_all_invalid_items_is_error(self):
        # A non-empty results list with no usable entry is malformed, not an
        # empty (0-hit) success.
        payload = {"code": 0, "data": {"results": [None, "x", 5]}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("no usable results", result.result)

    def test_search_anysearch_skips_invalid_items_keeps_valid(self):
        # Invalid entries are dropped while valid ones survive.
        payload = _anysearch_payload(
            [None, {"title": "T", "url": "https://a.example/1", "snippet": "s"}],
            total=1,
        )
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["count"], 1)
        self.assertEqual(result.result["results"][0]["url"], "https://a.example/1")

    def test_search_anysearch_item_requires_usable_url(self):
        # url is the minimum usable field; entries without a non-empty string
        # url are not real hits.
        payload = {"code": 0, "data": {"results": [{}, {"url": []}, {"url": "   "}]}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("no usable results", result.result)

    def test_search_anysearch_coerces_non_string_text_fields(self):
        # A valid url with wrong-typed title/snippet is kept, with the bad
        # fields normalized to empty strings instead of leaking their type.
        payload = _anysearch_payload(
            [{"url": "https://a.example/1", "title": {}, "snippet": []}],
        )
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["results"][0],
                         {"title": "", "url": "https://a.example/1", "snippet": ""})

    def test_search_anysearch_non_string_content_does_not_crash(self):
        # A numeric or object content must not raise when sliced for a snippet.
        for content in (123, {"unexpected": "shape"}, [1, 2, 3]):
            with self.subTest(content=content):
                payload = _anysearch_payload([{"url": "https://a.example/1", "content": content}])
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(200, payload)):
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "success")
                self.assertEqual(result.result["results"][0]["snippet"], "")

    def test_search_anysearch_tolerates_non_object_metadata(self):
        # A string/list/number metadata block must not fail a valid search.
        for meta in ("oops", [1, 2], 5):
            with self.subTest(meta=meta):
                payload = {"code": 0, "data": {"results": [
                    {"url": "https://a.example/1", "title": "T", "snippet": "s"}], "metadata": meta}}
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(200, payload)):
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "success")
                self.assertEqual(result.result["total"], 1)
                self.assertNotIn("search_time_ms", result.result)

    def test_search_anysearch_validates_metadata_values(self):
        # Negative/wrong-typed total_results falls back to the hit count;
        # search_time_ms is surfaced only when a non-negative number.
        base = {"url": "https://a.example/1", "title": "T", "snippet": "s"}
        cases = [
            ({"total_results": -5}, 1, False, None),
            ({"total_results": "12"}, 1, False, None),
            ({"total_results": 42, "search_time_ms": -1}, 42, False, None),
            ({"total_results": 42, "search_time_ms": "fast"}, 42, False, None),
            ({"total_results": 42, "search_time_ms": 12.5}, 42, True, 12.5),
        ]
        for meta, expected_total, has_time, expected_time in cases:
            with self.subTest(meta=meta):
                payload = {"code": 0, "data": {"results": [base], "metadata": meta}}
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(200, payload)):
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "success")
                self.assertEqual(result.result["total"], expected_total)
                if has_time:
                    self.assertEqual(result.result["search_time_ms"], expected_time)
                else:
                    self.assertNotIn("search_time_ms", result.result)

    def test_search_anysearch_ignores_non_string_request_id(self):
        # Object/list/number ids are not propagated; only a non-empty string is.
        payload = {"code": 0, "request_id": {"nested": "id"},
                   "data": {"results": [{"url": "https://a.example/1", "title": "T", "snippet": "s"}]}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertNotIn("request_id", result.result)

        # Same guard on the error path: a list id yields no request_id metadata.
        err = {"code": -1, "message": "bad", "request_id": [1, 2]}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, err)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIsNone(result.ext_data)

    def test_search_anysearch_reports_dropped_count(self):
        # Partial drops keep the good rows and surface how many were dropped.
        payload = {"code": 0, "data": {"results": [
            {"url": "https://a.example/1", "title": "T", "snippet": "s"},
            None,
            {"title": "no url"},
        ]}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["count"], 1)
        self.assertEqual(result.result["dropped_count"], 2)

    def test_search_anysearch_no_dropped_count_when_all_valid(self):
        # No dropped_count field when nothing was dropped.
        payload = _anysearch_payload([{"url": "https://a.example/1", "title": "T", "snippet": "s"}])
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertNotIn("dropped_count", result.result)

    def test_search_anysearch_omits_non_finite_search_time(self):
        # NaN and Infinity are not valid latencies and must be omitted.
        base = {"url": "https://a.example/1", "title": "T", "snippet": "s"}
        for bad in (float("inf"), float("-inf"), float("nan")):
            with self.subTest(search_time_ms=bad):
                payload = {"code": 0, "data": {"results": [base],
                                               "metadata": {"search_time_ms": bad}}}
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(200, payload)):
                    result = self.tool._search_anysearch("q", 10)
                self.assertEqual(result.status, "success")
                self.assertNotIn("search_time_ms", result.result)

    def test_search_anysearch_truncates_to_max_results(self):
        """上游返回多于 max_results 时，按请求量裁剪并报告 truncated_count。"""
        many = [
            {"url": f"https://a.example/{i}", "title": f"T{i}", "snippet": "s"}
            for i in range(12)
        ]
        payload = {"code": 0, "data": {"results": many, "metadata": {}}}
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["count"], 10)
        self.assertEqual(len(result.result["results"]), 10)
        self.assertEqual(result.result["truncated_count"], 2)
        self.assertNotIn("dropped_count", result.result)

    def test_search_anysearch_keeps_all_when_within_max_results(self):
        """回 <= max_results 时原样保留，不产生 truncated_count。"""
        ok = [{"url": f"https://a.example/{i}", "title": "T", "snippet": "s"} for i in range(8)]
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _anysearch_payload(ok))):
            result = self.tool._search_anysearch("q", 10)
        self.assertEqual(result.result["count"], 8)
        self.assertNotIn("truncated_count", result.result)


def _serply_payload(results):
    """Build a Serply /v1/search response body in the documented shape."""
    return {"results": results, "ads": [], "related_questions": []}


class TestSerplyKeyResolution(unittest.TestCase):
    """The serply key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("SERPLY_API_KEY")
        os.environ.pop("SERPLY_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("SERPLY_API_KEY", None)
        else:
            os.environ["SERPLY_API_KEY"] = self._prev_env

    def test_serply_key_from_tools_config(self):
        """tools.web_search.serply_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"serply_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("serply"), "test-key-123")
            with patch.dict(os.environ, {"SERPLY_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("serply"), "test-key-123")

    def test_serply_key_env_fallback(self):
        """Without a config value, SERPLY_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"SERPLY_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("serply"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("serply"), "")


class TestSerplyBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_serply with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_serply_maps_results(self):
        """Serply's title/link/description map to title/url/snippet, and the
        key travels in the X-Api-Key header alongside an explicit User-Agent."""
        payload = _serply_payload([
            {"title": "T1", "link": "https://a.example/1", "description": "s1"},
            {"title": "T2", "link": "https://a.example/2"},
        ])
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)) as mock_get:
            result = self.tool._search_serply("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "serply")
        self.assertEqual(result.result["total"], 2)
        self.assertEqual(result.result["count"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {"title": "T1", "url": "https://a.example/1", "snippet": "s1"})
        self.assertEqual(second, {"title": "T2", "url": "https://a.example/2", "snippet": ""})
        headers = mock_get.call_args[1]["headers"]
        self.assertEqual(headers.get("X-Api-Key"), "test-key-123")
        self.assertTrue(headers.get("User-Agent"))

    def test_search_serply_clamps_count(self):
        """count is clamped into 1-50 and sent as the `num` query parameter;
        a falsy count falls back to the default of 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, _serply_payload([]))) as mock_get:
            for count, expected in ((50, 50), (99, 50), (0, 10), (None, 10), (10, 10)):
                with self.subTest(count=count):
                    self.tool._search_serply("q", count)
                    url = mock_get.call_args[0][0]
                    self.assertIn(f"num={expected}", url)
                    self.assertIn("q=q", url)

    def test_search_serply_error_status_mapping(self):
        """401/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid Serply API key",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "get",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_serply("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


def _keenable_payload(results):
    """Build a Keenable /v1/search response body in the documented shape."""
    return {"query": "q", "results": results}


class TestKeenableKeyResolution(unittest.TestCase):
    """The keenable key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("KEENABLE_API_KEY")
        os.environ.pop("KEENABLE_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("KEENABLE_API_KEY", None)
        else:
            os.environ["KEENABLE_API_KEY"] = self._prev_env

    def test_keenable_key_from_tools_config(self):
        """tools.web_search.keenable_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"keenable_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("keenable"), "test-key-123")
            with patch.dict(os.environ, {"KEENABLE_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("keenable"), "test-key-123")

    def test_keenable_key_env_fallback(self):
        """Without a config value, KEENABLE_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"KEENABLE_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("keenable"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("keenable"), "")


class TestTavilyKeyResolution(unittest.TestCase):
    """The tavily key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("TAVILY_API_KEY")
        os.environ.pop("TAVILY_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("TAVILY_API_KEY", None)
        else:
            os.environ["TAVILY_API_KEY"] = self._prev_env

    def test_tavily_key_from_tools_config(self):
        """tools.web_search.tavily_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"tavily_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("tavily"), "test-key-123")
            with patch.dict(os.environ, {"TAVILY_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("tavily"), "test-key-123")

    def test_tavily_key_env_fallback(self):
        """Without a config value, TAVILY_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"TAVILY_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("tavily"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("tavily"), "")


class TestOutcrawlKeyResolution(unittest.TestCase):
    """The outcrawl key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("OUTCRAWL_API_KEY")
        os.environ.pop("OUTCRAWL_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("OUTCRAWL_API_KEY", None)
        else:
            os.environ["OUTCRAWL_API_KEY"] = self._prev_env

    def test_outcrawl_key_from_tools_config(self):
        """tools.web_search.outcrawl_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"outcrawl_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("outcrawl"), "test-key-123")
            with patch.dict(os.environ, {"OUTCRAWL_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("outcrawl"), "test-key-123")

    def test_outcrawl_key_env_fallback(self):
        """Without a config value, OUTCRAWL_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"OUTCRAWL_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("outcrawl"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("outcrawl"), "")


class TestFirecrawlKeyResolution(unittest.TestCase):
    """The firecrawl key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("FIRECRAWL_API_KEY")
        os.environ.pop("FIRECRAWL_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("FIRECRAWL_API_KEY", None)
        else:
            os.environ["FIRECRAWL_API_KEY"] = self._prev_env

    def test_firecrawl_key_from_tools_config(self):
        """tools.web_search.firecrawl_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"firecrawl_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("firecrawl"), "test-key-123")
            with patch.dict(os.environ, {"FIRECRAWL_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("firecrawl"), "test-key-123")

    def test_firecrawl_key_env_fallback(self):
        """Without a config value, FIRECRAWL_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"FIRECRAWL_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("firecrawl"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("firecrawl"), "")


class TestSpecstreamKeyResolution(unittest.TestCase):
    """The specstream key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("SPECSTREAM_API_KEY")
        os.environ.pop("SPECSTREAM_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("SPECSTREAM_API_KEY", None)
        else:
            os.environ["SPECSTREAM_API_KEY"] = self._prev_env

    def test_specstream_key_from_tools_config(self):
        """tools.web_search.specstream_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"specstream_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("specstream"), "test-key-123")
            with patch.dict(os.environ, {"SPECSTREAM_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("specstream"), "test-key-123")

    def test_specstream_key_env_fallback(self):
        """Without a config value, SPECSTREAM_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"SPECSTREAM_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("specstream"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("specstream"), "")


class TestOlostepKeyResolution(unittest.TestCase):
    """The olostep key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("OLOSTEP_API_KEY")
        os.environ.pop("OLOSTEP_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("OLOSTEP_API_KEY", None)
        else:
            os.environ["OLOSTEP_API_KEY"] = self._prev_env

    def test_olostep_key_from_tools_config(self):
        """tools.web_search.olostep_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"olostep_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("olostep"), "test-key-123")
            with patch.dict(os.environ, {"OLOSTEP_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("olostep"), "test-key-123")

    def test_olostep_key_env_fallback(self):
        """Without a config value, OLOSTEP_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"OLOSTEP_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("olostep"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("olostep"), "")
class TestSearchapiKeyResolution(unittest.TestCase):
    """The searchapi key lives under tools.web_search, falling back to env."""

    def setUp(self):
        self._prev_env = os.environ.get("SEARCHAPI_API_KEY")
        os.environ.pop("SEARCHAPI_API_KEY", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("SEARCHAPI_API_KEY", None)
        else:
            os.environ["SEARCHAPI_API_KEY"] = self._prev_env

    def test_searchapi_key_from_tools_config(self):
        """tools.web_search.searchapi_api_key is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"searchapi_api_key": "test-key-123"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_api_key("searchapi"), "test-key-123")
            with patch.dict(os.environ, {"SEARCHAPI_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("searchapi"), "test-key-123")

    def test_searchapi_key_env_fallback(self):
        """Without a config value, SEARCHAPI_API_KEY is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"SEARCHAPI_API_KEY": "env-key-456"}):
                self.assertEqual(web_search_module._get_api_key("searchapi"), "env-key-456")
            self.assertEqual(web_search_module._get_api_key("searchapi"), "")


class TestKeenableBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_keenable with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_keenable_keyless_uses_public_endpoint(self):
        """Without a key the public endpoint is called with the app title
        header and no X-API-Key; `snippet` maps to snippet, falling back to
        `description`, and `published_at` to datePublished."""
        payload = _keenable_payload([
            {"title": "T1", "url": "https://a.example/1", "snippet": "s1", "description": "",
             "published_at": "2026-08-07T09:56:16Z"},
            {"title": "T2", "url": "https://a.example/2", "snippet": "", "description": "d2"},
        ])
        with patch.object(web_search_module, "_get_api_key", return_value=""), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_keenable("cowagent", 10, "noLimit", False)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "keenable")
        self.assertEqual(result.result["total"], 2)
        self.assertEqual(result.result["count"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {"title": "T1", "url": "https://a.example/1", "snippet": "s1",
                                 "datePublished": "2026-08-07T09:56:16Z"})
        self.assertEqual(second["snippet"], "d2")
        self.assertEqual(second["datePublished"], "")

        self.assertEqual(mock_post.call_args[0][0], "https://api.keenable.ai/v1/search/public")
        headers = mock_post.call_args[1]["headers"]
        self.assertEqual(headers.get("X-Keenable-Title"), "cowagent")
        self.assertNotIn("X-API-Key", headers)
        body = mock_post.call_args[1]["json"]
        self.assertEqual(body["query"], "cowagent")
        self.assertEqual(body["max_results"], 10)
        self.assertEqual(body["snippet_max_length"], 300)
        self.assertNotIn("published_after", body)

    def test_search_keenable_keyed_uses_authenticated_endpoint(self):
        """With a key the authenticated endpoint is called with X-API-Key; the
        app title header is still sent. summary=True asks for longer snippets."""
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _keenable_payload([]))) as mock_post:
            result = self.tool._search_keenable("q", 10, "noLimit", True)

        self.assertEqual(result.status, "success")
        self.assertEqual(mock_post.call_args[0][0], "https://api.keenable.ai/v1/search")
        headers = mock_post.call_args[1]["headers"]
        self.assertEqual(headers.get("X-API-Key"), "test-key-123")
        self.assertEqual(headers.get("X-Keenable-Title"), "cowagent")
        self.assertEqual(mock_post.call_args[1]["json"]["snippet_max_length"], 1000)

    def test_search_keenable_clamps_count(self):
        """count is clamped into 1-50 and sent as max_results; a falsy count
        falls back to the default of 10."""
        with patch.object(web_search_module, "_get_api_key", return_value=""), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _keenable_payload([]))) as mock_post:
            for count, expected in ((50, 50), (99, 50), (0, 10), (None, 10), (10, 10)):
                with self.subTest(count=count):
                    self.tool._search_keenable("q", count, "noLimit", False)
                    self.assertEqual(mock_post.call_args[1]["json"]["max_results"], expected)

    def test_search_keenable_freshness_filter(self):
        """Named tokens become published_after; a date range becomes
        published_after + published_before; anything else sends no filter."""
        build = web_search_module.WebSearch._keenable_build_freshness_filter
        self.assertEqual(build("noLimit"), {})
        self.assertEqual(build(""), {})
        self.assertEqual(build("someday"), {})
        self.assertEqual(
            build("2025-01-01..2025-02-01"),
            {"published_after": "2025-01-01", "published_before": "2025-02-01"},
        )
        week = build("oneWeek")
        self.assertEqual(list(week), ["published_after"])
        from datetime import datetime, timedelta
        self.assertEqual(week["published_after"], (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d"))

    def test_search_keenable_error_status_mapping(self):
        """401/429 map to specific messages; other statuses are generic. A
        keyless 429 points at the optional key, a keyed one does not."""
        cases = {
            401: "Invalid Keenable API key",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_keenable("q", 10, "noLimit", False)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)
                self.assertNotIn("KEENABLE_API_KEY", result.result)

        with patch.object(web_search_module, "_get_api_key", return_value=""), \
                patch.object(web_search_module.requests, "post", return_value=_fake_response(429)):
            result = self.tool._search_keenable("q", 10, "noLimit", False)
        self.assertEqual(result.status, "error")
        self.assertIn("rate limit reached", result.result)
        self.assertIn("KEENABLE_API_KEY", result.result)


class TestTavilyBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_tavily with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_tavily_maps_results(self):
        """Tavily's content/source/score map to the unified output shape, and
        the query travels in the POST json body alongside the api_key."""
        payload = {
            "results": [
                {"title": "T1", "url": "https://a.example/1", "content": "c1",
                 "source": "a.example", "score": 0.9},
                {"title": "T2", "url": "https://a.example/2"},
            ]
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_tavily("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "tavily")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first["title"], "T1")
        self.assertEqual(first["url"], "https://a.example/1")
        self.assertEqual(first["snippet"], "c1")
        self.assertEqual(first["siteName"], "a.example")
        self.assertEqual(second["snippet"], "")
        body = mock_post.call_args[1]["json"]
        self.assertEqual(body["query"], "cowagent")
        self.assertEqual(body["api_key"], "test-key-123")

    def test_search_tavily_clamps_count(self):
        """count is clamped into 1-20 and sent as max_results; falsy -> 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"results": []})) as mock_post:
            for count, expected in ((20, 20), (99, 20), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    self.tool._search_tavily("q", count)
                    self.assertEqual(mock_post.call_args[1]["json"]["max_results"], expected)

    def test_search_tavily_error_status_mapping(self):
        """401/402/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid Tavily API key",
            402: "quota exhausted",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_tavily("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


class TestOutcrawlBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_outcrawl with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_outcrawl_maps_results(self):
        """Outcrawl's hits map to the unified output shape, the key travels as
        a Bearer token and the query in the POST json body."""
        payload = {
            "hits": [
                {"url": "https://a.example/1", "title": "T1", "snippet": "s1", "rank": 1},
                {"url": "https://a.example/2", "title": "T2", "rank": 2},
            ],
            "usage": {"credits": "1"},
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_outcrawl("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "outcrawl")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first["title"], "T1")
        self.assertEqual(first["url"], "https://a.example/1")
        self.assertEqual(first["snippet"], "s1")
        self.assertEqual(second["snippet"], "")
        self.assertEqual(mock_post.call_args[0][0], "https://api.outcrawl.ai/v1/search")
        self.assertEqual(mock_post.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        body = mock_post.call_args[1]["json"]
        self.assertEqual(body, {"query": "cowagent", "limit": 10})

    def test_search_outcrawl_clamps_count(self):
        """count is clamped into 1-20 and sent as limit; falsy -> 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"hits": []})) as mock_post:
            for count, expected in ((20, 20), (99, 20), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    self.tool._search_outcrawl("q", count)
                    self.assertEqual(mock_post.call_args[1]["json"]["limit"], expected)

    def test_search_outcrawl_error_status_mapping(self):
        """401/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid Outcrawl API key",
            429: "rate limit reached",
            402: "HTTP 402",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_outcrawl("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


class TestFirecrawlBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_firecrawl with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_firecrawl_maps_results(self):
        """Firecrawl's data.web items map to the unified output shape, the key
        travels as a Bearer token and the query in the POST json body."""
        payload = {
            "success": True,
            "data": {
                "web": [
                    {"url": "https://a.example/1", "title": "T1", "description": "s1", "position": 1},
                    {"url": "https://a.example/2", "title": "T2", "position": 2},
                ],
            },
            "creditsUsed": 2,
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_firecrawl("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "firecrawl")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {"title": "T1", "url": "https://a.example/1", "snippet": "s1"})
        self.assertEqual(second["snippet"], "")
        self.assertEqual(mock_post.call_args[0][0], "https://api.firecrawl.dev/v2/search")
        self.assertEqual(mock_post.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        body = mock_post.call_args[1]["json"]
        self.assertEqual(body, {"query": "cowagent", "limit": 10, "origin": "cowagent"})

    def test_search_firecrawl_clamps_count(self):
        """count is clamped into 1-20 and sent as limit; falsy -> 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"success": True, "data": {"web": []}})) as mock_post:
            for count, expected in ((20, 20), (99, 20), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    self.tool._search_firecrawl("q", count)
                    self.assertEqual(mock_post.call_args[1]["json"]["limit"], expected)

    def test_search_firecrawl_error_status_mapping(self):
        """401/402/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid Firecrawl API key",
            402: "credits exhausted",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_firecrawl("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)

    def test_search_firecrawl_unsuccessful_body(self):
        """A 200 response with success=false surfaces the API's error."""
        payload = {"success": False, "error": "Query is required"}
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_firecrawl("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("Query is required", result.result)


class TestSpecstreamBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_specstream with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_specstream_maps_sources(self):
        """data.sources items map to the unified output shape, the key travels
        as a Bearer token and the query as the q parameter of a GET."""
        payload = {
            "data": {
                "kind": "answer",
                "answer": None,
                "rows": [],
                "sources": [
                    {"url": "https://a.example/1", "title": "T1", "site": "a.example",
                     "snippet": "s1", "published": "2026-01-02", "cited": True},
                    {"url": "https://a.example/2", "title": "T2", "site": "a.example",
                     "snippet": None, "published": None, "cited": False},
                ],
            },
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)) as mock_get:
            result = self.tool._search_specstream("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "specstream")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {
            "title": "T1", "url": "https://a.example/1", "snippet": "s1",
            "siteName": "a.example", "datePublished": "2026-01-02",
        })
        self.assertEqual(second["snippet"], "")
        self.assertEqual(second["datePublished"], "")
        self.assertEqual(mock_get.call_args[0][0], "https://api.specstream.ai/v1/web-search")
        self.assertEqual(mock_get.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        self.assertEqual(mock_get.call_args[1]["params"], {"q": "cowagent"})

    def test_search_specstream_trims_to_count(self):
        """The API has no count parameter: count is clamped into 1-20 and the
        source list is cut locally; falsy -> 10."""
        sources = [{"url": f"https://a.example/{i}", "title": f"T{i}"} for i in range(30)]
        payload = {"data": {"sources": sources}}
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)):
            for count, expected in ((20, 20), (99, 20), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    result = self.tool._search_specstream("q", count)
                    self.assertEqual(len(result.result["results"]), expected)

    def test_search_specstream_empty_sources(self):
        """A reply without sources is an empty success, not an error."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, {"data": {"kind": "answer", "sources": []}})):
            result = self.tool._search_specstream("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["results"], [])

    def test_search_specstream_error_status_mapping(self):
        """401/402/503 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid SpecStream API key",
            402: "balance is empty",
            503: "temporarily unavailable",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "get",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_specstream("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)

    def test_search_specstream_503_reports_retry_after(self):
        """The Retry-After header of a 503 reaches the message."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(503, headers={"Retry-After": "7"})):
            result = self.tool._search_specstream("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("Retry after 7 seconds", result.result)


class TestOlostepBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_olostep with a stubbed HTTP layer."""
class TestSearchapiBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_searchapi with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_olostep_maps_links(self):
        """result.links items map to the unified output shape, the key travels
        as a Bearer token and the query in the POST json body."""
        payload = {
            "id": "search_test",
            "object": "search",
            "query": "cowagent",
            "result": {
                "links": [
                    {"url": "https://a.example/1", "title": "T1", "description": "s1"},
                    {"url": "https://a.example/2", "title": "T2", "description": None},
                ],
            },
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_olostep("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "olostep")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {"title": "T1", "url": "https://a.example/1", "snippet": "s1"})
        self.assertEqual(second["snippet"], "")
        self.assertEqual(mock_post.call_args[0][0], "https://api.olostep.com/v1/searches")
        self.assertEqual(mock_post.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        self.assertEqual(mock_post.call_args[1]["json"], {"query": "cowagent", "limit": 10})

    def test_search_olostep_clamps_count(self):
        """count is clamped into 1-25 (the API rejects more) and sent as
        limit; falsy -> 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"result": {"links": []}})) as mock_post:
            for count, expected in ((25, 25), (50, 25), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    self.tool._search_olostep("q", count)
                    self.assertEqual(mock_post.call_args[1]["json"]["limit"], expected)

    def test_search_olostep_empty_links(self):
        """A reply without links is an empty success, not an error."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, {"result": {"links": []}})):
            result = self.tool._search_olostep("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["results"], [])

    def test_search_olostep_error_status_mapping(self):
        """401/402/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid Olostep API key",
            402: "out of credits",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_olostep("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)

    def test_search_searchapi_maps_organic_results(self):
        """organic_results items map to the unified output shape; the key
        travels only as a Bearer token and the GET sends engine=google plus q
        (no num: Google ignores it, the count is applied locally)."""
        payload = {
            "search_metadata": {"id": "search_test", "status": "Success"},
            "search_parameters": {"engine": "google", "q": "cowagent", "hl": "en", "gl": "us"},
            "search_information": {"query_displayed": "cowagent", "total_results": 94},
            "organic_results": [
                {"position": 1, "title": "T1", "link": "https://a.example/1", "source": "a.example",
                 "domain": "a.example", "snippet": "s1", "date": "Feb 2, 2026"},
                {"position": 2, "title": "T2", "link": "https://a.example/2", "source": "a.example",
                 "domain": "a.example"},
            ],
            "related_searches": [],
            "pagination": {"current": 1, "next": "https://www.searchapi.io/api/v1/search?engine=google&page=2&q=cowagent"},
        }
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)) as mock_get:
            result = self.tool._search_searchapi("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "searchapi")
        self.assertEqual(result.result["total"], 2)
        self.assertEqual(result.result["count"], 2)
        first, second = result.result["results"]
        self.assertEqual(first, {
            "title": "T1", "url": "https://a.example/1", "snippet": "s1",
            "siteName": "a.example", "datePublished": "Feb 2, 2026",
        })
        self.assertEqual(second["snippet"], "")
        self.assertEqual(second["datePublished"], "")
        self.assertEqual(mock_get.call_args[0][0], "https://www.searchapi.io/api/v1/search")
        headers = mock_get.call_args[1]["headers"]
        self.assertEqual(headers["Authorization"], "Bearer test-key-123")
        params = mock_get.call_args[1]["params"]
        self.assertEqual(params, {"engine": "google", "q": "cowagent"})
        self.assertNotIn("num", params)
        self.assertNotIn("api_key", params)
        self.assertNotIn("test-key-123", mock_get.call_args[0][0])

    def test_search_searchapi_trims_to_count(self):
        """Google ignores a result-count parameter: count is clamped into 1-50
        and the organic list is cut locally; falsy -> 10."""
        organic = [{"position": i + 1, "title": f"T{i}", "link": f"https://a.example/{i}"} for i in range(60)]
        payload = {"organic_results": organic}
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)):
            for count, expected in ((50, 50), (99, 50), (0, 10), (None, 10), (5, 5)):
                with self.subTest(count=count):
                    result = self.tool._search_searchapi("q", count)
                    self.assertEqual(len(result.result["results"]), expected)

    def test_search_searchapi_empty_organic_results(self):
        """A reply without organic_results is an empty success, not an error."""
        payload = {"search_information": {"has_no_results_for": True}, "organic_results": []}
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_searchapi("q", 10)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["results"], [])

    def test_search_searchapi_error_status_mapping(self):
        """401/429 map to specific messages; other statuses are generic and
        carry the API's error body."""
        cases = {
            401: ({"error": "Invalid API key."}, "Invalid SearchApi API key"),
            429: ({"error": "Too many requests."}, "rate limit reached"),
            500: ({"error": "Internal server error."}, "HTTP 500"),
        }
        for status_code, (body, fragment) in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "get",
                                     return_value=_fake_response(status_code, body)):
                    result = self.tool._search_searchapi("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


class TestSearxngUrlResolution(unittest.TestCase):
    """SearXNG resolves an instance URL (not an API key) from config or env."""

    def setUp(self):
        self._prev_env = os.environ.get("SEARXNG_URL")
        os.environ.pop("SEARXNG_URL", None)

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("SEARXNG_URL", None)
        else:
            os.environ["SEARXNG_URL"] = self._prev_env

    def test_searxng_url_from_tools_config(self):
        """tools.web_search.searxng_url is resolved, and wins over env."""
        cfg = {"tools": {"web_search": {"searxng_url": "https://searx.example"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertEqual(web_search_module._get_searxng_url(), "https://searx.example")
            with patch.dict(os.environ, {"SEARXNG_URL": "https://env.example"}):
                self.assertEqual(web_search_module._get_searxng_url(), "https://searx.example")

    def test_searxng_url_env_fallback(self):
        """Without a config value, SEARXNG_URL is used; both empty -> ''."""
        with patch.object(web_search_module, "conf", lambda: {}):
            with patch.dict(os.environ, {"SEARXNG_URL": "https://env.example"}):
                self.assertEqual(web_search_module._get_searxng_url(), "https://env.example")
            self.assertEqual(web_search_module._get_searxng_url(), "")

    def test_searxng_qualifies_when_url_configured(self):
        """configured_providers() includes searxng once its URL is set."""
        cfg = {"tools": {"web_search": {"searxng_url": "https://searx.example"}}}
        with patch.object(web_search_module, "conf", lambda: cfg):
            self.assertIn("searxng", web_search_module.configured_providers())
        with patch.object(web_search_module, "conf", lambda: {}):
            self.assertNotIn("searxng", web_search_module.configured_providers())


class TestSearxngBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_searxng with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_searxng_requires_url(self):
        """Without an instance URL, the backend fails fast with guidance."""
        with patch.object(web_search_module, "_get_searxng_url", return_value=""):
            result = self.tool._search_searxng("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("SearXNG instance URL not configured", result.result)

    def test_search_searxng_maps_results(self):
        """content/engine map to snippet/siteName; count clamps the list."""
        payload = {
            "results": [
                {"title": "T1", "url": "https://a.example/1", "content": "c1",
                 "engine": "duckduckgo", "score": 1.2},
                {"title": "T2", "url": "https://a.example/2"},
            ]
        }
        with patch.object(web_search_module, "_get_searxng_url", return_value="https://searx.example/"), \
                patch.object(web_search_module.requests, "get",
                             return_value=_fake_response(200, payload)) as mock_get:
            result = self.tool._search_searxng("cowagent", 10)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "searxng")
        self.assertEqual(result.result["total"], 2)
        first, second = result.result["results"]
        self.assertEqual(first["snippet"], "c1")
        self.assertEqual(first["siteName"], "duckduckgo")
        self.assertEqual(second["snippet"], "")
        # Trailing slash on the instance URL is normalized; format=json is used.
        url = mock_get.call_args[0][0]
        self.assertIn("https://searx.example/search?", url)
        self.assertIn("format=json", url)

    def test_search_searxng_non_json_response(self):
        """A non-JSON body maps to a clear error message."""
        resp = MagicMock()
        resp.status_code = 200
        resp.json = MagicMock(side_effect=ValueError("not json"))
        resp.text = "<html>not json</html>"
        with patch.object(web_search_module, "_get_searxng_url", return_value="https://searx.example"), \
                patch.object(web_search_module.requests, "get", return_value=resp):
            result = self.tool._search_searxng("q", 10)
        self.assertEqual(result.status, "error")
        self.assertIn("non-JSON response", result.result)

    def test_search_searxng_error_status_mapping(self):
        """401/403/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "requires authentication",
            403: "access forbidden",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_searxng_url", return_value="https://searx.example"), \
                        patch.object(web_search_module.requests, "get",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_searxng("q", 10)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


def _deepseek_payload(results):
    """Build a DeepSeek /v1/tools/search response body in the documented shape."""
    return {"results": results}


def _deepseek_result(**overrides):
    item = {
        "rerank_score": 2.4,
        "title": "DeepSeek V4 model released",
        "url": "https://example.com/deepseek-v4",
        "snippet": "DeepSeek V4 is now available.",
        "summary": "DeepSeek has released the V4 model with improved tool calling.",
        "content": "",
        "site_name": "Example News",
        "site_icon": "https://example.com/favicon.ico",
        "date": "2026-06-01T00:00:00+00:00",
        "authority": 3,
    }
    item.update(overrides)
    return item


class TestDeepSeekKeyResolution(unittest.TestCase):
    """The deepseek key is the shared DeepSeek model credential (config or env)."""

    def test_model_key_fallback(self):
        cfg = {"deepseek_api_key": "model-key"}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            self.assertEqual(web_search_module._get_api_key("deepseek"), "model-key")

    def test_env_fallback(self):
        with patch.object(web_search_module, "conf", lambda: {}), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": "env-key"}):
            self.assertEqual(web_search_module._get_api_key("deepseek"), "env-key")

    def test_no_key_anywhere(self):
        with patch.object(web_search_module, "conf", lambda: {}), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            self.assertEqual(web_search_module._get_api_key("deepseek"), "")


class TestDeepSeekBackend(unittest.TestCase):
    """Behaviour of WebSearch._search_deepseek with a stubbed HTTP layer."""

    def setUp(self):
        self.tool = web_search_module.WebSearch()

    def test_search_deepseek_maps_results(self):
        """title/url/snippet/site_name/date map to the unified shape; the
        long summary is only surfaced when summary=True; authority and
        rerank_score ride along as DeepSeek-specific signals."""
        payload = _deepseek_payload([_deepseek_result(), _deepseek_result(title="T2", summary="")])
        with patch.object(web_search_module, "_get_api_key", return_value="test-key-123"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)) as mock_post:
            result = self.tool._search_deepseek("cowagent", 10, "noLimit", True)

        self.assertEqual(result.status, "success")
        self.assertEqual(result.result["backend"], "deepseek")
        self.assertEqual(result.result["count"], 2)
        first, second = result.result["results"]
        self.assertEqual(first["title"], "DeepSeek V4 model released")
        self.assertEqual(first["url"], "https://example.com/deepseek-v4")
        self.assertEqual(first["snippet"], "DeepSeek V4 is now available.")
        self.assertEqual(first["siteName"], "Example News")
        self.assertEqual(first["datePublished"], "2026-06-01T00:00:00+00:00")
        self.assertEqual(first["authority"], 3)
        self.assertEqual(first["rerank_score"], 2.4)
        self.assertIn("summary", first)
        self.assertNotIn("summary", second)
        # Bearer auth against the documented endpoint.
        self.assertEqual(mock_post.call_args[0][0], "https://api.deepseek.com/v1/tools/search")
        self.assertEqual(mock_post.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        self.assertEqual(mock_post.call_args[1]["json"]["query"], "cowagent")
        self.assertEqual(mock_post.call_args[1]["json"]["count"], 10)

    def test_search_deepseek_summary_flag_off(self):
        """summary=False keeps the long per-result summary out of the payload."""
        payload = _deepseek_payload([_deepseek_result()])
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_deepseek("q", 10, "noLimit", False)
        self.assertEqual(result.status, "success")
        self.assertNotIn("summary", result.result["results"][0])

    def test_search_deepseek_clamps_count(self):
        """count is clamped into 1-50; a falsy count falls back to 10."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _deepseek_payload([]))) as mock_post:
            for count, expected in ((50, 50), (99, 50), (0, 10), (None, 10), (10, 10)):
                with self.subTest(count=count):
                    self.tool._search_deepseek("q", count, "noLimit", False)
                    self.assertEqual(mock_post.call_args[1]["json"]["count"], expected)

    def test_search_deepseek_freshness_becomes_query_operators(self):
        """DeepSeek has no freshness parameter: the shared vocabulary is
        translated into the documented after:/before: query operators."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, _deepseek_payload([]))) as mock_post:
            self.tool._search_deepseek("q", 10, "noLimit", False)
            self.assertEqual(mock_post.call_args[1]["json"]["query"], "q")

            self.tool._search_deepseek("q", 10, "2025-01-01..2025-06-01", False)
            sent = mock_post.call_args[1]["json"]["query"]
            self.assertIn("after:2025-01-01", sent)
            self.assertIn("before:2025-06-01", sent)

            self.tool._search_deepseek("q", 10, "oneWeek", False)
            sent = mock_post.call_args[1]["json"]["query"]
            self.assertRegex(sent, r"^q after:\d{4}-\d{2}-\d{2}$")

    def test_search_deepseek_error_status_mapping(self):
        """401/402/429 map to specific messages; other statuses are generic."""
        cases = {
            401: "Invalid DeepSeek API key",
            402: "insufficient balance",
            429: "rate limit reached",
            500: "HTTP 500",
        }
        for status_code, fragment in cases.items():
            with self.subTest(status_code=status_code):
                with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                        patch.object(web_search_module.requests, "post",
                                     return_value=_fake_response(status_code)):
                    result = self.tool._search_deepseek("q", 10, "noLimit", False)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)

    def test_search_deepseek_429_names_the_documented_limit(self):
        """Search is limited to 100 QPS per account (text and image search share it)."""
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(429)):
            result = self.tool._search_deepseek("q", 10, "noLimit", False)
        self.assertIn("100 QPS", result.result)
        self.assertNotIn("5 QPS", result.result)

    def test_search_deepseek_business_error_envelope(self):
        """Even on HTTP 200, the OpenAI-compatible {"error": ...} envelope is
        surfaced instead of degrading to empty results."""
        payload = {"error": {"message": "'count' must be between 1 and 50",
                             "type": "invalid_request_error", "param": None,
                             "code": "invalid_request_error"}}
        with patch.object(web_search_module, "_get_api_key", return_value="k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_fake_response(200, payload)):
            result = self.tool._search_deepseek("q", 10, "noLimit", False)
        self.assertEqual(result.status, "error")
        self.assertIn("invalid_request_error", result.result)

    def test_deepseek_in_configured_providers(self):
        """A DeepSeek key alone makes the provider resolvable and selectable."""
        cfg = {"deepseek_api_key": "model-key"}
        with patch.object(web_search_module, "conf", lambda: cfg), \
                patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            self.assertEqual(web_search_module.configured_providers(), ["deepseek"])
            self.assertEqual(self.tool._resolve_provider(None), "deepseek")
            self.assertEqual(self.tool._resolve_provider("deepseek"), "deepseek")

    def test_web_console_lists_deepseek(self):
        """The Search panel mirrors the tool: order, labels, and key
        resolution all track the new backend."""
        from channel.web.api.models import ModelsHandler

        self.assertEqual(ModelsHandler._SEARCH_PROVIDERS, web_search_module.PROVIDER_ORDER)
        self.assertIn("deepseek", ModelsHandler._SEARCH_PROVIDER_LABELS)

        cfg = {"deepseek_api_key": "model-key"}
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            self.assertEqual(ModelsHandler._search_provider_key("deepseek", cfg), "model-key")
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "env-key"}):
            self.assertEqual(ModelsHandler._search_provider_key("deepseek", {}), "env-key")

        with patch.dict(os.environ, {k: "" for k in _ALL_SEARCH_ENV}):
            fresh = ModelsHandler._search_capability({})
            self.assertNotIn("deepseek", fresh["configured_providers"])
            keyed = ModelsHandler._search_capability({"deepseek_api_key": "sk-test"})
            self.assertIn("deepseek", keyed["configured_providers"])
            self.assertEqual(keyed["current_provider"], "deepseek")
            meta = next(p for p in keyed["providers"] if p["id"] == "deepseek")
            self.assertEqual(meta["api_base"], "https://api.deepseek.com/v1")


if __name__ == "__main__":
    unittest.main()
