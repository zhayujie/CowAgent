"""Search backends behind one interface.

Each backend is a ``SearchProvider``: where its credential lives, whether it
can run without one, and how to run a query. ``PROVIDERS`` is the canonical
order used by the auto strategy, the tool schema and the console.

A backend that takes arguments beyond the shared ones (query, count,
freshness, summary) declares them in ``params``. The tool only adds them to
its schema while that backend is the one bound to search, so other setups
never see them.
"""

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def web_search_block(config) -> dict:
    """The tools.web_search block of a config mapping, or {}."""
    tools = config.get("tools") if config else None
    block = tools.get("web_search") if isinstance(tools, dict) else None
    return block if isinstance(block, dict) else {}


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


@dataclass(frozen=True)
class SearchProvider:
    name: str
    label: str
    label_zh: str = ""
    # Credential under tools.web_search, or a top-level key shared with the
    # model vendor; the environment variable is the fallback for either.
    key_field: str = ""
    config_key: str = ""
    env: str = ""
    # tools.web_search switch that allows keyless use of a public endpoint.
    anonymous_field: str = ""
    # tools.web_search field holding an instance URL instead of a key.
    url_field: str = ""
    url_env: str = ""
    # Whether the backend's search takes the shared freshness / summary args.
    accepts_freshness: bool = False
    accepts_summary: bool = False
    params: Dict[str, dict] = field(default_factory=dict)

    @property
    def dedicated_key(self) -> bool:
        """The credential is the backend's own, not a model vendor key."""
        return bool(self.key_field)

    def api_key(self, config) -> str:
        if self.key_field:
            key = _text(web_search_block(config).get(self.key_field))
        elif self.config_key:
            key = _text(config.get(self.config_key)) if config else ""
        else:
            return ""
        return key or os.environ.get(self.env, "").strip()

    def url(self, config) -> str:
        if not self.url_field:
            return ""
        return _text(web_search_block(config).get(self.url_field)) or os.environ.get(self.url_env, "").strip()

    def anonymous_enabled(self, config) -> bool:
        return bool(self.anonymous_field) and anonymous_opt_in(web_search_block(config).get(self.anonymous_field))

    def search(self, tool, query: str, count: int, freshness: str, summary: bool,
               args: Dict[str, Any]):
        """Run one query. ``args`` is the full tool call, so a backend can read
        the ``params`` it declared."""
        call = [query, count]
        if self.accepts_freshness:
            call.append(freshness)
        if self.accepts_summary:
            call.append(summary)
        call.extend(args.get(name) for name in self.params)
        return getattr(tool, f"_search_{self.name}")(*call)


KEENABLE_OBJECTIVE_MAX_CHARS = 1000

KEENABLE_PARAMS: Dict[str, dict] = {
    "objective": {
        "type": "string",
        "description": (
            "Optional. Two or three natural sentences, with no field labels and no line breaks, that cover: "
            "the exact facts, entities, numbers, dates or names a useful page must contain; task context the "
            "query does not state (who, where, when, eligibility, date window); which kinds of sources count "
            "or must be excluded; what is already established from earlier steps; and what is still unknown. "
            "Every sentence must be self-contained: name the entities, places, dates and figures explicitly, "
            "and never refer to 'the task', 'the clue', 'the question', 'above' or earlier results. Do not "
            "paste the conversation, and do not include personal, confidential or sensitive information. "
            "At most 1,000 characters."
        ),
    },
}


PROVIDERS: Tuple[SearchProvider, ...] = (
    SearchProvider("deepseek", "DeepSeek", config_key="deepseek_api_key", env="DEEPSEEK_API_KEY",
                   accepts_freshness=True, accepts_summary=True),
    SearchProvider("bocha", "Bocha", label_zh="博查", key_field="bocha_api_key", env="BOCHA_API_KEY",
                   accepts_freshness=True, accepts_summary=True),
    SearchProvider("qianfan", "ERNIE", label_zh="百度", config_key="qianfan_api_key",
                   env="QIANFAN_API_KEY", accepts_freshness=True),
    SearchProvider("zhipu", "GLM", label_zh="智谱", config_key="zhipu_ai_api_key", env="ZHIPUAI_API_KEY",
                   accepts_freshness=True),
    SearchProvider("cowagent", "CowAgent", config_key="cowagent_api_key", env="COWAGENT_API_KEY",
                   accepts_freshness=True, accepts_summary=True),
    SearchProvider("linkai", "LinkAI", config_key="linkai_api_key", env="LINKAI_API_KEY",
                   accepts_freshness=True, accepts_summary=True),
    SearchProvider("anysearch", "AnySearch", key_field="anysearch_api_key", env="ANYSEARCH_API_KEY",
                   anonymous_field="anysearch_anonymous", accepts_freshness=True, accepts_summary=True),
    SearchProvider("serply", "Serply", key_field="serply_api_key", env="SERPLY_API_KEY"),
    SearchProvider("tavily", "Tavily", key_field="tavily_api_key", env="TAVILY_API_KEY"),
    SearchProvider("outcrawl", "Outcrawl", key_field="outcrawl_api_key", env="OUTCRAWL_API_KEY"),
    SearchProvider("firecrawl", "Firecrawl", key_field="firecrawl_api_key", env="FIRECRAWL_API_KEY"),
    SearchProvider("context", "Context.dev", key_field="context_api_key", env="CONTEXT_DEV_API_KEY"),
    SearchProvider("specstream", "SpecStream", key_field="specstream_api_key", env="SPECSTREAM_API_KEY"),
    SearchProvider("olostep", "Olostep", key_field="olostep_api_key", env="OLOSTEP_API_KEY"),
    SearchProvider("searchapi", "SearchApi", key_field="searchapi_api_key", env="SEARCHAPI_API_KEY"),
    SearchProvider("searxng", "SearXNG", url_field="searxng_url", url_env="SEARXNG_URL"),
    SearchProvider("keenable", "Keenable", key_field="keenable_api_key", env="KEENABLE_API_KEY",
                   anonymous_field="keenable_anonymous", accepts_freshness=True, accepts_summary=True,
                   params=KEENABLE_PARAMS),
    SearchProvider("serpapi", "SerpApi", key_field="serpapi_api_key", env="SERPAPI_API_KEY"),
    SearchProvider("tinyfish", "TinyFish", key_field="tinyfish_api_key", env="TINYFISH_API_KEY",
                   accepts_freshness=True),
)

_BY_NAME = {p.name: p for p in PROVIDERS}


def get_provider(name: str) -> Optional[SearchProvider]:
    return _BY_NAME.get((name or "").strip().lower())
