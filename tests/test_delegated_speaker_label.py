"""A delegated turn comes from a peer Agent, not the human user.

Delegated tasks are stored under the same ``user`` role the human uses, with a
``Delegated by Agent '<name>' (...)`` header.  Memory summaries labelled every
user-role message 用户, which taught the model that the delegating Agent was the
human.  The label must name the peer Agent instead, and the delegated prompt
must say so explicitly.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.memory.summarizer import MemoryFlushManager, _speaker_label
from agent.tools.agent_delegate.agent_delegate import delegated_prompt

DELEGATED = "Delegated by Agent 'Research' (research).\n\nTask:\ncollect facts"


def test_speaker_label_for_a_plain_user_message():
    assert _speaker_label("hello there") == "用户"


def test_speaker_label_names_the_delegating_agent():
    label = _speaker_label(DELEGATED)

    assert "Research" in label
    assert not label.startswith("用户")


def test_speaker_label_accepts_curly_and_straight_quotes():
    plain = _speaker_label("Delegated by Agent 'Research' (research).\n\nTask:\nx")
    curly = _speaker_label("Delegated by Agent ‘Research’ (research).\n\nTask:\nx")

    assert "Research" in plain and "Research" in curly


def test_conversation_format_labels_a_delegated_turn_as_the_peer(tmp_path):
    manager = MemoryFlushManager(tmp_path)
    messages = [
        {"role": "user", "content": DELEGATED},
        {"role": "assistant", "content": "done"},
        {"role": "user", "content": "real human question"},
    ]

    text = manager._format_conversation_for_summary(messages)

    lines = text.splitlines()
    assert lines[0].startswith("Research（")
    assert "非用户" in lines[0]
    assert "用户: real human question" in text


def test_fallback_summary_labels_a_delegated_turn_as_the_peer(tmp_path):
    messages = [
        {"role": "user", "content": DELEGATED},
        {"role": "assistant", "content": "found three facts"},
    ]

    summary = MemoryFlushManager._extract_summary_fallback(messages)

    first_line = summary.splitlines()[0]
    assert first_line.startswith("- Research（")
    assert "非用户" in first_line
    assert "found three facts" in summary


def test_delegated_prompt_says_the_sender_is_not_the_user():
    prompt = delegated_prompt("Research", "research", "do X")

    assert "peer Agent, NOT the user" in prompt
    assert "do X" in prompt
