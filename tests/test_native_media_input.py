"""Audio and video go straight to a main model that takes them, for the current run only."""

import json
import time
from io import BytesIO
from types import SimpleNamespace

import pytest

from agent.protocol import run_media
from agent.protocol.agent_stream import _TOOL_IMAGE_AGAIN, AgentStreamExecutor
from agent.protocol.message_utils import compress_turn_to_text_only
from agent.tools.read.read import Read
from agent.tools.vision.vision import Vision
from config import conf
from models.openai import native_media
from models.openai.responses_adapter import build_responses_payload

ENDPOINT = {"files_url": "https://api.openai.com/v1/files", "headers": {"Authorization": "Bearer k"}, "proxies": None}


class _Model:
    model = "gpt-6.3-astra"

    def __init__(self, reject=None, status=400):
        self.bot = SimpleNamespace(supports_vision=True)
        self.reject = reject
        self.status = status
        self.requests = []

    def catalog_model_meta(self):
        return {}

    def call_stream(self, request):
        self.requests.append(request.messages)
        if self.reject and _media(request.messages):
            yield {"error": {"message": self.reject}, "status_code": self.status}
            return
        yield {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}


def _media(messages):
    return [b for m in messages if isinstance(m.get("content"), list) for b in m["content"]
            if isinstance(b, dict) and b.get("type") in ("input_audio", "input_video_reference")]


def _texts(messages):
    return "\n".join(b.get("text", "") for m in messages if isinstance(m.get("content"), list)
                     for b in m["content"] if isinstance(b, dict) and b.get("type") == "text")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    (tmp_path / "a.mp3").write_bytes(b"audio")
    (tmp_path / "v.mp4").write_bytes(b"video")
    monkeypatch.setitem(conf(), "tools", {})
    monkeypatch.setitem(conf(), "voice_native_audio", False)
    monkeypatch.setattr(run_media, "endpoint_for", lambda model: ENDPOINT)
    monkeypatch.setattr(native_media, "get_video_duration_ms", lambda path: 1000)
    monkeypatch.setattr(native_media.MediaUploads, "_upload", lambda self, path, mime, endpoint: "file-1")
    monkeypatch.setattr(native_media.MediaUploads, "_watch",
                        lambda self, video, request, endpoint: f"a crossing, asked: {request}")
    monkeypatch.setattr("agent.tools.read.transcript.transcribe", lambda path, cancelled: ["[00:00] spoken words"])
    return tmp_path


def _executor(workspace, model, history=None, tools=None):
    agent = SimpleNamespace(name="t", messages=[], tools=[], workspace_dir=None, memory_manager=None,
                            _current_session_id="s", _current_agent_id="default", _current_context=None)
    return AgentStreamExecutor(agent=agent, model=model, system_prompt="", max_turns=3,
                               tools=tools or [Read({"cwd": str(workspace)}), Vision({"cwd": str(workspace)})],
                               messages=list(history or []))


def _start(ex, text):
    ex.run_user_message = {"role": "user", "content": [{"type": "text", "text": text}]}
    ex.messages.append(ex.run_user_message)
    ex._run_images = None
    ex._run_media = run_media.RunMedia(ex)


def _answer_read(ex, path, tool_id="t1"):
    result = ex._run_media.read("read", {"path": path}, tool_id)
    ex.messages += [
        {"role": "assistant", "content": [{"type": "tool_use", "id": tool_id, "name": "read", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "r"}]},
    ]
    return result


def test_attached_files_go_with_their_message_and_stay_out_of_history(workspace):
    ex = _executor(workspace, _Model())
    _start(ex, f"look\n[文件: {workspace}/a.mp3]\n[video: v.mp4]")
    sent = ex._prepare_messages()
    # The video goes as an account of it, since video_read can't sit beside tools.
    assert [b["type"] for b in _media(sent)] == ["input_audio"]
    assert "a crossing, asked: look" in _texts(sent)
    assert ex._run_media.in_request
    assert not _media(ex.messages)
    # A later turn has the path only, and says so.
    later = _executor(workspace, _Model(), history=ex.messages)
    _start(later, "and now?")
    sent = later._prepare_messages()
    assert not _media(sent) and run_media._NOT_ATTACHED in _texts(sent)


