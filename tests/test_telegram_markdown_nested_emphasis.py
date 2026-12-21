"""Bold and italic that start or end together must come out as nested tags.

Each emphasis style is replaced by its own pass, so ``***Note:***`` became
``<b><i>Note:</b></i>``. Telegram rejects a message whose tags cross, and the
channel then resends the whole chunk as plain text: one such phrase left the
raw markers on everything around it.
"""
from html.parser import HTMLParser
from itertools import product

import pytest

from channel.telegram.telegram_markdown import to_telegram_html


class _NestingChecker(HTMLParser):
    """Applies Telegram's rule: an end tag must match the last open tag."""

    def __init__(self):
        super().__init__()
        self.opened = []
        self.crossed = False

    def handle_starttag(self, tag, attrs):
        self.opened.append(tag)

    def handle_endtag(self, tag):
        if not self.opened or self.opened.pop() != tag:
            self.crossed = True


def _is_nested(rendered):
    checker = _NestingChecker()
    checker.feed(rendered)
    checker.close()
    return not checker.crossed and not checker.opened


@pytest.mark.parametrize("source, expected", [
    ("***Note:*** read this", "<b><i>Note:</i></b> read this"),
    ("- ***重点***：说明", "• <b><i>重点</i></b>：说明"),
    ("### ***Title***", "<b><b><i>Title</i></b></b>"),
    ("***`code`***", "<b><i><code>code</code></i></b>"),
    ("***[docs](https://x.y)***", '<b><i><a href="https://x.y">docs</a></i></b>'),
    ("**bold and *both***", "<b>bold and <i>both</i></b>"),
    ("***Note:** all italic*", "<i><b>Note:</b> all italic</i>"),
])
def test_bold_and_italic_sharing_a_marker_run_are_nested(source, expected):
    assert to_telegram_html(source) == expected


@pytest.mark.parametrize("source, expected", [
    ("***both* then bold**", "<b><i>both</i> then bold</b>"),
    ("*italic and **both***", "<i>italic and <b>both</b></i>"),
    ("**a *b* c** and *d **e** f*", "<b>a <i>b</i> c</b> and <i>d <b>e</b> f</i>"),
    ("**a****b**", "<b>a</b><b>b</b>"),
    ("**2 * 3** = 6", "<b>2 * 3</b> = 6"),
    ("**all *.py** and *.js and **more**", "<b>all *.py</b> and *.js and <b>more</b>"),
])
def test_emphasis_that_already_rendered_is_unchanged(source, expected):
    assert to_telegram_html(source) == expected


@pytest.mark.parametrize("source, expected", [
    ("**a ~~b** c~~", "<b>a ~~b</b> c~~"),
    ("**use _a** or b_", "<b>use _a</b> or b_"),
])
def test_overlapping_markers_stay_as_written(source, expected):
    assert to_telegram_html(source) == expected


def test_emphasis_tags_never_cross():
    tokens = ["*", "**", "***", "~~", "_", "a", " b"]
    for parts in product(tokens, repeat=5):
        source = "".join(parts)
        assert _is_nested(to_telegram_html(source)), source
