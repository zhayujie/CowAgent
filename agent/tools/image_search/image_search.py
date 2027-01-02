"""
Image search tool - find images by text or by a reference image.

Three backends with the same result shape:

  - deepseek: DeepSeek's Search API (https://api-docs.deepseek.com/guides/search),
    ``POST /v1/tools/search``.
  - cowagent: the CowAgent model API, ``POST {api_base}/search``.
  - linkai: the ``image-search`` plugin, ``POST {api_base}/v1/plugin/execute``.

  - text_to_image: search images with a text query.
  - image_to_image: search with an image (URL or local file), optionally
    narrowed to a region and refined with a text query.

Credentials and selection are those of web_search: the first configured
backend in its provider order, honouring its ``fixed`` strategy and
``disabled_providers``. The tool is only offered to the agent when one of the
backends is configured.
"""

import base64
import io
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from agent.tools.base_tool import BaseTool, ToolResult, _as_int
from agent.tools.utils.credentials import DENIED_MESSAGE, is_credential_path
from agent.tools.web_search import web_search
from common.log import logger
from common.utils import expand_path, get_cloud_headers
from config import conf

DEFAULT_TIMEOUT = 30
DEFAULT_COUNT = 10
MAX_COUNT = 50

# The API is read-only, so 408 / 429 / 5xx and network errors are retried.
MAX_ATTEMPTS = 3
RETRY_BACKOFF = (0.5, 1.5)
RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})

# Limits of the query image (DeepSeek Search API).
MAX_IMAGE_BYTES = 32 * 1024 * 1024
# The CowAgent and LinkAI APIs take a smaller inline image.
RELAY_MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_IMAGE_SIDE = 10
MAX_IMAGE_SIDE = 8192
MAX_URL_LENGTH = 8192
MAX_QUERY_LENGTH = 10000

REGION_KEYS = ("x_min", "y_min", "x_max", "y_max")

EXPIRY_NOTE = (
    "imageUrl and thumbnailUrl are temporary links that expire after about 7 days "
    "(HTTP 410 once expired); search again for fresh ones. Do not edit them."
)


class ImageSearchError(Exception):
    """A request the tool can explain to the model without calling the API."""


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


# web_search providers that can also search images.
BACKENDS = {"deepseek": "DeepSeek", "cowagent": "CowAgent", "linkai": "LinkAI"}


def _backend() -> str:
    """The backend to search with, or "" when none is configured."""
    available = [name for name in web_search.configured_providers() if name in BACKENDS]
    if web_search._configured_strategy() == "fixed":
        pinned = web_search._configured_provider()
        if pinned in available:
            return pinned
    return available[0] if available else ""


def _endpoint(backend: str) -> Tuple[str, str]:
    """``(url, api_key)`` of a backend."""
    if backend == "cowagent":
        from models.cowagent_provider import resolve_cowagent_credentials
        api_key, api_base = resolve_cowagent_credentials()
        return f"{api_base}/search", api_key
    if backend == "linkai":
        api_base = (conf().get("linkai_api_base") or "https://api.link-ai.tech").rstrip("/")
        return f"{api_base}/v1/plugin/execute", web_search._get_api_key("linkai")
    url = web_search.deepseek_tools_url(conf().get("deepseek_api_base"), "search")
    return url, web_search._get_api_key("deepseek")


