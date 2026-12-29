# encoding:utf-8
"""
Unit tests for the image_search tool (text_to_image / image_to_image on DeepSeek, CowAgent and LinkAI).

Covers request bodies for both search types, region validation, local files
(base64, format sniffing, size and dimension limits, credential guard), HTTP
and business-level error mapping, retries, result parsing, key resolution and
tool registration.

No real network is used: ``requests.post`` and ``time.sleep`` are stubbed.
"""

import base64
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests
from PIL import Image

from agent.tools.image_search import ImageSearch
from agent.tools.image_search import image_search as module
from agent.tools.web_search import web_search


def _fake_response(status_code=200, payload=None):
    resp = MagicMock()
    resp.status_code = status_code
    body = payload if payload is not None else {}
    resp.json = lambda: body
    resp.text = json.dumps(body)
    return resp


def _error_body(message, code="invalid_request_error"):
    return {"error": {"message": message, "type": "invalid_request_error", "param": None, "code": code}}


def _item(**overrides):
    item = {
        "image": {
            "originurl": "https://img.example.com/poster.png",
            "image_alt": "release poster",
            "url": "https://example.com/image/abc",
            "thumbnail_url": "https://example.com/image/abc-thumb",
        },
        "rerank_score": 2.1,
        "title": "Release poster",
        "url": "https://example.com/posters/v4",
        "snippet": "A poster for the release.",
        "summary": "A long summary of the poster page.",
        "content": [],
        "site_name": "Example News",
        "site_icon": "https://example.com/favicon.ico",
        "date": "2026-06-01T08:00:00+08:00",
        "authority": 2,
    }
    item.update(overrides)
    return item


def _png_bytes(size=(32, 32)):
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, "PNG")
    return buf.getvalue()


class ImageSearchTestCase(unittest.TestCase):
    def setUp(self):
        self.cfg = {"deepseek_api_key": "test-key-123"}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tool = ImageSearch({"cwd": self.tmp.name})
        for target in (
            patch.object(module, "conf", lambda: self.cfg),
            patch.object(web_search, "conf", lambda: self.cfg),
            patch("models.cowagent_provider.conf", lambda: self.cfg),
            patch.dict(os.environ, {p.env: "" for p in web_search.PROVIDERS if p.env}
                       | {"COWAGENT_API_BASE": "", "SEARXNG_URL": ""}),
            patch.object(module.time, "sleep"),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.sleep = module.time.sleep

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def run_tool(self, args, response=None):
        """Run the tool against a stubbed endpoint; returns (result, mock_post)."""
        response = response or _fake_response(200, {"type": "text_to_image", "results": [_item()]})
        with patch.object(module.requests, "post", return_value=response) as mock_post:
            return self.tool.execute(args), mock_post


class TestRequestBody(ImageSearchTestCase):
    def test_text_to_image_body(self):
        result, post = self.run_tool({"query": "red panda", "count": 5})
        self.assertEqual(result.status, "success")
        self.assertEqual(post.call_args[0][0], "https://api.deepseek.com/v1/tools/search")
        self.assertEqual(post.call_args[1]["headers"]["Authorization"], "Bearer test-key-123")
        # the API answers 400 when text_to_image carries an image field
        self.assertEqual(post.call_args[1]["json"], {"type": "text_to_image", "query": "red panda", "count": 5})

        self.cfg["deepseek_api_base"] = "https://proxy.example.com/v1/chat/completions"
        _, post = self.run_tool({"query": "q"})
        self.assertEqual(post.call_args[0][0], "https://proxy.example.com/v1/tools/search")

    def test_count_default_clamp_and_quoted_value(self):
        for given, expected in ((None, 10), (0, 1), (-3, 1), (50, 50), (999, 50)):
            with self.subTest(count=given):
                _, post = self.run_tool({"query": "q", "count": given})
                self.assertEqual(post.call_args[1]["json"]["count"], expected)
        with patch.object(module.requests, "post", return_value=_fake_response(200, {"results": []})) as post:
            self.tool.execute_tool({"query": "q", "count": "7"})
        self.assertEqual(post.call_args[1]["json"]["count"], 7)

    def test_image_to_image_with_url_region_and_query(self):
        empty = _fake_response(200, {"type": "image_to_image", "results": []})
        result, post = self.run_tool({"image": "https://example.com/cat.jpg"}, empty)
        self.assertEqual(result.status, "success")
        self.assertEqual(post.call_args[1]["json"], {
            "type": "image_to_image", "image": {"url": "https://example.com/cat.jpg"}, "count": 10})

        region = {"x_min": 0.1, "y_min": 0.2, "x_max": 0.8, "y_max": 0.9}
        _, post = self.run_tool({"image": "https://example.com/cat.jpg", "region": region,
                                 "query": "same style poster", "count": 3})
        self.assertEqual(post.call_args[1]["json"], {
            "type": "image_to_image",
            "image": {"url": "https://example.com/cat.jpg", "region": region},
            "query": "same style poster",
            "count": 3,
        })

        _, post = self.run_tool({"image": "https://example.com/a.png", "query": "   "})
        self.assertNotIn("query", post.call_args[1]["json"])

    def test_local_file_is_sent_as_base64_without_data_prefix(self):
        data = _png_bytes()
        path = self.write("cat.png", data)
        for arg in (path, "cat.png"):  # absolute and relative to cwd
            with self.subTest(path=arg):
                _, post = self.run_tool({"image": arg})
                image = post.call_args[1]["json"]["image"]
                self.assertEqual(set(image), {"base64"})
                self.assertFalse(image["base64"].startswith("data:"))
                self.assertEqual(base64.b64decode(image["base64"]), data)

    def test_bad_input_is_refused_without_a_request(self):
        cases = [
            ({}, "query"),
            ({"query": "q", "region": {"x_max": 0.5}}, "image"),
            ({"image": "https://example.com/a.png", "region": {"x_min": 0.9, "x_max": 0.1}}, "x_max"),
        ]
        for args, fragment in cases:
            with self.subTest(args=args):
                result, post = self.run_tool(args)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)
                post.assert_not_called()


