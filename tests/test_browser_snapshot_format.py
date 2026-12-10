"""How snapshot attributes and scroll results are worded for the model.

The page side is covered against a real browser in test_browser_snapshot_native.py.
"""

from unittest.mock import MagicMock

import pytest

from agent.tools.browser.browser_service import _flatten_tree
from agent.tools.browser.browser_tool import BrowserTool


def test_long_image_addresses_keep_the_file_name():
    url = "https://cdn.example.com/" + "a" * 100 + "/kitten-1080.jpg"
    line = _flatten_tree({"tag": "img", "src": url, "alt": "cat"})[0]
    assert line.startswith('img src="https://cdn.example.com/')
    assert 'kitten-1080.jpg" alt="cat"' in line
    assert len(line) < 120


def test_inline_images_show_only_their_type():
    line = _flatten_tree({"tag": "img", "src": "data:image/png;base64," + "A" * 5000})[0]
    assert line == 'img src="data:image/png;base64,..."'


def test_read_only_fields_are_marked():
    line = _flatten_tree({"tag": "input", "ref": 4, "type": "text", "readonly": True})[0]
    assert line == '[4] input type="text" readonly'


def _scroll(result, **args):
    tool = BrowserTool({})
    tool._service = MagicMock()
    tool._service.scroll.return_value = result
    return tool._do_scroll({"direction": "down", **args}).result, tool._service.scroll.call_args.kwargs


@pytest.mark.parametrize("result, expected", [
    ({"moved": True, "target": "<div#list>", "position": 400, "max": 2700},
     "Scrolled down in <div#list>: now at 400/2700 px."),
    ({"moved": True, "target": "page", "position": 900, "max": 900},
     "Scrolled down in the page: now at 900/900 px. Reached the end."),
    ({"moved": False, "target": "page", "position": 900, "max": 900},
     "Nothing scrolled: the page is already at the end (900/900 px)."),
])
def test_scroll_says_what_moved(result, expected):
    message, _ = _scroll({"scrolled": "down", **result})
    assert message == expected


def test_scroll_with_nothing_scrollable_points_at_ref():
    message, _ = _scroll({"scrolled": "down", "moved": False, "target": "page", "position": 0, "max": 0})
    assert "pass its ref or selector" in message


def test_scroll_passes_its_target_through():
    _, kwargs = _scroll({"scrolled": "down", "moved": True, "target": "page", "position": 1, "max": 9},
                        ref=7)
    assert kwargs["ref"] == 7 and kwargs["selector"] is None
