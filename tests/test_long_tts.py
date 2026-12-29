# encoding:utf-8
"""Long replies are spoken in pieces, up to a limit, and play while they grow."""

import os
import struct
import threading
import types
import wave

import pytest

web = pytest.importorskip("web")

from bridge.bridge import Bridge  # noqa: E402
from bridge.reply import Reply, ReplyType  # noqa: E402
from channel.web.api import files as files_api  # noqa: E402
from config import conf  # noqa: E402
from voice import long_tts  # noqa: E402

BROWSER = "Mozilla/5.0 (Windows NT 10.0) Chrome/130"
PHONE_APP = "okhttp/4.12.0"
SENTENCE = "这是一句用来测试的话。"  # 11 characters, weight 22
PLACEHOLDER = 0xFFFFFFFF


# -- split_text --------------------------------------------------------------

def test_split_keeps_all_text_and_every_limit():
    text = SENTENCE * 300
    limits = [200, 1000, 3000]
    pieces = long_tts.split_text(text, limits)
    assert "".join(pieces) == text
    assert len(pieces) > 3
    for i, piece in enumerate(pieces):
        assert long_tts._weight(piece) <= limits[min(i, 2)]
        assert piece.endswith("。")


@pytest.mark.parametrize("text", ["", "   ", "\n\n"])
def test_split_of_blank_text_is_empty(text):
    assert long_tts.split_text(text, [100]) == []


def test_split_falls_back_to_clauses_then_to_length():
    clauses = "一二三四，" * 10
    pieces = long_tts.split_text(clauses, [20])
    assert "".join(pieces) == clauses
    assert all(p.endswith("，") for p in pieces)

    run = "字" * 55
    pieces = long_tts.split_text(run, [20])
    assert "".join(pieces) == run
    assert [len(p) for p in pieces] == [10, 10, 10, 10, 10, 5]


def test_split_does_not_break_a_decimal_point():
    pieces = long_tts.split_text("Pi is 3.14159 today. Next one.", [22])
    assert pieces == ["Pi is 3.14159 today.", " Next one."]


# -- truncate_text -----------------------------------------------------------

def test_text_within_the_limit_is_not_cut():
    assert long_tts.truncate_text("a" * 1000, 1000) == "a" * 1000
    assert long_tts.truncate_text("a" * 5000, 0) == "a" * 5000


def test_cut_ends_at_the_last_whole_sentence():
    cut = long_tts.truncate_text(SENTENCE * 200, 1000)
    assert cut == SENTENCE * 90  # 990 characters; one more would be 1001


def test_a_sentence_ending_right_at_the_limit_is_kept():
    assert long_tts.truncate_text("一二三四。五六七八。", 5) == "一二三四。"
    assert long_tts.truncate_text("One two. Three four.", 8) == "One two."


def test_cut_does_not_drop_most_of_the_text_for_a_boundary():
    # The only sentence end is at the very start.
    assert long_tts.truncate_text("好。" + "一二三，" * 50, 100) == "好。" + "一二三，" * 24
    assert long_tts.truncate_text("好。" + "字" * 500, 100) == "好。" + "字" * 98


# -- mp3 ---------------------------------------------------------------------

def _mp3_frame(fill, tag=None):
    # MPEG1 Layer III, 128 kbps, 44.1 kHz, stereo: 417 bytes per frame.
    frame = bytearray(b"\xff\xfb\x90\x00" + bytes([fill]) * 413)
    if tag:
        frame[36:40] = tag
    return bytes(frame)


def _id3(payload):
    size = len(payload)
    return b"ID3\x04\x00\x00" + bytes((size >> s) & 0x7F for s in (21, 14, 7, 0)) + payload


@pytest.mark.parametrize("tag", [b"Xing", b"Info", b"VBRI"])
def test_mp3_tags_and_vbr_header_are_stripped(tag):
    audio = _mp3_frame(1) + _mp3_frame(2)
    data = _id3(b"x" * 300) + _mp3_frame(0, tag) + audio + b"TAG" + b"\x00" * 125
    assert long_tts._mp3_audio(data) == audio


def test_plain_mp3_is_left_alone():
    audio = _mp3_frame(1) + _mp3_frame(2)
    assert long_tts._mp3_audio(audio) == audio
    assert long_tts._mp3_audio(b"") == b""


# -- the live file -----------------------------------------------------------

def _write_wav(path, frames, rate=8000):
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(frames)
    return str(path)


def _sizes(path):
    with open(path, "rb") as f:
        head = f.read(44)
    return struct.unpack("<I", head[4:8])[0], struct.unpack("<I", head[40:44])[0]


