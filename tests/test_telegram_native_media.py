"""Drive a synthetic Telegram update through the real Responses serializer."""
import asyncio
import base64
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import requests

import config
from bridge.bridge import Bridge
from bridge.reply import Reply, ReplyType
from channel import channel, file_cache
from channel.telegram import telegram_channel as tg
from models.openai.openai_http_client import DEFAULT_TIMEOUT


@pytest.fixture
def chat(tmp_path, monkeypatch):
    cfg = config.Config(dict(agent=False, bot_type="openai", model="gpt-6.3-astra",
                             open_ai_api_key="offline", open_ai_native_media=True,
                             open_ai_api_type="responses", image_create_prefix=[]))
    monkeypatch.setattr(config, "config", cfg)
    # Keep the tokenizer from trying to download its vocabulary in a fresh HOME.
    monkeypatch.setattr("models.chatgpt.chat_gpt_session.num_tokens_from_messages", lambda *a: 10)
    bridge = Bridge.new_instance()
    monkeypatch.setattr(channel, "Bridge", lambda: bridge)
    monkeypatch.setattr(file_cache, "_file_cache", file_cache.FileCache())
    monkeypatch.setattr(tg.TelegramMessage, "get_tmp_dir", staticmethod(lambda: str(tmp_path)))
    bot = object.__new__(tg.TelegramChannel.__wrapped__)
    bot.bot_username = "offline"
    bot.channel_type = "telegram"
    bot._received_msgs = {}
    turns, wire, asr = [], [], []
    bot.produce = turns.append

    def transcribe(path):
        asr.append(Path(path).read_bytes())
        return Reply(ReplyType.TEXT, "transcribed")

    bridge.fetch_voice_to_text = transcribe
    state = NS(cfg=cfg, wire=wire, asr=asr, bridge=bridge, failure=None, upload_status=200, delete_ok=True)

    def send(session, request, **kw):
        assert request.url.startswith(("https://api.openai.com/v1/", "https://relay.invalid/"))
        if (request.url.endswith("/files") or request.method == "DELETE"
                or b"input_audio" in request.body or b"input_video_reference" in request.body):
            assert kw["allow_redirects"] is False
            assert kw["timeout"] == cfg.get("request_timeout", DEFAULT_TIMEOUT)
        wire.append(request)
        response = requests.Response()
        response.status_code = 200
        if request.url.endswith("/files"):
            response.status_code = state.upload_status
            body = {"id": "file-synthetic"}
        elif request.method == "DELETE":
            body = {"deleted": state.delete_ok}
        elif state.failure:
            if isinstance(state.failure, Exception):
                raise state.failure
            response.status_code, body = state.failure
            state.failure = None
        elif request.url.endswith("/chat/completions"):
            body = {"choices": [{"message": {"content": "heard"}}],
                    "usage": {"completion_tokens": 1, "total_tokens": 6}}
        else:
            body = {"status": "completed", "usage": {"input_tokens": 5, "output_tokens": 1},
                    "output": [{"type": "message", "content": [{"type": "output_text", "text": "heard"}]}]}
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setattr(requests.Session, "send", send)

    def receive(kind, data=b"", text="", mid=1, access=None):
        async def get_file(file_id):
            async def download(custom_path):
                Path(custom_path).write_bytes(data)
            return NS(download_to_drive=download)

        bot._bot = NS(get_file=get_file)
        msg = NS(message_id=mid, date=None, caption=text if kind else None, text=None if kind else text, photo=None, document=None,
                 audio=None, voice=None, video=None, video_note=None)
        if kind:
            mime = "audio/mpeg" if data.startswith(b"ID3") else "audio/wav"
            setattr(msg, kind, NS(file_id="sample", mime_type=mime))
        update = NS(effective_chat=NS(id=7, type="private"), effective_message=msg,
                    effective_user=NS(id=7, full_name="offline"))
        asyncio.run(bot._on_message(update, None))
        if turns:
            turn = turns.pop()
            turn["access"] = access
            return bot._generate_reply(turn)

    state.receive = receive
    return state


def clip(tmp_path, ext):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("requires ffmpeg and ffprobe")
    path = tmp_path / ("fixture." + ext)
    source = "color=blue:s=32x32" if ext == "mp4" else "sine=frequency=440"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-t", "0.2", str(path)],
                   check=True)
    return path.read_bytes()


