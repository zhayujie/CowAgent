# encoding:utf-8
"""qwen4-* models must route to the multimodal-generation endpoint.

Regression test for zhayujie/CowAgent#4507: `MULTIMODAL_MODEL_PREFIXES` did not
cover the qwen4 series, so `qwen4-max` was sent to the text Generation endpoint
and the gateway rejected it with "InvalidParameter - url error".
"""
import os
import sys
import types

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


def test_qwen4_models_are_routed_to_multimodal():
    from models.dashscope.dashscope_bot import DashscopeBot

    assert DashscopeBot._is_multimodal_model("qwen4-max") is True
    assert DashscopeBot._is_multimodal_model("qwen4-plus") is True
    assert DashscopeBot.model_supports_vision("qwen4-max") is True


def test_existing_text_models_are_not_multimodal():
    from models.dashscope.dashscope_bot import DashscopeBot

    assert DashscopeBot._is_multimodal_model("qwen-max") is False
    assert DashscopeBot._is_multimodal_model("qwen-plus") is False
