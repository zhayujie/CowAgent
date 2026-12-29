"""Bare URLs keep their characters when a reply is rendered for Telegram."""

import pytest

from channel.telegram.telegram_markdown import to_telegram_html


@pytest.mark.parametrize("url", [
    "https://github.com/a/b/blob/main/pkg/__init__.py",
    "https://example.com/_next_/app.js",
    "https://example.com/~~old~~/a",
    "https://example.com/?a=_x_&amp;b=1",
])
def test_markers_inside_a_bare_url_stay_as_written(url):
    source = url.replace("&amp;", "&")
    assert to_telegram_html(f"See {source} for __it__") == f"See {url} for <b>it</b>"


def test_bare_url_as_link_label():
    url = "https://example.com/__init__.py"
    assert to_telegram_html(f"**[{url}]({url})**") == f'<b><a href="{url}">{url}</a></b>'


@pytest.mark.parametrize("marker,tag", [("**", "b"), ("__", "b"), ("*", "i"), ("_", "i"), ("~~", "s")])
def test_emphasis_around_a_bare_url_is_rendered(marker, tag):
    url = "https://example.com/a_b"
    assert to_telegram_html(f"{marker}{url}{marker} ok") == f"<{tag}>{url}</{tag}> ok"
    assert to_telegram_html(f"{marker}see {url}{marker}") == f"<{tag}>see {url}</{tag}>"


def test_text_right_after_a_bare_url_is_still_formatted():
    assert to_telegram_html("https://example.com/a，**重点**") == "https://example.com/a，<b>重点</b>"
    assert to_telegram_html("https://example.com/a**重点**") == "https://example.com/a<b>重点</b>"
