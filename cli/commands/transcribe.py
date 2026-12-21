"""Transcribe a local recording without creating a chat turn."""

import os
import subprocess
import sys
import tempfile
import wave
from array import array
from pathlib import Path

import click

from cli.utils import ensure_sys_path

_RATE = 16000
_FRAME = _RATE // 50  # 20 ms of mono PCM16
_MAX_SECONDS = 3600
_MAX_CUE = 10 * _RATE
_PAUSE = _RATE // 2
_PAD = _RATE // 10


def _decode(source, pcm):
    # Only decode a local media container. In particular, do not follow
    # playlists or send the original video to the speech provider.
    try:
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-xerror",
            "-protocol_whitelist", "file", "-format_whitelist", "wav,mp3,ogg,flac,mov,matroska",
            "-i", str(source.absolute()), "-map", "0:a:0", "-ac", "1",
            "-af", f"aresample={_RATE}:async=1:first_pts=0",
            "-t", str(_MAX_SECONDS + 1), "-f", "s16le", str(pcm),
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=180)
    except FileNotFoundError:
        raise click.ClickException("Install ffmpeg and put it on PATH to transcribe recordings.") from None
    except (subprocess.SubprocessError, OSError):
        raise click.ClickException("Could not decode the first audio track. Check the media file and ffmpeg.") from None
    if pcm.stat().st_size > _MAX_SECONDS * _RATE * 2:
        raise click.ClickException("The recording exceeds one hour. Split it into shorter files.")


def _passages(stream):
    """Find non-quiet spans, preserving short pauses and 100 ms of padding."""
    position = end = 0
    start = None
    while True:
        raw = stream.read(_FRAME * 2)
        if not raw:
            break
        samples = array("h", raw)
        if sys.byteorder == "big":
            samples.byteswap()
        position += len(samples)
        if max(samples) > 100 or min(samples) < -100:
            if start is None:
                start = max(0, position - len(samples) - _PAD)
            end = position
        if start is None:
            continue
        if position - end >= _PAUSE:
            yield start, end + _PAD
            start = None
    if start is not None:
        yield start, min(position, end + _PAD)


def _segments(stream):
    # Balance a long passage across cues. A fixed stride can leave a
    # fraction of a word as a separate request at the end.
    for start, end in _passages(stream):
        length = end - start
        count = (length + _MAX_CUE - 1) // _MAX_CUE
        for i in range(count):
            yield start + i * length // count, start + (i + 1) * length // count


def _timestamp(sample, separator=","):
    seconds, ms = divmod(sample * 1000 // _RATE, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{ms:03}"


def _render(cues, suffix):
    if suffix == ".txt":
        return "".join(text + "\n" for _, _, text in cues)
    vtt = suffix == ".vtt"
    blocks = ["WEBVTT"] if vtt else []
    separator = "." if vtt else ","
    for index, (start, end, text) in enumerate(cues, 1):
        times = f"{_timestamp(start, separator)} --> {_timestamp(end, separator)}"
        # A provider can return newlines or markup. Keep each cue plain text.
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        blocks.append(f"{index}\n{times}\n{text}")
    return "\n\n".join(blocks) + "\n\n"


def _recognize(pcm, ranges):
    from bridge.bridge import Bridge
    from bridge.reply import ReplyType
    from config import load_config

    try:
        load_config()
    except Exception:
        raise click.ClickException("Could not load CowAgent configuration.") from None

    bridge = Bridge.new_instance()
    clip = pcm.with_suffix(".wav")
    cues = []
    with pcm.open("rb") as stream:
        for index, (start, end) in enumerate(ranges, 1):
            stream.seek(start * 2)
            with wave.open(str(clip), "wb") as wav:
                wav.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
                wav.writeframes(stream.read((end - start) * 2))
            click.echo(f"Transcribing {index}/{len(ranges)} at {_timestamp(start)}", err=True)
            try:
                reply = bridge.fetch_voice_to_text(str(clip))
            except Exception:
                reply = None
            if getattr(reply, "type", None) != ReplyType.TEXT or not isinstance(reply.content, str):
                raise click.ClickException(
                    f"Speech recognition failed at {_timestamp(start)}. Check your ASR settings."
                )
            text = " ".join(reply.content.split())
            if text:
                cues.append((start, end, text))
    if not cues:
        raise click.ClickException("No speech was recognized.")
    return cues


@click.command(context_settings={"help_option_names": ["--help"]})
@click.argument("media", type=click.Path(exists=True, dir_okay=False, readable=True, path_type=Path))
@click.option("-o", "--output", required=True, type=click.Path(dir_okay=False, path_type=Path),
              help="New UTF-8 file ending in .txt, .srt or .vtt.")
@click.option("--dry-run", is_flag=True, help="Count segments locally without sending audio or saving a file.")
def transcribe(media, output, dry_run):
    """Transcribe a local recording with configured ASR providers, without chat.

    Requires ffmpeg. Subtitle times are approximate audio segment boundaries.
    Auto ASR can use multiple providers. Preview the workload with --dry-run.
    """
    if not media.is_file():
        raise click.ClickException("Select a regular local file.")
    suffix = output.suffix.lower()
    if suffix not in (".txt", ".srt", ".vtt"):
        raise click.BadParameter("Choose .txt, .srt or .vtt.", param_hint="--output")
    if os.path.lexists(output):
        raise click.ClickException("Output already exists. Choose a new file.")
    if not output.parent.is_dir() or not os.access(output.parent, os.W_OK):
        raise click.ClickException("Select an existing, writable output directory.")

    ensure_sys_path()
    from common.atomic_write import create_text_exclusive

    try:
        with tempfile.TemporaryDirectory(prefix="cow-transcribe-") as directory:
            pcm = Path(directory) / "audio.pcm"
            _decode(media, pcm)
            with pcm.open("rb") as stream:
                ranges = list(_segments(stream))
            if not ranges:
                raise click.ClickException("No audible audio found.")
            if dry_run:
                seconds = sum(end - start for start, end in ranges) / _RATE
                click.echo(f"{len(ranges)} segments, {seconds:.2f} seconds of audio. Nothing sent or saved.")
                return
            # The CLI runs in its own process. Some adapters log the full
            # transcript or provider response, even at the default log level.
            from common.log import logger
            disabled = logger.disabled
            logger.disabled = True
            try:
                cues = _recognize(pcm, ranges)
            finally:
                logger.disabled = disabled
        create_text_exclusive(output, _render(cues, suffix), newline="\n")
    except FileExistsError:
        raise click.ClickException("Output already exists. Choose a new file.") from None
    except OSError:
        raise click.ClickException("Could not read or write files. Check permissions and free space.") from None
    click.echo(f"Saved {len(cues)} segments to {output}")
