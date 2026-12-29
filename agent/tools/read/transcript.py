# encoding:utf-8

"""What is said in an audio file, through the configured speech recognition."""

import array
import os
import sys
import tempfile
import threading
import wave
from collections import OrderedDict
from typing import Callable, List

from common.log import logger

# Providers cap the length of one clip; 120 seconds is the lowest among them.
_CHUNK_SECONDS = 100
# A cut looks for the quietest moment in the last part of its chunk, so words stay whole.
_CUT_WINDOW_SECONDS = 20
_MAX_SECONDS = 60 * 60
_CACHE_SIZE = 16

_cache: "OrderedDict[tuple, List[str]]" = OrderedDict()
_cache_lock = threading.Lock()


class TranscriptError(Exception):
    pass


def transcribe(path: str, cancelled: Callable[[], bool] = lambda: False) -> List[str]:
    """Lines of ``[mm:ss] text``, one per part of the recording.

    Raises TranscriptError when nothing could be recognized.
    """
    stat = os.stat(path)
    key = (os.path.realpath(path), stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return list(_cache[key])
    with tempfile.TemporaryDirectory(prefix="cow_asr_") as folder:
        lines = _transcribe(path, folder, cancelled)
    with _cache_lock:
        _cache[key] = lines
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return list(lines)


def _transcribe(path: str, folder: str, cancelled) -> List[str]:
    from voice.audio_convert import any_to_wav
    wav_path = os.path.join(folder, "audio.wav")
    # Read as 16 kHz mono PCM below, which a WAV of its own need not be.
    try:
        if path.lower().endswith(".wav"):
            from pydub import AudioSegment
            AudioSegment.from_file(path).set_frame_rate(16000).set_channels(1).set_sample_width(2) \
                .export(wav_path, format="wav")
        else:
            any_to_wav(path, wav_path)
    except Exception as e:
        logger.warning(f"[Read] Could not decode {os.path.basename(path)}: {type(e).__name__}")
        raise TranscriptError("the audio could not be decoded; ffmpeg or pydub may be missing") from e

    lines = []
    with wave.open(wav_path, "rb") as audio:
        rate = audio.getframerate()
        total = audio.getnframes()
        limit = min(total, _MAX_SECONDS * rate)
        start = 0
        while start < limit:
            if cancelled():
                raise TranscriptError("stopped by the user")
            audio.setpos(start)
            data = audio.readframes(min(_CHUNK_SECONDS * rate, limit - start))
            frames = len(data) // 2
            if start + frames < limit:
                frames = _quiet_cut(data, rate)
            if not frames:
                break
            text = _recognize(data[:frames * 2], rate, folder)
            if text:
                lines.append(f"[{start // rate // 60:02d}:{start // rate % 60:02d}] {text}")
            start += frames
    if not lines:
        raise TranscriptError("no speech was recognized")
    if limit < total:
        lines.append(f"[Only the first {_MAX_SECONDS // 60} minutes were transcribed; "
                     f"cut the rest into its own file to read it.]")
    return lines


def _quiet_cut(data: bytes, rate: int) -> int:
    """How many frames of ``data`` to keep, ending at its quietest late moment."""
    samples = array.array("h")
    samples.frombytes(data[:len(data) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    step = rate // 10
    begin = max(0, len(samples) - _CUT_WINDOW_SECONDS * rate)
    best, best_level = len(samples), None
    for at in range(begin, len(samples) - step + 1, step):
        level = sum(map(abs, samples[at:at + step]))
        if best_level is None or level <= best_level:
            best, best_level = at + step // 2, level
    return best


def _recognize(pcm: bytes, rate: int, folder: str) -> str:
    from bridge.bridge import Bridge
    from bridge.reply import ReplyType
    clip = os.path.join(folder, "clip.wav")
    with wave.open(clip, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    try:
        reply = Bridge().fetch_voice_to_text(clip)
    except Exception as e:
        logger.warning(f"[Read] Speech recognition failed: {e}")
        raise TranscriptError("speech recognition failed or is not configured") from e
    if reply is None or reply.type != ReplyType.TEXT:
        logger.warning(f"[Read] Speech recognition failed: {getattr(reply, 'content', None)}")
        raise TranscriptError("speech recognition failed or is not configured")
    return " ".join(str(reply.content or "").split())
