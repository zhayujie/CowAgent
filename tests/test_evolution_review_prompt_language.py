from agent.evolution.prompts import build_review_user_message
from common import i18n


def test_review_summary_follows_transcript_with_interface_fallback(monkeypatch):
    monkeypatch.setattr(i18n, "is_zh", lambda: True)
    msg = build_review_user_message("User: Always answer in short bullets.")

    assert "Write the summary in the language the user speaks in the transcript." in msg
    assert "Only if that is unclear, use: 中文" in msg
    assert "The summary should preferably be written in:" not in msg


def test_review_summary_fallback_for_english_interface(monkeypatch):
    monkeypatch.setattr(i18n, "is_zh", lambda: False)
    msg = build_review_user_message("User: 以后回答都用简短的要点。")

    assert "Write the summary in the language the user speaks in the transcript." in msg
    assert "Only if that is unclear, use: English" in msg