@pytest.mark.parametrize("kind,ext", [("voice", "ogg"), ("audio", "wav"), ("audio", "mp3")])
def test_inline_audio_once(chat, tmp_path, kind, ext, caplog):
    data = clip(tmp_path, ext)
    chat.cfg["open_ai_api_type"] = "auto"
    assert chat.receive(kind, data, "Listen").content == "heard"
    assert len(chat.asr) == 0
    assert not list(tmp_path.glob("sample.*"))
    assert chat.receive(kind, data) is None
    request, = chat.wire
    assert request.url == "https://api.openai.com/v1/responses"
    payload = json.loads(request.body)
    assert payload["store"] is False and payload["model"] == "gpt-6.3-astra"
    part, prompt = payload["input"][-1]["content"]
    encoded = base64.b64encode(data).decode()
    mime = "mpeg" if ext == "mp3" else ext
    assert part == {"type": "input_audio", "audio_url": f"data:audio/{mime};base64,{encoded}"}
    assert prompt == {"type": "input_text", "text": "Listen"}
    assert encoded[:80] not in caplog.text
    assert chat.receive(None, text="again", mid=2).content == "heard"
    assert b"input_audio" not in chat.wire[-1].body
    assert b"heard" in chat.wire[-1].body
    assert b"sample." not in chat.wire[-1].body


@pytest.mark.parametrize("cached", [True, False])
@pytest.mark.parametrize("timeout", [None, 17])
def test_video_once(chat, tmp_path, cached, timeout):
    if timeout is not None:
        chat.cfg["request_timeout"] = timeout
    data = clip(tmp_path, "mp4")
    if cached:
        assert chat.receive("video", data) is None
        assert not chat.wire
        reply = chat.receive(None, text="What color?", mid=2)
    else:
        reply = chat.receive("video", data, "What color?")
    assert reply.content == "heard"
    upload, request, delete = chat.wire
    assert upload.url == "https://api.openai.com/v1/files"
    assert data in upload.body and b"user_data" in upload.body and b"expires_after[seconds]" in upload.body
    assert request.url == "https://api.openai.com/v1/responses"
    payload = json.loads(request.body)
    assert payload["tools"] == [{"type": "video_read", "execution": "server"}]
    assert payload["input"][-1]["content"] == [
        {"type": "input_video_reference", "execution": "server", "file_id": "file-synthetic"},
        {"type": "input_text", "text": "What color?"}]
    assert delete.method == "DELETE" and delete.url == upload.url + "/file-synthetic"
    chat.receive(None, text="again", mid=3)
    assert len(chat.wire) == 4
    assert b"file-synthetic" not in chat.wire[-1].body
    assert b"sample.mp4" not in chat.wire[-1].body


@pytest.mark.parametrize("setting", [
    {"open_ai_native_media": False}, {"open_ai_native_media": "false"},
    {"open_ai_api_type": "chat"}, {"model": "gpt-6.2-sol"},
    {"open_ai_api_base": "https://relay.invalid/v1"},
])
def test_unsupported_route_uses_asr(chat, tmp_path, setting):
    chat.cfg.update(setting)
    chat.receive("audio", clip(tmp_path, "wav"))
    assert len(chat.asr) == 1
    request, = chat.wire
    assert b"transcribed" in request.body and b"input_audio" not in request.body


def test_agent_mode_uses_original_route(chat, monkeypatch):
    chat.cfg["agent"] = True
    monkeypatch.setattr(chat.bridge, "fetch_agent_reply",
                        lambda **kw: Reply(ReplyType.TEXT, kw["query"]))
    assert chat.receive("voice", b"data").content == "transcribed"
    assert len(chat.asr) == 1 and not chat.wire


def test_audio_rejection_falls_back_without_history(chat, tmp_path, caplog):
    chat.failure = 400, {"error": {"code": "audio_too_large", "message": "private-echo"}}
    assert chat.receive("audio", clip(tmp_path, "wav")).content == "heard"
    first, second = chat.wire
    assert b"input_audio" in first.body
    assert len(chat.asr) == 1
    assert b"transcribed" in second.body and b"[audio]" not in second.body
    assert "private-echo" not in caplog.text


