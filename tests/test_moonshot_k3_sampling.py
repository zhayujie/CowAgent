# encoding:utf-8
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class _Response:
    status_code = 200

    def json(self):
        return {
            "usage": {"total_tokens": 2, "completion_tokens": 1},
            "choices": [{"message": {"content": "title"}}],
        }


@pytest.mark.parametrize("model", ["kimi-k3.2-flash", "kimi-k3", "kimi-k3.1-pro"])
def test_reply_text_omits_sampling_params_for_kimi_k3(monkeypatch, model):
    from models.moonshot import moonshot_bot
    from models.session_manager import Session

    captured = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        captured["body"] = json
        return _Response()

    monkeypatch.setattr(moonshot_bot.requests, "post", fake_post)
    bot = moonshot_bot.MoonshotBot.__new__(moonshot_bot.MoonshotBot)
    bot.args = {"model": model, "temperature": 0.3, "top_p": 1.0}
    session = Session("s", system_prompt="")
    session.messages = [{"role": "user", "content": "hi"}]

    result = bot.reply_text(session)

    assert result["content"] == "title"
    assert captured["body"]["model"] == model
    assert "temperature" not in captured["body"]
    assert "top_p" not in captured["body"]
