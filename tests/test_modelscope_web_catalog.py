# encoding:utf-8
"""ModelScope integration in the web model-management catalogs."""

from channel.web.api.models import ModelsHandler
from channel.web.core.providers import PROVIDER_MODELS
from common import const


def test_modelscope_catalog_and_late_fallback_order():
    meta = PROVIDER_MODELS["modelscope"]
    assert meta["api_key_field"] == "modelscope_api_key"
    assert meta["api_base_key"] == "modelscope_base_url"
    assert meta["api_base_default"] == "https://api-inference.modelscope.cn/v1"
    assert meta["api_base_placeholder"] == "https://...../v1"
    assert meta["models"] == const.MODELSCOPE_MODEL_LIST
    # The vendor modal preselects models[0]; it must match the bot's runtime
    # default so the UI hint and the actual request agree.
    assert const.MODELSCOPE_MODEL_LIST[0] == const.MODELSCOPE_QWEN38_27B

    provider_ids = list(PROVIDER_MODELS)
    assert provider_ids.index("mimo") < provider_ids.index("modelscope")
    assert provider_ids.index("modelscope") < provider_ids.index("cowagent")
    assert provider_ids.index("modelscope") < provider_ids.index("linkai")

    vision_ids = list(ModelsHandler._VISION_PROVIDER_MODELS)
    image_ids = list(ModelsHandler._IMAGE_PROVIDER_MODELS)
    assert vision_ids.index("mimo") < vision_ids.index("modelscope")
    assert vision_ids.index("modelscope") < vision_ids.index("cowagent")
    assert vision_ids.index("modelscope") < vision_ids.index("linkai")
    assert image_ids.index("minimax") < image_ids.index("modelscope")
    assert image_ids.index("modelscope") < image_ids.index("cowagent")
    assert image_ids.index("modelscope") < image_ids.index("linkai")

    vision_order = [pid for pid, _key, _model in ModelsHandler._VISION_AUTO_ORDER]
    image_order = [pid for pid, _model in ModelsHandler._IMAGE_AUTO_ORDER]
    assert vision_order.index("modelscope") == vision_order.index("mimo") + 1
    assert image_order.index("cowagent") == image_order.index("modelscope") + 1
    assert ModelsHandler._IMAGE_PROVIDER_MODELS["modelscope"] == [
        "Qwen/Qwen-Image-2.1-Turbo",
        "Qwen/Qwen-Image-Edit",
        "Qwen/Qwen-Image-Edit-2511",
    ]
    assert ModelsHandler._VISION_PROVIDER_MODELS["modelscope"] == [
        const.MODELSCOPE_QWEN38_27B,
        "Qwen/Qwen4-35B-A3B",
        "Qwen/Qwen3.5-27B",
        "deepseek-ai/DeepSeek-V4.1-Flash-1017",
    ]


def test_chat_capability_uses_modelscope_bot_type_without_dashscope_inference():
    capability = ModelsHandler._chat_capability({
        "bot_type": "modelscope",
        "use_linkai": False,
        "model": const.MODELSCOPE_QWEN38_27B,
    })

    assert capability["current_provider"] == "modelscope"
