"""image_search reports the API's error text when the error field is a plain string."""
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent.tools.image_search import ImageSearch  # noqa: E402
from agent.tools.image_search import image_search as module  # noqa: E402
from agent.tools.web_search import web_search  # noqa: E402


def _response(body):
    resp = MagicMock()
    resp.status_code = 200
    resp.json = lambda: body
    resp.text = json.dumps(body)
    return resp


@pytest.mark.parametrize("error, expected", [
    ("search service is temporarily unavailable", "search service is temporarily unavailable"),
    ({"code": "oops", "message": "search service is temporarily unavailable"}, "oops"),
])
def test_error_text_reaches_the_result(monkeypatch, error, expected):
    for target in (module, web_search):
        monkeypatch.setattr(target, "conf", lambda: {"deepseek_api_key": "test-key"})
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    with patch.object(module.requests, "post", return_value=_response({"error": error})):
        result = ImageSearch({"cwd": os.getcwd()}).execute_tool({"query": "cat"})

    assert result.status == "error"
    assert expected in result.result
    assert "search service is temporarily unavailable" in result.result
    assert "has no attribute" not in result.result
