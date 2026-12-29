"""Aliyun TTS must keep the spaces between words.

``AliVoice.textToVoice`` strips characters the service cannot read before
sending the text, but its whitelist had no whitespace, so "How are you" was
sent as "Howareyou" and an English (or mixed) reply was read as one long word.
"""
from voice.ali import ali_voice


def _voice():
    voice = ali_voice.AliVoice.__new__(ali_voice.AliVoice)
    voice.api_url_text_to_voice = "https://example.invalid/tts"
    voice.app_key = "appkey"
    voice.get_valid_token = lambda: "token-id"
    return voice


def _sent_text(monkeypatch, text):
    sent = []

    def _tts(url, text, appkey, token):
        sent.append(text)
        return "/tmp/reply.wav"

    monkeypatch.setattr(ali_voice, "text_to_speech_aliyun", _tts)
    _voice().textToVoice(text)
    assert len(sent) == 1
    return sent[0]


def test_spaces_between_english_words_are_kept(monkeypatch):
    assert _sent_text(monkeypatch, "How are you today") == "How are you today"


def test_mixed_text_keeps_its_spaces(monkeypatch):
    assert _sent_text(monkeypatch, "我在用 CowAgent 聊天") == "我在用 CowAgent 聊天"


def test_unsupported_symbols_are_still_removed(monkeypatch):
    assert _sent_text(monkeypatch, "**你好**😀") == "你好"


def test_line_breaks_are_kept(monkeypatch):
    assert _sent_text(monkeypatch, "Hello\nworld") == "Hello\nworld"
