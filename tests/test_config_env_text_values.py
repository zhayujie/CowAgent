# encoding:utf-8
"""An environment override for a text setting keeps the text, also when it looks like a number."""

import os
import shutil
import sys
import tempfile
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import config as config_module


def _load_with_env(**env):
    data_dir = tempfile.mkdtemp(prefix="cow-env-text-")
    previous = config_module.config
    try:
        with patch.dict(os.environ, {"COW_DATA_DIR": data_dir, **env}, clear=False):
            config_module.load_config()
            return config_module.conf()
    finally:
        config_module.config = previous
        shutil.rmtree(data_dir, ignore_errors=True)


@pytest.mark.parametrize("value", [
    "123456", "0", "007", "-5", "1.10", "1e5", "12e45678", "1_234", "0x10", "3j", "12,34", "{}",
])
@pytest.mark.parametrize("name", ["OPEN_AI_API_KEY", "WEB_PASSWORD", "WECHATMP_TOKEN"])
def test_text_settings_keep_the_value_as_typed(name, value):
    assert _load_with_env(**{name: value}).get(name.lower()) == value


@pytest.mark.parametrize("name, value, expected", [
    ("WEB_PASSWORD", "'123456'", "123456"),
    ("WEB_PASSWORD", "None", None),
    ("TEXT_TO_VOICE", "False", False),
    ("TEXT_TO_VOICE", "true", True),
    ("CHANNEL_TYPE", "['feishu', 'dingtalk']", ["feishu", "dingtalk"]),
])
def test_other_literals_in_text_settings_are_unchanged(name, value, expected):
    assert _load_with_env(**{name: value}).get(name.lower()) == expected


@pytest.mark.parametrize("name, value, expected", [
    ("REQUEST_TIMEOUT", "90", 90),
    ("TEMPERATURE", "0.5", 0.5),
    ("CLOUD_PORT", "8080", 8080),
    ("SPEECH_RECOGNITION", "False", False),
    ("SINGLE_CHAT_PREFIX", "['bot', '@bot']", ["bot", "@bot"]),
    ("REASONING_EFFORT_BY_MODEL", "{'openai:gpt-5': 'low'}", {"openai:gpt-5": "low"}),
])
def test_other_settings_are_still_converted(name, value, expected):
    assert _load_with_env(**{name: value}).get(name.lower()) == expected
