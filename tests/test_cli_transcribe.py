"""Local media export, including a real CLI run against loopback ASR."""

import io
import json
import os
import shutil
import subprocess
import sys
import threading
import wave
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from click.testing import CliRunner

from bridge.reply import Reply, ReplyType
from cli.cli import main
from cli.commands import transcribe as command


def _audio(ms):
    return b"\x00\x10" * (16 * ms)


def _quiet(ms):
    return b"\x00\x00" * (16 * ms)


def test_continuous_speech_has_no_gaps_or_duplicate_samples():
    recording = _audio(65001)
    ranges = list(command._segments(io.BytesIO(recording)))
    assert len(ranges) == 7
    assert ranges[0][0] == 0 and ranges[-1][1] == len(recording) // 2
    assert all(a[1] == b[0] for a, b in zip(ranges, ranges[1:]))
    assert all(0 < end - start <= 160000 for start, end in ranges)
    assert min(end - start for start, end in ranges) > 9 * 16000
    assert command._timestamp(ranges[-1][1]) == "00:01:05,001"


@pytest.fixture
def invoke(tmp_path, monkeypatch):
    import config
    from bridge.bridge import Bridge

    source = tmp_path / "sample.mp3"
    source.write_bytes(b"original")
    scratch = []
    calls = []

    def decoded(path, pcm):
        assert path == source
        scratch.append(pcm.parent)
        pcm.write_bytes(_quiet(1000) + _audio(800) + _quiet(1000) + _audio(600))

    def recognize(self, path):
        with wave.open(path, "rb") as wav:
            calls.append((wav.getframerate(), wav.getnchannels(), wav.getnframes()))
        return replies.pop(0)

    replies = [Reply(ReplyType.TEXT, "Hello\n\nworld"), Reply(ReplyType.TEXT, "你好 <test>")]
    monkeypatch.setattr(command, "_decode", decoded)
    monkeypatch.setattr(config, "load_config", lambda: None)
    monkeypatch.setattr(Bridge.__wrapped__, "fetch_voice_to_text", recognize)

    def run(extension="srt", *args):
        dest = tmp_path / ("out." + extension)
        result = CliRunner().invoke(main, ["transcribe", str(source), "-o", str(dest), *args])
        assert all(not path.exists() for path in scratch)
        assert source.read_bytes() == b"original"
        return result, dest

    return run, calls, replies


@pytest.mark.parametrize("suffix,expected", [
    ("txt", "Hello world\n你好 <test>\n"),
    ("srt", "1\n00:00:00,900 --> 00:00:01,900\nHello world\n\n"
            "2\n00:00:02,700 --> 00:00:03,400\n你好 &lt;test&gt;\n\n"),
    ("vtt", "WEBVTT\n\n1\n00:00:00.900 --> 00:00:01.900\nHello world\n\n"
            "2\n00:00:02.700 --> 00:00:03.400\n你好 &lt;test&gt;\n\n"),
])
def test_formats_preserve_timeline_and_unicode(invoke, suffix, expected):
    run, calls, _ = invoke
    result, dest = run(suffix)
    assert result.exit_code == 0, result.output
    assert dest.read_bytes() == expected.encode()
    assert calls == [(16000, 1, 16000), (16000, 1, 11200)]
    assert "Hello" not in result.output


@pytest.mark.parametrize("bad", [None, Reply(ReplyType.ERROR, "private"), Reply(ReplyType.TEXT, ["private"])])
def test_failure_halfway_leaves_no_export(invoke, bad):
    run, calls, replies = invoke
    replies[1] = bad
    result, dest = run()
    assert result.exit_code != 0 and len(calls) == 2
    assert "00:00:02,700" in result.output and "private" not in result.output
    assert not dest.exists()


def test_dry_run_reports_work_without_asr_or_file(invoke):
    run, calls, _ = invoke
    result, dest = run("vtt", "--dry-run")
    assert result.exit_code == 0
    assert "2 segments, 1.70 seconds" in result.output
    assert not calls and not dest.exists()


def test_empty_recognition_is_not_a_successful_export(invoke):
    run, _, replies = invoke
    replies[:] = [Reply(ReplyType.TEXT, "  ")] * 2
    result, dest = run()
    assert result.exit_code != 0 and not dest.exists()


def test_no_clobber_or_unnecessary_requests(invoke, tmp_path):
    run, calls, _ = invoke
    (tmp_path / "out.srt").write_bytes(b"keep")
    result, dest = run()
    assert result.exit_code != 0 and dest.read_bytes() == b"keep"
    assert run("doc")[0].exit_code != 0
    assert not calls


def test_silence_is_not_sent(invoke, monkeypatch):
    run, calls, _ = invoke
    monkeypatch.setattr(command, "_decode", lambda path, pcm: pcm.write_bytes(_quiet(2000)))
    result, dest = run()
    assert result.exit_code != 0 and "No audible" in result.output
    assert not calls and not dest.exists()


@pytest.mark.parametrize("failure", ["missing", "timeout", "invalid", "long"])
def test_decode_errors_precede_asr(tmp_path, monkeypatch, failure):
    source = tmp_path / "input.wav"
    source.write_bytes(b"original")

    def decode(args, **kwargs):
        assert kwargs["timeout"] > 0 and "-nostdin" in args
        if failure == "long":
            with open(args[-1], "wb") as f:
                f.truncate(16000 * 2 * 3600 + 2)
        elif failure == "timeout":
            raise subprocess.TimeoutExpired(args, 180)
        elif failure == "missing":
            raise FileNotFoundError
        else:
            raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(subprocess, "run", decode)
    dest = tmp_path / "output.txt"
    result = CliRunner().invoke(main, ["transcribe", str(source), "-o", str(dest)])
    assert result.exit_code != 0 and not dest.exists()
    assert ("one hour" if failure == "long" else "ffmpeg") in result.output


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_cli_video_to_subtitles_with_configured_provider(tmp_path):
    media = tmp_path / "lesson clip.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:d=3",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-af",
        "volume=enable='between(t,1,2)':volume=0", "-c:v", "mpeg4", "-c:a", "aac", str(media),
    ], check=True, timeout=20)
    calls = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            header = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
            body = self.rfile.read(int(self.headers["Content-Length"]))
            parts = BytesParser(policy=policy.default).parsebytes(header + body)
            fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
                      for p in parts.iter_parts()}
            with wave.open(io.BytesIO(fields["file"]), "rb") as wav:
                calls.append((self.path, fields["model"], wav.getframerate(), wav.getnchannels()))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"text": f"private phrase {len(calls)}"}).encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cfg = {"voice_to_text": "custom:local", "voice_to_text_model": "offline",
               "custom_providers": [{"id": "local", "api_base": f"http://127.0.0.1:{server.server_port}/v1"}]}
        (tmp_path / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR")}
        env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path), COW_DATA_DIR=str(tmp_path),
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONUTF8="1")
        try:
            result = subprocess.run([sys.executable, "-m", "cli", "transcribe", media.name, "-o", "out.srt"],
                                    cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
        finally:
            server.shutdown()
    assert result.returncode == 0, result.stderr
    assert calls == [("/v1/audio/transcriptions", b"offline", 16000, 1)] * 2
    output = (tmp_path / "out.srt").read_text(encoding="utf-8")
    assert output.count(" --> ") == 2 and output.index("private phrase 1") < output.index("private phrase 2")
    assert "private phrase" not in result.stdout + result.stderr + (tmp_path / "run.log").read_text(encoding="utf-8")
