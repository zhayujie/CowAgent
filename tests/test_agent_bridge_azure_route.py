# encoding:utf-8
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def _fake_conf(**values):
    settings = {
        "use_linkai": False,
        "linkai_api_key": "",
        "bot_type": "",
        "use_azure_chatgpt": True,
    }
    settings.update(values)
    fake = MagicMock()
    fake.get.side_effect = lambda key, default=None: settings.get(key, default)
    return fake


class TestAgentBridgeAzureRouting(unittest.TestCase):
    """use_azure_chatgpt must route Agent mode to the Azure bot, as Bridge does."""

    def _resolve(self, model_name, **values):
        from bridge.agent_bridge import AgentLLMModel

        model = AgentLLMModel.__new__(AgentLLMModel)
        with patch("bridge.agent_bridge.conf", return_value=_fake_conf(**values)):
            return AgentLLMModel._resolve_bot_type(model, model_name)

    def test_azure_deployment_routes_to_azure_bot(self):
        from common import const

        self.assertEqual(self._resolve("gpt-4o"), const.CHATGPTONAZURE)
        self.assertEqual(self._resolve("my-gpt-deployment"), const.CHATGPTONAZURE)

    def test_vendor_prefix_still_wins_over_azure(self):
        from common import const

        # Bridge.__init__ applies the vendor rules after use_azure_chatgpt.
        self.assertEqual(self._resolve("deepseek-chat"), const.DEEPSEEK)
        self.assertEqual(self._resolve("claude-sonnet-4-6"), const.CLAUDEAPI)

    def test_configured_bot_type_wins_over_azure(self):
        from common import const

        self.assertEqual(self._resolve("gpt-4o", bot_type=const.OPENAI), const.OPENAI)

    def test_without_azure_stays_openai(self):
        from common import const

        self.assertEqual(self._resolve("gpt-4o", use_azure_chatgpt=False), const.OPENAI)


if __name__ == "__main__":
    unittest.main()