@pytest.mark.parametrize("first_upload_fails", [False, True])
def test_a_fallback_account_gets_its_own_video_upload(workspace, monkeypatch, first_upload_fails):
    uploads, watched = [], []

    def upload(self, path, mime, endpoint):
        uploads.append(endpoint)
        if first_upload_fails and endpoint == ENDPOINT:
            raise native_media.MediaError("upload refused")
        return f"file-{len(uploads)}"

    monkeypatch.setattr(native_media.MediaUploads, "_upload", upload)

    def watch(self, video, request, endpoint):
        watched.append(video["file_id"])
        return f"watched {video['file_id']}"

    monkeypatch.setattr(native_media.MediaUploads, "_watch", watch)
    ex = _executor(workspace, _Model())
    _start(ex, "look\n[video: v.mp4]")
    assert ("watched file-1" in _texts(ex._prepare_messages())) is not first_upload_fails

    # A fallback can use another account at the same URL. Later requests on
    # that account should reuse its upload, even with a fresh endpoint dict.
    backup = {**ENDPOINT, "headers": {"Authorization": "Bearer backup"}}
    monkeypatch.setattr(run_media, "endpoint_for", lambda model: dict(backup))
    for _ in range(2):
        assert "watched file-2" in _texts(ex._prepare_messages())
    assert uploads == [ENDPOINT, backup]
    # Watching is a request of its own, so it runs once per account.
    assert watched == (["file-2"] if first_upload_fails else ["file-1", "file-2"])


def test_other_models_get_exactly_what_they_got_before(workspace, monkeypatch):
    monkeypatch.setattr(run_media, "endpoint_for", lambda model: None)
    ex = _executor(workspace, _Model())
    _start(ex, f"[文件: {workspace}/a.mp3]")
    assert ex._prepare_messages() == ex.messages
    assert ex._run_media.read("read", {"path": "a.mp3"}, "t1") is None


def test_an_agent_without_read_is_not_given_files(workspace):
    ex = _executor(workspace, _Model(), tools=[Vision({"cwd": str(workspace)})])
    _start(ex, f"[文件: {workspace}/a.mp3]")
    assert not _media(ex._prepare_messages())


def test_a_confined_read_tool_is_not_bypassed(workspace, tmp_path_factory):
    # A visitor of a shared page may only open what is mounted for the page.
    from agent.guest.paths import PathGuard
    from agent.guest.tools import GuestTool

    work = tmp_path_factory.mktemp("visitor")
    guard = PathGuard.build(str(work))
    ex = _executor(workspace, _Model(), tools=[GuestTool(Read({"cwd": str(work)}), guard, ["path"])])
    _start(ex, f"[文件: {workspace}/a.mp3]")
    assert not _media(ex._prepare_messages())
    assert ex._run_media.read("read", {"path": f"{workspace}/a.mp3"}, "t1") is None


def test_reading_a_file_shows_it_once(workspace):
    ex = _executor(workspace, _Model())
    _start(ex, "check the video you made")
    assert _answer_read(ex, "v.mp4").result == run_media._READ_ATTACHED
    sent = ex._prepare_messages()
    assert not _media(sent) and not ex._run_media.in_request
    # In a message of its own, after the tool result.
    assert sent[-2]["content"][0]["type"] == "tool_result" and "a crossing" in _texts(sent[-1:])
    assert ex._run_media.read("read", {"path": f"{workspace}/v.mp4"}, "t2").result == run_media._READ_AGAIN