@pytest.mark.parametrize("failure", [
    requests.Timeout("private-echo"), (500, {"error": {"message": "private-echo"}}),
    (200, {"status": "failed"}), (200, {"status": "completed", "output": []}),
])
def test_uncertain_audio_failure_does_not_resend(chat, tmp_path, caplog, failure):
    chat.failure = failure
    reply = chat.receive("audio", clip(tmp_path, "wav"))
    assert reply.type == ReplyType.ERROR
    assert len(chat.wire) == 1 and not chat.asr
    assert "private-echo" not in caplog.text + reply.content
    assert not (tmp_path / "sample.wav").exists()


def test_failed_video_still_deletes_upload(chat, tmp_path):
    chat.failure = requests.Timeout()
    reply = chat.receive("video", clip(tmp_path, "mp4"), "What color?")
    assert reply.type == ReplyType.ERROR
    assert [r.method for r in chat.wire] == ["POST", "POST", "DELETE"]


def test_upload_failure_no_inference(chat, tmp_path):
    chat.upload_status = 503
    reply = chat.receive("video", clip(tmp_path, "mp4"), "What color?")
    assert reply.type == ReplyType.ERROR
    request, = chat.wire
    assert request.url.endswith("/files")


def test_delete_failure_preserves_answer(chat, tmp_path, caplog):
    chat.delete_ok = False
    assert chat.receive("video", clip(tmp_path, "mp4"), "What color?").content == "heard"
    assert len(chat.wire) == 3
    assert "file expiry" in caplog.text and "file-synthetic" not in caplog.text


def test_untrusted_reference_is_only_text(chat, tmp_path):
    clip(tmp_path, "mp4")
    chat.receive(None, text=f"look\n[file: {tmp_path / 'fixture.mp4'}]")
    request, = chat.wire
    assert b"input_video_reference" not in request.body


def test_invalid_and_oversize_media_follow_existing_paths(chat, tmp_path, monkeypatch):
    from models.openai import native_media
    chat.receive("audio", b"broken")
    assert len(chat.asr) == 1
    chat.receive("video", b"broken", "color?", mid=2)
    monkeypatch.setattr(native_media, "_MAX_BYTES", 10)
    chat.receive("video", clip(tmp_path, "mp4"), "color?", mid=3)
    assert len(chat.wire) == 3
    for req in chat.wire[1:]:
        assert b"[file:" in req.body and req.url.endswith("/responses")


@pytest.mark.parametrize("role", ["blocked", "guest"])
def test_non_admin_voice_gate(chat, role):
    from agent.guest.contacts import Access
    assert not chat.receive("voice", b"private", access=Access(role=role)).content
    assert not chat.wire and not chat.asr


@pytest.mark.parametrize("route", ["cowagent", "custom:relay"])
def test_other_provider_does_not_get_native_audio(chat, tmp_path, route, monkeypatch):
    chat.bridge.btype["chat"] = route
    monkeypatch.setattr(chat.bridge, "fetch_reply_content", lambda q, ctx: Reply(ReplyType.TEXT, q))
    assert chat.receive("audio", clip(tmp_path, "wav")).content == "transcribed"
    assert len(chat.asr) == 1 and not chat.wire


def test_probe_unavailable(chat, monkeypatch):
    monkeypatch.setenv("PATH", "")
    chat.receive("voice", b"unreadable")
    assert len(chat.asr) == 1
    assert b"input_audio" not in chat.wire[0].body


@pytest.mark.parametrize("duration,rate", [(1201, 8000), (1100, 48000)])
def test_audio_limits_before_request(chat, monkeypatch, duration, rate):
    info = {"format": {"format_name": "ogg", "duration": str(duration)},
            "streams": [{"codec_type": "audio", "sample_rate": str(rate), "channels": 1}]}
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: NS(stdout=json.dumps(info)))
    chat.receive("voice", b"synthetic")
    assert len(chat.asr) == 1
    request, = chat.wire
    assert b"input_audio" not in request.body


def test_mixed_batch_keeps_all_file_references(chat, tmp_path):
    assert chat.receive("video", clip(tmp_path, "mp4")) is None
    chat.receive("video", b"second", "describe", mid=2)
    request, = chat.wire
    assert request.body.count(b"[file:") == 2
