# encoding:utf-8
"""
Speech for long text, playable before all of it is synthesized.

Only the first `tts_max_chars` characters are spoken, which bounds the cost of
one reply.

Text longer than a single request is split on sentence boundaries into pieces
each provider accepts, and the pieces are synthesized a few at a time. When the
audio can be appended to (wav, mp3) the output file plays once the first piece
is in: the rest is appended in order while a listener is already hearing it,
and the upload route streams the file as it grows (see live_reader). The first
pieces are short so speech starts within seconds, and grow so each piece is
ready before playback reaches it. Other formats are joined once all is done.
"""
import os
import re
import shutil
import struct
import threading
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor

from bridge.reply import Reply, ReplyType
from common.log import logger
from common.tmp_dir import TmpDir
from config import conf
from voice import audio_convert

# Longest text spoken when `tts_max_chars` is missing or not a number.
_DEFAULT_MAX_CHARS = 1000

# Longest text per request, as a weighted length where a CJK character counts
# 2 (the way DeepSeek bills). None: the provider splits long text itself.
# Pieces stay well under each documented maximum, so the audio of one piece
# stays small and the pieces synthesize in parallel.
_SEGMENT_LIMITS = {
    "deepseek": 3000,   # 10,000 billing characters per request
    "openai": 3000,     # 4,096 characters
    "minimax": 3000,    # 10,000 characters
    "tencent": 280,     # 150 Chinese characters on the basic API
    "baidu": None,      # switches to its long-text API
    "edge": None,
    "google": None,
    "pytts": None,
}
_DEFAULT_SEGMENT_LIMIT = 1000
# Speech is made about seven times faster than it plays, so a piece is ready in
# time when it is at most a few times longer than all the audio before it.
# Browsers start playing a stream only after about five seconds of audio, which
# the first piece is well over.
_LEAD_PIECES = (200, 1000)
# Up to this much goes in one request, as it always did.
_SINGLE_REQUEST_WEIGHT = 600
_MAX_WORKERS = 3
_APPENDABLE = (".wav", ".mp3")
# How long a stream reader waits on a file that stopped growing, and a caller
# on one still being written.
_LIVE_IDLE_SECONDS = 600

_SENTENCE_END = re.compile(r"(?<=[。！？!?；;…\n])|(?<=\.)(?=\s)")
_CLAUSE_END = re.compile(r"(?<=[，,、：:])")


def _weight(text: str) -> int:
    return sum(2 if ord(ch) >= 0x2E80 else 1 for ch in text)


def segment_limit(provider: str):
    return _SEGMENT_LIMITS.get((provider or "").strip().lower(), _DEFAULT_SEGMENT_LIMIT)


def _max_chars() -> int:
    try:
        return int(conf().get("tts_max_chars", _DEFAULT_MAX_CHARS))
    except (TypeError, ValueError):
        return _DEFAULT_MAX_CHARS


