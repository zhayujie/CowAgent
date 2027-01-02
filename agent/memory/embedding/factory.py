"""
Shared embedding provider factory.

Resolves the embedding provider purely from config.json, so every caller
(agent initialization, knowledge base sync, index rebuild, ...) selects the
same provider instead of silently degrading to keyword-only search.

Two paths:
  A. Default (no `embedding_provider` in config.json):
     Auto-init OpenAI -> CowAgent -> LinkAI fallback, then the chat model's
     custom provider. Another server behind the OpenAI key and the custom
     provider are only used when they serve embeddings.
  B. Explicit (`embedding_provider` is set):
     Initialize the requested vendor with unified dim (default per vendor).
"""

import hashlib
import os
import re
import threading
import time
from urllib.parse import urlsplit

from common.log import logger

# Track whether the embedding model log has been printed in this process,
# so we avoid spamming it once per session/caller.
_embedding_logged: bool = False


def create_default_embedding_provider():
    """Build the embedding provider from config, or None for keyword-only mode.

    A non-string value in hand-edited config is treated as not configured.
    """
    from config import conf

    raw_provider = conf().get("embedding_provider")
    explicit_provider = raw_provider.strip().lower() if isinstance(raw_provider, str) else ""
    if not explicit_provider:
        return _init_legacy_provider()
    return _init_explicit_provider(explicit_provider)


def _init_legacy_provider():
    """Legacy auto-init path: OpenAI -> CowAgent -> LinkAI -> custom chat provider."""
    from agent.memory.embedding.provider import create_embedding_provider
    from config import conf

    embedding_provider = None
    embedding_model = None

    openai_api_key = conf().get("open_ai_api_key", "")
    openai_api_base = conf().get("open_ai_api_base", "")
    if openai_api_key and openai_api_key not in ["", "YOUR API KEY", "YOUR_API_KEY"]:
        try:
            model = "text-embedding-3-small"
            embedding_provider = create_embedding_provider(
                provider="openai",
                model=model,
                api_key=openai_api_key,
                api_base=openai_api_base or "https://api.openai.com/v1",
            )
            embedding_model = f"openai/{model}"
            # A Coding Plan or relay address in open_ai_api_base may only serve chat.
            if (
                urlsplit(embedding_provider.api_base).hostname != "api.openai.com"
                and not _serves_embeddings(embedding_provider, "The server at open_ai_api_base")
            ):
                embedding_provider = None
        except Exception as e:
            logger.warning(f"[EmbeddingFactory] OpenAI embedding failed: {e}")

    if embedding_provider is None:
        from models.cowagent_provider import resolve_cowagent_credentials
        cowagent_api_key, cowagent_api_base = resolve_cowagent_credentials()
        if cowagent_api_key:
            try:
                model = "text-embedding-3-small"
                embedding_provider = create_embedding_provider(
                    provider="cowagent",
                    model=model,
                    api_key=cowagent_api_key,
                    api_base=cowagent_api_base,
                )
                embedding_model = f"cowagent/{model}"
            except Exception as e:
                logger.warning(f"[EmbeddingFactory] CowAgent embedding failed: {e}")

    if embedding_provider is None:
        linkai_api_key = conf().get("linkai_api_key", "") or os.environ.get("LINKAI_API_KEY", "")
        linkai_api_base = (conf().get("linkai_api_base") or "https://api.link-ai.tech").strip().rstrip("/")
        if linkai_api_key and linkai_api_key not in ["", "YOUR API KEY", "YOUR_API_KEY"]:
            try:
                model = "text-embedding-3-small"
                embedding_provider = create_embedding_provider(
                    provider="linkai",
                    model=model,
                    api_key=linkai_api_key,
                    api_base=f"{linkai_api_base}/v1",
                    source_tagged=True,
                )
                embedding_model = f"linkai/{model}"
            except Exception as e:
                logger.warning(f"[EmbeddingFactory] LinkAI embedding failed: {e}")

    if embedding_provider is None:
        embedding_provider = _init_custom_chat_provider()
        if embedding_provider is not None:
            embedding_model = f"custom/{embedding_provider.model}"

    if embedding_provider is not None and embedding_model:
        _log_provider_once(f"{embedding_model} (dim={embedding_provider.dimensions})")

    return embedding_provider