def test_wav_header_is_a_placeholder_until_closed(tmp_path):
    live = long_tts._LiveFile(str(tmp_path / "out.wav"), ".wav")
    live.append(_write_wav(tmp_path / "a.wav", b"\x01\x00" * 100))
    assert _sizes(live.path) == (PLACEHOLDER, PLACEHOLDER)
    live.append(_write_wav(tmp_path / "b.wav", b"\x02\x00" * 50))
    live.close()
    assert _sizes(live.path) == (36 + 300, 300)
    with wave.open(live.path, "rb") as f:
        assert f.readframes(f.getnframes()) == b"\x01\x00" * 100 + b"\x02\x00" * 50


def test_wav_pieces_of_another_rate_are_refused(tmp_path):
    live = long_tts._LiveFile(str(tmp_path / "out.wav"), ".wav")
    try:
        live.append(_write_wav(tmp_path / "a.wav", b"\x01\x00" * 10))
        with pytest.raises(ValueError):
            live.append(_write_wav(tmp_path / "b.wav", b"\x01\x00" * 10, rate=16000))
    finally:
        live.close()


# -- speak -------------------------------------------------------------------

class FakeTts:
    """A provider whose pieces after the first wait for `release`."""

    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.calls = []
        self.fail = None
        self.release = threading.Event()
        self.release.set()

    def __call__(self, text):
        with self.lock:
            self.calls.append(text)
            number = len(self.calls)
        if not text.startswith("开头"):
            assert self.release.wait(10)
        if self.fail and self.fail in text:
            return Reply(ReplyType.ERROR, "boom")
        # One frame per character, so lengths show what was spoken.
        return Reply(ReplyType.VOICE, _write_wav(self.folder / f"piece{number}.wav", b"\x01\x00" * len(text)))


@pytest.fixture
def tts(tmp_path, monkeypatch):
    folder = tmp_path / "pieces"
    folder.mkdir()
    fake = FakeTts(folder)
    bridge = Bridge()
    monkeypatch.setattr(bridge, "fetch_text_to_voice", fake)
    monkeypatch.setattr(bridge, "get_bot_type", lambda kind: "deepseek")
    monkeypatch.setattr(bridge, "get_bot", lambda kind: None)
    monkeypatch.setitem(conf(), "tts_max_chars", 1000)
    yield fake
    fake.release.set()


def _frames(path):
    with wave.open(path, "rb") as f:
        return f.getnframes()


def _finish(path):
    """Wait until the background writer is entirely done with path."""
    long_tts.wait_written(path, 10)
    # The writer can unregister the file as soon as it wakes us.
    live = long_tts._live_file(path)
    assert live is None or live.done


LONG_TEXT = "开头" + SENTENCE * 80  # 882 characters: several pieces, under the limit


def test_short_text_is_one_request(tts, tmp_path):
    reply = long_tts.speak("开头，你好。", str(tmp_path / "out"))
    assert reply.type == ReplyType.VOICE
    assert tts.calls == ["开头，你好。"]
    assert os.path.isfile(reply.content)


def test_provider_with_segment_limit_below_single_request_weight_splits(tts, tmp_path, monkeypatch):
    monkeypatch.setattr(Bridge(), "get_bot_type", lambda kind: "tencent")
    # 201 Chinese chars = weight 402: above Tencent's 280 limit, below _SINGLE_REQUEST_WEIGHT (600).
    medium = "开头。" + SENTENCE * 18
    reply = long_tts.speak(medium, str(tmp_path / "out"))
    assert reply.type == ReplyType.VOICE
    _finish(reply.content)
    assert len(tts.calls) > 1
    assert all(long_tts._weight(call) <= 280 for call in tts.calls)
    assert "".join(tts.calls) == medium
    assert _frames(reply.content) == len(medium)

    tts.calls.clear()
    short = "开头。" + SENTENCE * 5  # weight 116 <= 280
    short_reply = long_tts.speak(short, str(tmp_path / "short"))
    assert short_reply.type == ReplyType.VOICE
    assert tts.calls == [short]


def test_long_text_is_spoken_in_full(tts, tmp_path):
    reply = long_tts.speak(LONG_TEXT, str(tmp_path / "out"))
    _finish(reply.content)
    assert len(tts.calls) > 1
    assert _frames(reply.content) == len(LONG_TEXT)
    assert long_tts.is_whole(reply.content)
    assert os.listdir(str(tts.folder)) == []


@pytest.mark.parametrize("provider", ["deepseek", "edge"])
def test_text_over_the_limit_is_cut(tts, tmp_path, monkeypatch, provider):
    monkeypatch.setattr(Bridge(), "get_bot_type", lambda kind: provider)
    reply = long_tts.speak("开头" + SENTENCE * 500, str(tmp_path / "out"))
    _finish(reply.content)
    assert sum(len(c) for c in tts.calls) == 2 + 11 * 90
    assert _frames(reply.content) == 2 + 11 * 90


