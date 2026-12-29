"""A page title reads as it does in a browser tab."""
import pytest

from agent.tools.web_fetch.web_fetch import WebFetch


@pytest.mark.parametrize(
    "html, expected",
    [
        ("<title>Tom &amp; Jerry&#39;s caf&eacute;</title>", "Tom & Jerry's caf\u00e9"),
        ("<title>\n    Release notes\n    | Docs\n</title>", "Release notes | Docs"),
        ("<title>&amp;lt;b&amp;gt; tag</title>", "&lt;b&gt; tag"),
        ("<title>  </title>", "Untitled"),
        ("<p>No title</p>", "Untitled"),
    ],
)
def test_page_title(html, expected):
    assert WebFetch._extract_title(html) == expected