def test_reused_call_id_keeps_each_file_with_its_own_read(workspace):
    ex = _executor(workspace, _Model())
    _start(ex, "compare these files")
    _answer_read(ex, "a.mp3", "call_0")
    first = ex._prepare_messages()
    assert len(_media(first)) == 1
    _answer_read(ex, "v.mp4", "call_0")

    sent = ex._prepare_messages()

    assert sent[:len(first)] == first
    assert len(_media(sent)) == 1
    assert "a crossing" in _texts(sent[-1:])
    assert ex._prepare_messages() == sent
    assert not _media(ex.messages)


@pytest.mark.parametrize("removal", ["compaction", "repair"])
def test_a_read_can_attach_the_file_again_after_its_result_is_removed(workspace, removal):
    ex = _executor(workspace, _Model())
    _start(ex, "listen to this")
    _answer_read(ex, "a.mp3")
    assert len(_media(ex._prepare_messages())) == 1
    if removal == "compaction":
        ex.messages = compress_turn_to_text_only({"messages": ex.messages})["messages"]
    else:
        # Repair removes an orphan result but keeps the steering text beside it.
        ex.messages = ex.messages[-1:]
        ex.messages[0]["content"].append({"type": "text", "text": "listen again"})
        ex._validate_and_fix_messages()
    assert not _media(ex._prepare_messages())

    assert _answer_read(ex, "a.mp3", "t2").result == run_media._READ_ATTACHED
    assert len(_media(ex._prepare_messages())) == 1


def test_reading_a_file_that_came_with_the_message_is_answered_without_it(workspace):
    ex = _executor(workspace, _Model())
    _start(ex, f"[文件: {workspace}/a.mp3]")
    ex._prepare_messages()
    assert ex._run_media.read("read", {"path": "a.mp3"}, "t1").result == run_media._READ_AGAIN


def test_a_file_that_cannot_be_sent_falls_back_to_the_tool_with_the_reason(workspace, monkeypatch):
    monkeypatch.setattr(native_media, "_MAX_VIDEO_BYTES", 1)
    ex = _executor(workspace, _Model())
    _start(ex, "look")
    result = ex._run_media.read("read", {"path": "v.mp4"}, "t1").result
    assert result["type"] == "video_metadata" and "200 MB" in result["not_attached"]


@pytest.mark.parametrize("error", [
    "unsupported content type input_audio",
    # Worded like an outage, but a refusal.
    "Audio input is not available. (Code: audio_input_unavailable)",
])
def test_a_rejected_request_is_sent_again_without_media(workspace, error):
    model = _Model(reject=error)
    ex = _executor(workspace, model)
    _start(ex, f"listen\n[文件: {workspace}/a.mp3]")
    assert ex._call_llm_stream()[0] == "ok"
    assert len(model.requests) == 2
    assert _media(model.requests[0]) and not _media(model.requests[1])
    assert run_media._NOT_ATTACHED in _texts(model.requests[1])
    # Now the tool does the work.
    assert ex._run_media.read("read", {"path": "a.mp3"}, "t1") is None


def test_a_server_error_that_repeats_also_drops_the_media(workspace, monkeypatch):
    monkeypatch.setattr("agent.protocol.agent_stream.time.sleep", lambda seconds: None)
    model = _Model(reject="internal error", status=500)
    ex = _executor(workspace, model)
    _start(ex, f"listen\n[文件: {workspace}/a.mp3]")
    assert ex._call_llm_stream()[0] == "ok"
    assert [bool(_media(request)) for request in model.requests] == [True, True, False]


def test_a_file_already_read_is_reported_missing_once_the_model_rejects_it(workspace):
    ex = _executor(workspace, _Model())
    _start(ex, "look")
    _answer_read(ex, "a.mp3")
    ex._run_media.disabled = True
    sent = ex._prepare_messages()
    assert not _media(sent) and "could not be attached" in _texts(sent)


