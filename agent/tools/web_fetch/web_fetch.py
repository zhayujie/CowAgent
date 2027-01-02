"""
Web Fetch tool - Fetch and extract readable content from web pages and remote files.

Supports:
- HTML web pages: extracts readable text content
- Document files (PDF, Word, TXT, Markdown, etc.): downloads to workspace/tmp and parses content
- Plain text downloads: prefers a declared HTTP charset, then detects the encoding
- DeepSeek Fetch backend (opt-in via tools.web_fetch.provider="deepseek"):
  returns the page as Markdown through DeepSeek's official Fetch API
  (https://api-docs.deepseek.com/guides/search)
- Olostep backend (opt-in via tools.web_fetch.provider="olostep"):
  returns the rendered page as Markdown through Olostep's Scrape API
  (https://docs.olostep.com/features/scrapes)
- SerpApi backend (opt-in via tools.web_fetch.provider="serpapi"):
  returns one page as Markdown through https://serpapi.com/extract-api
- TinyFish backend (opt-in via tools.web_fetch.provider="tinyfish"):
  returns the rendered page as Markdown through TinyFish Fetch
  (https://docs.tinyfish.ai/tinyfetch)
- Moli backend (opt-in via tools.web_fetch.provider="moli"):
  renders the page locally as Markdown with the Moli CLI
  (https://github.com/lexmount/moli)
"""

import codecs
import os
import re
import subprocess
import tempfile
import uuid
from html import unescape
from html.parser import HTMLParser
from typing import Dict, Any, Optional, Set
from urllib.parse import urlparse, unquote, urljoin

import requests

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.utils import serpapi, tinyfish
from agent.tools.utils.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES, truncate_head, format_size
from agent.tools.utils.url_safety import (
    validate_url_safe,
    safe_get,
    ssrf_protection_enabled,
)
from common.log import logger
from common.media_download import MediaTooLargeError, read_response, save_response
from common.pdf_text import pdf_page_text
from common.text_encoding import decode_text, is_certain
from config import conf