def truncate_text(text: str, max_chars: int) -> str:
    """The start of text, at most max_chars long; 0 or less means no limit.

    It ends at the last sentence end within the limit, or the last clause end
    when that would drop more than half of what fits, or else at the limit.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    for boundary in (_SENTENCE_END, _CLAUSE_END):
        # A boundary right at the limit counts, so one more character is
        # searched: "." only ends a sentence when whitespace follows it.
        ends = [m.start() for m in boundary.finditer(text[:max_chars + 1])]
        end = max((e for e in ends if e <= max_chars), default=0)
        if end * 2 >= max_chars:
            return text[:end]
    return text[:max_chars]


def _hard_split(text: str, limit: int) -> list:
    pieces, current, size = [], "", 0
    for ch in text:
        w = 2 if ord(ch) >= 0x2E80 else 1
        if current and size + w > limit:
            pieces.append(current)
            current, size = "", 0
        current += ch
        size += w
    if current:
        pieces.append(current)
    return pieces


def split_text(text: str, limits: list) -> list:
    """Pieces of text, each within its limit; the last limit holds for the rest.

    Pieces end at sentence ends where they can, then at clauses, and only a run
    with neither is cut by length.
    """
    chunks, current, size = [], "", 0
    pending = [u for u in reversed(_SENTENCE_END.split(text)) if u]
    while pending:
        unit = pending.pop()
        limit = limits[min(len(chunks), len(limits) - 1)]
        w = _weight(unit)
        if current and size + w > limit:
            chunks.append(current)
            current, size = "", 0
            pending.append(unit)
            continue
        if w > limit:
            parts = [p for p in _CLAUSE_END.split(unit) if p]
            if len(parts) < 2:
                parts = _hard_split(unit, limit)
            pending.extend(reversed(parts))
            continue
        current += unit
        size += w
    if current:
        chunks.append(current)
    return [c for c in chunks if c.strip()]


def _wav_header(params: tuple, data_size: int) -> bytes:
    channels, sampwidth, rate = params
    riff = 0xFFFFFFFF if data_size == 0xFFFFFFFF else 36 + data_size
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI", b"RIFF", riff, b"WAVE", b"fmt ", 16, 1, channels, rate,
        rate * channels * sampwidth, channels * sampwidth, sampwidth * 8, b"data", data_size,
    )


_MP3_BITRATES = {
    1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_MP3_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _mp3_audio(data: bytes) -> bytes:
    """The MPEG frames of one piece, without its ID3 tags or Xing/Info header."""
    if data[:3] == b"ID3" and len(data) >= 10:
        size = (data[6] & 0x7F) << 21 | (data[7] & 0x7F) << 14 | (data[8] & 0x7F) << 7 | (data[9] & 0x7F)
        data = data[10 + size + (10 if data[5] & 0x10 else 0):]
    if len(data) >= 128 and data[-128:-125] == b"TAG":
        data = data[:-128]
    if len(data) < 4 or data[0] != 0xFF or data[1] & 0xE0 != 0xE0 or (data[1] >> 1) & 3 != 1:
        return data
    # The first frame of an encoder's output may be a Xing/Info header that
    # states the frame count of this piece alone; left in, players report the
    # first piece's duration for the whole file.
    version = (data[1] >> 3) & 3
    rate_idx = (data[2] >> 2) & 3
    bitrate_idx = data[2] >> 4
    if version == 1 or rate_idx == 3 or bitrate_idx in (0, 15):
        return data
    bitrate = _MP3_BITRATES[1 if version == 3 else 2][bitrate_idx] * 1000
    rate = _MP3_RATES[version][rate_idx]
    padding = (data[2] >> 1) & 1
    frame_len = (144 if version == 3 else 72) * bitrate // rate + padding
    mono = (data[3] >> 6) == 3
    side_info = (17 if mono else 32) if version == 3 else (9 if mono else 17)
    tag = data[4 + side_info:8 + side_info]
    if tag in (b"Xing", b"Info") or data[36:40] == b"VBRI":
        return data[frame_len:]
    return data


def _join_audio(paths: list) -> str:
    """One file of the pieces, for formats that can't be appended to (needs ffmpeg)."""
    ext = os.path.splitext(paths[0])[1].lower()
    if any(os.path.splitext(p)[1].lower() != ext for p in paths):
        raise ValueError("audio pieces have different formats")
    if audio_convert.AudioSegment is None:
        raise ImportError(f"pydub is required to join {ext} audio")
    out = os.path.join(TmpDir().path(), f"reply-joined-{uuid.uuid4().hex}{ext}")
    try:
        joined = None
        for path in paths:
            piece = audio_convert.AudioSegment.from_file(path, parameters=["-nostdin"])
            joined = piece if joined is None else joined + piece
        joined.export(out, format=ext.lstrip("."))
    except Exception:
        _remove_quietly(out)
        raise
    return out


