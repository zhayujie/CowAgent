# encoding:utf-8
"""Browser scroll distance comes from `amount`, never from `timeout`."""

import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.browser.browser_service import BrowserService
from agent.tools.browser.browser_tool import BrowserTool


@pytest.mark.parametrize("args, expected", [
    ({"direction": "down", "timeout": 10000}, 500),
    ({"direction": "down", "amount": 250, "timeout": 10000}, 250),
    ({"direction": "down", "amount": None}, 500),
    ({"direction": None, "amount": None}, 500),
])
def test_scroll_distance(args, expected):
    tool = BrowserTool({})
    tool._service = MagicMock()
    tool._service.scroll.return_value = {"scrolled": "down", "scrollY": 0, "scrollHeight": 9000}

    assert tool._do_scroll(args).status == "success"
    assert tool._service.scroll.call_args.kwargs.get("amount", 500) == expected


@pytest.mark.parametrize("raw_direction", [None, "", "  ", "DOWN"])
def test_scroll_null_or_blank_direction_defaults_to_down(raw_direction):
    tool = BrowserTool({})
    stub = MagicMock()
    stub.take_notices.return_value = []
    stub.scroll.return_value = {
        "scrolled": "down",
        "amount": 500,
        "moved": True,
        "target": "page",
        "position": 500,
        "max": 2000,
        "scrollX": 0,
        "scrollY": 500,
        "scrollHeight": 2500,
    }
    tool._service = stub
    tool._check_engine_ready = lambda: None
    tool._check_memory_budget = lambda: None

    result = tool.execute_tool({"action": "scroll", "direction": raw_direction, "amount": None})

    assert result.status == "success", result.result
    assert stub.scroll.call_args.kwargs["direction"] == "down"
    assert stub.scroll.call_args.kwargs["amount"] == 500
    assert result.result.startswith("Scrolled down in the page:")


def test_scroll_invalid_non_null_amount_is_still_rejected():
    tool = BrowserTool({})
    tool._check_engine_ready = lambda: None
    tool._check_memory_budget = lambda: None

    result = tool.execute_tool({"action": "scroll", "direction": "down", "amount": "abc"})

    assert result.status == "error"
    assert "amount must be an integer" in result.result


def test_service_do_scroll_defaults_null_direction_and_amount():
    svc = BrowserService.__new__(BrowserService)
    page = MagicMock()
    page.evaluate.side_effect = [
        [1280, 720],
        {"page": {"pos": 0, "max": 1000, "x": 0, "y": 0, "height": 1720}},
        {"page": {"pos": 500, "max": 1000, "x": 0, "y": 500, "height": 1720}},
    ]
    svc._current_page = MagicMock(return_value=page)

    result = svc._do_scroll(None, None)

    assert result["scrolled"] == "down"
    assert result["amount"] == 500
    assert result["moved"] is True
    page.mouse.wheel.assert_called_once_with(0, 500)


def test_schema_advertises_amount():
    assert "amount" in BrowserTool.params["properties"]
