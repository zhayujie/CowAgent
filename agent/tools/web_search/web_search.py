"""Web Search tool. Supports eighteen backends with a unified response format:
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

Provider selection
  - strategy 'auto' (default): pick the first configured provider in the
    canonical order [deepseek, bocha, qianfan, zhipu, cowagent, linkai, anysearch,
    serply, tavily, outcrawl, firecrawl, context, specstream, olostep, searchapi, searxng, keenable, serpapi].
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
"""

import json
from copy import copy
import math
import os
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlsplit

import requests

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.utils import serpapi, web_providers as providers
from common.log import logger
from config import conf


DEFAULT_TIMEOUT = 30

# Canonical fallback order. deepseek (official search, reuses the model key)
# comes first; the rest are empirically ordered by Chinese real-time
# quality + relevance: bocha (best overall), qianfan (best for hot news),
# zhipu (strong on long-form articles), cowagent and linkai (aggregators),
# anysearch, serply (global Google/Bing SERP, last since it isn't
# benchmarked against the Chinese-market providers above), tavily, outcrawl,
# firecrawl, context, specstream, olostep, searchapi, searxng, keenable (global index, keyless tier behind an explicit
# opt-in), then serpapi so it never displaces an existing auto route.
PROVIDER_ORDER = ("deepseek", "bocha", "qianfan", "zhipu", "cowagent", "linkai", "anysearch", "serply", "tavily", "outcrawl", "firecrawl", "context", "specstream", "olostep", "searchapi", "searxng", "keenable", "serpapi")
_SEARCH_API_BASES = {
    "deepseek": ("deepseek_api_base", "https://api.deepseek.com/v1"),
    "zhipu": ("zhipu_ai_api_base", "https://open.bigmodel.cn/api/paas/v4"),
    "qianfan": ("qianfan_api_base", "https://qianfan.baidubce.com/v2"),
    "linkai": ("linkai_api_base", "https://api.link-ai.tech"),
}

PROVIDER_LABELS = {
    "bocha":   "Bocha",
    "zhipu":   "Zhipu",
    "qianfan": "Baidu Qianfan",
    "cowagent": "CowAgent",
    "linkai":  "LinkAI",
    "deepseek": "DeepSeek",
    "anysearch": "AnySearch",
    "serply":  "Serply",
    "tavily":  "Tavily",
    "outcrawl": "Outcrawl",
    "firecrawl": "Firecrawl",
    "context": "Context.dev",
    "specstream": "SpecStream",
    "olostep": "Olostep",
    "searchapi": "SearchApi",
    "searxng": "SearXNG",
    "keenable": "Keenable",
    "serpapi": "SerpApi",
}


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
    record = providers.provider_defaults(_tools_web_search_conf(), provider)
    if provider in providers.ANONYMOUS_PROVIDERS and record.get("anonymous") is True:
        return ""
    override = providers.string(record.get("api_key"))
    if override:
        return override
    if provider == "bocha":
        key = _conf_str(_tools_web_search_conf().get("bocha_api_key"), "")
        return key or os.environ.get("BOCHA_API_KEY", "").strip()
    if provider == "zhipu":
        key = _conf_str(conf().get("zhipu_ai_api_key"), "")
        return key or os.environ.get("ZHIPUAI_API_KEY", "").strip()
    if provider == "qianfan":
        key = _conf_str(conf().get("qianfan_api_key"), "")
        return key or os.environ.get("QIANFAN_API_KEY", "").strip()
    if provider == "cowagent":
        from models.cowagent_provider import resolve_cowagent_credentials
        return resolve_cowagent_credentials()[0]
    if provider == "linkai":
        key = _conf_str(conf().get("linkai_api_key"), "")
        return key or os.environ.get("LINKAI_API_KEY", "").strip()
    if provider == "deepseek":
        key = _conf_str(conf().get("deepseek_api_key"), "")
        return key or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if provider == "anysearch":
        key = _conf_str(_tools_web_search_conf().get("anysearch_api_key"), "")
        return key or os.environ.get("ANYSEARCH_API_KEY", "").strip()
    if provider == "serply":
        key = _conf_str(_tools_web_search_conf().get("serply_api_key"), "")
        return key or os.environ.get("SERPLY_API_KEY", "").strip()
    if provider == "tavily":
        key = _conf_str(_tools_web_search_conf().get("tavily_api_key"), "")
        return key or os.environ.get("TAVILY_API_KEY", "").strip()
    if provider == "outcrawl":
        key = _conf_str(_tools_web_search_conf().get("outcrawl_api_key"), "")
        return key or os.environ.get("OUTCRAWL_API_KEY", "").strip()
    if provider == "firecrawl":
        key = _conf_str(_tools_web_search_conf().get("firecrawl_api_key"), "")
        return key or os.environ.get("FIRECRAWL_API_KEY", "").strip()
    if provider == "context":
        key = _conf_str(_tools_web_search_conf().get("context_api_key"), "")
        return key or os.environ.get("CONTEXT_DEV_API_KEY", "").strip()
    if provider == "specstream":
        key = _conf_str(_tools_web_search_conf().get("specstream_api_key"), "")
        return key or os.environ.get("SPECSTREAM_API_KEY", "").strip()
    if provider == "olostep":
        key = _conf_str(_tools_web_search_conf().get("olostep_api_key"), "")
        return key or os.environ.get("OLOSTEP_API_KEY", "").strip()
    if provider == "searchapi":
        key = _conf_str(_tools_web_search_conf().get("searchapi_api_key"), "")
        return key or os.environ.get("SEARCHAPI_API_KEY", "").strip()
    if provider == "serpapi":
        return serpapi.api_key(conf())
    if provider == "keenable":
        key = _conf_str(_tools_web_search_conf().get("keenable_api_key"), "")
        return key or os.environ.get("KEENABLE_API_KEY", "").strip()
    return ""


