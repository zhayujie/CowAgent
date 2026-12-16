"""Vision calls to GPT-5.x / o-series models send max_completion_tokens."""

import pytest

import models.chatgpt.chat_gpt_bot as chatgpt_module


class _RecordingClient:
    def __init__(self):
        self.sent = None

    def chat_completions(self, **kwargs):
        self.sent = kwargs
        return {"choices": [{"message": {"content": "a cat"}}]}


class _ImageContext(dict):
    def __init__(self, image_path, model):
        super().__init__(gpt_model=model)
        self.content = str(image_path)


def _run(tmp_path, monkeypatch, model):
    image = tmp_path / "upload.png"
    image.write_bytes(b"not-a-real-image")
    monkeypatch.setattr(chatgpt_module, "conf", lambda: {})
    bot = chatgpt_module.ChatGPTBot.__new__(chatgpt_module.ChatGPTBot)
    bot._bot_type = ""
    bot._http_client = _RecordingClient()
    bot._use_responses_for_plain_calls = lambda: False
    reply = bot.reply_image(_ImageContext(image, model))
    assert reply.type.name == "TEXT"
    return bot._http_client.sent


@pytest.mark.parametrize("model", ["gpt-5.4", "gpt-5-mini", "o3", "o4-mini"])
def test_reasoning_models_use_max_completion_tokens(tmp_path, monkeypatch, model):
    sent = _run(tmp_path, monkeypatch, model)
    assert "max_tokens" not in sent
    assert sent["max_completion_tokens"] == 1000


def test_other_models_keep_max_tokens(tmp_path, monkeypatch):
    sent = _run(tmp_path, monkeypatch, "gpt-4o")
    assert sent["max_tokens"] == 1000
    assert "max_completion_tokens" not in sent