class _LiveFile:
    """An audio file appended to piece by piece while it is already being read.

    A wav is written with the 0xFFFFFFFF size placeholders of a streamed wav,
    which players read as "until the data ends", and gets its real sizes once
    complete.
    """

    def __init__(self, path: str, ext: str):
        self.path = path
        self.ext = ext
        self.cond = threading.Condition()
        self.size = 0
        self.done = False
        self._fh = open(path, "wb")
        self._wav = None
        self._data = 0

    def append(self, piece: str) -> None:
        if self.ext == ".wav":
            with wave.open(piece, "rb") as src:
                params = (src.getnchannels(), src.getsampwidth(), src.getframerate())
                frames = src.readframes(src.getnframes())
            if self._wav is None:
                self._wav = params
                self._fh.write(_wav_header(params, 0xFFFFFFFF))
            elif params != self._wav:
                raise ValueError(f"wav pieces differ: {params} vs {self._wav}")
            self._fh.write(frames)
            self._data += len(frames)
        else:
            with open(piece, "rb") as src:
                self._fh.write(_mp3_audio(src.read()))
        self._fh.flush()
        with self.cond:
            self.size = self._fh.tell()
            self.cond.notify_all()

    def close(self) -> None:
        try:
            if self._wav is not None:
                self._fh.seek(0)
                self._fh.write(_wav_header(self._wav, self._data))
            self._fh.close()
        finally:
            with self.cond:
                self.done = True
                self.cond.notify_all()


_live_files = {}
# Files that ended early because a piece failed.
_cut_short = set()
_live_lock = threading.Lock()


def _live_key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _live_file(path: str):
    with _live_lock:
        return _live_files.get(_live_key(path))


def live_reader(path: str):
    """The bytes of a file speak() is still writing, as they arrive; None for any other file."""
    live = _live_file(path)
    if live is None:
        return None

    def read():
        with open(live.path, "rb") as f:
            idle_since = time.monotonic()
            while True:
                data = f.read(65536)
                if data:
                    idle_since = time.monotonic()
                    yield data
                    continue
                with live.cond:
                    if live.done and f.tell() >= os.path.getsize(live.path):
                        return
                    if not live.done:
                        live.cond.wait(1.0)
                if time.monotonic() - idle_since > _LIVE_IDLE_SECONDS:
                    return

    return read()


def wait_written(path: str, timeout: float = _LIVE_IDLE_SECONDS) -> None:
    """Block until speak() has finished writing path, if it is writing it."""
    live = _live_file(path)
    if live is None:
        return
    with live.cond:
        live.cond.wait_for(lambda: live.done, timeout)


def is_whole(path: str) -> bool:
    """False for speech still being written, or that ended early on a failure."""
    key = _live_key(path)
    with _live_lock:
        live = _live_files.get(key)
        return key not in _cut_short and (live is None or live.done)


def _remove_quietly(path: str) -> None:
    try:
        if path and os.path.isfile(path):
            os.remove(path)
    except OSError:
        pass


def _is_voice(reply) -> bool:
    return reply is not None and reply.type == ReplyType.VOICE and bool(reply.content)


def _settle(reply, dest: str):
    """Move a finished audio file to dest plus its extension."""
    if not _is_voice(reply):
        return reply
    target = dest + (os.path.splitext(reply.content)[1].lower() or ".mp3")
    shutil.move(reply.content, target)
    return Reply(ReplyType.VOICE, target)


def _discard(futures: list) -> None:
    """Drop pieces no longer wanted, deleting the audio of any still in flight."""
    for future in futures:
        future.cancel()
        future.add_done_callback(
            lambda f: f.cancelled() or (_is_voice(f.result()) and _remove_quietly(f.result().content))
        )


def _append_rest(live: _LiveFile, futures: list, pool: ThreadPoolExecutor) -> None:
    index = 0
    whole = False
    try:
        for index, future in enumerate(futures):
            reply = future.result()
            if not _is_voice(reply):
                logger.warning(
                    f"[LongTTS] piece {index + 2} failed, speech ends early: {getattr(reply, 'content', None)}"
                )
                _discard(futures[index + 1:])
                return
            try:
                live.append(reply.content)
            finally:
                _remove_quietly(reply.content)
        whole = True
    except Exception as e:
        logger.warning(f"[LongTTS] appending piece {index + 2} failed, speech ends early: {e}")
        _discard(futures[index + 1:])
    finally:
        if not whole:
            # Before close(), which wakes the readers that check is_whole().
            with _live_lock:
                _cut_short.add(_live_key(live.path))
        live.close()
        with _live_lock:
            _live_files.pop(_live_key(live.path), None)
        pool.shutdown(wait=False)
        logger.info(f"[LongTTS] finished {live.path}")


