"""
Embedding providers for memory

Supports multiple OpenAI-compatible embedding vendors:
  - openai     (text-embedding-3-small / large)
  - linkai     (OpenAI-compatible passthrough)
  - dashscope  (Aliyun Tongyi text-embedding-v4)
  - doubao     (ByteDance Doubao Seed1.5 / large-text on Volcengine Ark)
  - zhipu      (ZhipuAI embedding-3)
  - gemini     (Google Gemini via its OpenAI-compatible endpoint)
  - custom     (any OpenAI-compatible endpoint)

Vendor keys here intentionally match the project's bot_type constants in
common.const (OPENAI, LINKAI, QWEN_DASHSCOPE, DOUBAO, ZHIPU_AI).

Custom providers (bot_type "custom" or "custom:<id>") reuse the same
OpenAI-compatible REST client with user-supplied api_key / api_base.

All providers share a single OpenAI-compatible REST client. Vendor-specific
behaviors (truncation, query instruction prefix) are configured via metadata.
"""

import hashlib
import math
import random
import re
import time
from abc import ABC, abstractmethod
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional
from urllib.parse import urlparse

# HTTP read timeout for a single embeddings request (seconds). A batch of
# 64+ chunks can take 30-50s end-to-end from China-side networks, so 30s is
# routinely too tight; 90s gives meaningful headroom without letting bad
# endpoints hang forever.
EMBEDDING_HTTP_TIMEOUT = 90

# OpenAI-compatible endpoints reject an empty string inside an `input` array
# and fail the entire batch on it, so blank texts are substituted rather than
# dropped: the returned vectors must stay aligned with the caller's texts.
BLANK_INPUT_PLACEHOLDER = " "


def _is_blank(text) -> bool:
    return not text or not text.strip()


# A rate-limited request is retried a couple of times. Memory search can sync
# inline before it answers, so the waits stay short; past them the request
# fails and the next sync picks the work up again.
RATE_LIMIT_RETRIES = 2
RATE_LIMIT_MAX_WAIT = 10.0


class EmbeddingRateLimitError(ValueError):
    """The inline retry budget ran out. A later sync can honor the remaining delay."""

    def __init__(self, response, message: str = "Embedding API rate limit exceeded"):
        super().__init__(message)
        self.completed: List[List[float]] = []
        delay = _retry_after(response)
        # A paced worker honors the provider's own delay when it gave one, and
        # falls back to its own bounded backoff + jitter when it did not.
        self.has_provider_delay = delay is not None and math.isfinite(delay)
        if not self.has_provider_delay:
            delay = 2 ** RATE_LIMIT_RETRIES + random.uniform(0, 0.5)
        self.retry_after = delay


def _retry_after(response) -> Optional[float]:
    """Read Retry-After (seconds or HTTP-date), falling back to Google RetryInfo."""
    value = response.headers.get("Retry-After", "")
    try:
        delay = float(value)
        if math.isfinite(delay) and delay >= 0:
            return delay
    except (TypeError, ValueError):
        pass
    if isinstance(value, str) and value:
        try:
            deadline = parsedate_to_datetime(value)
            if deadline.tzinfo is None:  # The legacy asctime form is also UTC.
                deadline = deadline.replace(tzinfo=timezone.utc)
            return max(0.0, deadline.timestamp() - time.time())
        except (TypeError, ValueError, OverflowError, OSError):  # TypeError before 3.10
            pass
    try:
        body = response.json()
    except Exception:
        return None
    # Google's OpenAI-compatible endpoint wraps the error object in a list.
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and str(detail.get("@type", "")).endswith("google.rpc.RetryInfo"):
            match = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay", "")))
            if match:
                return float(match.group(1))
    return None


def _post_with_retry(url: str, headers: dict, payload: dict, timeout: float,
                     max_wait: float = RATE_LIMIT_MAX_WAIT):
    """POST, retrying only an HTTP 429, within ``max_wait`` seconds in total.

    A paced background worker passes ``max_wait=0``: it reserves the next
    request time itself, so it must not sleep/retry inline. Raises requests'
    HTTPError for the final non-2xx answer.
    """
    import requests

    waited = 0.0
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
        if response.status_code != 429 or attempt == RATE_LIMIT_RETRIES:
            break
        delay = _retry_after(response)
        if delay is None:
            delay = 2 ** attempt + random.uniform(0, 0.5)
        if waited + delay > max_wait:
            break
        from common.log import logger
        logger.warning(f"[Embedding] rate limited (429), retrying in {delay:.1f}s "
                       f"(attempt {attempt + 1}/{RATE_LIMIT_RETRIES})")
        time.sleep(delay)
        waited += delay
    response.raise_for_status()
    return response


