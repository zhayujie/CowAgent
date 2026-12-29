"""Qianfan web search has to honor the date-range form of ``freshness``.

The tool schema offers ``"2025-01-01..2025-02-01"`` next to the named tokens
and lists qianfan among the backends that honor it, but the qianfan backend
only translated the named tokens. A range was dropped, so the search ran with
no time filter at all.
"""
import json
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from agent.tools.web_search import WebSearch
from agent.tools.web_search import web_search as web_search_module


def _ok_response():
    resp = MagicMock()
    resp.status_code = 200
    resp.json = lambda: {"references": []}
    resp.text = json.dumps({"references": []})
    resp.headers = {}
    return resp


def _sent_payload(freshness):
    tool = WebSearch()
    with patch.object(web_search_module, "_get_api_key", return_value="k"), \
            patch.object(web_search_module.requests, "post", return_value=_ok_response()) as post:
        result = tool._search_qianfan("q", 10, freshness)
    assert result.status == "success"
    return post.call_args[1]["json"]


def test_date_range_becomes_page_time_filter():
    payload = _sent_payload("2025-01-01..2025-02-01")
    assert payload.get("search_filter") == {
        "range": {"page_time": {"gte": "2025-01-01", "lte": "2025-02-01"}}
    }


def test_named_token_still_works():
    payload = _sent_payload("oneWeek")
    page_time = payload["search_filter"]["range"]["page_time"]
    assert set(page_time) == {"gte", "lt"}


def test_no_filter_for_nolimit_or_malformed_range():
    for freshness in ("noLimit", "", "someday", "2025-02-01..2025-01-01", "2025-01-01..", "2025-13-01..2025-12-31"):
        assert "search_filter" not in _sent_payload(freshness), freshness