class TestLocalInput(ImageSearchTestCase):
    def test_parse_region(self):
        self.assertEqual(module.parse_region({"x_min": 0.25, "x_max": 0.75}),
                         {"x_min": 0.25, "y_min": 0.0, "x_max": 0.75, "y_max": 1.0})
        self.assertEqual(module.parse_region('{"x_max": 0.5}')["x_max"], 0.5)
        self.assertIsNone(module.parse_region(None))
        self.assertIsNone(module.parse_region({}))
        bad = [{"x_min": -0.1}, {"x_max": 1.5}, {"x_min": 0.8, "x_max": 0.2}, {"y_min": 0.9, "y_max": 0.9},
               {"x_min": "left"}, {"x_min": True}, {"x_min": float("nan")}, {"width": 0.5}, [0, 0, 1, 1], "not json"]
        for region in bad:
            with self.subTest(region=region):
                with self.assertRaises(module.ImageSearchError):
                    module.parse_region(region)

    def test_formats_are_detected_by_content(self):
        samples = {
            "jpeg": b"\xff\xd8\xff\xe0" + b"0" * 20,
            "png": b"\x89PNG\r\n\x1a\n" + b"0" * 20,
            "gif": b"GIF89a" + b"0" * 20,
            "webp": b"RIFF\x00\x00\x00\x00WEBPVP8 ",
        }
        for name, data in samples.items():
            with self.subTest(format=name):
                self.assertEqual(module.sniff_image(data), name)
        self.assertIsNone(module.sniff_image(b"%PDF-1.7"))

    def test_unusable_inputs_are_refused_without_a_request(self):
        self.write("fake.png", b"%PDF-1.7 not an image")
        self.write("tiny.png", _png_bytes((5, 40)))
        big = self.write("big.png", _png_bytes())
        cred = self.write("cred.png", _png_bytes())
        cases = [
            ({"image": "nope.png"}, "not found", None),
            ({"image": self.tmp.name}, "not found", None),
            ({"image": "fake.png"}, "unsupported image format", None),
            ({"image": "tiny.png"}, "10-8192", None),
            ({"image": big}, "limit", patch.object(module, "MAX_IMAGE_BYTES", 10)),
            ({"image": cred}, "", patch.object(module, "is_credential_path", return_value=True)),
            ({"image": "https://example.com/a b.png"}, "whitespace", None),
            ({"image": "https://example.com/" + "a" * 8200}, "8192", None),
        ]
        for args, fragment, ctx in cases:
            with self.subTest(args=str(args)[:40]):
                if ctx:
                    ctx.start()
                try:
                    result, post = self.run_tool(args)
                finally:
                    if ctx:
                        ctx.stop()
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)
                post.assert_not_called()