class EmbeddingProvider(ABC):
    """Base class for embedding providers"""

    @abstractmethod
    def embed(self, text: str) -> List[float]:
        """Generate embedding for a single text (treated as a query by default)"""
        pass

    @abstractmethod
    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        """Generate embeddings for multiple texts (treated as documents)"""
        pass

    def embed_query(self, text: str) -> List[float]:
        """Generate embedding for a query string (may apply vendor instruction prefix)"""
        return self.embed(text)

    @property
    @abstractmethod
    def dimensions(self) -> int:
        """Effective embedding dimensions"""
        pass


# ---------------------------------------------------------------------------
# Vendor metadata table
# ---------------------------------------------------------------------------
#
# Each entry describes how to reach a vendor's embedding endpoint. Most
# vendors expose an OpenAI-compatible /embeddings API; the few that don't
# (currently: doubao) set `provider_class` to pick a dedicated adapter.
# Fields:
#   provider_class          : optional adapter key ("doubao"); defaults to OpenAI-compat
#   default_base_url        : default API base when not overridden by user
#   default_model           : default embedding model name
#   default_dimensions      : recommended unified dim when explicit path is enabled
#   supports_dim_param      : whether the API accepts a `dimensions` request param
#   needs_client_truncate   : whether to slice + L2-normalize on the client side
#   needs_client_normalize  : whether to L2-normalize on the client (always safe)
#   query_instruction       : optional prefix for asymmetric retrieval (Doubao Seed)
#   max_batch_size          : max texts per /embeddings request; embed_batch
#                             auto-paginates above this. Conservative defaults.
#
EMBEDDING_VENDORS = {
    "openai": {
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "text-embedding-3-small",
        # Match the legacy default so users adding `embedding_provider: openai`
        # to an existing index don't need to rebuild. Override via
        # embedding_dimensions if you want 1024 / 1536 / 3072.
        "default_dimensions": 1536,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        # OpenAI permits up to 2048 items per request, but a single call
        # carrying hundreds of long chunks routinely exceeds the 30s read
        # timeout from China-side networks. 64 keeps each call well under
        # both the token-per-request budget and a reasonable wall clock.
        "max_batch_size": 64,
    },
    "cowagent": {
        "default_base_url": "https://api.cowagent.cn/v1",
        "default_model": "text-embedding-3-small",
        "default_dimensions": 1536,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        "max_batch_size": 64,
    },
    "linkai": {
        "default_base_url": "https://api.link-ai.tech/v1",
        "default_model": "text-embedding-3-small",
        "default_dimensions": 1536,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        "max_batch_size": 64,
    },
    "dashscope": {
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "text-embedding-v4",
        "default_dimensions": 1024,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        "max_batch_size": 10,  # DashScope hard cap (text-embedding-v4)
    },
    "doubao": {
        # Doubao no longer offers an OpenAI-compatible /v1/embeddings endpoint.
        # Current models are unified under /api/v3/embeddings/multimodal
        # which uses a structured `input` payload — see DoubaoEmbeddingProvider.
        "provider_class": "doubao",
        "default_base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-embedding-vision-251215",
        # Native options: 1024 or 2048. We default to 1024 to align with the
        # other Chinese vendors (dashscope/zhipu) and keep storage footprint
        # consistent across providers; users can still override via
        # `embedding_dimensions: 2048` in config.
        "default_dimensions": 1024,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        # Multimodal endpoint produces ONE embedding per call (input list is
        # a single document's parts, not a batch). embed_batch loops.
        "max_batch_size": 1,
    },
    "zhipu": {
        "default_base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "embedding-3",
        "default_dimensions": 1024,
        "supports_dim_param": True,
        "needs_client_truncate": False,
        "needs_client_normalize": False,
        "query_instruction": "",
        "max_batch_size": 64,
    },
    # Google Gemini. Google's OpenAI-compatible surface already serves
    # /embeddings, so this entry is only the preset for the two values the
    # compatibility docs ask users to copy by hand: the base URL and the model.
    # No `dimensions` param is assumed (supports_dim_param is False), so a
    # reduced size is produced the documented way for these models — slice the
    # returned vector and re-normalize — which is why truncation is on here.
    # The 1024 default matches dashscope/zhipu to keep one index size across
    # vendors; override with `embedding_dimensions` for the native width.
    "gemini": {
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-embedding-2",
        "default_dimensions": 1024,
        "supports_dim_param": False,
        "needs_client_truncate": True,
        "needs_client_normalize": True,
        "query_instruction": "",
        "max_batch_size": 64,
    },
    # Custom provider — any OpenAI-compatible /embeddings endpoint. The
    # user must supply api_base + model (api_key is optional) via the web console
    # (stored in custom_providers list or legacy custom_api_key / custom_api_base).
    # Dimensions defaults to 1024 but can be overridden via config's
    # embedding_dimensions. No dim-param support assumption — safest
    # default for unknown endpoints.
    "custom": {
        "default_base_url": "",
        "default_model": "",
        "default_dimensions": 1024,
        "supports_dim_param": False,
        "needs_client_truncate": False,
        "needs_client_normalize": True,
        "query_instruction": "",
        "max_batch_size": 64,
    },
}