@pytest.mark.parametrize("enabled", [False, True])
def test_the_recording_of_a_spoken_message_is_sent_only_when_switched_on(workspace, monkeypatch, enabled):
    monkeypatch.setitem(conf(), "voice_native_audio", enabled)
    monkeypatch.setattr("voice.recordings.resolve", lambda url, agent_id=None: str(workspace / "a.mp3"))
    ex = _executor(workspace, _Model())
    ex.agent._current_context = {"voice_url": "/uploads/voice_input_1.mp3"}
    _start(ex, "what I said")
    sent = ex._prepare_messages()
    assert len(_media(sent)) == int(enabled)
    assert (run_media._RECORDING_ATTACHED in _texts(sent)) is enabled


def test_vision_on_the_users_own_image_shows_it_without_a_separate_call(workspace):
    (workspace / "p.png").write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
        b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7V\xbd\xfa\x00\x00\x00\x00IEND\xaeB`\x82")
    ex = _executor(workspace, _Model())
    _start(ex, f"what is this\n[image: {workspace}/p.png]")
    ex._prepare_messages()
    again = ex._image_again("vision", {"image": "p.png"})
    assert again.result == _TOOL_IMAGE_AGAIN and again.image == "p.png"
    assert ex._image_again("vision", {"image": "other.png"}) is None


# --- models/openai -----------------------------------------------------------


@pytest.mark.parametrize("settings,bot_type,model,taken", [
    ({}, "openai", "gpt-6.3-astra", True),
    ({"open_ai_api_base": "https://api.openai.com/v1"}, "openai", "gpt-6.3-astra-2026-12-01", True),
    ({"open_ai_api_base": "https://relay.example/v1"}, "openai", "gpt-6.3-astra", True),
    ({"open_ai_api_type": "responses"}, "openai", "vendor/gpt-6.3-astra", True),
    ({"open_ai_api_type": "chat"}, "openai", "gpt-6.3-astra", False),
    ({"open_ai_api_key": ""}, "openai", "gpt-6.3-astra", False),
    ({}, "openai", "gpt-5.5", False),
    ({}, "custom", "gpt-6.3-astra", True),
    ({"cowagent_api_key": "k"}, "cowagent", "gpt-6.3-astra", False),
])
def test_media_goes_by_the_model_name_over_the_responses_api(monkeypatch, settings, bot_type, model, taken):
    from models.chatgpt.chat_gpt_bot import ChatGPTBot
    base = {"open_ai_api_key": "k", "open_ai_api_base": "", "open_ai_api_type": "auto",
            "custom_api_key": "k", "custom_api_base": "https://custom.example/v1", "proxy": ""}
    for key, value in {**base, **settings}.items():
        monkeypatch.setitem(conf(), key, value)
    llm = SimpleNamespace(model=model, bot=ChatGPTBot(bot_type))
    assert (native_media.endpoint_for(llm) is not None) is taken


def test_payload_carries_media_and_adds_video_read_only_for_video():
    def payload(*parts):
        return build_responses_payload(model="gpt-6.3-astra", messages=[{"role": "user", "content": list(parts)}],
                                       tools=[{"type": "function", "function": {"name": "read"}}])
    audio = {"type": "input_audio", "audio_url": "data:audio/mpeg;base64,AA=="}
    video = {"type": "input_video_reference", "execution": "server", "file_id": "file-1"}
    assert payload(audio)["input"][0]["content"] == [audio]
    assert [t["type"] for t in payload(audio)["tools"]] == ["function"]
    assert payload(video)["tools"][-1] == {"type": "video_read", "execution": "server"}


def test_a_video_is_watched_in_a_request_without_the_agents_tools(tmp_path, monkeypatch):
    import requests
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video")
    sent = []

    response = requests.Response()
    response.status_code = 200
    response.raw = BytesIO(
        b'data: {"type": "response.output_text.delta", "delta": "a "}\n\n'
        b'data: {"type": "response.output_text.delta",\n'
        b'data: "delta": "red "}\n\n'
        b'data: {"type": "response.output_text.delta", "delta": "car"}\n\n'
        b'data: {"type": "response.completed"}\n\n'
    )

    monkeypatch.setattr(native_media.MediaUploads, "_upload", lambda self, path, mime, endpoint: "file-1")
    monkeypatch.setattr(requests, "post", lambda url, json, **kwargs: sent.append(json) or response)
    endpoint = {**ENDPOINT, "model": "gpt-6.3-astra", "responses_url": "https://api.openai.com/v1/responses"}
    block = native_media.MediaUploads().block(str(video), endpoint, "what happens?")
    assert block["type"] == "text" and block["text"].endswith("a red car")
    assert [t["type"] for t in sent[0]["tools"]] == ["video_read"]
    assert "what happens?" in sent[0]["input"][0]["content"][0]["text"]


def test_video_watch_can_stop_during_keepalives(monkeypatch):
    import requests

    response = requests.Response()
    response.status_code = 200
    response.raw = BytesIO(b": waiting for video processing\n\n")
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: response)
    endpoint = {**ENDPOINT, "model": "gpt-6.3-astra", "responses_url": "https://api.openai.com/v1/responses"}
    video = {"type": "input_video_reference", "execution": "server", "file_id": "file-1"}
    with pytest.raises(native_media.MediaError, match="stopped by the user"):
        native_media.MediaUploads(cancelled=lambda: True)._watch(video, "what happens?", endpoint)


def test_a_video_that_cannot_be_watched_is_reported(workspace, monkeypatch):
    def refuse(self, video, request, endpoint):
        raise native_media.MediaError("refused")

    monkeypatch.setattr(native_media.MediaUploads, "_watch", refuse)
    ex = _executor(workspace, _Model())
    _start(ex, "look\n[video: v.mp4]")
    text = _texts(ex._prepare_messages())
    assert run_media._NOT_ATTACHED in text and "v.mp4: refused" in text


def test_large_audio_goes_inline_when_there_is_no_files_api(tmp_path, monkeypatch):
    import requests
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"a" * 100)
    monkeypatch.setattr(native_media, "_INLINE_BYTES", 10)
    monkeypatch.setattr(native_media, "get_video_duration_ms", lambda path: 1000)
    monkeypatch.setattr(requests, "post", lambda *args, **kwargs: SimpleNamespace(status_code=404))
    assert native_media.MediaUploads().block(str(audio), ENDPOINT)["audio_url"].startswith("data:audio/mpeg;base64,")


def test_the_upload_is_streamed_expires_and_is_deleted(tmp_path, monkeypatch):
    import requests
    video = tmp_path / "private name.mp4"
    video.write_bytes(b"v" * 3000)
    seen = {}

    def post(url, headers, data, **kwargs):
        body = b""
        length = len(data)
        while True:
            chunk = data.read(1024)
            if not chunk:
                break
            body += chunk
        seen.update(url=url, body=body, length=length)
        return SimpleNamespace(status_code=200, json=lambda: {"id": "file-9"})

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(native_media.MediaUploads, "_watch", lambda self, video, request, endpoint: video["file_id"])
    deleted = []
    monkeypatch.setattr(native_media, "_delete_files", lambda files: deleted.extend(files))
    uploads = native_media.MediaUploads()
    assert uploads.block(str(video), ENDPOINT)["text"].endswith("file-9")
    assert len(seen["body"]) == seen["length"] and b"v" * 3000 in seen["body"]
    assert b"expires_after[seconds]" in seen["body"] and b"private name" not in seen["body"]
    uploads.close()
    for _ in range(100):
        if deleted:
            break
        time.sleep(0.01)
    assert deleted == [("file-9", ENDPOINT)]


# --- read --------------------------------------------------------------------


def test_read_returns_a_transcript_or_why_there_is_none(tmp_path, monkeypatch):
    from agent.tools.read import transcript
    (tmp_path / "a.mp3").write_bytes(b"audio")
    tool = Read({"cwd": str(tmp_path)})
    monkeypatch.setattr(transcript, "transcribe", lambda path, cancelled: ["[00:00] one", "[01:40] two"])
    result = tool.execute({"path": "a.mp3", "limit": 1}).result
    assert result["type"] == "audio_metadata"
    assert "one" in result["transcript"] and "two" not in result["transcript"]

    def fail(path, cancelled):
        raise transcript.TranscriptError("speech recognition is not configured")
    monkeypatch.setattr(transcript, "transcribe", fail)
    result = tool.execute({"path": "a.mp3"})
    assert result.status == "success" and "not configured" in result.result["transcript_error"]
    json.dumps(result.result)


def test_long_audio_is_cut_at_a_quiet_moment_and_recognized_once(tmp_path, monkeypatch):
    import wave
    from agent.tools.read import transcript
    from bridge.reply import Reply, ReplyType
    rate = 16000
    path = tmp_path / "long.mp3"
    path.write_bytes(b"encoded")

    def decode(source, target):
        with wave.open(target, "wb") as out:
            out.setnchannels(1), out.setsampwidth(2), out.setframerate(rate)
            loud = b"\x00\x20" * rate
            # Silent only in second 90, inside the window where the first cut may fall.
            out.writeframes(loud * 90 + b"\x00\x00" * rate + loud * 60)

    monkeypatch.setattr("voice.audio_convert.any_to_wav", decode)
    lengths = []

    def recognize(clip):
        with wave.open(clip, "rb") as audio:
            lengths.append(audio.getnframes() / rate)
        return Reply(ReplyType.TEXT, f"part {len(lengths)}")

    monkeypatch.setattr("bridge.bridge.Bridge", lambda: SimpleNamespace(fetch_voice_to_text=recognize))
    lines = transcript.transcribe(str(path))
    assert 90 <= lengths[0] <= 91 and sum(lengths) == pytest.approx(151)
    assert lines == ["[00:00] part 1", "[01:30] part 2"]
    assert transcript.transcribe(str(path)) == lines and len(lengths) == 2


# --- channels ----------------------------------------------------------------


def test_a_video_sent_on_its_own_in_feishu_is_a_file(monkeypatch, tmp_path):
    from bridge.context import ContextType
    from channel.feishu import feishu_message
    fetched = []
    monkeypatch.setattr(feishu_message, "_download_resource", lambda *args, **kwargs: fetched.append(args[1]) or True)
    monkeypatch.setattr(feishu_message.state_dir, "tmp_dir", lambda: tmp_path)
    message = feishu_message.FeishuMessage({
        "app_id": "app", "sender": {"sender_id": {"open_id": "u"}},
        "message": {"message_id": "m", "message_type": "media", "chat_type": "p2p",
                    "content": json.dumps({"file_key": "file_v3", "image_key": "cover", "file_name": "clip.mov"})},
    }, access_token="t")
    message.prepare()
    assert "media" in message.SUPPORTED_TYPES
    assert message.ctype == ContextType.FILE and message.is_video
    assert message.content == str(tmp_path / "file_v3.mov") and fetched == ["file_v3"]


@pytest.mark.parametrize("caption,expected", [("summarize this", "FILE"), ("", "VOICE")])
def test_a_captioned_audio_file_in_telegram_is_a_question_about_it(caption, expected):
    import asyncio
    telegram_channel = pytest.importorskip("channel.telegram.telegram_channel")

    async def download(file_id, suffix="", original_name=""):
        return "/tmp/x" + suffix
    message = SimpleNamespace(caption=caption, photo=None, voice=None,
                              audio=SimpleNamespace(file_id="f", mime_type="audio/mpeg"))
    ctype, path, text = asyncio.run(
        telegram_channel.TelegramChannel.__wrapped__._parse_message(SimpleNamespace(_download_file=download), message))
    assert ctype.name == expected and text == caption and path == "/tmp/x.mp3"