class TestErrors(ImageSearchTestCase):
    def test_no_key_is_reported_clearly(self):
        self.cfg.clear()
        result, post = self.run_tool({"query": "q"})
        self.assertEqual(result.status, "error")
        self.assertIn("deepseek_api_key", result.result)
        self.assertIn("DEEPSEEK_API_KEY", result.result)
        post.assert_not_called()

    def test_http_errors_are_mapped(self):
        # (status, message fragment, expected attempts); 4xx other than 429 are not retried
        cases = [
            (401, "Invalid DeepSeek API key", 1),
            (402, "insufficient balance", 1),
            (404, "HTTP 404", 1),
            (413, "HTTP 413", 1),
            (429, "100 QPS", module.MAX_ATTEMPTS),
            (503, "busy", module.MAX_ATTEMPTS),
            (500, "HTTP 500", module.MAX_ATTEMPTS),
        ]
        for status, fragment, attempts in cases:
            with self.subTest(status=status):
                result, post = self.run_tool({"image": "https://example.com/a.png"},
                                             _fake_response(status, _error_body("boom")))
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)
                self.assertNotIn("5 QPS", result.result)
                self.assertNotIn("test-key-123", str(result.result))
                self.assertEqual(post.call_count, attempts)

        result, _ = self.run_tool({"query": "q"}, _fake_response(400, _error_body("image is unavailable")))
        self.assertIn("image is unavailable", result.result)
        result, _ = self.run_tool({"query": "q"}, _fake_response(400, _error_body("Content Exists Risk")))
        self.assertIn("content review", result.result)

    def test_unexpected_200_bodies(self):
        result, _ = self.run_tool({"query": "q"}, _fake_response(200, _error_body("bad", code="oops")))
        self.assertEqual(result.status, "error")
        self.assertIn("oops", result.result)
        resp = _fake_response(200)
        resp.json = MagicMock(side_effect=ValueError("no json"))
        result, _ = self.run_tool({"query": "q"}, resp)
        self.assertIn("not JSON", result.result)


class TestRetries(ImageSearchTestCase):
    def test_retries_busy_responses_then_succeeds(self):
        ok = _fake_response(200, {"type": "image_to_image", "results": [_item()]})
        with patch.object(module.requests, "post",
                          side_effect=[_fake_response(503), _fake_response(429), ok]) as post:
            result = self.tool.execute({"image": "https://example.com/a.png"})
        self.assertEqual(result.status, "success")
        self.assertEqual(post.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_network_errors_and_timeouts(self):
        for exc, fragment in ((requests.ConnectionError("down"), "connect"), (requests.Timeout(), "timed out")):
            with self.subTest(exc=type(exc).__name__):
                with patch.object(module.requests, "post", side_effect=exc):
                    result = self.tool.execute({"query": "q"})
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


class TestResults(ImageSearchTestCase):
    def test_result_shape(self):
        payload = {"type": "text_to_image", "results": [_item()]}
        result, _ = self.run_tool({"query": "poster"}, _fake_response(200, payload))
        data = result.result
        self.assertEqual((data["type"], data["query"], data["backend"], data["count"]),
                         ("text_to_image", "poster", "deepseek", 1))
        self.assertIn("7 days", data["note"])
        self.assertEqual(data["results"][0], {
            "title": "Release poster",
            "url": "https://example.com/posters/v4",
            "imageUrl": "https://example.com/image/abc",
            "thumbnailUrl": "https://example.com/image/abc-thumb",
            "snippet": "A poster for the release.",
            "siteName": "Example News",
            "datePublished": "2026-06-01T08:00:00+08:00",
            "originUrl": "https://img.example.com/poster.png",
            "alt": "release poster",
        })
        # long summary and site icon are not passed on
        self.assertNotIn("summary", data["results"][0])
        self.assertNotIn("site_icon", json.dumps(data))

    def test_links_missing_fields_and_empty_results(self):
        link = "https://example.com/image/AbC123?x=1&y=2"
        payload = {"results": [
            _item(image={"url": link, "thumbnail_url": None}),
            {"title": "bare", "url": "https://example.com/p"},
            _item(site_name=None, date=None, snippet="", summary="s" * 500, image={}),
            "garbage",
        ]}
        result, _ = self.run_tool({"query": "q"}, _fake_response(200, payload))
        linked, bare, nulls = result.result["results"]
        self.assertEqual(linked["imageUrl"], link)  # passed through untouched
        self.assertEqual(linked["thumbnailUrl"], "")
        self.assertEqual(bare["imageUrl"], "")
        self.assertNotIn("originUrl", bare)
        self.assertEqual((nulls["siteName"], nulls["datePublished"]), ("", ""))
        self.assertEqual(len(nulls["snippet"]), 300)  # falls back to a cut summary
        self.assertEqual(result.result["count"], 3)

        result, _ = self.run_tool({"query": "q"}, _fake_response(200, {"results": []}))
        self.assertEqual((result.status, result.result["count"]), ("success", 0))


class TestCowAgent(ImageSearchTestCase):
    def setUp(self):
        super().setUp()
        self.cfg = {"cowagent_api_key": "cow-key", "cowagent_api_base": "https://api.example.com/v1/"}

    def test_request_and_results(self):
        self.write("cat.png", _png_bytes())
        item = {"title": "T", "url": "https://p", "snippet": "s", "site_name": "S", "published_at": "2026-06-01",
                "image": {"url": "https://i", "thumbnail_url": "https://t", "origin_url": "https://o", "alt": "a"}}
        ok = _fake_response(200, {"type": "image_to_image", "results": [item]})
        result, post = self.run_tool({"image": "cat.png", "count": 2}, ok)
        self.assertEqual(post.call_args[0][0], "https://api.example.com/v1/search")
        self.assertEqual(post.call_args[1]["headers"]["Authorization"], "Bearer cow-key")
        self.assertEqual(set(post.call_args[1]["json"]["image"]), {"base64"})
        self.assertEqual(result.result["backend"], "cowagent")
        self.assertEqual(result.result["results"][0], {
            "title": "T", "url": "https://p", "imageUrl": "https://i", "thumbnailUrl": "https://t",
            "snippet": "s", "siteName": "S", "datePublished": "2026-06-01", "originUrl": "https://o", "alt": "a"})

    def test_errors(self):
        cases = [
            (_fake_response(401), "Invalid CowAgent API key"),
            (_fake_response(402, _error_body("credit is used up")), "credit is used up"),
            # an older server answers a web search: not to be shown as images
            (_fake_response(200, {"object": "search.results", "results": []}), "does not support image search"),
        ]
        for response, fragment in cases:
            with self.subTest(status=response.status_code):
                result, _ = self.run_tool({"query": "q"}, response)
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)
        self.write("big.png", _png_bytes())
        with patch.object(module, "RELAY_MAX_IMAGE_BYTES", 10):
            result, post = self.run_tool({"image": "big.png"})
        self.assertIn("limit", result.result)
        post.assert_not_called()