def _l2_normalize(vec: List[float]) -> List[float]:
    """Normalize a vector to unit length (L2 norm). Returns input on zero vector."""
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """
    OpenAI-compatible embedding provider.

    Used for openai/linkai/dashscope/ark/zhipu by configuring the metadata
    fields. The legacy two-arg constructor (model, api_key, api_base) keeps
    working, so the original OpenAI/LinkAI fallback code path is unchanged.
    """

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        extra_headers: Optional[dict] = None,
        dimensions: Optional[int] = None,
        supports_dim_param: bool = True,
        needs_client_truncate: bool = False,
        needs_client_normalize: bool = False,
        query_instruction: str = "",
        max_batch_size: int = 256,
        source_tagged: Optional[bool] = None,
        require_api_key: bool = True,
    ):
        """
        Args:
            model: Model name (e.g. text-embedding-3-small, text-embedding-v4, embedding-3)
            api_key: API key (required unless require_api_key is False)
            api_base: API base URL (defaults to OpenAI)
            extra_headers: Optional extra HTTP headers
            dimensions: Target output dimension. Required when supports_dim_param
                is False and needs_client_truncate is True (used to slice).
            supports_dim_param: Whether the vendor accepts a `dimensions` body param
            needs_client_truncate: Slice the returned vector to `dimensions`
            needs_client_normalize: L2-normalize on the client after slicing
            query_instruction: Optional prefix prepended to query texts only
            max_batch_size: Max items per /embeddings request; embed_batch
                auto-paginates above this.
            require_api_key: False for endpoints that may need no auth; no
                Authorization header is sent when the key is empty.
        """
        self.model = model
        self.api_key = api_key
        self.api_base = api_base or "https://api.openai.com/v1"
        self.extra_headers = extra_headers or {}
        if source_tagged is None:
            _host = (urlparse(self.api_base).hostname or "").lower()
            source_tagged = _host == "link-ai.tech" or _host.endswith(".link-ai.tech")
        self._source_tagged = source_tagged
        self.supports_dim_param = supports_dim_param
        self.needs_client_truncate = needs_client_truncate
        self.needs_client_normalize = needs_client_normalize
        self.query_instruction = query_instruction or ""
        self.max_batch_size = max(1, int(max_batch_size or 1))

        if require_api_key and (not self.api_key or self.api_key in ["", "YOUR API KEY", "YOUR_API_KEY"]):
            raise ValueError("Embedding API key is not configured")

        if dimensions is not None and dimensions > 0:
            self._dimensions = dimensions
        else:
            # Legacy heuristic for OpenAI text-embedding-3-* family
            self._dimensions = 1536 if "small" in model else 3072

    def _request_headers(self) -> dict:
        headers = dict(self.extra_headers)
        if self._source_tagged:
            try:
                from common.utils import apply_client_source
                apply_client_source(headers)
            except Exception:
                pass
        return headers

    @staticmethod
    def _sanitize_input(input_data):
        """Swap blank texts for a placeholder before they hit the wire."""
        texts = [input_data] if isinstance(input_data, str) else list(input_data)
        blanks = sum(1 for t in texts if _is_blank(t))
        if blanks:
            from common.log import logger
            logger.warning(
                f"[Embedding] {blanks}/{len(texts)} blank input(s) replaced with a "
                f"placeholder; the caller should not embed empty texts"
            )
        cleaned = [BLANK_INPUT_PLACEHOLDER if _is_blank(t) else t for t in texts]
        return cleaned[0] if isinstance(input_data, str) else cleaned

    def _call_api(self, input_data, timeout: float = EMBEDDING_HTTP_TIMEOUT,
                  max_wait: float = RATE_LIMIT_MAX_WAIT):
        """Call OpenAI-compatible /embeddings endpoint"""
        import requests

        url = f"{self.api_base}/embeddings"
        headers = {
            "Content-Type": "application/json",
            **self._request_headers(),
        }
        if self.api_key:
            headers = {"Authorization": f"Bearer {self.api_key}", **headers}
        data = {
            "input": self._sanitize_input(input_data),
            "model": self.model,
        }
        if self.supports_dim_param and self._dimensions:
            data["dimensions"] = self._dimensions

        try:
            return _post_with_retry(url, headers, data, timeout, max_wait=max_wait).json()
        except requests.exceptions.ConnectionError as e:
            raise ConnectionError(
                f"Failed to connect to embedding API at {url}. "
                f"Please check network and api_base. Error: {str(e)}"
            )
        except requests.exceptions.Timeout as e:
            raise TimeoutError(f"Embedding API request timed out. Error: {str(e)}")
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 401:
                raise ValueError("Invalid embedding API key")
            elif e.response.status_code == 429:
                raise EmbeddingRateLimitError(e.response)
            else:
                raise ValueError(
                    f"Embedding API request failed: "
                    f"{e.response.status_code} - {e.response.text}"
                )

    def _post_process(self, raw: List[float]) -> List[float]:
        """Apply optional client-side truncation + normalization"""
        vec = raw
        if self.needs_client_truncate and self._dimensions and len(vec) > self._dimensions:
            vec = vec[: self._dimensions]
        if self.needs_client_normalize:
            vec = _l2_normalize(vec)
        return vec

    def embed(self, text: str) -> List[float]:
        """Generate embedding (treated as document by default)"""
        result = self._call_api(text)
        return self._post_process(result["data"][0]["embedding"])

    def embed_query(self, text: str) -> List[float]:
        """Generate embedding for a query (applies vendor instruction prefix if any)"""
        if self.query_instruction:
            text = f"{self.query_instruction}{text}"
        return self.embed(text)

    def probe(self, timeout: float = 10) -> None:
        """Raise unless the endpoint returns a usable embedding for a tiny input."""
        result = self._call_api("ping", timeout=timeout)
        if not result["data"][0]["embedding"]:
            raise ValueError("Embedding API returned an empty vector")

    def embed_batch(self, texts: List[str], allow_retry: bool = True) -> List[List[float]]:
        """Generate embeddings for multiple documents.

        Automatically paginates by self.max_batch_size so callers can pass any
        number of texts. Order of returned vectors matches the input order.
        ``allow_retry=False`` makes each request single-shot: a paced worker
        reserves its own next start time and handles 429 delays itself.
        """
        if not texts:
            return []
        out: List[List[float]] = []
        step = self.max_batch_size
        for i in range(0, len(texts), step):
            chunk = texts[i:i + step]
            try:
                if allow_retry:
                    result = self._call_api(chunk)
                else:
                    result = self._call_api(chunk, max_wait=0.0)
            except EmbeddingRateLimitError as exc:
                exc.completed = out
                raise
            items = result["data"]
            if len(items) != len(chunk):
                raise ValueError("Embedding batch response count does not match input count")
            # Some gateways answer out of order; `index` is the request position.
            if any("index" in item for item in items):
                # Some gateways omit the default index of zero. The exact
                # coverage check rejects multiple omissions or an explicit zero
                # alongside an omission.
                indices = [item.get("index", 0) for item in items]
                if (any(type(index) is not int for index in indices)
                        or set(indices) != set(range(len(chunk)))):
                    raise ValueError("Embedding batch indexes must cover every input exactly once")
                items = sorted(items, key=lambda item: item.get("index", 0))
            out.extend(self._post_process(item["embedding"]) for item in items)
        return out

    @property
    def dimensions(self) -> int:
        return self._dimensions


