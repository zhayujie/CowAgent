"""Voice messages are kept for playback: stored with their turn, deleted with the conversation."""

import os
import time
from types import SimpleNamespace

import pytest

from agent.memory.conversation_store import ConversationStore
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel import chat_channel as chat_channel_module
from voice import recordings


@pytest.fixture
def folder(tmp_path, monkeypatch):
    registry = SimpleNamespace(get=lambda agent_id=None: SimpleNamespace(workspace=str(tmp_path)))
    monkeypatch.setattr("agent.registry.get_agent_registry", lambda: registry)
    monkeypatch.setattr(recordings, "_pruned_at", {})
    return tmp_path / "tmp"


def _recording(folder, name="voice_input_1.webm", size=4, age=0):
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(b"x" * size)
    os.utime(path, (time.time() - age,) * 2)
    return path


@pytest.mark.parametrize("name,decoded,kept", [
    ("note.opus", None, ".ogg"),
    ("note.mp3", "note.wav", ".mp3"),
    ("note.silk", "note.wav", ".wav"),
    ("note.amr", None, None),
])
def test_a_playable_copy_is_kept(folder, tmp_path, name, decoded, kept):
    for item in filter(None, (name, decoded)):
        (tmp_path / item).write_bytes(b"audio")
    url = recordings.keep(str(tmp_path / name), decoded and str(tmp_path / decoded), "helper")
    if kept is None:
        assert url == ""
        return
    assert url.endswith("?agent_id=helper")
    path = recordings.resolve(url)
    assert path.endswith(kept) and os.path.dirname(path) == str(folder)


@pytest.mark.parametrize("url", [
    None, 5, "", "/uploads/other.mp3", "/uploads/../voice_input_1.webm", "/uploads/voice_input_missing.webm",
    "/api/file?path=/etc/passwd", "voice_input_1.webm",
])
def test_only_a_recording_that_exists_resolves(folder, url):
    _recording(folder)
    assert recordings.resolve(url) is None
    assert recordings.accept(url) == ""


def test_a_client_url_is_rebuilt_before_it_is_stored(folder):
    _recording(folder)
    assert recordings.accept('/uploads/voice_input_1.webm?agent_id=x&"><script>', "helper") \
        == "/uploads/voice_input_1.webm?agent_id=helper"


def test_old_recordings_go_first_by_age_then_by_total_size(folder, monkeypatch):
    monkeypatch.setattr(recordings, "MAX_TOTAL_BYTES", 10)
    expired = _recording(folder, "voice_input_a.webm", 1, recordings.MAX_AGE_SECONDS + 60)
    oldest = _recording(folder, "voice_input_b.webm", 6, 300)
    newer = _recording(folder, "voice_input_c.webm", 6, 200)
    other = _recording(folder, "report.mp3", 50, recordings.MAX_AGE_SECONDS * 2)
    assert recordings.prune(str(folder)) == 2
    assert not expired.exists() and not oldest.exists()
    assert newer.exists() and other.exists()


def test_history_returns_the_recording_and_deleting_the_session_removes_it(folder, tmp_path):
    path = _recording(folder)
    store = ConversationStore(tmp_path / "conversations.db")
    url = "/uploads/voice_input_1.webm"
    store.append_messages("s", [
        {"role": "user", "content": [{"type": "text", "text": "hello"}], "extras": {"voice": {"url": url}}},
        {"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
    ], channel_type="web")

    turn = store.load_history_page("s")["messages"][0]
    assert turn["content"] == "hello" and turn["extras"] == {"voice": {"url": url}}
    assert "voice_input" not in str([m["content"] for m in store.load_messages("s")])

    store.clear_session("s")
    assert not path.exists()


def test_the_transcript_carries_its_recording_and_temp_files_go(folder, tmp_path, monkeypatch):
    class Plugins:
        def emit_event(self, event):
            return event

    source = tmp_path / "in.opus"
    source.write_bytes(b"audio")
    monkeypatch.setattr(chat_channel_module, "PluginManager", Plugins)
    monkeypatch.setattr(chat_channel_module, "any_to_wav", lambda src, dst: open(dst, "wb").write(b"wav"))
    monkeypatch.setattr(chat_channel_module.Channel, "build_voice_to_text",
                        lambda self, path: Reply(ReplyType.TEXT, "hello"))
    channel = chat_channel_module.ChatChannel.__new__(chat_channel_module.ChatChannel)
    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(
        get_agent_bridge=lambda: SimpleNamespace(route_context=lambda context: "helper")))
    monkeypatch.setattr(channel, "_compose_context", lambda ctype, content, **kw: Context(ctype, content, kwargs=kw))
    answered = []
    real = channel._generate_reply

    def generate(context, reply=None):
        if context.type == ContextType.TEXT:
            answered.append(context)
            return Reply(ReplyType.TEXT, "ok")
        return real(context)

    monkeypatch.setattr(channel, "_generate_reply", generate)
    generate(Context(ContextType.VOICE, str(source), kwargs={"msg": SimpleNamespace(prepare=lambda: None)}))

    assert answered[0].content == "hello"
    assert recordings.resolve(answered[0]["voice_url"]).endswith(".ogg")
    assert not source.exists() and not (tmp_path / "in.wav").exists()
