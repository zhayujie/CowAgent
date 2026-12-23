# encoding:utf-8
"""A feed's headlines and summaries survive when they are wrapped in CDATA."""
import io

import pytest
import requests

from agent.tools.web_fetch.web_fetch import WebFetch

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title><![CDATA[Daily Tech]]></title>
<item>
<title><![CDATA[Typhoon lands tonight]]></title>
<description><![CDATA[<p>Coastal lines cancel <b>12</b> trains.</p>]]></description>
</item>
<item>
<title>Plain headline</title>
<description>Plain summary</description>
</item>
</channel></rss>"""


def _fetch(monkeypatch, body, content_type):
    response = requests.Response()
    response.status_code = 200
    response.url = "https://example.com/feed"
    response.headers["Content-Type"] = content_type
    response.raw = io.BytesIO(body.encode("utf-8"))
    monkeypatch.setattr(WebFetch, "_safe_get", staticmethod(lambda url, **kwargs: response))
    result = WebFetch().execute({"url": response.url})
    assert result.status == "success", result.result
    return [line for line in result.result.splitlines() if line]


@pytest.mark.parametrize("content_type", ["application/rss+xml; charset=utf-8", "text/xml; charset=utf-8"])
def test_feed_keeps_text_wrapped_in_cdata(monkeypatch, content_type):
    assert _fetch(monkeypatch, FEED, content_type) == [
        "Title: Daily Tech",
        "Content:",
        "Daily Tech",
        "Typhoon lands tonight",
        "Coastal lines cancel 12 trains.",
        "Plain headline",
        "Plain summary",
    ]


def test_html_page_still_ignores_cdata(monkeypatch):
    # Browsers treat it as a comment in HTML.
    page = "<title>Page</title><p>Shown</p><![CDATA[<p>Hidden</p>]]>"
    assert _fetch(monkeypatch, page, "text/html; charset=utf-8") == ["Title: Page", "Content:", "Page", "Shown"]