class DoubaoEmbeddingProvider(EmbeddingProvider):
    """
    Doubao (Volcengine Ark) multimodal embedding provider.

    Doubao deprecated their OpenAI-compatible /v1/embeddings endpoint and
    unified everything under /api/v3/embeddings/multimodal, which uses a
    structured `input: [{type, text|image_url|video_url}, ...]` payload.

    Notes:
      * The endpoint produces ONE embedding per call (input list is multiple
        modality parts of a single document, not a batch). embed_batch
        therefore loops per-text — no native batch support.
      * Native dimensions: 1024 or 2048 (default 1024 to align with other
        Chinese vendors). No client-side truncation needed.
      * Auth: Bearer ARK API key.
    """

    max_batch_size = EMBEDDING_VENDORS["doubao"]["max_batch_size"]

    def __init__(
        self,
        model: str,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        extra_headers: Optional[dict] = None,
        dimensions: Optional[int] = None,
    ):
        self.model = model
        self.api_key = api_key
        self.api_base = api_base or "https://ark.cn-beijing.volces.com/api/v3"
        self.extra_headers = extra_headers or {}
        if not self.api_key or self.api_key in ["", "YOUR API KEY", "YOUR_API_KEY"]:
            raise ValueError("Doubao embedding API key (ark_api_key) is not configured")

        if dimensions in (1024, 2048):
            self._dimensions = dimensions
        elif dimensions is None:
            self._dimensions = 1024
        else:
            raise ValueError(
                f"Doubao embedding dimensions must be 1024 or 2048, got {dimensions}"
            )

    def _call_api(self, text: str, max_wait: float = RATE_LIMIT_MAX_WAIT) -> List[float]:
        """One call → one embedding. multimodal endpoint takes a single
        document represented as a list of typed parts; we send a single
        text part."""
        import requests

        url = f"{self.api_base}/embeddings/multimodal"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            **self.extra_headers,
        }
        payload = {
            "model": self.model,
            "input": [{"type": "text", "text": BLANK_INPUT_PLACEHOLDER if _is_blank(text) else text}],
            "dimensions": self._dimensions,
            "encoding_format": "float",
        }

        try:
            body = _post_with_retry(
                url, headers, payload, EMBEDDING_HTTP_TIMEOUT, max_wait=max_wait
            ).json()
        except requests.exceptions.ConnectionError as e:
            raise ConnectionError(
                f"Failed to connect to Doubao embedding API at {url}. "
                f"Please check network and api_base. Error: {str(e)}"
            )
        except requests.exceptions.Timeout as e:
            raise TimeoutError(f"Doubao embedding API request timed out. Error: {str(e)}")
        except requests.exceptions.HTTPError as e:
            if e.response.status_code == 401:
                raise ValueError("Invalid Doubao (ark) embedding API key")
            elif e.response.status_code == 429:
                raise EmbeddingRateLimitError(e.response, "Doubao embedding API rate limit exceeded")
            else:
                raise ValueError(
                    f"Doubao embedding API request failed: "
                    f"{e.response.status_code} - {e.response.text}"
                )

        # Response shape per docs: {"data": {"embedding": [...]}}
        data = body.get("data")
        if isinstance(data, dict) and "embedding" in data:
            return data["embedding"]
        # Some providers wrap as a list of one — be defensive
        if isinstance(data, list) and data and "embedding" in data[0]:
            return data[0]["embedding"]
        raise ValueError(f"Unexpected Doubao embedding response shape: {body}")

    def embed(self, text: str) -> List[float]:
        return self._call_api(text)

    def embed_batch(self, texts: List[str], allow_retry: bool = True) -> List[List[float]]:
        # Each completed request covers exactly one input.
        out = []
        for text in texts:
            try:
                if allow_retry:
                    out.append(self._call_api(text))
                else:
                    out.append(self._call_api(text, max_wait=0.0))
            except EmbeddingRateLimitError as exc:
                exc.completed = out
                raise
        return out

    @property
    def dimensions(self) -> int:
        return self._dimensions


