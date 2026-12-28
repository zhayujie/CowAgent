# encoding:utf-8

"""Live transcription over the CowAgent model API."""

from typing import Callable, Optional

from models.cowagent_provider import resolve_cowagent_credentials
from voice.live import Transcriber
from voice.relay_asr import relay_factory

LIVE_MODELS = ("qwen-audio-3.1-asr-flash-message", "seed-asr-2.0")


def factory(hotwords: dict) -> Optional[Callable[[], Transcriber]]:
    api_key, api_base = resolve_cowagent_credentials()
    if not api_key:
        return None
    return relay_factory(api_base, {"Authorization": f"Bearer {api_key}"}, LIVE_MODELS, hotwords)
