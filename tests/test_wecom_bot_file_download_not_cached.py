"""A wecom_bot file or video whose download failed must not be cached.

``WecomBotMessage.prepare()`` downloads lazily and only logs on failure, so
``content`` keeps pointing at the path the constructor reserved -- a file that
was never written. Caching it hands the agent an unreadable attachment on the
user's next message, and the user sees no error at all.

Sibling of ``test_wechat_attachment_download_not_cached.py`` (weixin, wechat_kf).
"""

import pytest

from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
from channel.file_cache import get_file_cache
from channel.wecom_bot import wecom_bot_channel as wbc
from channel.wecom_bot import wecom_bot_message as wbm

def _download_fails(url, aeskey):
    raise OSError("url expired")


CHANNEL_CLS = wbc.WecomBotChannel.__wrapped__
USER_ID = "user-1"
A_PDF = b"%PDF-1.7 payload"


@pytest.fixture
def agent_workspace(tmp_path):
    """Pin the tmp dir the message writes into, and start from an empty cache."""
    set_agent_registry(AgentRegistry([AgentProfile(id="w1", name="W", workspace=str(tmp_path))], "w1"))
    get_file_cache().clear(USER_ID)
    yield tmp_path
    get_file_cache().clear(USER_ID)
    # None, not the previous instance: an instance argument re-pins the
    # registry and would leak this workspace into the later tests.
    set_agent_registry(None)


def _channel(composed):
    """A channel with no socket and no config: _build_context needs neither."""
    channel = CHANNEL_CLS.__new__(CHANNEL_CLS)
    channel._compose_context = lambda ctype, content, **kwargs: composed.append(content) or None
    return channel


def _body(msgtype, msgid):
    media = {"url": "https://wecom.example.com/media", "aeskey": "k"}
    return {
        "msgtype": msgtype,
        "msgid": msgid,
        "from": {"userid": USER_ID},
        "aibotid": "bot-1",
        msgtype: media,
    }


def _text_body(msgid, content):
    return {
        "msgtype": "text",
        "msgid": msgid,
        "from": {"userid": USER_ID},
        "aibotid": "bot-1",
        "text": {"content": content},
    }


@pytest.mark.parametrize("msgtype", ["file", "video"])
def test_a_failed_download_is_not_cached(agent_workspace, monkeypatch, msgtype):
    monkeypatch.setattr(wbm, "_decrypt_media", _download_fails)

    assert _channel([])._build_context(_body(msgtype, "m-1"), is_group=False) is None
    assert get_file_cache().get(USER_ID) == [], "a path that was never written must not be cached"


def test_a_successful_download_is_still_cached(agent_workspace, monkeypatch):
    monkeypatch.setattr(wbm, "_decrypt_media", lambda url, aeskey: A_PDF)

    assert _channel([])._build_context(_body("file", "m-2"), is_group=False) is None
    cached = get_file_cache().get(USER_ID)
    assert [entry["type"] for entry in cached] == ["file"]
    assert cached[0]["path"].endswith(".pdf")


def test_the_next_question_carries_no_unreadable_attachment(agent_workspace, monkeypatch):
    monkeypatch.setattr(wbm, "_decrypt_media", _download_fails)
    composed = []
    channel = _channel(composed)

    channel._build_context(_body("file", "m-3"), is_group=False)
    assert get_file_cache().get(USER_ID) == []
    channel._build_context(_text_body("m-4", "what does it say?"), is_group=False)

    assert composed == ["what does it say?"], "no [文件: ...] reference for a file that is not there"