def speak(text: str, dest: str) -> Reply:
    """Speech for text at dest plus its extension, ready to play on return.

    Text over `tts_max_chars` is cut (see truncate_text). For text that takes
    several requests, a wav or mp3 returns once its first piece is written, and
    the rest keeps being appended in the background.
    """
    from bridge.bridge import Bridge

    total = len(text)
    text = truncate_text(text, _max_chars())
    if len(text) < total:
        logger.info(f"[LongTTS] speaking the first {len(text)} of {total} chars (tts_max_chars)")
    bridge = Bridge()
    limit = segment_limit(str(bridge.get_bot_type("text_to_voice") or ""))
    chunks = []
    if limit and _weight(text) > min(_SINGLE_REQUEST_WEIGHT, limit):
        chunks = split_text(text, [min(n, limit) for n in _LEAD_PIECES] + [limit])
    if len(chunks) <= 1:
        return _settle(bridge.fetch_text_to_voice(text), dest)

    def piece(chunk: str):
        reply = None
        for _ in range(2):
            try:
                reply = bridge.fetch_text_to_voice(chunk)
            except Exception as e:
                logger.warning(f"[LongTTS] piece raised: {e}")
                reply = None
            if _is_voice(reply):
                break
        return reply

    logger.info(f"[LongTTS] {_weight(text)} weighted chars in {len(chunks)} pieces")
    # Made once here, so the parallel pieces don't each create the provider.
    bridge.get_bot("text_to_voice")
    pool = ThreadPoolExecutor(max_workers=_MAX_WORKERS)
    futures = [pool.submit(piece, chunk) for chunk in chunks]
    first = futures[0].result()
    if not _is_voice(first):
        _discard(futures[1:])
        pool.shutdown(wait=False)
        logger.warning(f"[LongTTS] first piece failed: {getattr(first, 'content', None)}")
        return first if first is not None else Reply(ReplyType.ERROR, "tts failed")

    ext = os.path.splitext(first.content)[1].lower()
    if ext in _APPENDABLE:
        live = None
        try:
            live = _LiveFile(dest + ext, ext)
            live.append(first.content)
        except Exception as e:
            logger.warning(f"[LongTTS] starting {dest + ext} failed: {e}")
            if live is not None:
                live.close()
                _remove_quietly(live.path)
            _discard(futures[1:])
            pool.shutdown(wait=False)
            return Reply(ReplyType.ERROR, str(e))
        finally:
            _remove_quietly(first.content)
        with _live_lock:
            _live_files[_live_key(live.path)] = live
        threading.Thread(target=_append_rest, args=(live, futures[1:], pool), daemon=True).start()
        return Reply(ReplyType.VOICE, live.path)

    # Not appendable: wait for every piece, then join them.
    replies = [first] + [f.result() for f in futures[1:]]
    pool.shutdown(wait=False)
    paths = [r.content for r in replies if _is_voice(r)]
    try:
        failed = [r for r in replies if not _is_voice(r)]
        if failed:
            reply = failed[0]
            logger.warning(f"[LongTTS] {len(failed)} of {len(chunks)} pieces failed: {getattr(reply, 'content', None)}")
            return reply if reply is not None else Reply(ReplyType.ERROR, "tts failed")
        return _settle(Reply(ReplyType.VOICE, _join_audio(paths)), dest)
    except Exception as e:
        logger.warning(f"[LongTTS] joining {len(paths)} pieces failed: {e}")
        return Reply(ReplyType.ERROR, str(e))
    finally:
        for path in paths:
            _remove_quietly(path)
