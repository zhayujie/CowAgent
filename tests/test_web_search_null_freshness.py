"""An explicit null freshness searches with the default "noLimit".

The key is present, so ``args.get("freshness", "noLimit")`` returned None and
bocha and linkai were sent ``"freshness": null``.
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


class TestNullFreshness(unittest.TestCase):

    def _search(self, provider, args, reply):
        tool = WebSearch({})
        with patch.object(tool, "_resolve_provider", lambda requested: provider), \
                patch.object(web_search_module, "_get_api_key", lambda name: "k"), \
                patch.object(web_search_module.requests, "post", return_value=_resp(reply)) as post:
            result = tool.execute_tool(args)
        self.assertEqual(result.status, "success", result.result)
        return post.call_args.kwargs["json"]

    def test_bocha_null_freshness_sends_no_limit(self):
        payload = self._search("bocha", {"query": "q", "freshness": None},
                               {"code": 200, "data": {"webPages": None}})
        self.assertEqual(payload["freshness"], "noLimit")

    def test_linkai_null_freshness_sends_no_limit(self):
        payload = self._search("linkai", {"query": "q", "freshness": None},
                               {"success": True, "data": {"webPages": {"value": []}}})
        self.assertEqual(payload["args"]["freshness"], "noLimit")

    def test_a_given_freshness_is_still_sent(self):
        payload = self._search("bocha", {"query": "q", "freshness": "oneWeek"},
                               {"code": 200, "data": {"webPages": None}})
        self.assertEqual(payload["freshness"], "oneWeek")


if __name__ == "__main__":
    unittest.main()