def anonymous_opt_in(value) -> bool:
    """Whether a config value explicitly enables keyless search. Anything not
    clearly "on" (e.g. the string "false") stays off, since it sends queries
    to a third party."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value == 1
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return False


def _anysearch_anonymous_enabled() -> bool:
    """Check if AnySearch anonymous mode is enabled via config."""
    block = _tools_web_search_conf()
    return anonymous_opt_in(providers.provider_defaults(block, "anysearch").get("anonymous", block.get("anysearch_anonymous")))


def _keenable_anonymous_enabled() -> bool:
    """Check if Keenable anonymous (keyless) mode is enabled via config."""
    block = _tools_web_search_conf()
    return anonymous_opt_in(providers.provider_defaults(block, "keenable").get("anonymous", block.get("keenable_anonymous")))


def _get_searxng_url() -> str:
    """Resolve SearXNG instance URL from config or environment."""
    block = _tools_web_search_conf()
    url = providers.string(providers.provider_defaults(block, "searxng").get("url")) or _conf_str(block.get("searxng_url"))
    return url or os.environ.get("SEARXNG_URL", "").strip()


def parse_provider_list(raw) -> List[str]:
    """Normalize a provider list config value (list, or comma-separated string)."""
    return providers.provider_list(raw)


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
    result = []
    accounts = providers.accounts(_tools_web_search_conf(), PROVIDER_ORDER)
    for p in PROVIDER_ORDER:
        if p not in disabled and (
            _get_api_key(p) or (p == "searxng" and _get_searxng_url())
            or (p == "anysearch" and _anysearch_anonymous_enabled())
            or (p == "keenable" and _keenable_anonymous_enabled())
        ):
            result.append(p)
        for account_id, account in accounts.items():
            credential = account.get("url" if p == "searxng" else "api_key")
            if account["provider"] == p and account_id not in disabled and (
                providers.string(credential) or (p in providers.ANONYMOUS_PROVIDERS and account.get("anonymous") is True)
            ):
                result.append(account_id)
    return result


def _configured_strategy() -> str:
    return _conf_str(_tools_web_search_conf().get("strategy"), "auto").lower()


def _configured_provider() -> str:
    return _conf_str(_tools_web_search_conf().get("provider"), "").lower()


def _search_content_excerpt(content: str, max_results: int) -> str:
    # Budget the opt-in page text across results so it cannot dominate the context.
    limit = 32_000 // max(1, max_results)
    return content if len(content) <= limit else content[:limit] + "\n[Content truncated]"


class WebSearch(BaseTool):
    """Tool for searching the web across multiple providers."""

    name: str = "web_search"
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

    _account = None
    _http_status = None

    def __init__(self, config: dict = None):
        self.config = config or {}

    def _api_key(self, provider: str) -> str:
        if self._account is not None:
            return providers.string(self._account.get("api_key"))
        return _get_api_key(provider)

    def _api_base(self, provider: str) -> str:
        if provider == "cowagent":
            from models.cowagent_provider import default_cowagent_api_base, resolve_cowagent_credentials
            default = default_cowagent_api_base()
            legacy = resolve_cowagent_credentials()[1] if self._account is None else ""
        else:
            config_key, default = _SEARCH_API_BASES[provider]
            legacy = _conf_str(conf().get(config_key)) if self._account is None else ""
        if self._account is not None:
            record = self._account
        else:
            record = providers.provider_defaults(_tools_web_search_conf(), provider)
        return (providers.string(record.get("api_base")) or legacy or default).rstrip("/")

    def _options(self, provider: str) -> dict:
        block = _tools_web_search_conf()
        record = self._account if self._account is not None else providers.provider_defaults(block, provider)
        return providers.settings_options("web_search", block, provider, record, legacy=self._account is None)

    def _request(self, send, *args, **kwargs):
        response = send(*args, **kwargs)
        self._http_status = response.status_code
        return response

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
        if _configured_strategy() != "auto":
            return schema
        available = configured_providers()
        if len(available) < 2:
            return schema

        description = "Optional. Specifies the search backend. You may switch between providers when the user wants results from a particular source or from multiple sources."
        accounts = providers.accounts(_tools_web_search_conf(), PROVIDER_ORDER)
        names = {
            account_id: providers.string(accounts[account_id].get("name")) or accounts[account_id]["provider"]
            for account_id in available if account_id in accounts
        }
        if names:
            description += " Configured account labels: " + json.dumps(names, ensure_ascii=False)
        schema["parameters"]["properties"]["provider"] = {
            "type": "string",
            "enum": available,
            "description": description,
        }
        return schema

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

        accounts = providers.accounts(_tools_web_search_conf(), PROVIDER_ORDER)
        if requested:
            req = requested.strip().lower()
            if req in available:
                return req
            matching = next((item for item in available if accounts.get(item, {}).get("provider") == req), None)
            if matching:
                return matching
            logger.warning(f"[WebSearch] requested provider '{requested}' unavailable, falling back")

        if _configured_strategy() == "fixed":
            pinned = _configured_provider()
            if pinned in available:
                return pinned
            if pinned:
                matching = next((item for item in available if accounts.get(item, {}).get("provider") == pinned), None)
                if matching:
                    return matching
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
        summary = args.get("summary")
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
                "deepseek_api_key / anysearch_api_key / SERPLY_API_KEY / TAVILY_API_KEY / OUTCRAWL_API_KEY / FIRECRAWL_API_KEY / CONTEXT_DEV_API_KEY / SPECSTREAM_API_KEY / OLOSTEP_API_KEY / SEARCHAPI_API_KEY / SEARXNG_URL / SERPAPI_API_KEY."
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

        accounts = providers.accounts(_tools_web_search_conf(), PROVIDER_ORDER)
        vendor = accounts[provider]["provider"] if provider in accounts else provider
        candidates = [provider]
        if _configured_strategy() != "fixed":
            candidates.extend(
                account_id for account_id in available
                if account_id != provider and (account_id == vendor or accounts.get(account_id, {}).get("provider") == vendor)
            )
        result = None
        attempted_credentials = set()
        for account_id in candidates:
            call = copy(self)
            call._account = accounts.get(account_id)
            call._http_status = None
            key = call._api_key(vendor) if len(candidates) > 1 else ""
            if key:
                base = call._api_base(vendor) if vendor in providers.BASE_URL_PROVIDERS else ""
                if vendor == "deepseek":
                    base = deepseek_tools_url(base, "search")
                credential = (base, key)
                if credential in attempted_credentials:
                    continue
                attempted_credentials.add(credential)
            result = call._execute_provider(vendor, query, count, freshness, summary)
            if result.status == "success":
                if account_id in accounts and isinstance(result.result, dict):
                    result.result["account_id"] = account_id
                return result
            if call._http_status not in providers.ACCOUNT_FAILURE_STATUSES and not (
                vendor == "bocha" and call._http_status == 403
            ):
                return result
        return result

    def _execute_provider(self, provider, query, count, freshness, summary):
        options = self._options(provider)
        if freshness is None:
            freshness = options.get("freshness", "noLimit") if provider != "context" else "noLimit"
        if summary is None:
            summary = options.get("summary", False)
        try:
            if provider == "bocha":
                return self._search_bocha(query, count, freshness, summary)
            if provider == "zhipu":
                return self._search_zhipu(query, count, freshness)
            if provider == "qianfan":
                return self._search_qianfan(query, count, freshness)
            if provider == "cowagent":
                return self._search_cowagent(query, count, freshness, summary)
            if provider == "linkai":
                return self._search_linkai(query, count, freshness, summary)
            if provider == "deepseek":
                return self._search_deepseek(query, count, freshness, summary)
            if provider == "anysearch":
                return self._search_anysearch(query, count, freshness, summary)
            if provider == "serply":
                return self._search_serply(query, count)
            if provider == "tavily":
                return self._search_tavily(query, count)
            if provider == "outcrawl":
                return self._search_outcrawl(query, count)
            if provider == "firecrawl":
                return self._search_firecrawl(query, count)
            if provider == "context":
                return self._search_context(query, count)
            if provider == "specstream":
                return self._search_specstream(query, count)
            if provider == "olostep":
                return self._search_olostep(query, count)
            if provider == "searchapi":
                return self._search_searchapi(query, count)
            if provider == "searxng":
                return self._search_searxng(query, count)
            if provider == "keenable":
                return self._search_keenable(query, count, freshness, summary)
            if provider == "serpapi":
                return self._search_serpapi(query, count)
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
        api_key = self._api_key("bocha")
        url = "https://api.bochaai.com/v1/web-search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = {"query": query, "count": count, "freshness": freshness, "summary": summary}
        payload.update({key: value for key, value in self._options("bocha").items() if key in ("include", "exclude")})

        logger.debug(f"[WebSearch] bocha: query='{query}', count={count}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("zhipu")
        api_base = self._api_base("zhipu")
        url = f"{api_base}/web_search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        # Zhipu Web Search expects `search_query` <= 70 chars; truncate
        # gracefully so a long agent-supplied query doesn't get rejected.
        trimmed_query = (query or "")[:70]
        options = self._options("zhipu")
        engine = options.get("search_engine", "search_pro")

        payload: Dict[str, Any] = {
            "search_engine": engine,
            "search_query": trimmed_query,
            "search_intent": False,
            "count": max(1, min(int(count or 10), 50)),
            "search_recency_filter": freshness if freshness in (
                "oneDay", "oneWeek", "oneMonth", "oneYear", "noLimit"
            ) else "noLimit",
        }
        payload.update({key: options[key] for key in ("content_size", "search_domain_filter") if key in options})

        logger.debug(f"[WebSearch] zhipu: query='{trimmed_query}', count={payload['count']}, engine={engine}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("qianfan")
        api_base = self._api_base("qianfan")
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

        options = self._options("qianfan")
        if "edition" in options:
            payload["edition"] = options["edition"]
        if "enable_rewrite" in options:
            payload["query_policy"] = {"enable_rewrite": options["enable_rewrite"]}

        # Baidu AI Search expects freshness as a date-range filter, not a
        # named recency token. Translate our shared vocabulary into the
        # underlying page_time range expected by the API.
        search_filter = self._qianfan_build_freshness_filter(freshness)
        if search_filter:
            payload["search_filter"] = search_filter

        logger.debug(f"[WebSearch] qianfan: query='{query}', count={count}, freshness={freshness!r}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        if not freshness or freshness == "noLimit":
            return None
        delta_days = {"oneDay": 1, "oneWeek": 7, "oneMonth": 30, "oneYear": 365}.get(freshness)
        if not delta_days:
            return None
        from datetime import datetime, timedelta
        now = datetime.now()
        end_date = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        start_date = (now - timedelta(days=delta_days)).strftime("%Y-%m-%d")
        return {"range": {"page_time": {"gte": start_date, "lt": end_date}}}

    # ------------------------------------------------------------------
    # LinkAI (plugin)
    # ------------------------------------------------------------------

    def _search_linkai(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        api_key = self._api_key("linkai")
        api_base = self._api_base("linkai")
        url = f"{api_base}/v1/plugin/execute"

        from common.utils import get_cloud_headers
        headers = get_cloud_headers(api_key)

        payload = {"code": "web-search",
                   "args": {"query": query, "count": count, "freshness": freshness,
                            "summary": bool(summary)}}
        logger.debug(f"[WebSearch] linkai: query='{query}', count={count}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("cowagent")
        api_base = self._api_base("cowagent")
        payload = {
            "query": query,
            "count": max(1, min(int(count or 10), 50)),
            "freshness": freshness or "noLimit",
            "summary": bool(summary),
        }
        logger.debug(f"[WebSearch] cowagent: query='{query}', count={payload['count']}")
        resp = self._request(requests.post,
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
        api_key = self._api_key("deepseek")
        url = deepseek_tools_url(self._api_base("deepseek"), "search")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload: Dict[str, Any] = {
            "query": self._deepseek_build_query(query, freshness),
            "count": max(1, min(int(count or 10), 50)),
        }
        options = self._options("deepseek")
        if "need_content" in options:
            payload["need_content"] = options["need_content"]

        logger.debug(f"[WebSearch] deepseek: query='{payload['query']}', count={payload['count']}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid DeepSeek API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: DeepSeek API — insufficient balance. Top up at https://platform.deepseek.com")
        if resp.status_code == 429:
            return ToolResult.fail("Error: DeepSeek Search API rate limit reached (5 QPS per account).")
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
            if options.get("need_content") and isinstance(it.get("content"), str):
                item["content"] = _search_content_excerpt(it["content"], count)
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
        api_key = self._api_key("anysearch")
        url = "https://api.anysearch.com/v1/search"
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        # AnySearch also serves anonymous traffic with a daily free quota, so
        # the Authorization header is only sent when a key is configured.
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        # AnySearch accepts 1-10 results; the shared tool schema allows 1-10.
        max_results = max(1, min(int(count or 10), 10))
        payload = {"query": query, "max_results": max_results, "format": "json"}
        payload.update(self._options("anysearch"))
        logger.debug(f"[WebSearch] anysearch: query='{query}', max_results={max_results}, has_key={bool(api_key)}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("serply")
        options = self._options("serply")
        device = options.pop("device", None)
        path = urlencode({"q": query, "num": max(1, min(int(count or 10), 50)), **options})
        headers = {
            "X-Api-Key": api_key,
            "Accept": "application/json",
            # Serply sits behind Cloudflare, which rejects the default
            # requests User-Agent, so send an explicit one.
            "User-Agent": "CowAgent",
        }

        if device:
            headers["X-User-Agent"] = device
        logger.debug(f"[WebSearch] serply: query='{query}', count={count}")
        resp = self._request(requests.get, f"https://api.serply.io/v1/search/{path}", headers=headers, timeout=DEFAULT_TIMEOUT)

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

    def _search_keenable(self, query: str, count: int, freshness: str, summary: bool) -> ToolResult:
        api_key = self._api_key("keenable")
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
        options = self._options("keenable")
        payload.update({key: options[key] for key in ("site", "snippet_max_length") if key in options})

        logger.debug(
            f"[WebSearch] keenable: query='{query}', max_results={payload['max_results']}, keyed={bool(api_key)}"
        )
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("tavily")
        url = "https://api.tavily.com/search"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        max_results = max(1, min(int(count or 10), 20))
        options = self._options("tavily")
        search_depth = options.get("search_depth", "basic")

        payload: Dict[str, Any] = {
            "api_key": api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": search_depth,
            "include_answer": False,
            **options,
        }

        logger.debug(f"[WebSearch] tavily: query='{query}', max_results={max_results}, depth={search_depth}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT, allow_redirects=False)

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Tavily API key.")
        if resp.status_code in (402, 432, 433):
            return ToolResult.fail("Error: Tavily API quota exhausted. Check usage at https://tavily.com")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Tavily API rate limit reached.")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Tavily API returned HTTP {resp.status_code}: {serpapi.text(resp.text, api_key)[:200]}")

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
                **({"content": _search_content_excerpt(it["raw_content"], max_results)}
                   if options.get("include_raw_content") and isinstance(it.get("raw_content"), str) else {}),
            })
        return ToolResult.success({
            "query": query, "backend": "tavily",
            "total": len(results), "count": len(results), "results": results,
            **({"answer": data["answer"]} if options.get("include_answer") and data.get("answer") else {}),
        })

    # ------------------------------------------------------------------
    # Outcrawl
    # ------------------------------------------------------------------

    def _search_outcrawl(self, query: str, count: int) -> ToolResult:
        api_key = self._api_key("outcrawl")
        url = "https://api.outcrawl.ai/v1/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        limit = max(1, min(int(count or 10), 20))
        payload: Dict[str, Any] = {"query": query, "limit": limit}

        logger.debug(f"[WebSearch] outcrawl: query='{query}', limit={limit}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("firecrawl")
        url = "https://api.firecrawl.dev/v2/search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        limit = max(1, min(int(count or 10), 20))
        options = self._options("firecrawl")
        category = options.pop("category", None)
        for key in ("include_domains", "exclude_domains"):
            if key in options:
                options[{"include_domains": "includeDomains", "exclude_domains": "excludeDomains"}[key]] = options.pop(key)
        payload: Dict[str, Any] = {"query": query, "limit": limit, "origin": "cowagent", **options}
        if category:
            payload["categories"] = [category]

        logger.debug(f"[WebSearch] firecrawl: query='{query}', limit={limit}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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

    def _search_context(self, query: str, count: int) -> ToolResult:
        if len(query) > 500:
            return ToolResult.fail("Error: Context.dev search queries must be at most 500 characters.")
        options = self._options("context")
        for key, api_key in (("include_domains", "includeDomains"), ("exclude_domains", "excludeDomains")):
            if key in options:
                options[api_key] = options.pop(key)
        try:
            resp = self._request(
                requests.post, "https://api.context.dev/v1/web/search",
                headers={"Authorization": f"Bearer {self._api_key('context')}", "Content-Type": "application/json"},
                json={
                    "query": query, "numResults": count,
                    "highlightsOptions": {"enabled": True, "maxCharacters": 1000},
                    "timeoutOpts": {"milliseconds": 25000, "behavior": "fail"},
                    **options,
                },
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
        api_key = self._api_key("specstream")
        url = "https://api.specstream.ai/v1/web-search"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        # The API has no result-count parameter, so the list is trimmed here.
        limit = max(1, min(int(count or 10), 20))

        logger.debug(f"[WebSearch] specstream: query='{query}', limit={limit}")
        resp = self._request(requests.get, url, headers=headers, params={"q": query}, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("olostep")
        url = "https://api.olostep.com/v1/searches"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # The API accepts a limit of 1 to 25 and answers HTTP 400 above that.
        limit = max(1, min(int(count or 10), 25))
        payload: Dict[str, Any] = {"query": query, "limit": limit}

        payload.update(self._options("olostep"))
        logger.debug(f"[WebSearch] olostep: query='{query}', limit={limit}")
        resp = self._request(requests.post, url, headers=headers, json=payload, timeout=DEFAULT_TIMEOUT)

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
        api_key = self._api_key("searchapi")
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
        resp = self._request(requests.get, url, headers=headers, params={"engine": "google", "q": query, **self._options("searchapi")}, timeout=DEFAULT_TIMEOUT)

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
        key = self._api_key("serpapi")
        try:
            data = serpapi.request_json({"engine": "google", "q": query, **self._options("serpapi")}, key,
                                        connect_timeout=DEFAULT_TIMEOUT, read_timeout=DEFAULT_TIMEOUT,
                                        max_bytes=2 * 1024 * 1024, read_seconds=DEFAULT_TIMEOUT)
        except serpapi.SerpApiError as e:
            self._http_status = e.status_code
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
    # SearXNG (self-hosted meta search engine)
    # ------------------------------------------------------------------

    def _search_searxng(self, query: str, count: int) -> ToolResult:
        base_url = (providers.string(self._account.get("url")) if self._account is not None else _get_searxng_url()).rstrip("/")
        if not base_url:
            return ToolResult.fail("Error: SearXNG instance URL not configured. Set tools.web_search.searxng_url or SEARXNG_URL.")

        params = {
            "q": query,
            "format": "json",
            "pageno": 1,
        }
        params.update({"categories": "general", **self._options("searxng")})

        url = f"{base_url}/search?{urlencode(params)}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "CowAgent",
        }

        logger.debug(f"[WebSearch] searxng: query='{query}', instance={providers.display_http_url(base_url)}")
        resp = self._request(requests.get, url, headers=headers, timeout=DEFAULT_TIMEOUT)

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