@pytest.mark.parametrize("value, spoken", [(0, 2 + 11 * 200), (None, 2 + 11 * 90), ("bad", 2 + 11 * 90), ("50", 2 + 11 * 4)])
def test_limit_setting(tts, tmp_path, monkeypatch, value, spoken):
    monkeypatch.setitem(conf(), "tts_max_chars", value)
    reply = long_tts.speak("开头" + SENTENCE * 200, str(tmp_path / "out"))
    _finish(reply.content)
    assert _frames(reply.content) == spoken


def test_failing_middle_piece_keeps_what_came_before(tts, tmp_path):
    text = "开头" + SENTENCE * 30 + "坏的一句。" + SENTENCE * 50
    tts.fail = "坏的"
    reply = long_tts.speak(text, str(tmp_path / "out"))
    assert reply.type == ReplyType.VOICE
    _finish(reply.content)
    pieces = long_tts.split_text(text, [200, 1000, 3000])
    bad = next(i for i, p in enumerate(pieces) if "坏的" in p)
    assert 0 < bad < len(pieces) - 1
    assert _frames(reply.content) == sum(len(p) for p in pieces[:bad])
    assert sum("坏的" in c for c in tts.calls) == 2  # tried again once
    assert not long_tts.is_whole(reply.content)


def test_failing_first_piece_is_an_error_without_a_file(tts, tmp_path):
    tts.fail = "开头"
    reply = long_tts.speak(LONG_TEXT, str(tmp_path / "out"))
    assert reply.type == ReplyType.ERROR
    assert not (tmp_path / "out.wav").exists()


# -- /uploads ----------------------------------------------------------------

@pytest.fixture
def uploads(tmp_path, monkeypatch):
    folder = tmp_path / "uploads"
    folder.mkdir()
    monkeypatch.setattr(files_api, "_require_auth", lambda: None)
    monkeypatch.setattr(files_api, "_get_upload_dir", lambda agent_id=None: str(folder))
    monkeypatch.setattr(files_api.web, "input", lambda **kwargs: types.SimpleNamespace(agent_id=""))

    def get(name, agent, range_header=None):
        """(body, response headers); web.ctx is per thread, so set it here."""
        headers = {}
        env = {"HTTP_USER_AGENT": agent}
        if range_header:
            env["HTTP_RANGE"] = range_header
        web.ctx.env = env
        web.ctx.headers = []
        try:
            body = files_api.UploadsHandler().GET(name)
            headers.update(web.ctx.headers)
        finally:
            web.ctx.clear()
        return body, headers

    get.folder = folder
    return get


@pytest.mark.parametrize("range_header", [None, "bytes=0-"])
def test_browser_streams_speech_while_it_is_made(tts, uploads, range_header):
    tts.release.clear()
    reply = long_tts.speak(LONG_TEXT, str(uploads.folder / "voice"))
    body, headers = uploads("voice.wav", BROWSER, range_header)
    assert headers["Cache-Control"] == "no-store"
    first = next(body)
    # Audio is out while the other pieces are still being made.
    assert first[:4] == b"RIFF" and len(first) > 44
    assert not long_tts._live_file(reply.content).done
    tts.release.set()
    assert len(first) + sum(len(d) for d in body) == 44 + 2 * len(LONG_TEXT)


@pytest.mark.parametrize("agent, range_header", [(PHONE_APP, None), (BROWSER, "bytes=0-1")])
def test_other_requests_wait_for_the_whole_file(tts, uploads, agent, range_header):
    tts.release.clear()
    long_tts.speak(LONG_TEXT, str(uploads.folder / "voice"))
    answer = []
    worker = threading.Thread(
        target=lambda: answer.append(uploads("voice.wav", agent, range_header)), daemon=True)
    worker.start()
    worker.join(0.3)
    assert worker.is_alive()
    tts.release.set()
    worker.join(10)
    body, headers = answer[0]
    if range_header:
        assert body == b"RI"
        assert headers["Content-Range"] == f"bytes 0-1/{44 + 2 * len(LONG_TEXT)}"
    else:
        assert len(body) == 44 + 2 * len(LONG_TEXT)
        assert struct.unpack("<I", body[40:44])[0] == 2 * len(LONG_TEXT)
    assert headers["Cache-Control"] == "public, max-age=86400"


def test_speech_that_ended_early_is_not_cached(tts, uploads):
    tts.fail = "坏的"
    reply = long_tts.speak(LONG_TEXT + "坏的一句。", str(uploads.folder / "voice"))
    _finish(reply.content)
    _, headers = uploads("voice.wav", PHONE_APP)
    assert headers["Cache-Control"] == "no-store"
