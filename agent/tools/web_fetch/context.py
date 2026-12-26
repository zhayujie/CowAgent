"""Authenticated Context.dev scraping for public web pages."""

import json
import re
from urllib.parse import unquote, urlparse

import requests

from agent.tools.utils.url_safety import validate_url_safe
from common.media_download import read_response

SCRAPE_URL = "https://api.context.dev/v1/web/scrape"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_SECRET_PATH = re.compile(
    r"/(?:(?:access[_-]?)?token|secret|password|(?:api[_-]?)?key|auth|webhooks?|reset|invite|signature)(?:/|$)",
    re.IGNORECASE,
)


def validate_target(url: str, key: str):
    """Only disclose plain public page URLs to the scrape service."""
    if not isinstance(url, str) or len(url) > 8192:
        raise ValueError
    parsed = urlparse(url)
    decoded = unquote(url)
    host = (parsed.hostname or "").rstrip(".").lower()
    if (parsed.scheme not in ("http", "https") or not host or parsed.port == 0
            or parsed.username is not None or "%" in parsed.netloc or not parsed.netloc.isascii()
            or host == "localhost" or host.endswith((".localhost", ".local", ".internal"))
            or any(c.isspace() or not c.isprintable() for c in url)
            or any(c in decoded for c in "\\?#;=%") or _SECRET_PATH.search(decoded)
            or (key and (key in url or key in decoded))):
        raise ValueError
    validate_url_safe(url)


def _check_status(response, **kwargs):
    # Requests prepares the next redirect (including reading its body) even
    # with allow_redirects=False. Stop that before it can bypass the byte cap.
    if response.status_code != 200:
        response.close()
        raise requests.HTTPError(response=response)


def scrape(url: str, key: str):
    with requests.Session() as session:
        # Never let ambient netrc credentials replace the configured bearer.
        session.trust_env = False
        response = session.post(
            SCRAPE_URL, json={"url": url, "formats": {"markdown": True}},
            headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
            stream=True, timeout=(10, 30), allow_redirects=False,
            hooks={"response": _check_status},
        )
        body = read_response(response, MAX_RESPONSE_BYTES, max_seconds=60)

    data = json.loads(body)
    markdown = data.get("markdown") if isinstance(data, dict) else None
    if not isinstance(markdown, dict):
        raise ValueError
    content = markdown.get("data")
    if "status" not in markdown and "success" not in markdown:
        raise ValueError
    if (markdown.get("status", "success") != "success" or markdown.get("success", True) is not True
            or markdown.get("error") or data.get("status", "success") != "success"
            or data.get("success", True) is not True or data.get("error")
            or data.get("partial", False) is not False or markdown.get("requested", True) is not True
            or not isinstance(content, str) or not content.strip() or "\x00" in content):
        raise ValueError
    metadata = data.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ValueError
    for source in (data, metadata, markdown):
        for field in ("url", "finalUrl", "final_url"):
            if field in source and source[field] != url:
                validate_target(source[field], key)
    title = metadata.get("title") or data.get("title") or "Untitled"
    if not isinstance(title, str) or "\x00" in title:
        raise ValueError
    return title.replace(key, "[REDACTED]"), content.replace(key, "[REDACTED]")