def sniff_image(data: bytes) -> Optional[str]:
    """The image format of ``data`` by its magic bytes, or None."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def parse_region(value) -> Optional[Dict[str, float]]:
    """Validate a region given as an object (or a JSON string) of relative
    coordinates. Missing edges default to the whole image, as in the API."""
    if value is None or value == "" or value == {}:
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ImageSearchError("region must be an object like {\"x_min\": 0.1, \"y_min\": 0.1, \"x_max\": 0.9, \"y_max\": 0.9}")
    if not isinstance(value, dict):
        raise ImageSearchError("region must be an object with x_min, y_min, x_max, y_max")
    unknown = sorted(set(value) - set(REGION_KEYS))
    if unknown:
        raise ImageSearchError(f"region has unknown field(s): {', '.join(unknown)}")

    region: Dict[str, float] = {}
    for key, default in zip(REGION_KEYS, (0.0, 0.0, 1.0, 1.0)):
        raw = value.get(key)
        if raw is None:
            region[key] = default
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ImageSearchError(f"region.{key} must be a number between 0 and 1")
        try:
            number = float(raw)
        except ValueError:
            raise ImageSearchError(f"region.{key} must be a number between 0 and 1")
        if not 0.0 <= number <= 1.0:  # also rejects NaN
            raise ImageSearchError(f"region.{key} must be between 0 and 1, got {raw}")
        region[key] = number
    if region["x_max"] <= region["x_min"] or region["y_max"] <= region["y_min"]:
        raise ImageSearchError("region needs x_max > x_min and y_max > y_min")
    return region


class ImageSearch(BaseTool):
    """Search images by text or by a reference image."""

    name: str = "image_search"
    abandon_on_cancel: bool = True
    external_content: bool = True
    description: str = (
        "Search the web for images by text (`query`) or by a reference image (`image`). "
        "To show a result to the user, write ![title](imageUrl) in the reply."
    )

    params: dict = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Text to search for. With `image`, an optional hint.",
            },
            "image": {
                "type": "string",
                "description": "Reference image: an HTTP(S) URL or a local file path.",
            },
            "region": {
                "type": "object",
                "description": "Part of `image` to search, in relative coordinates from 0 to 1.",
                "properties": {
                    "x_min": {"type": "number"},
                    "y_min": {"type": "number"},
                    "x_max": {"type": "number"},
                    "y_max": {"type": "number"},
                },
            },
            "count": {
                "type": "integer",
                "description": f"Number of results (1-{MAX_COUNT}, default {DEFAULT_COUNT})",
            },
        },
        "required": [],
    }

    def __init__(self, config: dict = None):
        self.config = config or {}
        # Declaring cwd is also what makes the bridge inject the workspace.
        self.cwd = self.config.get("cwd", os.getcwd())

    @staticmethod
    def is_available() -> bool:
        """Offered to the agent once a backend is configured."""
        return bool(_backend())

    # ------------------------------------------------------------------
    # Input handling
    # ------------------------------------------------------------------

    def _resolve_path(self, path: str) -> str:
        path = expand_path(path)
        if os.path.isabs(path):
            return path
        return os.path.abspath(os.path.join(self.cwd, path))

    def _image_field(self, image: str, region: Optional[Dict[str, float]], max_bytes: int) -> Dict[str, Any]:
        """The ``image`` object of the request: a URL as is, a local file as base64."""
        if image.startswith(("http://", "https://")):
            if len(image) > MAX_URL_LENGTH:
                raise ImageSearchError(f"image URL is longer than {MAX_URL_LENGTH} characters")
            if any(ch.isspace() for ch in image):
                raise ImageSearchError("image URL must not contain whitespace")
            field: Dict[str, Any] = {"url": image}
        else:
            field = {"base64": self._read_local_image(image, max_bytes)}
        if region:
            field["region"] = region
        return field

    def _read_local_image(self, path: str, max_bytes: int) -> str:
        resolved = self._resolve_path(path)
        # The file is sent to an external API, so it gets the same credential
        # guard as the file tools; the resolved path also catches symlinks.
        if is_credential_path(resolved):
            raise ImageSearchError(DENIED_MESSAGE)
        if not os.path.isfile(resolved):
            raise ImageSearchError(f"image file not found: {path}")
        size = os.path.getsize(resolved)
        if size > max_bytes:
            raise ImageSearchError(
                f"image is {size / 1048576:.1f} MiB, over the {max_bytes // 1048576} MiB limit")
        with open(resolved, "rb") as f:
            data = f.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ImageSearchError(f"image is over the {max_bytes // 1048576} MiB limit")
        if sniff_image(data) is None:
            raise ImageSearchError("unsupported image format; use JPEG, PNG, GIF or WebP")
        self._check_dimensions(data)
        return base64.b64encode(data).decode("ascii")

    @staticmethod
    def _check_dimensions(data: bytes) -> None:
        """Reject sides outside 10-8192 px before uploading. Skipped when Pillow
        is missing or cannot read the header; the API then judges the image."""
        try:
            from PIL import Image
            with Image.open(io.BytesIO(data)) as img:
                width, height = img.size
        except Exception:
            return
        if min(width, height) < MIN_IMAGE_SIDE or max(width, height) > MAX_IMAGE_SIDE:
            raise ImageSearchError(
                f"image is {width}x{height} px; each side must be {MIN_IMAGE_SIDE}-{MAX_IMAGE_SIDE} px")

    def build_payload(self, args: Dict[str, Any], backend: str = "deepseek") -> Tuple[Dict[str, Any], str]:
        """The request body and the search type for a tool call."""
        query = _text(args.get("query"))
        image = _text(args.get("image"))
        region = parse_region(args.get("region"))
        if len(query) > MAX_QUERY_LENGTH:
            raise ImageSearchError(f"query is longer than {MAX_QUERY_LENGTH} characters")

        count = _as_int(args.get("count")) if args.get("count") not in (None, "") else DEFAULT_COUNT
        if count is None:
            raise ImageSearchError(f"count must be an integer, got {args.get('count')!r}")
        count = max(1, min(count, MAX_COUNT))

        if not image:
            if region:
                raise ImageSearchError("region only applies to search by image; pass `image` too")
            if not query:
                raise ImageSearchError("pass `query` to search by text, or `image` to search by image")
            return {"type": "text_to_image", "query": query, "count": count}, "text_to_image"

        payload: Dict[str, Any] = {
            "type": "image_to_image",
            "image": self._image_field(
                image, region, MAX_IMAGE_BYTES if backend == "deepseek" else RELAY_MAX_IMAGE_BYTES),
            "count": count,
        }
        if query:
            payload["query"] = query
        return payload, "image_to_image"

    # ------------------------------------------------------------------
    # Request and response
    # ------------------------------------------------------------------

    @staticmethod
    def _error_message(resp) -> str:
        """The message of an OpenAI-style error body, or the start of the text."""
        try:
            err = (resp.json() or {}).get("error") or {}
            message = err.get("message")
            if message:
                return str(message)[:200]
        except Exception:
            pass
        return (resp.text or "")[:200]

    def _post(self, url: str, headers: dict, payload: dict):
        """POST with retries for statuses and failures that are safe to repeat.
        Returns a response, or raises a requests exception once attempts run out."""
        for attempt in range(MAX_ATTEMPTS):
            last = attempt == MAX_ATTEMPTS - 1
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)
            except (requests.Timeout, requests.ConnectionError):
                if last:
                    raise
            else:
                if resp.status_code not in RETRY_STATUSES or last:
                    return resp
            time.sleep(RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)])

    def _fail_for_status(self, resp, search_type: str, backend: str) -> ToolResult:
        status = resp.status_code
        if backend == "cowagent":
            # Its messages are written for the user, e.g. where to top up credit.
            if status == 401:
                return ToolResult.fail("Error: Invalid CowAgent API key.")
            return ToolResult.fail(f"Error: CowAgent API returned HTTP {status}: {self._error_message(resp)}")
        if backend == "linkai":
            if status == 401:
                return ToolResult.fail("Error: Invalid LinkAI API key.")
            return ToolResult.fail(f"Error: LinkAI API returned HTTP {status}: {self._error_message(resp)}")
        if status == 400:
            message = self._error_message(resp)
            if "Content Exists Risk" in message:
                return ToolResult.fail("Error: DeepSeek content review blocked the query or the image (Content Exists Risk).")
            return ToolResult.fail(f"Error: DeepSeek Search rejected the request (HTTP 400): {message}")
        if status == 401:
            return ToolResult.fail("Error: Invalid DeepSeek API key.")
        if status == 402:
            return ToolResult.fail("Error: DeepSeek API — insufficient balance. Top up at https://platform.deepseek.com")
        if status == 429:
            return ToolResult.fail("Error: DeepSeek Search API rate limit reached (100 QPS per account, shared with text search). Try again shortly.")
        if status == 503 and search_type == "image_to_image":
            return ToolResult.fail("Error: DeepSeek image preprocessing is busy (HTTP 503). Try again shortly.")
        return ToolResult.fail(f"Error: DeepSeek Search API returned HTTP {status}: {self._error_message(resp)}")

    @staticmethod
    def _parse_results(data: dict) -> List[Dict[str, Any]]:
        results = []
        for it in data.get("results") or []:
            if not isinstance(it, dict):
                continue
            img = it.get("image") if isinstance(it.get("image"), dict) else {}
            snippet = it.get("snippet") or (it.get("summary") or "")[:300]
            item = {
                "title": it.get("title") or "",
                "url": it.get("url") or "",
                "imageUrl": img.get("url") or "",
                "thumbnailUrl": img.get("thumbnail_url") or "",
                "snippet": snippet,
                "siteName": it.get("site_name") or "",
                "datePublished": it.get("date") or it.get("published_at") or "",
            }
            # Optional: where the image sits on its page, and its alt text.
            origin = img.get("originurl") or img.get("origin_url")
            if origin:
                item["originUrl"] = origin
            alt = img.get("image_alt") or img.get("alt")
            if alt:
                item["alt"] = alt
            results.append(item)
        return results

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        backend = _backend()
        if not backend:
            return ToolResult.fail(
                "Error: image_search needs a DeepSeek, CowAgent or LinkAI API key. Set deepseek_api_key, "
                "cowagent_api_key or linkai_api_key in config.json, or DEEPSEEK_API_KEY / "
                "COWAGENT_API_KEY / LINKAI_API_KEY in the environment (env_config(action=\"set\", key=..., value=\"your-key\"))."
            )
        label = BACKENDS[backend]

        try:
            payload, search_type = self.build_payload(args, backend)
        except ImageSearchError as e:
            return ToolResult.fail(f"Error: {e}")

        url, api_key = _endpoint(backend)
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        body = payload
        if backend == "linkai":
            headers = get_cloud_headers(api_key)
            body = {"code": "image-search", "args": payload}
        logger.debug(f"[ImageSearch] {backend} {search_type}: count={payload['count']}, query={payload.get('query', '')!r}")

        try:
            resp = self._post(url, headers, body)
        except requests.Timeout:
            return ToolResult.fail(f"Error: {label} Search request timed out after {DEFAULT_TIMEOUT}s")
        except requests.ConnectionError:
            return ToolResult.fail(f"Error: Failed to connect to {label} Search API")

        if resp.status_code != 200:
            return self._fail_for_status(resp, search_type, backend)

        try:
            data = resp.json()
        except ValueError:
            return ToolResult.fail(f"Error: {label} Search returned a response that is not JSON")
        if backend == "linkai" and isinstance(data, dict):
            if not data.get("success"):
                return ToolResult.fail(f"Error: LinkAI image search failed: {data.get('message') or 'unknown error'}")
            data = data.get("data")
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    data = None
        if not isinstance(data, dict):
            return ToolResult.fail(f"Error: {label} Search returned an unexpected response")
        if data.get("error"):
            err = data["error"]
            # A relay set as deepseek_api_base may send the error as a plain string.
            if not isinstance(err, dict):
                return ToolResult.fail(f"Error: {label} Search returned an error: {str(err)[:200]}")
            return ToolResult.fail(f"Error: {label} Search returned {err.get('code')}: {err.get('message', '')}")

        # A relay without image search may ignore `type` and answers with web pages.
        if backend != "deepseek" and data.get("type") != search_type:
            return ToolResult.fail(f"Error: this {label} API server does not support image search yet.")

        results = self._parse_results(data)
        return ToolResult.success({
            "type": search_type,
            "query": payload.get("query", ""),
            "backend": backend,
            "count": len(results),
            "results": results,
            "note": EXPIRY_NOTE,
        })