_PROBE_RETRY_SECONDS = 600
# (api_base, key digest, model) -> (usable, checked_at)
_probe_results: dict = {}
_probe_lock = threading.Lock()


def _serves_embeddings(provider, source: str) -> bool:
    """Probe once whether the endpoint behind an automatic choice has embeddings.

    Many OpenAI-compatible chat endpoints have no /embeddings route. A sync
    whose embedding call fails leaves the index untouched, so enabling an
    unusable endpoint would stop new memories from being indexed at all,
    even for keyword search.
    """
    from agent.memory.embedding.provider import EmbeddingRateLimitError

    key = (
        provider.api_base,
        hashlib.sha256(provider.api_key.encode()).hexdigest()[:16],
        provider.model,
    )
    with _probe_lock:
        cached = _probe_results.get(key)
        if cached and (cached[0] or time.time() - cached[1] < _PROBE_RETRY_SECONDS):
            return cached[0]
        try:
            provider.probe()
            usable = True
        except (ConnectionError, TimeoutError, EmbeddingRateLimitError):
            # Offline or rate limited says nothing about the route. Notes indexed
            # without vectors now would not get them later, so let the sync retry.
            return True
        except Exception as e:
            # A 5xx is an outage too; the HTTP error is the context of the raised one.
            response = getattr(e.__context__, "response", None)
            if getattr(response, "status_code", 0) >= 500:
                return True
            usable = False
            logger.warning(
                f"[EmbeddingFactory] {source} does not serve "
                f"{provider.model} embeddings ({e}); memory uses keyword-only search. "
                f"Set embedding_provider to enable vector search."
            )
        _probe_results[key] = (usable, time.time())
    return usable


def _init_custom_chat_provider():
    """Reuse the chat model's custom provider for embeddings, if it serves them."""
    from agent.memory.embedding.provider import create_embedding_provider
    from config import conf
    from models.custom_provider import (
        parse_custom_bot_type, resolve_custom_credentials, resolve_custom_headers,
    )

    bot_type = conf().get("bot_type", "")
    if not parse_custom_bot_type(bot_type)[0]:
        return None
    api_key, api_base, _ = resolve_custom_credentials(bot_type)
    if not api_key or not api_base or api_key in ["YOUR API KEY", "YOUR_API_KEY"]:
        return None

    model = "text-embedding-3-small"
    try:
        provider = create_embedding_provider(
            provider="openai",
            model=model,
            api_key=api_key,
            api_base=api_base.rstrip("/"),
            extra_headers=resolve_custom_headers(bot_type) or None,
        )
    except Exception as e:
        logger.warning(f"[EmbeddingFactory] Custom provider embedding failed: {e}")
        return None

    return provider if _serves_embeddings(provider, "The custom model provider") else None


def _init_explicit_provider(provider_key: str):
    """Explicit-provider path: build the configured vendor."""
    from agent.memory.embedding.provider import EMBEDDING_VENDORS, create_embedding_provider
    from config import conf

    # Custom providers ("custom:<id>") resolve credentials from custom_providers.
    resolved_provider_key = provider_key
    if provider_key.startswith("custom:"):
        resolved_provider_key = "custom"

    meta = EMBEDDING_VENDORS.get(resolved_provider_key)
    if meta is None:
        logger.error(
            f"[EmbeddingFactory] Unknown embedding_provider '{provider_key}'. "
            f"Supported: {sorted(EMBEDDING_VENDORS.keys())}. "
            f"Memory will run in keyword-only mode."
        )
        return None

    api_key = _resolve_api_key(provider_key)
    api_base = _resolve_api_base(provider_key, meta["default_base_url"])

    # Custom endpoints may need no auth (e.g. Ollama, LM Studio).
    if not api_key and not provider_key.startswith("custom:"):
        logger.error(
            f"[EmbeddingFactory] embedding_provider='{provider_key}' is set but its "
            f"API key is missing. Memory will run in keyword-only mode."
        )
        return None

    raw_model = conf().get("embedding_model")
    model = raw_model.strip() if isinstance(raw_model, str) else ""
    # Custom providers without a model fall back to the provider's default.
    if not model and resolved_provider_key == "custom":
        from models.custom_provider import parse_custom_bot_type, get_custom_providers, _find_provider_by_id
        _, custom_id = parse_custom_bot_type(provider_key)
        if custom_id:
            entry = _find_provider_by_id(get_custom_providers(), custom_id)
            if entry and entry.get("model"):
                model = entry["model"]
    if not model and resolved_provider_key != "custom":
        model = meta["default_model"]

    try:
        cfg_dim = int(conf().get("embedding_dimensions") or 0)
    except (TypeError, ValueError):
        cfg_dim = 0
    dim = cfg_dim if cfg_dim > 0 else meta["default_dimensions"]

    extra_headers = None
    if provider_key.startswith("custom:"):
        from models.custom_provider import resolve_custom_headers
        extra_headers = resolve_custom_headers(provider_key) or None

    try:
        provider = create_embedding_provider(
            provider=resolved_provider_key,
            model=model,
            api_key=api_key,
            api_base=api_base,
            dimensions=dim,
            extra_headers=extra_headers,
            source_tagged=True if resolved_provider_key == "linkai" else None,
        )
    except Exception as e:
        logger.error(
            f"[EmbeddingFactory] Failed to init embedding provider "
            f"'{provider_key}/{model}': {e}"
        )
        return None

    _log_provider_once(f"{provider_key}/{model} (dim={provider.dimensions})")
    return provider


