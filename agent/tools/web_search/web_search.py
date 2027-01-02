"""Web Search tool. Supports twenty-one backends with a unified response format:
  - deepseek (https://api-docs.deepseek.com/guides/search, official Search API)
  - bocha   (https://open.bochaai.com)
  - zhipu   (https://docs.bigmodel.cn/cn/guide/tools/web-search)
  - qianfan (https://cloud.baidu.com/doc/qianfan/s/2mh4su4uy)
  - cowagent (https://cowagent.ai, reuses the CowAgent model API key)
  - linkai  (https://link-ai.tech, fallback)
  - anysearch (https://anysearch.com)
  - serply  (https://serply.io, Google/Bing SERP API)
  - tavily  (https://tavily.com, AI-optimized search API)
  - outcrawl (https://outcrawl.ai, scrape and search API for AI agents)
  - firecrawl (https://www.firecrawl.dev/?utm_source=cowagent&utm_medium=integration, context API for AI agents)
  - context (https://context.dev, web search with query-relevant Highlights)
  - specstream (https://specstream.ai/docs/search-api, web search and page extraction API)
  - olostep (https://docs.olostep.com, web search, scraping and crawling API for AI agents)
  - searchapi (https://www.searchapi.io, Google SERP API)
  - searxng (https://docs.searxng.org, self-hosted meta search engine)
  - keenable (https://keenable.ai, keyless tier behind an explicit opt-in)
  - serpapi (https://serpapi.com, Google organic search)
  - tinyfish (https://docs.tinyfish.ai/tinysearch, TinyFish Search)
  - seltz (https://docs.seltz.ai/search/search-concepts, web search from its own index)
  - automatio (https://automatio.ai/api-docs, web search API)

Provider selection
  - strategy 'auto' (default): pick the first configured provider in the
    canonical order [deepseek, bocha, qianfan, zhipu, cowagent, linkai, anysearch,
    serply, tavily, outcrawl, firecrawl, context, specstream, olostep, searchapi, searxng, keenable, serpapi, tinyfish, seltz,
    automatio].
    Keenable counts as configured with a key or with the explicit `keenable_anonymous` opt-in (same contract as
    `anysearch_anonymous`). When the caller passes an explicit `provider`
    it overrides the pick; an invalid/unconfigured one silently falls back
    to the auto order.
  - strategy 'fixed': use the configured provider; if its credential is
    missing at call time, silently fall back to auto order (no card hint).
  - tools.web_search.disabled_providers: providers excluded from search even
    though their credential is present (e.g. a model vendor key that should
    only serve chat).

Credentials
  - bocha   : tools.web_search.bocha_api_key  ->  env BOCHA_API_KEY
  - zhipu   : conf.zhipu_ai_api_key            ->  env ZHIPUAI_API_KEY
  - qianfan : conf.qianfan_api_key             ->  env QIANFAN_API_KEY
  - cowagent: conf.cowagent_api_key            ->  env COWAGENT_API_KEY
  - linkai  : conf.linkai_api_key              ->  env LINKAI_API_KEY
  - deepseek: conf.deepseek_api_key           ->  env DEEPSEEK_API_KEY
  - anysearch : tools.web_search.anysearch_api_key  -> env ANYSEARCH_API_KEY
  - serply  : tools.web_search.serply_api_key  ->  env SERPLY_API_KEY
  - tavily  : tools.web_search.tavily_api_key  ->  env TAVILY_API_KEY
  - outcrawl: tools.web_search.outcrawl_api_key  ->  env OUTCRAWL_API_KEY
  - firecrawl: tools.web_search.firecrawl_api_key  ->  env FIRECRAWL_API_KEY
  - context: tools.web_search.context_api_key  ->  env CONTEXT_DEV_API_KEY
  - specstream: tools.web_search.specstream_api_key  ->  env SPECSTREAM_API_KEY
  - olostep : tools.web_search.olostep_api_key  ->  env OLOSTEP_API_KEY
  - searchapi: tools.web_search.searchapi_api_key  ->  env SEARCHAPI_API_KEY
  - searxng : tools.web_search.searxng_url     ->  env SEARXNG_URL
  - keenable: tools.web_search.keenable_api_key -> env KEENABLE_API_KEY (optional,
              only lifts the rate limits of the keyless public endpoint);
              keyless use is opt-in via tools.web_search.keenable_anonymous
  - serpapi : tools.web_search.serpapi_api_key -> env SERPAPI_API_KEY
  - tinyfish: tools.web_search.tinyfish_api_key -> env TINYFISH_API_KEY
  - seltz   : tools.web_search.seltz_api_key   -> env SELTZ_API_KEY
  - automatio: tools.web_search.automatio_api_key -> env AUTOMATIO_API_KEY
"""

import json
import math
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlsplit

import requests

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.utils import serpapi, tinyfish
from agent.tools.web_search.providers import (  # noqa: F401
    KEENABLE_OBJECTIVE_MAX_CHARS, PROVIDERS, anonymous_opt_in, get_provider,
)
from common.log import logger
from config import conf


DEFAULT_TIMEOUT = 30

# Canonical fallback order, kept in agent/tools/web_search/providers.py.
# deepseek (official search, reuses the model key) comes first; the rest are
# empirically ordered by Chinese real-time quality + relevance: bocha (best
# overall), qianfan (best for hot news), zhipu (strong on long-form articles),
# cowagent and linkai (aggregators), anysearch, serply (global Google/Bing SERP,
# last since it isn't benchmarked against the Chinese-market providers above),
# tavily, outcrawl, firecrawl, context, specstream, olostep, searchapi, searxng,
# keenable (global index, keyless tier behind an explicit opt-in), then serpapi,
# tinyfish, seltz and automatio so they never displace an existing auto route.
PROVIDER_ORDER = tuple(p.name for p in PROVIDERS)

PROVIDER_LABELS = {p.name: p.label for p in PROVIDERS}


def _tools_web_search_conf() -> dict:
    """Return the tools.web_search config block (dict-like)."""
    
    tools_cfg = conf().get("tools") or {}
    if not isinstance(tools_cfg, dict):
        return {}
    block = tools_cfg.get("web_search") or {}
    return block if isinstance(block, dict) else {}


def deepseek_tools_url(api_base, name: str) -> str:
    """DeepSeek tool endpoint under the configured deepseek_api_base."""
    base = _conf_str(api_base, "https://api.deepseek.com/v1").rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    return f"{base}/v1/tools/{name}"


def _conf_str(value, default: str = "") -> str:
    """A stripped string config value; non-strings (hand-edited JSON) and blanks give ``default``."""
    return (value.strip() if isinstance(value, str) else "") or default


def _get_api_key(provider: str) -> str:
    """Resolve API key for a provider, with conf -> env fallback."""
    backend = get_provider(provider)
    return backend.api_key(conf()) if backend else ""


def _anysearch_anonymous_enabled() -> bool:
    """Check if AnySearch anonymous mode is enabled via config."""
    return get_provider("anysearch").anonymous_enabled(conf())


def _keenable_anonymous_enabled() -> bool:
    """Check if Keenable anonymous (keyless) mode is enabled via config."""
    return get_provider("keenable").anonymous_enabled(conf())


def _get_searxng_url() -> str:
    """Resolve SearXNG instance URL from config or environment."""
    return get_provider("searxng").url(conf())


def parse_provider_list(raw) -> List[str]:
    """Normalize a provider list config value (list, or comma-separated string)."""
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, list):
        return []
    return [p.strip().lower() for p in raw if isinstance(p, str) and p.strip()]


