# encoding:utf-8
import os
import sys
import types
from http import HTTPStatus

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if "dashscope" not in sys.modules:
    fake_dashscope = types.ModuleType("dashscope")
    fake_generation_models = types.SimpleNamespace(
        qwen_turbo="qwen-turbo",
        qwen_plus="qwen-plus",
        qwen_max="qwen-max",
        bailian_v1="qwen-bailian-v1",
    )
    fake_dashscope.Generation = types.SimpleNamespace(Models=fake_generation_models)
    fake_dashscope.MultiModalConversation = object
    sys.modules["dashscope"] = fake_dashscope

import pytest

from models.dashscope import dashscope_bot as bot_module
from models.dashscope.dashscope_bot import DashscopeBot


class _FakeResponse:
    status_code = HTTPStatus.OK
    output = {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}
    usage = {"total_tokens": 3, "output_tokens": 1}


class _Recorder:
    def __init__(self):
        self.kwargs = None

    def call(self, *args, **kwargs):
        self.kwargs = kwargs
        return _FakeResponse()


@pytest.mark.parametrize("model_name", ["qwen-plus", "qwen3.7-plus"])
def test_reply_text_sends_configured_temperature_and_top_p(monkeypatch, model_name):
    settings = {"temperature": 0.2, "top_p": 0.5, "dashscope_api_key": "sk-test"}
    monkeypatch.setattr(bot_module, "conf", lambda: settings)
    monkeypatch.setattr(DashscopeBot, "_apply_base_url", staticmethod(lambda: None))
    monkeypatch.setattr(bot_module.dashscope, "api_key", None, raising=False)

    recorder = _Recorder()
    monkeypatch.setattr(bot_module, "MultiModalConversation", recorder)

    bot = DashscopeBot.__new__(DashscopeBot)
    bot.model_name = model_name
    bot.client = recorder
    session = types.SimpleNamespace(messages=[{"role": "user", "content": "hi"}])

    result = bot.reply_text(session)

    assert result["content"] == "ok"
    assert recorder.kwargs["temperature"] == 0.2
    assert recorder.kwargs["top_p"] == 0.5
