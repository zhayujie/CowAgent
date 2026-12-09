"""Configuration shared by the web tools and their settings clients."""

import re
from urllib.parse import urlsplit


FETCH_PROVIDERS = ("direct", "deepseek", "olostep", "serpapi", "tavily")
ANONYMOUS_PROVIDERS = ("anysearch", "keenable")
BASE_URL_PROVIDERS = ("deepseek", "qianfan", "zhipu", "cowagent", "linkai")
ACCOUNT_ID = re.compile(r"account:[a-z0-9-]+")


def _field(key, zh, en, kind="text", *, choices=(), choice_labels=None, minimum=None, maximum=None):
    field = {"key": key, "label": {"zh": zh, "en": en}, "type": kind}
    if choices:
        field["choices"] = choices
    if choice_labels:
        field["choice_labels"] = choice_labels
    if minimum is not None:
        field.update(min=minimum, max=maximum)
    return field


_FRESHNESS = _field("freshness", "默认时间范围", "Default time range", "select",
                    choices=("noLimit", "oneDay", "oneWeek", "oneMonth", "oneYear"))
_SUMMARY = _field("summary", "默认附带摘要", "Include summaries by default", "boolean")
_DOMAINS = (
    _field("include_domains", "限定域名", "Include domains", "list"),
    _field("exclude_domains", "排除域名", "Exclude domains", "list"),
)
_COUNTRY = _field("country", "国家或地区", "Country or region")
_GOOGLE_LOCALE = (
    _field("gl", "结果国家代码", "Result country code"),
    _field("hl", "界面语言代码", "Interface language code"),
    _field("location", "搜索地理位置", "Search location"),
)
_TAVILY_SEARCH_DEPTHS = {"basic": 1, "advanced": 2, "fast": 1, "ultra-fast": 1}
_NONE_CHOICE = {"": {"zh": "无", "zh-Hant": "無", "en": "None"}}

SEARCH_FIELDS = {
    "deepseek": (_FRESHNESS, _SUMMARY, _field("need_content", "附带网页正文", "Include page content", "boolean")),
    "bocha": (_FRESHNESS, _SUMMARY,
              _field("include", "限定域名（逗号分隔）", "Include domains (comma-separated)"),
              _field("exclude", "排除域名（逗号分隔）", "Exclude domains (comma-separated)")),
    "qianfan": (_FRESHNESS,
                _field("edition", "搜索版本", "Search edition", "select", choices=("standard", "turbo", "pro")),
                _field("enable_rewrite", "查询改写", "Rewrite queries", "boolean")),
    "zhipu": (_FRESHNESS,
              _field("search_engine", "搜索引擎", "Search engine", "select",
                     choices=("search_std", "search_pro", "search_pro_sogou", "search_pro_quark")),
              _field("content_size", "正文长度", "Content size", "select", choices=("medium", "high")),
              _field("search_domain_filter", "限定域名", "Restrict to domain")),
    "cowagent": (_FRESHNESS, _SUMMARY),
    "linkai": (_FRESHNESS, _SUMMARY),
    "anysearch": (
        _field("zone", "搜索区域", "Search region", "select", choices=("cn", "intl")),
        _field("language", "首选语言", "Preferred language"),
        _field("tag", "垂直搜索标签", "Vertical search tag"),
    ),
    "serply": (
        _GOOGLE_LOCALE[0],
        _field("device", "设备类型", "Device type", "select", choices=("desktop", "mobile")),
    ),
    "tavily": (
        _field("search_depth", "搜索深度", "Search depth", "select", choices=tuple(_TAVILY_SEARCH_DEPTHS),
               choice_labels={
                   depth: {
                       "zh": f"{depth}（{credits} 积分）",
                       "zh-Hant": f"{depth}（{credits} 點）",
                       "en": f"{depth} ({credits} {'credit' if credits == 1 else 'credits'})",
                   }
                   for depth, credits in _TAVILY_SEARCH_DEPTHS.items()
               }),
        _field("topic", "搜索主题", "Topic", "select", choices=("general", "news", "finance")),
        _field("time_range", "时间范围", "Time range", "select", choices=("day", "week", "month", "year")),
        *_DOMAINS,
        _field("include_answer", "生成答案", "Generate an answer", "select", choices=("basic", "advanced"),
               choice_labels=_NONE_CHOICE),
        _field("include_raw_content", "附带网页正文", "Include page content", "select", choices=("markdown", "text"),
               choice_labels=_NONE_CHOICE),
    ),
    "firecrawl": (
        _COUNTRY, _field("location", "搜索地理位置", "Search location"),
        _field("tbs", "时间筛选（例如 qdr:w）", "Time filter (e.g. qdr:w)"),
        _field("category", "搜索类别", "Result category", "select", choices=("research", "pdf")),
        *_DOMAINS,
    ),
    "context": (
        _COUNTRY, *_DOMAINS,
        _field("freshness", "时间范围", "Time range", "select",
               choices=("last_24_hours", "last_week", "last_month", "last_year")),
    ),
    "olostep": (*_DOMAINS, _field("fast_mode", "快速搜索", "Fast search", "boolean")),
    "searchapi": _GOOGLE_LOCALE,
    "serpapi": (*_GOOGLE_LOCALE, _field("tbs", "时间筛选（例如 qdr:w）", "Time filter (e.g. qdr:w)"),
                _field("safe", "安全搜索", "Safe search", "select", choices=("active", "off"))),
    "searxng": (
        _field("language", "搜索语言（例如 zh-CN）", "Search language (e.g. en)"),
        _field("categories", "搜索分类（逗号分隔）", "Categories (comma-separated)"),
        _field("engines", "搜索引擎（逗号分隔）", "Search engines (comma-separated)"),
        _field("time_range", "时间范围", "Time range", "select", choices=("day", "month", "year")),
        _field("safesearch", "安全搜索级别（0 至 2）", "Safe search level (0 to 2)", "integer", minimum=0, maximum=2),
    ),
    "keenable": (_FRESHNESS, _SUMMARY, _field("site", "限定域名", "Restrict to domain"),
                 _field("snippet_max_length", "摘要字符上限", "Snippet character limit", "integer",
                        minimum=0, maximum=10000)),
}