def _resolve_api_key(provider_key: str) -> str:
    """Pick the API key for an explicit embedding provider from config."""
    from config import conf

    if provider_key.startswith("custom:"):
        from models.custom_provider import parse_custom_bot_type, get_custom_providers, _find_provider_by_id
        _, custom_id = parse_custom_bot_type(provider_key)
        if custom_id:
            entry = _find_provider_by_id(get_custom_providers(), custom_id)
            if entry:
                return entry.get("api_key", "")
        return ""

    if provider_key == "cowagent":
        from models.cowagent_provider import resolve_cowagent_credentials
        return resolve_cowagent_credentials()[0]

    key_map = {
        "openai":    "open_ai_api_key",
        "linkai":    "linkai_api_key",
        "dashscope": "dashscope_api_key",
        "doubao":    "ark_api_key",
        "zhipu":     "zhipu_ai_api_key",
        "gemini":    "gemini_api_key",
    }
    field = key_map.get(provider_key)
    if not field:
        return ""
    value = conf().get(field, "") or ""
    if value in ["", "YOUR API KEY", "YOUR_API_KEY"]:
        return ""
    return value


def _resolve_api_base(provider_key: str, default_base: str) -> str:
    """Pick the API base for an explicit embedding provider from config."""
    from config import conf

    if provider_key.startswith("custom:"):
        from models.custom_provider import parse_custom_bot_type, get_custom_providers, _find_provider_by_id
        _, custom_id = parse_custom_bot_type(provider_key)
        if custom_id:
            entry = _find_provider_by_id(get_custom_providers(), custom_id)
            if entry and entry.get("api_base"):
                return entry["api_base"]
        return default_base

    if provider_key == "cowagent":
        from models.cowagent_provider import resolve_cowagent_credentials
        return resolve_cowagent_credentials()[1]

    # `dashscope_api_base` is the SDK form used by chat (`<root>/api/v1`), while
    # embeddings are served by the OpenAI-compatible route on the same host.
    if provider_key == "dashscope":
        raw_base = conf().get("dashscope_api_base")
        value = raw_base.strip().rstrip("/") if isinstance(raw_base, str) else ""
        if not value:
            return default_base
        root = re.sub(r"/(api|compatible-mode)/v1$", "", value)
        return f"{root}/compatible-mode/v1"

    base_map = {
        "openai":    "open_ai_api_base",
        "linkai":    "linkai_api_base",
        "doubao":    "ark_base_url",
        "zhipu":     "zhipu_ai_api_base",
    }
    field = base_map.get(provider_key)
    if not field:
        return default_base
    raw_base = conf().get(field)
    value = raw_base.strip() if isinstance(raw_base, str) else ""
    if not value:
        return default_base
    if provider_key == "linkai" and not value.rstrip("/").endswith("/v1"):
        return f"{value.rstrip('/')}/v1"
    return value


def _log_provider_once(detail: str):
    global _embedding_logged
    if not _embedding_logged:
        logger.info(f"[EmbeddingFactory] Embedding model in use: {detail}")
        _embedding_logged = True