class EmbeddingCache:
    """In-memory cache for embeddings to avoid recomputation"""

    def __init__(self):
        self.cache = {}

    def get(self, text: str, provider: str, model: str) -> Optional[List[float]]:
        key = self._compute_key(text, provider, model)
        return self.cache.get(key)

    def put(self, text: str, provider: str, model: str, embedding: List[float]):
        key = self._compute_key(text, provider, model)
        self.cache[key] = embedding

    @staticmethod
    def _compute_key(text: str, provider: str, model: str) -> str:
        content = f"{provider}:{model}:{text}"
        return hashlib.md5(content.encode("utf-8")).hexdigest()

    def clear(self):
        self.cache.clear()


def create_embedding_provider(
    provider: str = "openai",
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    api_base: Optional[str] = None,
    extra_headers: Optional[dict] = None,
    dimensions: Optional[int] = None,
    source_tagged: Optional[bool] = None,
) -> EmbeddingProvider:
    """
    Factory function to create an embedding provider.

    Backward compatible: when called with provider in {"openai", "linkai"}
    and no `dimensions` arg, behaves exactly as before (1536-dim OpenAI).

    New providers ("dashscope", "doubao", "zhipu") require explicit configuration
    and use the unified 1024-dim defaults from EMBEDDING_VENDORS.

    Args:
        provider: Vendor key (one of EMBEDDING_VENDORS)
        model: Model name (uses vendor default if None)
        api_key: API key (required)
        api_base: API base URL (uses vendor default if None)
        extra_headers: Optional extra HTTP headers
        dimensions: Target output dimension (uses vendor default if None)

    Returns:
        EmbeddingProvider instance
    """
    meta = EMBEDDING_VENDORS.get(provider)
    if meta is None:
        raise ValueError(
            f"Unsupported embedding provider: {provider}. "
            f"Supported: {sorted(EMBEDDING_VENDORS.keys())}"
        )

    # Doubao uses a non-OpenAI-compatible multimodal endpoint.
    if meta.get("provider_class") == "doubao":
        final_dim = dimensions if (dimensions and dimensions > 0) else meta["default_dimensions"]
        instance = DoubaoEmbeddingProvider(
            model=model or meta["default_model"],
            api_key=api_key,
            api_base=api_base or meta["default_base_url"],
            extra_headers=extra_headers,
            dimensions=final_dim,
        )
        instance.provider_key = provider
        return instance

    # Legacy two-arg call for openai/linkai keeps 1536-dim default behavior
    # so existing data isn't invalidated.
    is_legacy_call = (
        provider in ("openai", "linkai")
        and dimensions is None
    )
    if is_legacy_call:
        instance = OpenAIEmbeddingProvider(
            model=model or "text-embedding-3-small",
            api_key=api_key,
            api_base=api_base,
            extra_headers=extra_headers,
            source_tagged=source_tagged,
        )
        instance.provider_key = provider
        return instance

    final_dim = dimensions if (dimensions and dimensions > 0) else meta["default_dimensions"]
    resolved_model = model or meta["default_model"]
    resolved_base = api_base or meta["default_base_url"]
    # Custom providers require explicit api_base and model — they cannot
    # fall back to OpenAI defaults like built-in vendors do.
    if provider == "custom":
        if not resolved_base:
            raise ValueError("Custom embedding provider requires an api_base URL")
        if not resolved_model:
            raise ValueError("Custom embedding provider requires a model name")
    instance = OpenAIEmbeddingProvider(
        model=resolved_model,
        api_key=api_key,
        api_base=resolved_base,
        extra_headers=extra_headers,
        dimensions=final_dim,
        supports_dim_param=meta["supports_dim_param"],
        needs_client_truncate=meta["needs_client_truncate"],
        needs_client_normalize=meta["needs_client_normalize"],
        query_instruction=meta["query_instruction"],
        max_batch_size=meta.get("max_batch_size", 256),
        source_tagged=source_tagged,
        require_api_key=provider != "custom",
    )
    instance.provider_key = provider
    return instance