FETCH_FIELDS = {
    "olostep": (
        _COUNTRY,
        _field("wait_before_scraping", "渲染等待时间（毫秒）", "Render wait (milliseconds)", "integer",
               minimum=0, maximum=10000),
        _field("format", "正文格式", "Content format", "select", choices=("markdown", "text")),
    ),
    "serpapi": (
        _field("no_cache", "跳过缓存", "Bypass cached results", "boolean"),
        _field("device", "设备类型", "Device type", "select", choices=("desktop", "tablet", "mobile")),
        _field("include_tags", "保留的 CSS 选择器", "CSS selectors to keep"),
        _field("exclude_tags", "排除的 CSS 选择器", "CSS selectors to remove"),
    ),
    "tavily": (
        _field("extract_depth", "提取深度", "Extraction depth", "select", choices=("basic", "advanced")),
        _field("format", "正文格式", "Content format", "select", choices=("markdown", "text")),
        _field("timeout", "提取超时（秒）", "Extraction timeout (seconds)", "integer", minimum=1, maximum=60),
    ),
}

_LEGACY_SEARCH_OPTIONS = {
    "tavily": ("search_depth",),
    "zhipu": ("search_engine", "content_size"),
    "anysearch": ("zone", "language"),
    "searxng": ("language", "categories"),
}


def as_dict(value):
    return value if isinstance(value, dict) else {}


def string(value):
    return value.strip() if isinstance(value, str) else ""


def config_block(config, namespace):
    return as_dict(as_dict(config.get("tools")).get(namespace))


def provider_list(raw):
    if isinstance(raw, str):
        raw = raw.split(",")
    return [string(value).lower() for value in raw if string(value)] if isinstance(raw, list) else []


def accounts(block, providers):
    """Ignore unknown or malformed records in a manually edited config."""
    return {
        account_id: value
        for account_id, value in as_dict(block.get("accounts")).items()
        if isinstance(account_id, str) and ACCOUNT_ID.fullmatch(account_id)
        and isinstance(value, dict) and value.get("provider") in providers and value["provider"] != "direct"
    }


def provider_defaults(block, provider):
    return as_dict(as_dict(block.get("provider_settings")).get(provider))


def fields(namespace, provider):
    source = SEARCH_FIELDS if namespace == "web_search" else FETCH_FIELDS
    return source.get(provider, ())


def clean_options(namespace, provider, raw, *, strict=False):
    if not isinstance(raw, dict):
        if strict:
            raise ValueError("Parameters must be an object.")
        return {}
    result = {}
    schema = {field["key"]: field for field in fields(namespace, provider)}
    for key, value in raw.items():
        field = schema.get(key)
        if not field:
            if strict:
                raise ValueError(f"Unsupported parameter: {key}")
            continue
        if value is None or value == "" or value == []:
            continue
        kind = field["type"]
        if kind in ("select", "text"):
            valid = isinstance(value, str) and 0 < len(value.strip()) <= 1024
            if valid:
                value = value.strip()
                if namespace == "web_search" and provider == "context" and key == "freshness" and value == "last_day":
                    value = "last_24_hours"
                valid = kind == "text" or value in field["choices"]
        elif kind == "boolean":
            valid = isinstance(value, bool)
        elif kind == "integer":
            valid = type(value) is int and field["min"] <= value <= field["max"]
        else:
            valid = isinstance(value, list) and len(value) <= 100
            if valid:
                valid = all(isinstance(item, str) and 0 < len(item.strip()) <= 253 for item in value)
            if valid:
                value = [item.strip() for item in value]
        if valid:
            result[key] = value
        elif strict:
            raise ValueError(f"Invalid value for {key}.")
    if namespace == "web_search" and provider == "firecrawl" and all(result.get(key) for key in ("include_domains", "exclude_domains")):
        if strict:
            raise ValueError("Firecrawl accepts either included or excluded domains per account.")
        result.pop("exclude_domains")
    return result


def settings_options(namespace, block, provider, record, *, legacy):
    if "options" in record or not legacy or namespace != "web_search":
        return clean_options(namespace, provider, record.get("options"))
    values = {key: string(block.get(f"{provider}_{key}")) for key in _LEGACY_SEARCH_OPTIONS.get(provider, ())}
    for key in ("search_depth", "search_engine", "content_size", "zone"):
        if key in values:
            values[key] = values[key].lower()
    return clean_options(namespace, provider, values)


def http_url(value):
    try:
        url = urlsplit(value)
        port = url.port
        return (url.scheme in ("http", "https") and bool(url.hostname) and port != 0
                and not any(char.isspace() for char in value)
                and not (url.username or url.password or url.query or url.fragment))
    except ValueError:
        return False


def display_http_url(value):
    """Show an instance address without URL credentials or query parameters."""
    try:
        url = urlsplit(value)
        public_url = url._replace(netloc=url.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()
    except ValueError:
        return ""
    return public_url if http_url(public_url) else ""


ACCOUNT_FAILURE_STATUSES = (401, 402, 429, 432, 433)
