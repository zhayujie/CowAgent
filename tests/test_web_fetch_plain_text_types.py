# encoding:utf-8
"""Text formats other than HTML and XML come back as served, not run through the page parser."""
import io

import pytest
import requests

from agent.tools.web_fetch.web_fetch import WebFetch

MARKDOWN = "# Notes\n\n```java\nList<String> names;\n    if (a < b) {}\n```\n"
CSV = "name,city\nAda,New  York\n"


def _fetch(monkeypatch, body, content_type, url="https://example.com/export"):
    response = requests.Response()
    response.status_code = 200
    response.url = url
    response.headers["Content-Type"] = content_type
    response.raw = io.BytesIO(body.encode("utf-8"))
    monkeypatch.setattr(WebFetch, "_safe_get", staticmethod(lambda url, **kwargs: response))
    result = WebFetch().execute({"url": url})
    assert result.status == "success", result.result
    return result.result


@pytest.mark.parametrize(
    "body, content_type",
    [
        (MARKDOWN, "text/markdown; charset=utf-8"),
        (CSV, "text/csv; charset=utf-8"),
        (MARKDOWN, "text/plain; charset=utf-8"),
    ],
)
def test_plain_text_types_are_returned_unchanged(monkeypatch, body, content_type):
    assert _fetch(monkeypatch, body, content_type) == "Title: Untitled\n\nContent:\n" + body


def test_html_page_is_still_extracted(monkeypatch):
    page = "<title>Page</title><p>Shown</p>"
    assert _fetch(monkeypatch, page, "text/html; charset=utf-8") == "Title: Page\n\nContent:\nPage\nShown"