def disabled_providers() -> List[str]:
    """Providers the user switched off for search while keeping their credential."""
    return parse_provider_list(_tools_web_search_conf().get("disabled_providers"))


def configured_providers() -> List[str]:
    """Configured providers in canonical order. anysearch and keenable qualify
    with a real key OR an explicit anonymous opt-in; nothing goes keyless
    unless the user turned it on. searxng
    qualifies when an instance URL is configured. Providers listed in
    tools.web_search.disabled_providers are skipped."""
    disabled = set(disabled_providers())
    config = conf()
    result = []
    for p in PROVIDERS:
        if p.name in disabled:
            continue
        if _get_api_key(p.name) or p.anonymous_enabled(config) or p.url(config):
            result.append(p.name)
    return result

def _configured_strategy() -> str:
    return _conf_str(_tools_web_search_conf().get("strategy"), "auto").lower()


def _configured_provider() -> str:
    return _conf_str(_tools_web_search_conf().get("provider"), "").lower()


class WebSearch(BaseTool):
    """Tool for searching the web across multiple providers."""

    name: str = "web_search"
    abandon_on_cancel: bool = True
    external_content: bool = True
    description: str = "Search the web for real-time information. Returns titles, URLs, and snippets."

    params: dict = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Search query string"
            },
            "count": {
                "type": "integer",
                "description": "Number of results to return (1-50, default: 10)"
            },
            "freshness": {
                "type": "string",
                "description": (
                    "Time range filter. Options: "
                    "'noLimit' (default), 'oneDay', 'oneWeek', 'oneMonth', 'oneYear', "
                    "or date range like '2025-01-01..2025-02-01'. "
                    "Honored by bocha/zhipu/qianfan/linkai/deepseek/keenable; ignored by anysearch. "
                    "DeepSeek has no native freshness parameter, so it is translated into the "
                    "documented after:/before: query operators."
                )
            },
            "summary": {
                "type": "boolean",
                "description": "Whether to include text summary for each result (default: false). "
                               "Bocha/linkai/deepseek/keenable only; ignored by anysearch."
            }
        },
        "required": ["query"]
    }

    def __init__(self, config: dict = None):
        self.config = config or {}

    @staticmethod
    def is_available() -> bool:
        """Tool is offered to the agent when at least one provider has a key
        or an explicit anonymous opt-in (anysearch_anonymous / keenable_anonymous)."""
        return bool(configured_providers())

    def get_json_schema(self) -> dict:
        """Augment the static schema with a `provider` field — only when the
        user has ≥2 providers configured AND strategy is 'auto'. Otherwise
        the backend picks silently and exposing the field would only waste
        the agent's tokens."""
        schema = {
            "name": self.name,
            "description": self.description,
            "parameters": json.loads(json.dumps(self.params)),  # deep copy
        }
        available = configured_providers()
        bound = self._bound_provider(available)
        if bound is not None and bound.params:
            schema["parameters"]["properties"].update(json.loads(json.dumps(bound.params)))
        if _configured_strategy() != "auto":
            return schema
        if len(available) < 2:
            return schema

        schema["parameters"]["properties"]["provider"] = {
            "type": "string",
            "enum": available,
            "description": "Optional. Specifies the search backend. You may switch between providers when the user wants results from a particular source or from multiple sources.",
        }
        return schema

    @staticmethod
    def _bound_provider(available: List[str]):
        """The backend every call goes to: the pinned one under the fixed
        strategy, or the only one configured. None while calls may switch."""
        if _configured_strategy() == "fixed" and _configured_provider() in available:
            return get_provider(_configured_provider())
        if len(available) == 1:
            return get_provider(available[0])
        return None

    # ------------------------------------------------------------------
    # Provider resolution
    # ------------------------------------------------------------------

    def _resolve_provider(self, requested: Optional[str]) -> Optional[str]:
        """Pick a provider for this call.

        Priority: caller-supplied (if configured) > fixed strategy (if
        configured) > first configured in PROVIDER_ORDER. Silent fallback
        when the desired one has no key.

        anysearch/keenable only count as configured when they have a key or
        their explicit anonymous opt-in, so neither is guaranteed to be here.
        """
        available = configured_providers()
        if not available:
            return None

        if requested:
            req = requested.strip().lower()
            if req in available:
                return req
            logger.warning(f"[WebSearch] requested provider '{requested}' unavailable, falling back")

        if _configured_strategy() == "fixed":
            pinned = _configured_provider()
            if pinned in available:
                return pinned
            if pinned:
                logger.warning(f"[WebSearch] pinned provider '{pinned}' unavailable, falling back to auto")

        # available is already in canonical priority order, so its first entry
        # is the highest-priority configured provider.
        return available[0]

    @staticmethod
    def _resolution_reason(requested: Optional[str], chosen: str) -> str:
        """Human-readable explanation for why `chosen` won the resolver."""
        if requested and requested.strip().lower() == chosen:
            return "caller-requested"
        strategy = _configured_strategy()
        if strategy == "fixed" and _configured_provider() == chosen:
            return "fixed-strategy"
        return "auto-fallback"

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        query = (args.get("query") or "").strip()
        if not query:
            return ToolResult.fail("Error: 'query' parameter is required")

        count = args.get("count", 10)
        freshness = args.get("freshness")
        if freshness is None:
            # Models send an explicit null for an optional argument too.
            freshness = "noLimit"
        summary = args.get("summary", False)
        if not isinstance(count, int) or count < 1 or count > 50:
            count = 10

        requested = args.get("provider")
        provider = self._resolve_provider(requested)
        # Reachable on a fresh install where nothing is configured and no
        # anonymous tier was opted into; guards the dispatch below.
        if not provider:
            return ToolResult.fail(
                "Error: No search provider configured. "
                "Configure one of BOCHA_API_KEY / zhipu_ai_api_key / qianfan_api_key / linkai_api_key / "
                "deepseek_api_key / anysearch_api_key / SERPLY_API_KEY / TAVILY_API_KEY / OUTCRAWL_API_KEY / FIRECRAWL_API_KEY / CONTEXT_DEV_API_KEY / SPECSTREAM_API_KEY / OLOSTEP_API_KEY / SEARCHAPI_API_KEY / SEARXNG_URL / SERPAPI_API_KEY / TINYFISH_API_KEY / SELTZ_API_KEY / AUTOMATIO_API_KEY."
            )

        # Always log the routing decision so multi-provider deployments can
        # tell at a glance which backend served any given query.
        available = configured_providers()
        reason = self._resolution_reason(requested, provider)
        q_preview = query if len(query) <= 60 else (query[:57] + "...")
        logger.info(
            f"[WebSearch] provider={provider} reason={reason} "
            f"available={list(available)} query={q_preview!r} count={count} freshness={freshness}"
        )

        try:
            backend = get_provider(provider)
            if backend is not None:
                return backend.search(self, query, count, freshness, summary, args)
            return ToolResult.fail(f"Error: Unknown provider '{provider}'")
        except requests.Timeout:
            return ToolResult.fail(f"Error: Search request timed out after {DEFAULT_TIMEOUT}s")
        except requests.ConnectionError:
            return ToolResult.fail("Error: Failed to connect to search API")
        except Exception as e:
            logger.error(f"[WebSearch] Unexpected error ({provider}): {e}", exc_info=True)
            return ToolResult.fail(f"Error: Search failed - {str(e)}")

    # ------------------------------------------------------------------
    # Bocha
    # ------------------------------------------------------------------

    def _search_bocha(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        api_key = _get_api_key("bocha")
        url = "https://api.bochaai.com/v1/web-search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {"query": query, "count": count, "freshness": freshness, "summary": bool(summary)}

        logger.debug(f"[WebSearch] bocha: query='{query}', count={count}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid bocha API key.")
        if resp.status_code == 403:
            return ToolResult.fail("Error: bocha API — insufficient balance. Top up at https://open.bochaai.com")
        if resp.status_code == 429:
            return ToolResult.fail("Error: bocha API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: bocha API returned HTTP {resp.status_code}")

        data = resp.json()
        api_code = data.get("code")
        if api_code is not None and api_code != 200:
            msg = data.get("msg") or "Unknown error"
            return ToolResult.fail(f"Error: bocha API error (code={api_code}): {msg}")

        # No-result queries come back with "webPages": null, not a missing key.
        pages = ((data.get("data") or {}).get("webPages") or {}).get("value", []) or []
        results = []
        for p in pages:
            item = {
                "title": p.get("name", ""),
                "url": p.get("url", ""),
                "snippet": p.get("snippet", ""),
                "siteName": p.get("siteName", ""),
                "datePublished": p.get("datePublished") or p.get("dateLastCrawled", ""),
            }
            if p.get("summary"):
                item["summary"] = p["summary"]
            results.append(item)
        total = ((data.get("data") or {}).get("webPages") or {}).get("totalEstimatedMatches", len(results))
        return ToolResult.success({
            "query": query, "backend": "bocha",
            "total": total, "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Zhipu
    # ------------------------------------------------------------------

    def _search_zhipu(self, query: str, count: int, freshness: str) -> ToolResult:
        api_key = _get_api_key("zhipu")
        api_base = (conf().get("zhipu_ai_api_base") or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
        url = f"{api_base}/web_search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        # Zhipu Web Search expects `search_query` <= 70 chars; truncate
        # gracefully so a long agent-supplied query doesn't get rejected.
        trimmed_query = (query or "")[:70]
        engine = _conf_str(_tools_web_search_conf().get("zhipu_search_engine"), "search_pro").lower()
        if engine not in ("search_std", "search_pro", "search_pro_sogou", "search_pro_quark"):
            engine = "search_pro"

        payload: Dict[str, Any] = {
            "search_engine": engine,
            "search_query": trimmed_query,
            "search_intent": False,
            "count": max(1, min(int(count or 10), 50)),
            "search_recency_filter": freshness if freshness in (
                "oneDay", "oneWeek", "oneMonth", "oneYear", "noLimit"
            ) else "noLimit",
        }
        content_size = _conf_str(_tools_web_search_conf().get("zhipu_content_size"), "").lower()
        if content_size in ("medium", "high"):
            payload["content_size"] = content_size

        logger.debug(f"[WebSearch] zhipu: query='{trimmed_query}', count={payload['count']}, engine={engine}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Zhipu API key.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Zhipu API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        # Business-level errors (1701/1702/1703 etc.) come back as
        # {"error": {"code","message"}} even on HTTP 200.
        if isinstance(data, dict) and data.get("error"):
            err = data["error"] or {}
            return ToolResult.fail(f"Error: Zhipu returned {err.get('code')}: {err.get('message','')}")

        items = data.get("search_result") or (data.get("data") or {}).get("search_result") or []
        results = []
        for it in items:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("link") or it.get("url", ""),
                "snippet": it.get("content") or it.get("snippet", ""),
                "siteName": it.get("media") or it.get("siteName", ""),
                "datePublished": it.get("publish_date") or it.get("datePublished", ""),
            })
        return ToolResult.success({
            "query": query, "backend": "zhipu",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Qianfan (Baidu)
    # ------------------------------------------------------------------

    def _search_qianfan(self, query: str, count: int, freshness: str) -> ToolResult:
        api_key = _get_api_key("qianfan")
        api_base = (conf().get("qianfan_api_base") or "https://qianfan.baidubce.com/v2").rstrip("/")
        url = f"{api_base}/ai_search/web_search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "X-Appbuilder-From": "cow",
        }

        count = max(1, min(int(count or 10), 50))
        payload: Dict[str, Any] = {
            "messages": [{"role": "user", "content": query}],
            "search_source": "baidu_search_v2",
            "resource_type_filter": [{"type": "web", "top_k": count}],
        }

        # Baidu AI Search expects freshness as a date-range filter, not a
        # named recency token. Translate our shared vocabulary into the
        # underlying page_time range expected by the API.
        search_filter = self._qianfan_build_freshness_filter(freshness)
        if search_filter:
            payload["search_filter"] = search_filter

        logger.debug(f"[WebSearch] qianfan: query='{query}', count={count}, freshness={freshness!r}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Qianfan API key.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Qianfan API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        # Even on HTTP 200 Baidu surfaces business errors as {"code","message"}.
        if isinstance(data, dict) and data.get("code"):
            return ToolResult.fail(f"Error: Qianfan returned {data.get('code')}: {data.get('message','')}")

        refs = data.get("references") or []
        results = []
        for d in refs:
            results.append({
                "title": d.get("title", ""),
                "url": d.get("url", ""),
                "snippet": (d.get("content") or "")[:200],
                "siteName": d.get("web_anchor") or d.get("website") or "",
                "datePublished": d.get("date", ""),
            })
        return ToolResult.success({
            "query": query, "backend": "qianfan",
            "total": len(results), "count": len(results), "results": results,
        })

    @staticmethod
    def _qianfan_build_freshness_filter(freshness: str) -> Optional[Dict[str, Any]]:
        if not isinstance(freshness, str) or not freshness or freshness == "noLimit":
            return None
        from datetime import datetime, timedelta
        delta_days = {"oneDay": 1, "oneWeek": 7, "oneMonth": 30, "oneYear": 365}.get(freshness)
        if not delta_days:
            # Date range form: "2025-01-01..2025-02-01", both ends inclusive.
            start, sep, end = freshness.partition("..")
            try:
                after = datetime.strptime(start.strip(), "%Y-%m-%d").date()
                before = datetime.strptime(end.strip(), "%Y-%m-%d").date()
            except ValueError:
                return None
            if not sep or after > before:
                return None
            return {"range": {"page_time": {"gte": after.isoformat(), "lte": before.isoformat()}}}
        now = datetime.now()
        end_date = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        start_date = (now - timedelta(days=delta_days)).strftime("%Y-%m-%d")
        return {"range": {"page_time": {"gte": start_date, "lt": end_date}}}

    # ------------------------------------------------------------------
    # LinkAI (plugin)
    # ------------------------------------------------------------------

    def _search_linkai(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        api_key = _get_api_key("linkai")
        api_base = (conf().get("linkai_api_base") or "https://api.link-ai.tech").rstrip("/")
        url = f"{api_base}/v1/plugin/execute"

        from common.utils import get_cloud_headers
        headers = get_cloud_headers(api_key)

        payload = {"code": "web-search",
                   "args": {"query": query, "count": count, "freshness": freshness,
                            "summary": bool(summary)}}
        logger.debug(f"[WebSearch] linkai: query='{query}', count={count}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid LinkAI API key.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: LinkAI API returned HTTP {resp.status_code}")

        data = resp.json()
        if not data.get("success"):
            msg = data.get("message") or "Unknown error"
            return ToolResult.fail(f"Error: LinkAI search failed: {msg}")

        raw = data.get("data", "")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                return ToolResult.success({
                    "query": query, "backend": "linkai",
                    "total": 1, "count": 1, "results": [{"content": raw}],
                })

        if isinstance(raw, dict) and "webPages" in raw:
            # Same shape bocha documents: a no-result query comes back with
            # `"webPages": null` or an empty `value`, not with a missing key.
            # Reporting that as one hit made the model answer "found 1 result"
            # with nothing to cite, so an empty page has to stay empty.
            web_pages = raw.get("webPages") or {}
            pages = web_pages.get("value", []) or []
            results = []
            for p in pages:
                item = {
                    "title": p.get("name", ""),
                    "url": p.get("url", ""),
                    "snippet": p.get("snippet", ""),
                    "siteName": p.get("siteName", ""),
                    "datePublished": p.get("datePublished") or p.get("dateLastCrawled", ""),
                }
                if p.get("summary"):
                    item["summary"] = p["summary"]
                results.append(item)
            total = web_pages.get("totalEstimatedMatches", len(results))
            return ToolResult.success({
                "query": query, "backend": "linkai",
                "total": total, "count": len(results), "results": results,
            })

        return ToolResult.success({
            "query": query, "backend": "linkai",
            "total": 1, "count": 1, "results": [{"content": str(raw)}],
        })

    # ------------------------------------------------------------------
    # CowAgent (POST {api_base}/search)
    # ------------------------------------------------------------------

    def _search_cowagent(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        from models.cowagent_provider import resolve_cowagent_credentials
        api_key, api_base = resolve_cowagent_credentials()
        payload = {
            "query": query,
            "count": max(1, min(int(count or 10), 50)),
            "freshness": freshness or "noLimit",
            "summary": bool(summary),
        }
        logger.debug(f"[WebSearch] cowagent: query='{query}', count={payload['count']}")
        resp = requests.post(
            f"{api_base}/search",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
            timeout=DEFAULT_TIMEOUT,
        )
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if resp.status_code != 200:
            err = data.get("error") if isinstance(data, dict) else None
            msg = err.get("message") if isinstance(err, dict) else ""
            if resp.status_code == 401:
                return ToolResult.fail(f"Error: Invalid CowAgent API key. {msg}".rstrip())
            return ToolResult.fail(f"Error: CowAgent API returned HTTP {resp.status_code}. {msg}".rstrip())

        results = []
        for p in (data.get("results") or []) if isinstance(data, dict) else []:
            item = {
                "title": p.get("title", ""),
                "url": p.get("url", ""),
                "snippet": p.get("snippet", ""),
                "siteName": p.get("site_name", ""),
                "datePublished": p.get("published_at", ""),
            }
            if p.get("summary"):
                item["summary"] = p["summary"]
            results.append(item)
        return ToolResult.success({
            "query": query, "backend": "cowagent",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # DeepSeek (official Search API)
    # ------------------------------------------------------------------

    @staticmethod
    def _deepseek_build_query(query: str, freshness: str) -> str:
        """Translate the shared freshness vocabulary into DeepSeek's query
        operators. The Search API has no freshness parameter; the docs define
        after:/before: operators (YYYY or YYYY-MM-DD), so the time filter is
        appended to the query instead of being dropped silently."""
        if not freshness or freshness == "noLimit":
            return query
        delta_days = {"oneDay": 1, "oneWeek": 7, "oneMonth": 30, "oneYear": 365}.get(freshness)
        if delta_days:
            from datetime import datetime, timedelta
            after = (datetime.now() - timedelta(days=delta_days)).strftime("%Y-%m-%d")
            return f"{query} after:{after}"
        start, sep, end = freshness.partition("..")
        if sep and start.strip() and end.strip():
            return f"{query} after:{start.strip()} before:{end.strip()}"
        return query

    def _search_deepseek(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        api_key = _get_api_key("deepseek")
        url = deepseek_tools_url(conf().get("deepseek_api_base"), "search")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload: Dict[str, Any] = {
            "query": self._deepseek_build_query(query, freshness),
            "count": max(1, min(int(count or 10), 50)),
        }

        logger.debug(f"[WebSearch] deepseek: query='{payload['query']}', count={payload['count']}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid DeepSeek API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: DeepSeek API — insufficient balance. Top up at https://platform.deepseek.com")
        if resp.status_code == 429:
            return ToolResult.fail("Error: DeepSeek Search API rate limit reached (100 QPS per account, shared with image search).")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: DeepSeek Search API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        # Business-level errors use the OpenAI-compatible {"error": {...}}
        # envelope, with param always null.
        if isinstance(data, dict) and data.get("error"):
            err = data["error"] or {}
            return ToolResult.fail(f"Error: DeepSeek Search returned {err.get('code')}: {err.get('message', '')}")

        items = data.get("results") or []
        results = []
        for it in items:
            item = {
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                "snippet": it.get("snippet", ""),
                "siteName": it.get("site_name") or "",
                "datePublished": it.get("date") or "",
                # DeepSeek-specific signals, kept for callers that want them.
                "authority": it.get("authority"),
                "rerank_score": it.get("rerank_score"),
            }
            # The API always returns a long summary; only surface it when the
            # caller asked for summaries, matching the shared `summary` flag.
            if summary and it.get("summary"):
                item["summary"] = it["summary"]
            results.append(item)
        return ToolResult.success({
            "query": query, "backend": "deepseek",
            "total": len(results), "count": len(results), "results": results,
        })

    def _search_anysearch(self, query: str, count: int, freshness: str = "noLimit", summary: bool = False) -> ToolResult:
        if freshness and freshness != "noLimit":
            logger.warning(f"[WebSearch] anysearch does not support freshness ({freshness!r}); ignoring")
        if summary:
            logger.warning("[WebSearch] anysearch does not support summary; ignoring")
        api_key = _get_api_key("anysearch")
        url = "https://api.anysearch.com/v1/search"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        # AnySearch also serves anonymous traffic with a daily free quota, so
        # the Authorization header is only sent when a key is configured.
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        # AnySearch accepts 1-10 results; the shared tool schema allows 1-10.
        max_results = max(1, min(int(count or 10), 10))
        payload = {"query": query, "max_results": max_results, "format": "json"}
        zone = _conf_str(_tools_web_search_conf().get("anysearch_zone"), "").lower()
        if zone in ("cn", "intl"):
            payload["zone"] = zone
        # Forward any configured language; the API validates it. Whitelisting
        # only zh-CN/en silently dropped every other language the user set.
        language = _conf_str(_tools_web_search_conf().get("anysearch_language"), "")
        if language:
            payload["language"] = language
        logger.debug(f"[WebSearch] anysearch: query='{query}', max_results={max_results}, has_key={bool(api_key)}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        # request_id is echoed in a response header and/or the JSON body.
        # Capture it up front so every branch - including the error returns
        # below - can surface it for support and log correlation. Only a
        # non-empty string counts; an object/list/number id is ignored.
        def _clean_request_id(value: Any) -> Optional[str]:
            return value.strip() if isinstance(value, str) and value.strip() else None

        request_id = _clean_request_id(resp.headers.get("X-Request-ID"))
        if not request_id:
            try:
                peek = resp.json()
                request_id = _clean_request_id(peek.get("request_id")) if isinstance(peek, dict) else None
            except ValueError:
                request_id = None

        def _fail(message: str) -> ToolResult:
            """Fail, attaching request_id when the API provided one."""
            if request_id:
                return ToolResult.fail(
                    f"{message} (request_id: {request_id})",
                    ext_data={"request_id": request_id},
                )
            return ToolResult.fail(message)

        if resp.status_code == 401:
            if api_key:
                return _fail("Error: Invalid AnySearch API key.")
            return _fail(
                "Error: AnySearch authentication failed. Try configuring an API key at https://anysearch.com")
        if resp.status_code == 402:
            if api_key:
                return _fail("Error: AnySearch quota exhausted. Check usage at https://anysearch.com")
            return _fail(
                "Error: AnySearch anonymous quota exhausted. Configure an API key at https://anysearch.com for higher limits.")
        if resp.status_code == 429:
            return _fail("Error: AnySearch API rate limit reached.")
        if resp.status_code != 200:
            return _fail(f"Error: AnySearch API returned HTTP {resp.status_code}")

        # A 200 does not guarantee a well-formed body; validate the documented
        # envelope instead of degrading a malformed reply to empty results.
        try:
            data = resp.json()
        except ValueError:
            return _fail("Error: AnySearch API returned a non-JSON response.")
        if not isinstance(data, dict):
            return _fail("Error: AnySearch API returned a malformed response (expected a JSON object).")
        request_id = request_id or _clean_request_id(data.get("request_id"))

        # Success is business code 0. A missing or non-integer code is
        # malformed; reject bool explicitly since it is an int subclass, so
        # code=false does not slip through as 0.
        api_code = data.get("code")
        if isinstance(api_code, bool) or not isinstance(api_code, int):
            return _fail("Error: AnySearch API returned a malformed response (missing or invalid 'code').")
        if api_code != 0:
            msg = data.get("message") or "Unknown error"
            return _fail(f"Error: AnySearch API error (code={api_code}): {msg}")

        # data must be an object carrying a results list; data:null or a wrong
        # type is malformed rather than an empty result set.
        body = data.get("data")
        if not isinstance(body, dict):
            return _fail("Error: AnySearch API returned a malformed response (missing 'data').")
        raw_results = body.get("results")
        if not isinstance(raw_results, list):
            return _fail("Error: AnySearch API returned a malformed response ('data.results' is not a list).")

        # Normalize each entry defensively: an item is usable only if it has
        # a non-empty string url (the minimum identity of a search hit). Text
        # fields present but not strings are treated as absent rather than
        # trusted, so url:[], title:{} or a numeric/object content can neither
        # leak a wrong type nor crash the snippet slice.
        def _normalize_item(item: Dict[str, Any]) -> Optional[Dict[str, str]]:
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                return None
            title = item.get("title")
            snippet = item.get("snippet")
            if not (isinstance(snippet, str) and snippet):
                content = item.get("content")
                snippet = content[:200] if isinstance(content, str) else ""
            return {
                "title": title if isinstance(title, str) else "",
                "url": url,
                "snippet": snippet,
            }

        normalized_all = []
        for it in raw_results:
            if not isinstance(it, dict):
                continue
            normalized = _normalize_item(it)
            if normalized is not None:
                normalized_all.append(normalized)

        # A non-empty results list that yields nothing usable is malformed, not
        # an empty result set; surface it instead of a misleading 0-hit success.
        if raw_results and not normalized_all:
            return _fail("Error: AnySearch API returned a malformed response (no usable results).")
        # Partial drops are tolerated so a few bad rows never sink a good
        # search, but the loss is reported instead of vanishing silently.
        invalid_dropped = len(raw_results) - len(normalized_all)

        # The API is documented to honour max_results, but never trust upstream
        # to stay within it: trim the usable hits down to what was requested so
        # `count` keeps meaning "rows in this response".
        results = normalized_all[:max_results]
        truncated_count = len(normalized_all) - len(results)

        # metadata is optional and best-effort: a wrong-typed block (string,
        # list, ...) must not fail an otherwise valid search, so treat anything
        # that is not an object as absent.
        meta = body.get("metadata")
        if not isinstance(meta, dict):
            meta = {}

        # total_results feeds a count shown to the user; ignore negatives and
        # non-integers (bool included) and fall back to the number of hits.
        total = meta.get("total_results")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            total = len(results)

        result = {
            "query": query,
            "backend": "anysearch",
            "total": total,
            "count": len(results),
            "results": results,
        }
        if invalid_dropped:
            result["dropped_count"] = invalid_dropped
        if truncated_count:
            result["truncated_count"] = truncated_count

        if request_id:
            result["request_id"] = request_id
        # Only surface a finite, non-negative numeric latency; drop bool, NaN,
        # Infinity and bad types.
        search_time_ms = meta.get("search_time_ms")
        if (isinstance(search_time_ms, (int, float))
                and not isinstance(search_time_ms, bool)
                and math.isfinite(search_time_ms)
                and search_time_ms >= 0):
            result["search_time_ms"] = search_time_ms

        return ToolResult.success(result)

    # ------------------------------------------------------------------
    # Serply
    # ------------------------------------------------------------------

    def _search_serply(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("serply")
        path = urlencode({"q": query, "num": max(1, min(int(count or 10), 50))})
        headers = {
            "X-Api-Key": api_key,
            "Accept": "application/json",
            # Serply sits behind Cloudflare, which rejects the default
            # requests User-Agent, so send an explicit one.
            "User-Agent": "CowAgent",
        }

        logger.debug(f"[WebSearch] serply: query='{query}', count={count}")
        resp = requests.get(f"https://api.serply.io/v1/search/{path}", headers=headers, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Serply API key.")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Serply API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Serply API returned HTTP {resp.status_code}")

        data = resp.json()
        items = data.get("results") or []
        results = []
        for it in items:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("link", ""),
                "snippet": it.get("description", ""),
            })
        return ToolResult.success({
            "query": query, "backend": "serply",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Keenable
    # ------------------------------------------------------------------

    def _search_keenable(self, query: str, count: int, freshness: str, summary: bool,
                         objective: Any = None) -> ToolResult:
        api_key = _get_api_key("keenable")
        # Keenable serves anonymous traffic on a public endpoint that wants an
        # app title instead of a key (rate limited per IP: 10 requests/s,
        # 1000/hour). Reaching this branch without a key means the user set
        # keenable_anonymous. A key switches to the authenticated endpoint,
        # which only lifts those limits.
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Keenable-Title": "cowagent",
        }
        if api_key:
            url = "https://api.keenable.ai/v1/search"
            headers["X-API-Key"] = api_key
        else:
            url = "https://api.keenable.ai/v1/search/public"

        payload: Dict[str, Any] = {
            "query": query,
            "max_results": max(1, min(int(count or 10), 50)),
            # A hint, not a hard cap: the API rounds up to a word boundary.
            "snippet_max_length": 1000 if summary else 300,
        }
        payload.update(self._keenable_build_freshness_filter(freshness))
        # Optional hint written by the model; sent only when non-blank and
        # never logged.
        objective = objective.strip()[:KEENABLE_OBJECTIVE_MAX_CHARS].strip() if isinstance(objective, str) else ""
        if objective:
            payload["objective"] = objective

        logger.debug(
            f"[WebSearch] keenable: query='{query}', max_results={payload['max_results']}, keyed={bool(api_key)}"
        )
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Keenable API key.")
        if resp.status_code == 429:
            hint = "" if api_key else " Set keenable_api_key / KEENABLE_API_KEY to lift the keyless limit."
            return ToolResult.fail(f"Error: Keenable API rate limit reached.{hint}")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Keenable API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        results = []
        for it in data.get("results") or []:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                # `snippet` carries the page text; `description` is usually empty.
                "snippet": it.get("snippet") or it.get("description") or "",
                "datePublished": it.get("published_at") or "",
            })
        return ToolResult.success({
            "query": query, "backend": "keenable",
            "total": len(results), "count": len(results), "results": results,
        })

    @staticmethod
    def _keenable_build_freshness_filter(freshness: str) -> Dict[str, str]:
        """Translate the shared freshness vocabulary into Keenable's
        `published_after` / `published_before` (YYYY-MM-DD) request fields.
        Accepts the named tokens and the `2025-01-01..2025-02-01` range form."""
        if not freshness or freshness == "noLimit":
            return {}
        delta_days = {"oneDay": 1, "oneWeek": 7, "oneMonth": 30, "oneYear": 365}.get(freshness)
        if delta_days:
            from datetime import datetime, timedelta
            return {"published_after": (datetime.now() - timedelta(days=delta_days)).strftime("%Y-%m-%d")}
        start, sep, end = freshness.partition("..")
        if sep and start.strip() and end.strip():
            return {"published_after": start.strip(), "published_before": end.strip()}
        return {}

    # ------------------------------------------------------------------
    # Tavily
    # ------------------------------------------------------------------

    def _search_tavily(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("tavily")
        url = "https://api.tavily.com/search"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        max_results = max(1, min(int(count or 10), 20))
        search_depth = _conf_str(_tools_web_search_conf().get("tavily_search_depth"), "basic").lower()
        if search_depth not in ("basic", "advanced"):
            search_depth = "basic"

        payload: Dict[str, Any] = {
            "api_key": api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": search_depth,
            "include_answer": False,
        }

        logger.debug(f"[WebSearch] tavily: query='{query}', max_results={max_results}, depth={search_depth}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Tavily API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: Tavily API quota exhausted. Check usage at https://tavily.com")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Tavily API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Tavily API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        items = data.get("results") or []
        results = []
        for it in items:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                "snippet": it.get("content") or it.get("snippet", ""),
                "siteName": it.get("source") or "",
                "score": it.get("score"),
            })
        return ToolResult.success({
            "query": query, "backend": "tavily",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Outcrawl
    # ------------------------------------------------------------------

    def _search_outcrawl(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("outcrawl")
        url = "https://api.outcrawl.ai/v1/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        limit = max(1, min(int(count or 10), 20))
        payload: Dict[str, Any] = {"query": query, "limit": limit}

        logger.debug(f"[WebSearch] outcrawl: query='{query}', limit={limit}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Outcrawl API key.")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Outcrawl API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Outcrawl API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        results = []
        for it in data.get("hits") or []:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                "snippet": it.get("snippet", ""),
            })
        return ToolResult.success({
            "query": query, "backend": "outcrawl",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Firecrawl
    # ------------------------------------------------------------------

    def _search_firecrawl(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("firecrawl")
        url = "https://api.firecrawl.dev/v2/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        limit = max(1, min(int(count or 10), 20))
        payload: Dict[str, Any] = {"query": query, "limit": limit, "origin": "cowagent"}

        logger.debug(f"[WebSearch] firecrawl: query='{query}', limit={limit}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Firecrawl API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: Firecrawl API credits exhausted.")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Firecrawl API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Firecrawl API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        if data.get("success") is False:
            return ToolResult.fail(f"Error: Firecrawl API error: {data.get('error') or 'unknown error'}")
        results = []
        for it in (data.get("data") or {}).get("web") or []:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                "snippet": it.get("description", ""),
            })
        return ToolResult.success({
            "query": query, "backend": "firecrawl",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Context.dev
    # ------------------------------------------------------------------

    # Shared freshness windows mapped to Context.dev's `freshness` values. Any other
    # input (noLimit, custom date ranges, non-strings) sends no time filter.
    _CONTEXT_FRESHNESS = {
        "oneDay": "last_24_hours", "oneWeek": "last_week",
        "oneMonth": "last_month", "oneYear": "last_year",
    }

    def _search_context(self, query: str, count: int, freshness: str = "noLimit") -> ToolResult:
        if len(query) > 500:
            return ToolResult.fail("Error: Context.dev search queries must be at most 500 characters.")
        body = {
            "query": query, "numResults": count,
            "highlightsOptions": {"enabled": True, "maxCharacters": 1000},
            "timeoutOpts": {"milliseconds": 25000, "behavior": "fail"},
        }
        window = self._CONTEXT_FRESHNESS.get(freshness) if isinstance(freshness, str) else None
        if window:
            body["freshness"] = window
        try:
            resp = requests.post(
                "https://api.context.dev/v1/web/search",
                headers={"Authorization": f"Bearer {_get_api_key('context')}", "Content-Type": "application/json"},
                json=body,
                timeout=DEFAULT_TIMEOUT, allow_redirects=False,
            )
            if resp.status_code != 200:
                reason = {
                    401: "Invalid Context.dev API key.",
                    402: "Context.dev API credits exhausted.",
                    403: "Context.dev API access denied.",
                    429: "Context.dev API rate limit reached.",
                }.get(resp.status_code, f"Context.dev API returned HTTP {resp.status_code}.")
                return ToolResult.fail(f"Error: {reason}")
            data = resp.json()
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                return ToolResult.fail("Error: Context.dev returned an invalid search response.")
            if data.get("partial", False) is not False:
                return ToolResult.fail("Error: Context.dev returned incomplete search results. Try again.")
            results = []
            for item in data["results"][:count]:
                if not isinstance(item, dict) or not isinstance(item.get("title"), str) or not isinstance(item.get("url"), str):
                    return ToolResult.fail("Error: Context.dev returned an invalid search result.")
                title, url = item["title"].strip(), item["url"].strip()
                parsed_url = urlsplit(url)
                if not title or parsed_url.scheme not in ("http", "https") or not parsed_url.hostname or parsed_url.username or parsed_url.password:
                    return ToolResult.fail("Error: Context.dev returned an invalid source URL or title.")
                highlights = item.get("highlights")
                snippet = ""
                if highlights is not None:
                    if not isinstance(highlights, dict) or highlights.get("code") not in (
                        "SUCCESS", "NOT_REQUESTED", "TIMEOUT", "CONTENT_TOO_LARGE", "WEBSITE_ACCESS_ERROR", "WEBSITE_BLOCKED", "ERROR",
                    ):
                        return ToolResult.fail("Error: Context.dev returned invalid Highlights.")
                    if highlights["code"] == "SUCCESS":
                        passages = highlights.get("highlights")
                        if not isinstance(passages, list) or any(not isinstance(passage, str) for passage in passages):
                            return ToolResult.fail("Error: Context.dev returned invalid Highlights.")
                        snippet = "\n".join(passage.strip() for passage in passages).strip()
                if not snippet:
                    description = item.get("description")
                    if description is not None and not isinstance(description, str):
                        return ToolResult.fail("Error: Context.dev returned an invalid search description.")
                    snippet = "[Highlights unavailable; search description only.] " + (description or "")
                results.append({"title": title, "url": url, "snippet": snippet})
            return ToolResult.success({
                "query": query, "backend": "context",
                "total": len(results), "count": len(results), "results": results,
            })
        except requests.Timeout:
            return ToolResult.fail(f"Error: Context.dev search timed out after {DEFAULT_TIMEOUT}s.")
        except Exception:
            # Transport and validation exceptions can contain credentials or upstream payloads.
            return ToolResult.fail("Error: Context.dev search failed. Check your API key and provider availability.")

    # ------------------------------------------------------------------
    # SpecStream
    # ------------------------------------------------------------------

    def _search_specstream(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("specstream")
        url = "https://api.specstream.ai/v1/web-search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        # The API has no result-count parameter, so the list is trimmed here.
        limit = max(1, min(int(count or 10), 20))

        logger.debug(f"[WebSearch] specstream: query='{query}', limit={limit}")
        resp = requests.get(url, headers=headers, params={"q": query}, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid SpecStream API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: SpecStream balance is empty. Add funds at https://specstream.ai")
        if resp.status_code == 503:
            retry_after = (resp.headers or {}).get("Retry-After")
            suffix = f" Retry after {retry_after} seconds." if retry_after else ""
            return ToolResult.fail(f"Error: SpecStream API is temporarily unavailable.{suffix}")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: SpecStream API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = (resp.json() or {}).get("data") or {}
        results = []
        for it in (data.get("sources") or [])[:limit]:
            results.append({
                "title": it.get("title") or "",
                "url": it.get("url") or "",
                "snippet": it.get("snippet") or "",
                "siteName": it.get("site") or "",
                "datePublished": it.get("published") or "",
            })
        return ToolResult.success({
            "query": query, "backend": "specstream",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Olostep
    # ------------------------------------------------------------------

    def _search_olostep(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("olostep")
        url = "https://api.olostep.com/v1/searches"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # The API accepts a limit of 1 to 25 and answers HTTP 400 above that.
        limit = max(1, min(int(count or 10), 25))
        payload: Dict[str, Any] = {"query": query, "limit": limit}

        logger.debug(f"[WebSearch] olostep: query='{query}', limit={limit}")
        resp = requests.post(url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Olostep API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: Olostep API key is invalid or out of credits. Check https://www.olostep.com/dashboard")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Olostep API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Olostep API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = (resp.json() or {}).get("result") or {}
        results = []
        for it in data.get("links") or []:
            results.append({
                "title": it.get("title") or "",
                "url": it.get("url") or "",
                "snippet": it.get("description") or "",
            })
        return ToolResult.success({
            "query": query, "backend": "olostep",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # SearchApi
    # ------------------------------------------------------------------

    def _search_searchapi(self, query: str, count: int) -> ToolResult:
        api_key = _get_api_key("searchapi")
        url = "https://www.searchapi.io/api/v1/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        # Google no longer honors a per-request result count, so the API
        # returns one page (about 10 organic results) and the list is trimmed
        # here. Only engine and q are sent; the key never travels in the URL.
        limit = max(1, min(int(count or 10), 50))

        logger.debug(f"[WebSearch] searchapi: query='{query}', limit={limit}")
        resp = requests.get(url, headers=headers, params={"engine": "google", "q": query}, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid SearchApi API key.")
        if resp.status_code == 429:
            return ToolResult.fail("Error: SearchApi rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: SearchApi returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json() or {}
        results = []
        for it in (data.get("organic_results") or [])[:limit]:
            results.append({
                "title": it.get("title") or "",
                "url": it.get("link") or "",
                "snippet": it.get("snippet") or "",
                "siteName": it.get("source") or "",
                "datePublished": it.get("date") or "",
            })
        return ToolResult.success({
            "query": query, "backend": "searchapi",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # SerpApi
    # ------------------------------------------------------------------

    def _search_serpapi(self, query: str, count: int) -> ToolResult:
        key = _get_api_key("serpapi")
        try:
            data = serpapi.request_json({"engine": "google", "q": query}, key,
                                        connect_timeout=DEFAULT_TIMEOUT, read_timeout=DEFAULT_TIMEOUT,
                                        max_bytes=2 * 1024 * 1024, read_seconds=DEFAULT_TIMEOUT)
        except serpapi.SerpApiError as e:
            return ToolResult.fail(f"Error: {e}")

        pages = data.get("organic_results", [] if "search_metadata" in data else None)
        if not isinstance(pages, list):
            return ToolResult.fail("Error: Invalid SerpApi organic results.")
        results = []
        for page in pages:
            if not isinstance(page, dict):
                continue
            url = serpapi.text(page.get("link"), key)
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
            except ValueError:
                continue
            results.append({
                "title": serpapi.text(page.get("title"), key), "url": url,
                "snippet": serpapi.text(page.get("snippet"), key),
                "siteName": serpapi.text(page.get("source"), key),
                "datePublished": serpapi.text(page.get("date"), key),
            })
            if len(results) >= min(count, 10):
                break
        if pages and not results:
            return ToolResult.fail("Error: No usable links in SerpApi organic results.")
        return ToolResult.success({
            "query": serpapi.text(query, key), "backend": "serpapi",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # TinyFish
    # ------------------------------------------------------------------

    @staticmethod
    def _tinyfish_build_freshness_filter(freshness: str) -> Dict[str, Any]:
        """Translate the shared freshness vocabulary into TinyFish Search's
        `recency_minutes` (named tokens) or `after_date` / `before_date`
        (YYYY-MM-DD range). Anything else is dropped rather than sent, because
        the API rejects malformed dates with HTTP 400."""
        if not freshness or freshness == "noLimit":
            return {}
        days = {"oneDay": 1, "oneWeek": 7, "oneMonth": 30, "oneYear": 365}.get(freshness)
        if days:
            return {"recency_minutes": days * 24 * 60}
        from datetime import datetime
        start, sep, end = freshness.partition("..")
        try:
            after = datetime.strptime(start.strip(), "%Y-%m-%d").date()
            before = datetime.strptime(end.strip(), "%Y-%m-%d").date()
        except ValueError:
            after = before = None
        if not sep or after is None or after > before:
            logger.warning(f"[WebSearch] tinyfish: unsupported freshness {freshness!r}; ignoring")
            return {}
        return {"after_date": after.isoformat(), "before_date": before.isoformat()}

    def _search_tinyfish(self, query: str, count: int, freshness: str = "noLimit") -> ToolResult:
        key = _get_api_key("tinyfish")
        params: Dict[str, Any] = {"query": query}
        params.update(self._tinyfish_build_freshness_filter(freshness))
        try:
            data = tinyfish.request_json("GET", tinyfish.SEARCH_URL, key, params=params,
                                         connect_timeout=DEFAULT_TIMEOUT, read_timeout=DEFAULT_TIMEOUT,
                                         max_bytes=2 * 1024 * 1024, read_seconds=DEFAULT_TIMEOUT)
        except tinyfish.TinyFishError as e:
            return ToolResult.fail(f"Error: {e}")

        pages = data.get("results")
        if not isinstance(pages, list):
            return ToolResult.fail("Error: Invalid TinyFish search results.")
        results = []
        # One TinyFish Search page holds at most 10 results and there is no
        # count parameter, so the limit is applied here.
        for page in pages:
            if not isinstance(page, dict):
                continue
            url = tinyfish.text(page.get("url"), key)
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
            except ValueError:
                continue
            results.append({
                "title": tinyfish.text(page.get("title"), key), "url": url,
                "snippet": tinyfish.text(page.get("snippet"), key),
                "siteName": tinyfish.text(page.get("site_name"), key),
                "datePublished": tinyfish.text(page.get("date"), key),
            })
            if len(results) >= min(count, 10):
                break
        return ToolResult.success({
            "query": query, "backend": "tinyfish",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # SearXNG (self-hosted meta search engine)
    # ------------------------------------------------------------------

    def _search_searxng(self, query: str, count: int) -> ToolResult:
        base_url = _get_searxng_url().rstrip("/")
        if not base_url:
            return ToolResult.fail("Error: SearXNG instance URL not configured. Set tools.web_search.searxng_url or SEARXNG_URL.")

        params = {
            "q": query,
            "format": "json",
            "pageno": 1,
        }
        language = _conf_str(_tools_web_search_conf().get("searxng_language"), "")
        if language:
            params["language"] = language
        categories = _conf_str(_tools_web_search_conf().get("searxng_categories"), "general")
        if categories:
            params["categories"] = categories

        url = f"{base_url}/search?{urlencode(params)}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "CowAgent",
        }

        logger.debug(f"[WebSearch] searxng: query='{query}', instance={base_url}")
        resp = requests.get(url, headers=headers, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: SearXNG instance requires authentication.")
        if resp.status_code == 403:
            return ToolResult.fail("Error: SearXNG instance access forbidden. Check instance CORS/API settings.")
        if resp.status_code == 429:
            return ToolResult.fail("Error: SearXNG rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: SearXNG returned HTTP {resp.status_code}: {resp.text[:200]}")

        try:
            data = resp.json()
        except (ValueError, TypeError):
            return ToolResult.fail("Error: SearXNG returned non-JSON response. Ensure the instance supports format=json.")

        items = data.get("results") or []
        results = []
        for it in items[:max(1, min(int(count or 10), 50))]:
            results.append({
                "title": it.get("title", ""),
                "url": it.get("url", ""),
                "snippet": it.get("content") or it.get("snippet", ""),
                "siteName": it.get("engine") or it.get("source") or "",
                "score": it.get("score"),
            })
        return ToolResult.success({
            "query": query, "backend": "searxng",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Seltz
    # ------------------------------------------------------------------

    _SELTZ_FRESHNESS = {"oneDay": "now-1d", "oneWeek": "now-1w", "oneMonth": "now-1M", "oneYear": "now-1y"}

    @classmethod
    def _seltz_build_date_filter(cls, freshness: str) -> Dict[str, str]:
        """Translate the shared freshness vocabulary into Seltz's `from_date` /
        `to_date`. Named windows are offsets from now; a YYYY-MM-DD range is
        inclusive on both ends. Anything else is dropped rather than sent,
        because the API rejects malformed dates with HTTP 400."""
        if not isinstance(freshness, str) or not freshness or freshness == "noLimit":
            return {}
        offset = cls._SELTZ_FRESHNESS.get(freshness)
        if offset:
            return {"from_date": offset}
        from datetime import datetime
        start, sep, end = freshness.partition("..")
        try:
            first = datetime.strptime(start.strip(), "%Y-%m-%d").date()
            last = datetime.strptime(end.strip(), "%Y-%m-%d").date()
        except ValueError:
            first = last = None
        if not sep or first is None or first > last:
            logger.warning(f"[WebSearch] seltz: unsupported freshness {freshness!r}; ignoring")
            return {}
        return {"from_date": first.isoformat(), "to_date": last.isoformat()}

    def _search_seltz(self, query: str, count: int, freshness: str = "noLimit") -> ToolResult:
        body: Dict[str, Any] = {
            "query": query, "max_results": count,
            "fields": {
                # Seltz has no title field: the start of the page text carries
                # it, and stands in when a page has no matching passage.
                "content": {"max_characters_per_result": 500},
                "snippets": {
                    "max_snippets_per_result": 3, "max_tokens_per_result": 256,
                    # The response-wide budget must cover every result.
                    "max_tokens": max(512, 256 * count),
                },
                "properties": False,
            },
        }
        body.update(self._seltz_build_date_filter(freshness))
        try:
            resp = requests.post(
                "https://api.seltz.ai/v1/search",
                headers={"x-api-key": _get_api_key("seltz"), "Content-Type": "application/json"},
                json=body, timeout=DEFAULT_TIMEOUT, allow_redirects=False,
            )
            if resp.status_code != 200:
                reason = {
                    401: "Invalid Seltz API key.",
                    402: "Seltz API credits exhausted.",
                    429: "Seltz API rate limit reached.",
                }.get(resp.status_code, f"Seltz API returned HTTP {resp.status_code}.")
                return ToolResult.fail(f"Error: {reason}")
            data = resp.json()
        except requests.Timeout:
            return ToolResult.fail(f"Error: Seltz search timed out after {DEFAULT_TIMEOUT}s.")
        except Exception:
            # Transport exceptions can contain credentials or upstream payloads.
            return ToolResult.fail("Error: Seltz search failed. Check your network and API key.")

        documents = data.get("documents") if isinstance(data, dict) else None
        if not isinstance(documents, list):
            return ToolResult.fail("Error: Invalid Seltz search results.")
        results = []
        for doc in documents:
            if not isinstance(doc, dict):
                continue
            url = _conf_str(doc.get("url"))
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
            except ValueError:
                continue
            content = _conf_str(doc.get("content"))
            first_line = content.partition("\n")[0].strip()
            title = first_line.lstrip("#").strip() if first_line.startswith("#") else ""
            snippets = doc.get("snippets")
            passages = [_conf_str(s.get("text")) for s in snippets if isinstance(s, dict)] \
                if isinstance(snippets, list) else []
            results.append({
                "title": title or parsed.hostname, "url": url,
                "snippet": "\n".join(p for p in passages if p) or content,
                "siteName": parsed.hostname,
                "datePublished": _conf_str(doc.get("published_date")),
            })
            if len(results) >= count:
                break
        return ToolResult.success({
            "query": query, "backend": "seltz",
            "total": len(results), "count": len(results), "results": results,
        })

    # ------------------------------------------------------------------
    # Automatio
    # ------------------------------------------------------------------

    def _search_automatio(self, query: str, count: int) -> ToolResult:
        try:
            resp = requests.post(
                "https://automatio.ai/api/v1/tools/web_search",
                headers={"Authorization": f"Bearer {_get_api_key('automatio')}", "Content-Type": "application/json"},
                json={"query": query}, timeout=DEFAULT_TIMEOUT, allow_redirects=False,
            )
            if resp.status_code != 200:
                reason = {
                    401: "Invalid Automatio API key.",
                    402: "Automatio API credits exhausted.",
                    429: "Automatio API rate limit reached.",
                }.get(resp.status_code, f"Automatio API returned HTTP {resp.status_code}.")
                return ToolResult.fail(f"Error: {reason}")
            data = resp.json()
        except requests.Timeout:
            return ToolResult.fail(f"Error: Automatio search timed out after {DEFAULT_TIMEOUT}s.")
        except Exception:
            # Transport exceptions can contain credentials or upstream payloads.
            return ToolResult.fail("Error: Automatio search failed. Check your network and API key.")

        payload = data.get("data") if isinstance(data, dict) else None
        items = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return ToolResult.fail("Error: Invalid Automatio search results.")
        results = []
        for item in items:
            if not isinstance(item, dict):
                continue
            url = _conf_str(item.get("url"))
            try:
                parsed = urlsplit(url)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
            except ValueError:
                continue
            results.append({
                "title": _conf_str(item.get("title")) or parsed.hostname, "url": url,
                "snippet": _conf_str(item.get("description")),
                "siteName": parsed.hostname,
                "datePublished": _conf_str(item.get("date")),
            })
            # The API has no result limit parameter, so `count` is applied here.
            if len(results) >= count:
                break
        return ToolResult.success({
            "query": query, "backend": "automatio",
            "total": len(results), "count": len(results), "results": results,
        })
