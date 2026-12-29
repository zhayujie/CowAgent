# encoding:utf-8

"""Live transcription over the LinkAI model API."""

from typing import Callable, Optional

from common.utils import apply_client_source, apply_cloud_user
from config import conf
from voice.live import Transcriber
from voice.relay_asr import relay_factory

LIVE_MODELS = ("qwen-audio-3.1-asr-flash-message", "doubao-asr-2.0")


def factory(hotwords: dict) -> Optional[Callable[[], Transcriber]]:
    api_key = (conf().get("linkai_api_key") or "").strip()
    if not api_key:
        return None
    headers = {"Authorization": f"Bearer {api_key}"}
    apply_client_source(headers)
    # Read here: the connection is opened on a thread that knows no user.
    apply_cloud_user(headers)
    api_base = (conf().get("linkai_api_base") or "https://api.link-ai.tech").rstrip("/")
    return relay_factory(f"{api_base}/v1", headers, LIVE_MODELS, hotwords)