class TestLinkAI(ImageSearchTestCase):
    def test_plugin_request_and_responses(self):
        self.cfg = {"linkai_api_key": "link-key"}
        data = json.dumps({"type": "text_to_image", "results": [_item()]})
        result, post = self.run_tool({"query": "q"}, _fake_response(200, {"success": True, "data": data}))
        self.assertEqual(post.call_args[0][0], "https://api.link-ai.tech/v1/plugin/execute")
        self.assertEqual(post.call_args[1]["json"], {
            "code": "image-search", "args": {"type": "text_to_image", "query": "q", "count": 10}})
        self.assertEqual((result.result["backend"], result.result["count"]), ("linkai", 1))

        for body, fragment in (({"success": False, "message": "no such plugin"}, "no such plugin"),
                               ({"success": True, "data": {"webPages": {}}}, "does not support image search")):
            with self.subTest(body=body):
                result, _ = self.run_tool({"query": "q"}, _fake_response(200, body))
                self.assertEqual(result.status, "error")
                self.assertIn(fragment, result.result)


class TestAvailability(ImageSearchTestCase):
    def test_backend_follows_web_search_selection(self):
        both = {"deepseek_api_key": "d", "cowagent_api_key": "c"}
        pin = lambda **block: {**both, "tools": {"web_search": block}}
        cases = [
            ({}, ""),
            ({"linkai_api_key": "l"}, "linkai"),
            ({"cowagent_api_key": "c", "linkai_api_key": "l"}, "cowagent"),
            ({"cowagent_api_key": "c"}, "cowagent"),
            (both, "deepseek"),
            (pin(strategy="fixed", provider="cowagent"), "cowagent"),
            (pin(strategy="fixed", provider="bocha"), "deepseek"),
            (pin(disabled_providers=["deepseek"]), "cowagent"),
        ]
        for cfg, expected in cases:
            with self.subTest(cfg=cfg):
                self.cfg = cfg
                self.assertEqual(module._backend(), expected)
                self.assertEqual(ImageSearch.is_available(), bool(expected))
        self.cfg = {}
        with patch.dict(os.environ, {"COWAGENT_API_KEY": "env-key"}):
            self.assertEqual(module._backend(), "cowagent")

    def test_schema_and_registration(self):
        schema = self.tool.get_json_schema()
        self.assertEqual(schema["name"], "image_search")
        self.assertEqual(set(schema["parameters"]["properties"]), {"query", "image", "region", "count"})
        self.assertEqual(schema["parameters"]["required"], [])
        self.assertTrue(self.tool.external_content)
        import agent.tools as tools
        self.assertIs(tools.ImageSearch, ImageSearch)


if __name__ == "__main__":
    unittest.main()