DEFAULT_TIMEOUT = 30
# A slow sender never trips the per-read timeout, so a page read is capped as a whole.
PAGE_READ_SECONDS = 60
# Olostep waits about 55s for a scrape before it answers HTTP 504, so the
# client waits a little longer than that to receive the 504.
OLOSTEP_TIMEOUT = 60
# Extract may spend 30s fetching the page before it can send the response.
SERPAPI_EXTRACT_READ_TIMEOUT = 35
# TinyFish Fetch is asked to give up on the page after 45s, so the client waits
# a little longer than that to receive the per-URL error.
TINYFISH_PAGE_TIMEOUT_MS = 45000
TINYFISH_READ_TIMEOUT = 55
MAX_FILE_SIZE = 50 * 1024 * 1024  # 50MB
# Moli waits up to DEFAULT_TIMEOUT for the page, so the outer process limit is
# longer to let it finish and report its own error.
MOLI_TIMEOUT = 60

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Accept": "*/*",
}

# Supported document file extensions
PDF_SUFFIXES: Set[str] = {".pdf"}
WORD_SUFFIXES: Set[str] = {".docx"}
TEXT_SUFFIXES: Set[str] = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".log"}
SPREADSHEET_SUFFIXES: Set[str] = {".xls", ".xlsx"}
PPT_SUFFIXES: Set[str] = {".ppt", ".pptx"}

ALL_DOC_SUFFIXES = PDF_SUFFIXES | WORD_SUFFIXES | TEXT_SUFFIXES | SPREADSHEET_SUFFIXES | PPT_SUFFIXES

# Content-Type prefix -> the suffix the payload is saved under. This is the one
# place that decides "this response is a document, not a web page": the binary
# check and the suffix lookup used to be separate lists, and
# `application/msword` (Word 97-2003 .doc) matched neither -- so it fell through
# to the HTML path and was decoded as a page, returning mojibake with a success
# status. A suffix absent from ALL_DOC_SUFFIXES means "a document we recognise
# but cannot parse", and the caller says so rather than guessing.
DOCUMENT_CONTENT_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml": ".docx",
    "application/vnd.ms-word": ".doc",
    "application/msword": ".doc",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml": ".xlsx",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/vnd.openxmlformats-officedocument.presentationml": ".pptx",
}

# The generic "unknown binary" type. Anything else that is not a document we
# recognise is a page as far as this tool knows.
GENERIC_BINARY_CONTENT_TYPE = "application/octet-stream"


def _match_document_content_type(content_type: str) -> str:
    """The suffix *content_type* declares, or "" when it is not a document type."""
    ct_lower = (content_type or "").lower()
    for ct_prefix, suffix in DOCUMENT_CONTENT_TYPES.items():
        if ct_prefix in ct_lower:
            return suffix
    return ""


# How an HTML page starts; a BOM, an XML declaration and comments may come first.
_HTML_START_RE = re.compile(
    rb"(?:\xef\xbb\xbf)?\s*(?:<\?xml[^>]*>\s*)?(?:<!--.*?-->\s*)*<(?:!doctype\s+html|html)\b",
    re.IGNORECASE | re.DOTALL,
)


def _is_html_page(content_type: str, start: bytes) -> bool:
    """Whether a response is a page. Some servers label plain files text/html, so look inside too."""
    return "html" in (content_type or "").lower() and _HTML_START_RE.match(start) is not None


_CHARSET_RE = re.compile(r'charset\s*=\s*["\']?\s*([\w\-]+)', re.IGNORECASE)
_META_CHARSET_RE = re.compile(rb'<meta[^>]+charset\s*=\s*["\']?\s*([\w\-]+)', re.IGNORECASE)
_META_HTTP_EQUIV_RE = re.compile(
    rb'<meta[^>]+http-equiv\s*=\s*["\']?Content-Type["\']?[^>]+content\s*=\s*["\'][^"\']*charset=([\w\-]+)',
    re.IGNORECASE,
)

# Charset labels that browsers decode with a superset codec, per the WHATWG
# Encoding Standard (https://encoding.spec.whatwg.org/#names-and-labels).
# Pages rely on the superset (gb2312 pages use GBK characters, ISO-8859-1
# pages use windows-1252 quotes), and Python's narrower codec garbles them.
# All of the standard's labels for these encodings are listed, including ones
# Python doesn't know at all, such as x-sjis and windows-874.
_BROWSER_CHARSETS = {
    label: codec
    for codec, labels in (
        ("gb18030", "chinese csgb2312 csiso58gb231280 gb2312 gb_2312 gb_2312-80 gbk iso-ir-58 x-gbk"),
        ("cp932", "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis"),
        ("cp949", "cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989 ksc5601 "
                  "ksc_5601 windows-949"),
        ("big5hkscs", "big5 big5-hkscs cn-big5 csbig5 x-x-big5"),
        ("cp1252", "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 iso-ir-100 iso8859-1 "
                   "iso88591 iso_8859-1 iso_8859-1:1987 l1 latin1 us-ascii windows-1252 x-cp1252"),
        ("cp1254", "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9 iso_8859-9:1989 "
                   "l5 latin5 windows-1254 x-cp1254"),
        ("cp874", "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874"),
    )
    for label in labels.split()
}


def _tools_web_fetch_conf() -> dict:
    """Return the tools.web_fetch config block (dict-like)."""
    tools_cfg = conf().get("tools") or {}
    if not isinstance(tools_cfg, dict):
        return {}
    block = tools_cfg.get("web_fetch") or {}
    return block if isinstance(block, dict) else {}


def _conf_str(value, default: str = "") -> str:
    """A stripped string config value; non-strings (hand-edited JSON) and blanks give ``default``."""
    return (value.strip() if isinstance(value, str) else "") or default


def _fetch_provider() -> str:
    """The fetch backend: "direct" (default, fetch and parse locally),
    or an explicitly selected Markdown provider: DeepSeek, Olostep, SerpApi,
    TinyFish or Moli. Unknown values fail loudly so a typo never silently
    changes backends."""
    provider = _conf_str(_tools_web_fetch_conf().get("provider"), "direct").lower()
    if provider not in ("direct", "deepseek", "olostep", "serpapi", "tinyfish", "moli"):
        raise ValueError(
            f"Unknown tools.web_fetch.provider {provider!r}; "
            "expected 'direct', 'deepseek', 'olostep', 'serpapi', 'tinyfish' or 'moli'"
        )
    return provider


def _deepseek_api_key() -> str:
    """The DeepSeek model key, which the Fetch API also accepts."""
    key = _conf_str(conf().get("deepseek_api_key"), "")
    return key or os.environ.get("DEEPSEEK_API_KEY", "").strip()


def _olostep_api_key() -> str:
    """The Olostep key of the web_search provider, which the Scrape API also accepts."""
    tools_cfg = conf().get("tools") or {}
    block = tools_cfg.get("web_search") or {} if isinstance(tools_cfg, dict) else {}
    key = _conf_str(block.get("olostep_api_key") if isinstance(block, dict) else "", "")
    return key or os.environ.get("OLOSTEP_API_KEY", "").strip()


def _extract_charset_from_content_type(content_type: str) -> Optional[str]:
    """Extract charset from Content-Type header value."""
    m = _CHARSET_RE.search(content_type)
    return m.group(1) if m else None


def _extract_charset_from_html_meta(raw_bytes: bytes) -> Optional[str]:
    """Extract charset from HTML <meta> tags in the first few KB of raw bytes."""
    m = _META_CHARSET_RE.search(raw_bytes)
    if m:
        return m.group(1).decode("ascii", errors="ignore")
    m = _META_HTTP_EQUIV_RE.search(raw_bytes)
    if m:
        return m.group(1).decode("ascii", errors="ignore")
    return None


def _browser_charset(label: str) -> str:
    """The codec a browser decodes a charset label with, or the label itself."""
    return _BROWSER_CHARSETS.get(label.lower(), label)


def _decode_text_download(data: bytes, charset: Optional[str]) -> str:
    """Decode a text file with its declared charset, or as the read tool would."""
    declared = []
    # As in a browser, a byte order mark wins over the declared charset.
    if charset and not data.startswith((codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec = _BROWSER_CHARSETS.get(charset.lower())
        # Downloads with a legacy label are often UTF-8 anyway, and the browser
        # codec would read much of that as garbage, so UTF-8 goes first. Real
        # legacy text is rarely valid UTF-8.
        declared = ["utf-8", codec] if codec else [charset]
    for encoding in declared:
        try:
            return data.decode(encoding)
        except (UnicodeError, LookupError):
            continue

    try:
        text, encoding = decode_text(data)
        if is_certain(data, encoding):
            return text
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    # With this little to go on, GBK is the better guess.
    try:
        return data.decode("gbk")
    except UnicodeDecodeError:
        return text


def _get_url_suffix(url: str) -> str:
    """Extract file extension from URL path, ignoring query params."""
    path = unquote(urlparse(url).path)
    return os.path.splitext(path)[-1].lower()


def _is_document_url(url: str) -> bool:
    """Check if URL points to a downloadable document file."""
    suffix = _get_url_suffix(url)
    return suffix in ALL_DOC_SUFFIXES


def _parse_content_length(response: requests.Response) -> int:
    """Content-Length as a non-negative int, or 0 when absent or malformed."""
    try:
        return max(int(response.headers.get("Content-Length", 0)), 0)
    except (TypeError, ValueError):
        return 0


def _unwrap_cdata(markup: str) -> str:
    """Replace each CDATA section with its content.

    Feeds usually wrap headlines and summaries in them, and HTMLParser drops
    them silently as unknown declarations.
    """
    head, *sections = markup.split("<![CDATA[")
    return head + "".join(section.replace("]]>", "", 1) for section in sections)


# Stands in for a <pre> block while the text around it is normalized. Page text
# can't contain it: the parser drops NUL characters, as browsers do.
_PRE_MARK = "\0"


class _PageTextParser(HTMLParser):
    """Keep text and block boundaries without treating quoted attributes as text.

    The text of each <pre> block is kept as written, in ``pre_blocks``, and
    ``parts`` holds _PRE_MARK in its place. Images become Markdown images when
    their source resolves to an http(s) URL against ``base_url``.
    """

    _BLOCK_TAGS = frozenset({
        "address", "article", "aside", "blockquote", "caption", "center",
        "dd", "details", "dialog", "div", "dl", "dt", "fieldset", "figcaption",
        "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section",
        "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    })

    def __init__(self, base_url: str = ""):
        # Decode character references once, in text rather than in markup.
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden_tags = []
        self.pre_blocks = []
        self.pre_parts = []
        self.pre_depth = 0
        self.base_url = base_url
        self.seen_base_href = False
        self.seen_images = set()

    def handle_starttag(self, tag, attrs):
        # Templates may nest and contain scripts, styles and placeholder images.
        if tag in ("script", "style", "template"):
            self.hidden_tags.append(tag)
        if self.hidden_tags:
            return
        if tag == "br" or tag in self._BLOCK_TAGS:
            self._line_break(forced=tag == "br")
        elif tag == "base" and not self.seen_base_href:
            attributes = dict(attrs)
            if "href" in attributes:
                self.seen_base_href = True
                try:
                    base = urljoin(self.base_url, (attributes["href"] or "").strip())
                    parsed = urlparse(base)
                except ValueError:
                    return
                if parsed.scheme in ("http", "https") and parsed.hostname:
                    self.base_url = base
        elif tag == "img" and not self.pre_depth:
            self._image(dict(attrs))
        if tag == "pre":
            self.pre_depth += 1

    def _image(self, attrs):
        # Tracking pixels carry no content.
        if (attrs.get("width") or "").strip() in ("0", "1") or (attrs.get("height") or "").strip() in ("0", "1"):
            return
        # Lazy-loaded images keep the real source in a data attribute.
        src = next((v.strip() for v in (attrs.get("src"), attrs.get("data-src"), attrs.get("data-original"))
                    if v and v.strip() and not v.strip().lower().startswith("data:")), "")
        if not src:
            return
        try:
            url = urljoin(self.base_url, src) if self.base_url else src
            scheme = urlparse(url).scheme
        except ValueError:
            return
        if scheme not in ("http", "https") or url in self.seen_images:
            return
        self.seen_images.add(url)
        alt = re.sub(r"[\[\]\s]+", " ", attrs.get("alt") or "").strip()
        url = url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        self.parts.append(f"![{alt}]({url})")

    def handle_endtag(self, tag):
        if self.hidden_tags:
            if tag == self.hidden_tags[-1]:
                self.hidden_tags.pop()
        elif tag in self._BLOCK_TAGS:
            if tag == "pre" and self.pre_depth:
                self.pre_depth -= 1
                if not self.pre_depth:
                    self._end_pre()
            self._line_break()

    def handle_data(self, data):
        data = data.replace(_PRE_MARK, "")
        if data and not self.hidden_tags:
            (self.pre_parts if self.pre_depth else self.parts).append(data)

    def close(self):
        super().close()
        if self.pre_depth:  # an unclosed <pre> runs to the end of the page
            self.pre_depth = 0
            self._end_pre()

    def _line_break(self, forced=False):
        if not self.pre_depth:
            self.parts.append("\n")
        elif forced or (self.pre_parts and not self.pre_parts[-1].endswith("\n")):
            # Inside <pre>, a block starts a new line but doesn't add a blank one.
            self.pre_parts.append("\n")

    def _end_pre(self):
        # As in browsers, CRLF and CR are newlines and the newline right after <pre>
        # is skipped; other leading blank lines and the trailing whitespace go too.
        text = re.sub(r"\r\n?", "\n", "".join(self.pre_parts))
        text = re.sub(r"^\s*\n", "", text).rstrip()
        self.pre_parts = []
        if text:
            self.pre_blocks.append(text)
            self.parts.append(_PRE_MARK)


class WebFetch(BaseTool):
    """Tool for fetching web pages and remote document files"""

    name: str = "web_fetch"
    external_content: bool = True
    description: str = (
        "Fetch content from a http/https URL. For web pages, extracts readable text. "
        "For document files (PDF, Word, TXT, Markdown, Excel, PPT), downloads and parses the file content. "
        "Supported file types: .pdf, .docx, .txt, .md, .csv, .xls, .xlsx, .ppt, .pptx"
    )

    params: dict = {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "The HTTP/HTTPS URL to fetch (web page or document file link)"
            }
        },
        "required": ["url"]
    }

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        # `{"url": null}` has the key present, so the dict default never
        # applies; `or` also covers the explicit null.
        url = (args.get("url") or "").strip()
        if not url:
            return ToolResult.fail("Error: 'url' parameter is required")

        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return ToolResult.fail("Error: Invalid URL (must start with http:// or https://)")

        # SSRF guard: reject URLs that resolve to private/loopback/link-local/
        # cloud-metadata addresses before any request is issued. Applies to
        # every backend, including those that send the URL to a third party.
        try:
            validate_url_safe(url)
        except ValueError as e:
            return ToolResult.fail(f"Error: {e}")

        try:
            provider = _fetch_provider()
        except ValueError as e:
            return ToolResult.fail(f"Error: {e}")

        if _is_document_url(url):
            result = self._fetch_document(url)
            if result is not None:
                return result
            # A page about the file, such as a README.md on GitHub: read it as a page.

        if provider == "deepseek":
            return self._fetch_deepseek(url)

        if provider == "olostep":
            return self._fetch_olostep(url)

        if provider == "serpapi":
            return self._fetch_serpapi(url)

        if provider == "tinyfish":
            return self._fetch_tinyfish(url)

        if provider == "moli":
            return self._fetch_moli(url)

        return self._fetch_webpage(url)

    # ---- DeepSeek Fetch backend ----

    def _fetch_deepseek(self, url: str) -> ToolResult:
        """Fetch a page as Markdown through DeepSeek's official Fetch API.

        Useful for pages the direct backend cannot render (JS-heavy sites);
        billed per successful request, so it stays opt-in.
        """
        api_key = _deepseek_api_key()
        if not api_key:
            return ToolResult.fail(
                "Error: tools.web_fetch.provider is 'deepseek' but no DeepSeek API key is configured. "
                "Set deepseek_api_key or the DEEPSEEK_API_KEY environment variable."
            )

        from agent.tools.web_search.web_search import deepseek_tools_url
        endpoint = deepseek_tools_url(conf().get("deepseek_api_base"), "fetch")
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        logger.debug(f"[WebFetch] deepseek: url='{url}'")
        try:
            resp = requests.post(endpoint, headers=headers, json={"url": url}, timeout=DEFAULT_TIMEOUT)
        except requests.Timeout:
            return ToolResult.fail(f"Error: DeepSeek Fetch request timed out after {DEFAULT_TIMEOUT}s")
        except requests.ConnectionError:
            return ToolResult.fail("Error: Failed to connect to DeepSeek Fetch API")
        except Exception as e:
            logger.error(f"[WebFetch] DeepSeek Fetch unexpected error: {e}", exc_info=True)
            return ToolResult.fail(f"Error: DeepSeek Fetch failed - {str(e)}")

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid DeepSeek API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: DeepSeek API — insufficient balance. Top up at https://platform.deepseek.com")
        if resp.status_code == 403:
            return ToolResult.fail("Error: DeepSeek Fetch rejected the URL (security policy).")
        if resp.status_code == 404:
            return ToolResult.fail(f"Error: DeepSeek Fetch could not retrieve usable content for URL: {url}")
        if resp.status_code == 429:
            return ToolResult.fail("Error: DeepSeek Fetch API rate limit reached (5 QPS per account).")
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: DeepSeek Fetch API returned HTTP {resp.status_code}: {resp.text[:200]}")

        data = resp.json()
        # Business-level errors use the OpenAI-compatible {"error": {...}}
        # envelope, with param always null.
        if isinstance(data, dict) and data.get("error"):
            err = data["error"] or {}
            return ToolResult.fail(f"Error: DeepSeek Fetch returned {err.get('code')}: {err.get('message', '')}")

        title = data.get("title") or "Untitled"
        content = data.get("content") or ""
        if not content.strip():
            return ToolResult.fail(f"Error: DeepSeek Fetch returned no content for URL: {url}")
        return ToolResult.success(f"Title: {title}\n\nContent:\n{content}")

    # ---- Olostep backend ----

    def _fetch_olostep(self, url: str) -> ToolResult:
        """Fetch a page as Markdown through Olostep's Scrape API.

        Olostep renders the page in a browser, so it also reads JS-heavy
        sites the direct backend cannot; billed per scrape, so it stays opt-in.
        """
        api_key = _olostep_api_key()
        if not api_key:
            return ToolResult.fail(
                "Error: tools.web_fetch.provider is 'olostep' but no Olostep API key is configured. "
                "Set tools.web_search.olostep_api_key or the OLOSTEP_API_KEY environment variable."
            )

        endpoint = "https://api.olostep.com/v1/scrapes"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {"url_to_scrape": url, "formats": ["markdown"]}
        logger.debug(f"[WebFetch] olostep: url='{url}'")
        try:
            resp = requests.post(endpoint, headers=headers, json=payload, timeout=OLOSTEP_TIMEOUT)
        except requests.Timeout:
            return ToolResult.fail(f"Error: Olostep scrape request timed out after {OLOSTEP_TIMEOUT}s")
        except requests.ConnectionError:
            return ToolResult.fail("Error: Failed to connect to Olostep API")
        except Exception as e:
            logger.error(f"[WebFetch] Olostep scrape unexpected error: {e}", exc_info=True)
            return ToolResult.fail(f"Error: Olostep scrape failed - {str(e)}")

        if resp.status_code == 401:
            return ToolResult.fail("Error: Invalid Olostep API key.")
        if resp.status_code == 402:
            return ToolResult.fail("Error: Olostep API key is invalid or out of credits. Check https://www.olostep.com/dashboard")
        if resp.status_code == 429:
            return ToolResult.fail("Error: Olostep API rate limit reached.")
        if resp.status_code == 504:
            return ToolResult.fail(
                f"Error: Olostep could not finish scraping in time; the page may be slow or blocked. "
                f"Retrying may help. URL: {url}"
            )
        if resp.status_code != 200:
            return ToolResult.fail(f"Error: Olostep API returned HTTP {resp.status_code}: {resp.text[:200]}")

        result = (resp.json() or {}).get("result") or {}
        title = (result.get("page_metadata") or {}).get("title") or "Untitled"
        content = result.get("markdown_content") or ""
        if not content.strip():
            return ToolResult.fail(f"Error: Olostep returned no content for URL: {url}")
        return ToolResult.success(f"Title: {title}\n\nContent:\n{content}")

    def _fetch_serpapi(self, url: str) -> ToolResult:
        key = serpapi.api_key(conf())
        try:
            data = serpapi.request_json({"engine": "extract", "url": url}, key,
                                        connect_timeout=DEFAULT_TIMEOUT, read_timeout=SERPAPI_EXTRACT_READ_TIMEOUT,
                                        max_bytes=MAX_FILE_SIZE, read_seconds=PAGE_READ_SECONDS)
        except serpapi.SerpApiError as e:
            return ToolResult.fail(f"Error: {e}")

        content = serpapi.text(data.get("markdown"), key)
        if not content.strip():
            return ToolResult.fail("Error: SerpApi Extract returned no Markdown.")
        info = data.get("page_information")
        info = info if isinstance(info, dict) else {}
        final_url = info.get("final_url")
        if final_url and final_url != url:
            if not isinstance(final_url, str):
                return ToolResult.fail("Error: Invalid SerpApi Extract final URL.")
            try:
                validate_url_safe(final_url)
            except ValueError:
                return ToolResult.fail("Error: SerpApi Extract final URL blocked by URL safety checks.")
        title = serpapi.text(info.get("title"), key)
        output = f"Title: {title.strip() or 'Untitled'}\n\nContent:\n{content}"
        try:
            encoded = output.encode("utf-8")
        except UnicodeEncodeError:
            return ToolResult.fail("Error: Invalid Unicode in SerpApi Extract response.")
        if len(encoded) > DEFAULT_MAX_BYTES or output.count("\n") >= DEFAULT_MAX_LINES:
            marker = "\n[Content truncated]"
            # Markdown paragraphs can be a single long line. Keep a valid UTF-8
            # prefix of it rather than discarding the entire paragraph.
            prefix = encoded[:DEFAULT_MAX_BYTES - len(marker)].decode("utf-8", errors="ignore")
            output = "\n".join(prefix.split("\n", DEFAULT_MAX_LINES - 1)[:DEFAULT_MAX_LINES - 1]) + marker
        return ToolResult.success(output)

    def _fetch_tinyfish(self, url: str) -> ToolResult:
        """Fetch one page as Markdown through TinyFish Fetch, which renders
        JavaScript when the page needs it."""
        key = tinyfish.api_key(conf())
        payload = {"urls": [url], "format": "markdown", "per_url_timeout_ms": TINYFISH_PAGE_TIMEOUT_MS}
        try:
            data = tinyfish.request_json("POST", tinyfish.FETCH_URL, key, payload=payload,
                                         connect_timeout=DEFAULT_TIMEOUT, read_timeout=TINYFISH_READ_TIMEOUT,
                                         max_bytes=MAX_FILE_SIZE, read_seconds=PAGE_READ_SECONDS)
        except tinyfish.TinyFishError as e:
            return ToolResult.fail(f"Error: {e}")

        pages = data.get("results")
        page = pages[0] if isinstance(pages, list) and pages and isinstance(pages[0], dict) else None
        if page is None:
            # TinyFish Fetch answers 200 when a page cannot be read and lists
            # the reason in errors[] (e.g. page_not_found, timeout).
            errors = data.get("errors")
            first = errors[0] if isinstance(errors, list) and errors and isinstance(errors[0], dict) else {}
            reason = tinyfish.text(first.get("error"), key).strip()[:200] or "no content returned"
            return ToolResult.fail(f"Error: TinyFish could not fetch the page: {reason}")

        content = tinyfish.text(page.get("text"), key)
        if not content.strip():
            return ToolResult.fail("Error: TinyFish Fetch returned no content.")
        final_url = page.get("final_url")
        if final_url and final_url != url:
            if not isinstance(final_url, str):
                return ToolResult.fail("Error: Invalid TinyFish Fetch final URL.")
            try:
                validate_url_safe(final_url)
            except ValueError:
                return ToolResult.fail("Error: TinyFish Fetch final URL blocked by URL safety checks.")
        title = tinyfish.text(page.get("title"), key)
        output = f"Title: {title.strip() or 'Untitled'}\n\nContent:\n{content}"
        try:
            encoded = output.encode("utf-8")
        except UnicodeEncodeError:
            return ToolResult.fail("Error: Invalid Unicode in TinyFish Fetch response.")
        if len(encoded) > DEFAULT_MAX_BYTES or output.count("\n") >= DEFAULT_MAX_LINES:
            marker = "\n[Content truncated]"
            prefix = encoded[:DEFAULT_MAX_BYTES - len(marker)].decode("utf-8", errors="ignore")
            output = "\n".join(prefix.split("\n", DEFAULT_MAX_LINES - 1)[:DEFAULT_MAX_LINES - 1]) + marker
        return ToolResult.success(output)

    def _fetch_moli(self, url: str) -> ToolResult:
        """Render a page locally as Markdown with the Moli CLI.

        When SSRF protection is enabled (including a strict URL guard or guest
        request), use the direct guarded HTTP path: Moli makes its own requests,
        follows redirects and loads subresources, so the Python-side safety
        checks cannot validate every hop. Otherwise run the local CLI with host
        file access blocked and bounded time/output.
        """
        if ssrf_protection_enabled():
            logger.debug(f"[WebFetch] moli: using direct guarded path for url='{url}'")
            return self._fetch_webpage(url)

        cmd = [
            "moli", "fetch", "--dump", "markdown",
            "--block-host-file-access",
            "--wait", "networkidle",
            "--timeout-ms", str(DEFAULT_TIMEOUT * 1000),
            "--fail",
            url,
        ]
        logger.debug(f"[WebFetch] moli: url='{url}'")
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            try:
                completed = subprocess.run(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    timeout=MOLI_TIMEOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except FileNotFoundError:
                return ToolResult.fail(
                    "Error: Moli CLI ('moli') was not found on PATH. "
                    "Install it from https://github.com/lexmount/moli and try again."
                )
            except subprocess.TimeoutExpired:
                return ToolResult.fail(f"Error: Moli fetch timed out after {MOLI_TIMEOUT}s")
            except OSError as e:
                return ToolResult.fail(f"Error: Failed to run Moli CLI: {e}")

            if completed.returncode != 0:
                stderr_file.seek(0)
                stderr = stderr_file.read(4096).decode("utf-8", errors="replace")
                reason = next(
                    (line[len("Reason:"):].strip()[:200]
                     for line in stderr.splitlines() if line.startswith("Reason:")),
                    "",
                )
                if reason:
                    return ToolResult.fail(f"Error: Moli fetch failed: {reason}")
                return ToolResult.fail(f"Error: Moli fetch failed with exit code {completed.returncode}")

            stdout_file.seek(0)
            stdout = stdout_file.read(DEFAULT_MAX_BYTES + 1).decode("utf-8", errors="replace")

        if not stdout.strip():
            return ToolResult.fail(f"Error: Moli returned no content for URL: {url}")

        content = stdout.rstrip("\r\n")
        output = f"Content:\n{content}"
        encoded = output.encode("utf-8")
        if len(encoded) > DEFAULT_MAX_BYTES or output.count("\n") >= DEFAULT_MAX_LINES:
            marker = "\n[Content truncated]"
            prefix = encoded[:DEFAULT_MAX_BYTES - len(marker)].decode("utf-8", errors="ignore")
            output = "\n".join(prefix.split("\n", DEFAULT_MAX_LINES - 1)[:DEFAULT_MAX_LINES - 1]) + marker
        return ToolResult.success(output)

    # ---- Safe request helper ----

    @staticmethod
    def _safe_get(url: str, **kwargs) -> requests.Response:
        """Issue a GET request through the shared redirect-aware SSRF helper.

        Thin wrapper: it only injects this tool's own headers/timeout.
        ``agent.tools.utils.url_safety.safe_get`` disables auto-redirect and
        re-validates every hop, so a public URL cannot 3xx-bounce into a
        private, loopback, link-local or cloud-metadata address.

        Raises:
            ValueError: if any hop resolves to a non-public address.
        """
        kwargs.setdefault("headers", DEFAULT_HEADERS)
        kwargs.setdefault("timeout", DEFAULT_TIMEOUT)
        return safe_get(url, **kwargs)

    # ---- Web page fetching ----

    def _fetch_webpage(self, url: str) -> ToolResult:
        """Fetch and extract readable text from an HTML web page."""
        response = None
        try:
            parsed = urlparse(url)
            try:
                response = self._safe_get(url, stream=True)
                response.raise_for_status()
            except requests.Timeout:
                return ToolResult.fail(f"Error: Request timed out after {DEFAULT_TIMEOUT}s")
            except requests.ConnectionError:
                return ToolResult.fail(f"Error: Failed to connect to {parsed.netloc}")
            except requests.HTTPError as e:
                return ToolResult.fail(f"Error: HTTP {e.response.status_code} for URL: {url}")
            except ValueError as e:
                return ToolResult.fail(f"Error: {e}")
            except Exception as e:
                return ToolResult.fail(f"Error: Failed to fetch URL: {e}")

            content_type = response.headers.get("Content-Type", "")
            if self._is_binary_content_type(content_type) and not _is_document_url(url):
                return self._handle_download_by_content_type(url, response, content_type)

            content_length = _parse_content_length(response)
            if content_length > MAX_FILE_SIZE:
                return ToolResult.fail(
                    f"Error: File too large ({format_size(content_length)} > {format_size(MAX_FILE_SIZE)})"
                )

            try:
                body = read_response(response, MAX_FILE_SIZE, max_seconds=PAGE_READ_SECONDS)
            except MediaTooLargeError:
                return ToolResult.fail(
                    f"Error: File too large (>{format_size(MAX_FILE_SIZE)}), download aborted"
                )
            except requests.Timeout:
                return ToolResult.fail(f"Error: Reading {parsed.netloc} took longer than {PAGE_READ_SECONDS}s")
            # .content and .text decode these bytes instead of draining the spent stream.
            response._content = body
            response._content_consumed = True

            response.encoding = self._detect_encoding(response)
            html = response.text
            media_type = content_type.split(";", 1)[0].strip().lower()
            # Markdown, CSV and other text formats are returned as served: the
            # page parser drops anything shaped like a tag ("List<String>") and
            # collapses spacing and indentation.
            if media_type == "application/json" or (
                media_type.startswith("text/") and "html" not in media_type and "xml" not in media_type
            ):
                title = "Untitled"
                text = html
            else:
                if "xml" in media_type:
                    html = _unwrap_cdata(html)
                title = self._extract_title(html)
                text = self._extract_text(html, response.url or url)

            return ToolResult.success(f"Title: {title}\n\nContent:\n{text}")
        finally:
            if response is not None:
                response.close()

    # ---- Document fetching ----

    def _fetch_document(self, url: str, suffix: Optional[str] = None,
                        response: Optional[requests.Response] = None) -> Optional[ToolResult]:
        """Download or reuse a document response and extract its text content.

        Returns None when the URL answers with an HTML page instead of the file it names.
        """
        try:
            suffix = suffix or _get_url_suffix(url)
            parsed = urlparse(url)
            filename = self._extract_filename(url)
            if _get_url_suffix(url) not in ALL_DOC_SUFFIXES:
                filename += suffix
            tmp_dir = self._ensure_tmp_dir()

            local_path = os.path.join(tmp_dir, filename)
            logger.info(f"[WebFetch] Downloading document: {url} -> {local_path}")

            try:
                if response is None:
                    response = self._safe_get(url, stream=True)
                response.raise_for_status()

                content_length = _parse_content_length(response)
                if content_length > MAX_FILE_SIZE:
                    return ToolResult.fail(
                        f"Error: File too large ({format_size(content_length)} > {format_size(MAX_FILE_SIZE)})"
                    )

                save_response(response, local_path, MAX_FILE_SIZE, max_seconds=PAGE_READ_SECONDS)

            except MediaTooLargeError:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: File too large (>{format_size(MAX_FILE_SIZE)}), download aborted")
            except requests.Timeout:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: Download from {parsed.netloc} timed out after {DEFAULT_TIMEOUT}s")
            except requests.ConnectionError:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: Download from {parsed.netloc} failed: connection error")
            except requests.HTTPError as e:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: HTTP {e.response.status_code} for URL: {url}")
            except ValueError as e:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: {e}")
            except Exception as e:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: Failed to download file: {e}")

            content_type = response.headers.get("Content-Type", "")
            with open(local_path, "rb") as f:
                is_page = _is_html_page(content_type, f.read(4096))
            if is_page:
                self._cleanup_file(local_path)
                return None

            try:
                charset = _extract_charset_from_content_type(content_type)
                text = self._parse_document(local_path, suffix, charset=charset)
            except Exception as e:
                self._cleanup_file(local_path)
                return ToolResult.fail(f"Error: Failed to parse document: {e}")

            if not text or not text.strip():
                file_size = os.path.getsize(local_path)
                return ToolResult.success(
                    f"File downloaded to: {local_path} ({format_size(file_size)})\n"
                    f"No text content could be extracted. The file may contain only images or be encrypted."
                )

            truncation = truncate_head(text)
            result_text = truncation.content

            file_size = os.path.getsize(local_path)
            header = f"[Document: {filename} | Size: {format_size(file_size)} | Saved to: {local_path}]\n\n"

            if truncation.first_line_exceeds_limit:
                # Bound the slice before encoding and drop any incomplete final character.
                limit = truncation.max_bytes
                result_text = text[:limit].encode("utf-8")[:limit].decode("utf-8", errors="ignore")
                header += "[Content truncated: showing a partial first line]\n\n"
            elif truncation.truncated:
                header += f"[Content truncated: showing {truncation.output_lines} of {truncation.total_lines} lines]\n\n"

            return ToolResult.success(header + result_text)
        finally:
            if response is not None:
                response.close()

    def _parse_document(self, file_path: str, suffix: str, charset: Optional[str] = None) -> str:
        """Parse document file and return extracted text."""
        from common.office_text import is_legacy_office, legacy_office_message
        if is_legacy_office(file_path, suffix):
            raise ValueError(legacy_office_message(suffix))
        if suffix in PDF_SUFFIXES:
            return self._parse_pdf(file_path)
        elif suffix in WORD_SUFFIXES:
            return self._parse_word(file_path)
        elif suffix in TEXT_SUFFIXES:
            return self._parse_text(file_path, charset=charset)
        elif suffix in SPREADSHEET_SUFFIXES:
            return self._parse_spreadsheet(file_path)
        elif suffix in PPT_SUFFIXES:
            return self._parse_ppt(file_path)
        else:
            return self._parse_text(file_path)

    def _parse_pdf(self, file_path: str) -> str:
        """Extract text from PDF using pypdf."""
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ImportError("pypdf library is required for PDF parsing. Install with: pip install pypdf")

        reader = PdfReader(file_path)
        text_parts = []
        for page_num, page in enumerate(reader.pages, 1):
            page_text = pdf_page_text(page)
            if page_text.strip():
                text_parts.append(f"--- Page {page_num}/{len(reader.pages)} ---\n{page_text}")

        return "\n\n".join(text_parts)

    def _parse_word(self, file_path: str) -> str:
        """Extract text from Word documents (.docx)."""
        from common.office_text import docx_blocks
        return "\n\n".join(text for text in docx_blocks(file_path) if text.strip())

    def _parse_text(self, file_path: str, charset: Optional[str] = None) -> str:
        """Read plain text, trying a declared charset before detecting the encoding."""
        with open(file_path, "rb") as f:
            text = _decode_text_download(f.read(), charset)
        return text.replace("\r\n", "\n").replace("\r", "\n")

    def _parse_spreadsheet(self, file_path: str) -> str:
        """Extract text from Excel files (.xls/.xlsx)."""
        try:
            import openpyxl
        except ImportError:
            raise ImportError(
                "openpyxl library is required for .xlsx parsing. Install with: pip install openpyxl"
            )

        from common.office_text import spreadsheet_sheets
        result_parts = []
        with spreadsheet_sheets(file_path, openpyxl.load_workbook) as sheets:
            for name, sheet_rows in sheets:
                rows = [" | ".join(cells) for cells in sheet_rows if any(cells)]
                if rows:
                    result_parts.append(f"--- Sheet: {name} ---\n" + "\n".join(rows))

        return "\n\n".join(result_parts)

    def _parse_ppt(self, file_path: str) -> str:
        """Extract text from PowerPoint files (.ppt/.pptx)."""
        from common.office_text import pptx_slides
        slides = pptx_slides(file_path)
        text_parts = []

        for slide_num, slide_texts in enumerate(slides, 1):
            if slide_texts:
                text_parts.append(f"--- Slide {slide_num}/{len(slides)} ---\n" + "\n".join(slide_texts))

        return "\n\n".join(text_parts)

    # ---- Encoding detection ----

    @staticmethod
    def _detect_encoding(response: requests.Response) -> str:
        """Detect response encoding with priority: Content-Type header > HTML meta > chardet > utf-8.

        The detected label is mapped to the codec a browser decodes it with.
        """
        # 1. Check Content-Type header for explicit charset
        content_type = response.headers.get("Content-Type", "")
        charset = _extract_charset_from_content_type(content_type)
        if charset:
            return _browser_charset(charset)

        # 2. Scan raw bytes for HTML meta charset declaration
        raw = response.content[:4096]
        charset = _extract_charset_from_html_meta(raw)
        if charset:
            return _browser_charset(charset)

        # 3. Use apparent_encoding (chardet-based detection) if confident enough
        apparent = response.apparent_encoding
        if apparent:
            apparent_lower = apparent.lower()
            # Trust CJK / Windows encodings detected by chardet, including the Japanese
            # and Korean Windows code pages, which it names CP932 and CP949
            trusted_prefixes = ("utf", "gb", "big5", "euc", "shift_jis", "iso-2022", "windows", "ascii")
            trusted_names = ("cp932", "cp949")
            if apparent_lower in trusted_names or any(apparent_lower.startswith(p) for p in trusted_prefixes):
                return _browser_charset(apparent)

        # 4. Fallback
        return "utf-8"

    # ---- Helper methods ----

    def _ensure_tmp_dir(self) -> str:
        """Ensure workspace/tmp directory exists and return its path."""
        tmp_dir = os.path.join(self.cwd, "tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        return tmp_dir

    def _extract_filename(self, url: str) -> str:
        """Extract a safe filename from URL, with a short UUID prefix to avoid collisions."""
        path = urlparse(url).path
        basename = os.path.basename(unquote(path))
        if not basename or basename == "/":
            basename = "downloaded_file"
        # Sanitize: keep only safe chars
        basename = re.sub(r'[^\w.\-]', '_', basename)
        short_id = uuid.uuid4().hex[:8]
        return f"{short_id}_{basename}"

    @staticmethod
    def _cleanup_file(path: str):
        """Remove a file if it exists, ignoring errors."""
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    @staticmethod
    def _is_binary_content_type(content_type: str) -> bool:
        """Check if Content-Type indicates a binary/document response."""
        if _match_document_content_type(content_type):
            return True
        return GENERIC_BINARY_CONTENT_TYPE in (content_type or "").lower()

    def _handle_download_by_content_type(self, url: str, response: requests.Response, content_type: str) -> ToolResult:
        """Handle a URL that returned binary content instead of HTML."""
        detected_suffix = _match_document_content_type(content_type) or None

        if detected_suffix and detected_suffix in ALL_DOC_SUFFIXES:
            # Content-Type selects the parser, not a different network URL.
            # Reuse this response, including for signed or single-use downloads.
            return self._fetch_document(url, suffix=detected_suffix, response=response)
        response.close()
        return ToolResult.fail(f"Error: URL returned binary content ({content_type}), not a supported document type")

    # ---- HTML extraction ----

    @staticmethod
    def _extract_title(html: str) -> str:
        match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        # As in a browser tab: character references decoded, whitespace collapsed.
        title = " ".join(unescape(match.group(1)).split()) if match else ""
        return title or "Untitled"

    @staticmethod
    def _extract_text(html: str, base_url: str = "") -> str:
        parser = _PageTextParser(base_url)
        parser.feed(html)
        parser.close()
        text = "".join(parser.parts)
        text = re.sub(r"[^\S\n]+", " ", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        lines = [line.strip() for line in text.splitlines()]
        text = "\n".join(lines)
        # Code in <pre> keeps its indentation, spacing and blank lines.
        pre_blocks = iter(parser.pre_blocks)
        return re.sub(_PRE_MARK, lambda _: next(pre_blocks), text.strip())
