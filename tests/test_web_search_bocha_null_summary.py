"""An explicit null summary is sent to bocha as false, not null.

The key is present, so ``args.get("summary", False)`` returned None, and
``_search_bocha`` put it into the request body as ``"summary": null``.
"""
import unittest
from unittest.mock import MagicMock, patch

from agent.tools.web_search import web_search as web_search_module
from agent.tools.web_search.web_search import WebSearch


def _resp(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    return resp


class TestBochaNullSummary(unittest.TestCase):

    def _payload(self, args):
        tool = WebSearch({})
        with patch.object(tool, "_resolve_provider", lambda requested: "bocha"), \
                patch.object(web_search_module, "_get_api_key", lambda name: "k"), \
                patch.object(web_search_module.requests, "post",
                             return_value=_resp({"code": 200, "data": {"webPages": None}})) as post:
            result = tool.execute_tool(args)
        self.assertEqual(result.status, "success", result.result)
        return post.call_args.kwargs["json"]

    def test_null_summary_is_sent_as_false(self):
        self.assertIs(self._payload({"query": "q", "summary": None})["summary"], False)

    def test_true_summary_is_still_sent(self):
        self.assertIs(self._payload({"query": "q", "summary": True})["summary"], True)


if __name__ == "__main__":
    unittest.main()
