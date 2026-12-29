# encoding:utf-8

"""
Live transcription: text comes back while the user is still talking.

A client sends its microphone audio piece by piece (16 kHz mono 16-bit PCM) and
reads the text so far from each answer; see channel/web/api/voice_live.py. A
``LiveSession`` keeps the audio that is not settled yet, so a connection lost
on the way to the provider is opened again where the last finished sentence
ended. When that fails too, or the provider can't stream at all, the audio
left over is recognised in one go at the end.
"""

import importlib
import threading
import time
import uuid
import wave
from typing import Callable, Iterator, List, NamedTuple, Optional

from common.log import logger
from config import conf

SAMPLE_RATE = 16000
BYTES_PER_MS = SAMPLE_RATE * 2 // 1000
# Audio is passed on in pieces of this size, the 100 ms providers recommend.
PIECE_BYTES = 100 * BYTES_PER_MS

# Providers that stream, and the module with their Transcriber.
_TRANSCRIBERS = {
    "dashscope": "voice.dashscope.live_asr",
    "volcengine": "voice.volcengine.live_asr",
    "cowagent": "voice.cowagent.live_asr",
    "linkai": "voice.linkai.live_asr",
}

MAX_CONNECT_FAILURES = 2
# A session nobody has called for this long was abandoned.
IDLE_SECONDS = 60
# How long the end waits for the provider's last words.
FINISH_SECONDS = 6
# Audio kept at most: about 15 minutes.
MAX_PENDING_BYTES = 15 * 60 * 1000 * BYTES_PER_MS
# Less audio than this holds no word worth a request of its own.
MIN_REST_BYTES = 300 * BYTES_PER_MS


class LiveError(Exception):
    """The recognition failed; the message can be shown to the user."""


class Result(NamedTuple):
    text: str
    # The sentence is over and its text won't change.
    final: bool
    # Where the sentence ends, in ms from the first audio sent; None if unknown.
    end_ms: Optional[int] = None


class Transcriber:
    """One streaming connection to a provider."""

    def open(self) -> None:
        """Connect; returns once audio can be sent."""
        raise NotImplementedError

    def send(self, pcm: bytes) -> None:
        raise NotImplementedError

    def finish(self) -> None:
        """No more audio will come. Called from the thread that sends."""
        raise NotImplementedError

    def results(self) -> Iterator[Result]:
        """Results as they come, ending after the last one that follows ``finish``.
        Each replaces the ones before it until one is final."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


def streaming_providers() -> List[str]:
    return list(_TRANSCRIBERS)


def hotwords(agent_names=()) -> dict:
    """Words the recogniser should expect, each with how strongly (1-5, or 50)."""
    words = {}
    configured = conf().get("voice_hotwords") or []
    if isinstance(configured, str):
        configured = configured.replace("，", ",").split(",")
    for word in ["CowAgent", *configured]:
        if isinstance(word, str) and word.strip():
            words[word.strip()] = 50
    for name in agent_names:
        if isinstance(name, str) and name.strip():
            words.setdefault(name.strip(), 4)
    return words


def transcriber_factory(provider: str, agent_names=()) -> Optional[Callable[[], Transcriber]]:
    """What opens a connection to ``provider``; None when it can't stream."""
    module = _TRANSCRIBERS.get(provider)
    if not module:
        return None
    try:
        return importlib.import_module(module).factory(hotwords(agent_names))
    except ImportError as e:
        logger.warning(f"[LiveASR] {provider} is unavailable: {e}")
        return None


class LiveSession:
    """One recording being transcribed. ``live`` tells whether text comes before its end."""

    def __init__(self, open_transcriber: Optional[Callable[[], Transcriber]],
                 recognise: Callable[[bytes], str], keep_audio: bool = False):
        self.id = uuid.uuid4().hex
        self.live = open_transcriber is not None
        self._open_transcriber = open_transcriber
        self._recognise = recognise
        self._keep_audio = keep_audio
        self._cond = threading.Condition()
        # Audio from byte `_start` of the recording on; what came before is settled.
        self._pcm = bytearray()
        self._start = 0
        self._settled = 0
        self._sentences: List[str] = []
        self._partial = ""
        self._ended = False
        self._ending = threading.Lock()
        self._complete = False
        self._done = False
        self._closed = False
        self._connection: Optional[Transcriber] = None
        self._touched = time.monotonic()
        # Where the recording was stored, once it was.
        self.audio_url: Optional[str] = None
        if self.live:
            threading.Thread(target=self._run, name="live-asr", daemon=True).start()

    # ---- the client's side ----

    @property
    def received(self) -> int:
        return self._start + len(self._pcm)

    @property
    def idle(self) -> bool:
        return time.monotonic() - self._touched > IDLE_SECONDS

    def add(self, offset: int, pcm: bytes) -> None:
        """Take audio that starts at byte ``offset`` of the recording. A piece sent
        again after a lost answer is recognised by its offset and not taken twice."""
        with self._cond:
            self._touched = time.monotonic()
            if self._ended:
                return
            if self._closed:
                raise LiveError("the recording has timed out")
            known = self.received - offset
            if known < 0:
                raise LiveError("audio is missing")
            if len(self._pcm) + len(pcm) > MAX_PENDING_BYTES:
                raise LiveError("the recording is too long")
            self._pcm.extend(pcm[known:])
            self._cond.notify_all()

    def state(self) -> dict:
        """The text so far, and the byte up to which the audio is settled: a client
        that loses the session only has to have the rest recognised again."""
        with self._cond:
            sentences = [{"text": text, "final": True} for text in self._sentences]
            if self._partial:
                sentences.append({"text": self._partial, "final": False})
            return {"sentences": sentences, "settled": self._settled}

    def end(self) -> None:
        """No more audio; returns once all of it is recognised. Safe to call again
        when the answer to the first call was lost."""
        with self._ending:
            if not self._complete:
                self._end()
                self._complete = True

    def _end(self) -> None:
        with self._cond:
            self._touched = time.monotonic()
            self._ended = True
            self._cond.notify_all()
            if self.live:
                self._cond.wait_for(lambda: self._done or not self.live, FINISH_SECONDS)
            finished = self._done
            # From here on the provider's results come too late.
            self._closed = True
            rest = bytes(self._pcm[self._settled - self._start:])
            partial = self._partial
        self.close()
        if finished:
            return
        text = ""
        if len(rest) >= MIN_REST_BYTES:
            try:
                text = self._recognise(rest)
            except LiveError:
                # What was on screen already is better than an error.
                if not partial and not self._sentences:
                    raise
                text = partial
        with self._cond:
            self._partial = ""
            if text:
                self._sentences.append(text)
            self._settled = self.received

    def audio(self) -> bytes:
        """The whole recording, when it was kept."""
        return bytes(self._pcm) if self._keep_audio else b""

    def close(self) -> None:
        """Hang up. What was recognised stays readable."""
        with self._cond:
            self._closed = True
            connection, self._connection = self._connection, None
            self._cond.notify_all()
        if connection:
            connection.close()

    # ---- the provider's side ----

    def _run(self) -> None:
        failures = 0
        while not self._closed:
            began = self._settled
            try:
                self._stream()
                return
            except Exception as e:
                if self._closed:
                    return
                # A connection that got somewhere earns new attempts.
                failures = 1 if self._settled > began else failures + 1
                logger.warning(f"[LiveASR] connection lost ({failures}): {e}")
                if failures > MAX_CONNECT_FAILURES:
                    break
                # One that timed out before anything was said is opened again with the first sound.
                with self._cond:
                    self._cond.wait_for(lambda: self._closed or self._ended or self.received > self._settled, IDLE_SECONDS)
        with self._cond:
            self.live = False
            self._cond.notify_all()

    def _stream(self) -> None:
        connection = self._open_transcriber()
        with self._cond:
            if self._closed:
                return
            self._connection = connection
            base = self._settled
        sender = None
        try:
            connection.open()
            sender = threading.Thread(target=self._send, args=(connection, base), name="live-asr-send", daemon=True)
            sender.start()
            for result in connection.results():
                self._take(result, base)
            with self._cond:
                if self._closed:
                    return
                if not self._ended:
                    raise LiveError("the provider ended the recognition")
                if self._partial:
                    self._sentences.append(self._partial)
                    self._partial = ""
                self._done = True
                self._cond.notify_all()
        finally:
            with self._cond:
                if self._connection is connection:
                    self._connection = None
                self._cond.notify_all()
            connection.close()
            if sender:
                sender.join(1)

    def _take(self, result: Result, base: int) -> None:
        with self._cond:
            if self._closed:
                return
            if not result.final:
                self._partial = result.text
                return
            self._partial = ""
            if result.text:
                self._sentences.append(result.text)
            if result.end_ms is not None:
                end = base + result.end_ms * BYTES_PER_MS
                self._settled = max(self._settled, min(end, self.received))
            if not self._keep_audio:
                del self._pcm[:self._settled - self._start]
                self._start = self._settled

    def _send(self, connection: Transcriber, position: int) -> None:
        try:
            while True:
                with self._cond:
                    ready = self._cond.wait_for(
                        lambda: self._connection is not connection or self._ended or self.received > position, 5)
                    if self._connection is not connection:
                        return
                    if not ready:
                        if self.idle:
                            break
                        continue
                    at = position - self._start
                    piece = bytes(self._pcm[at:at + PIECE_BYTES])
                    ended = self._ended
                if piece:
                    connection.send(piece)
                    position += len(piece)
                elif ended:
                    connection.finish()
                    return
            self.close()
        except Exception as e:
            logger.debug(f"[LiveASR] sending stopped: {e}")
            # Wakes the thread that reads, which decides what comes next.
            connection.close()


_sessions = {}
_sessions_lock = threading.Lock()


def start_session(agent_id: Optional[str] = None, keep_audio: bool = False) -> LiveSession:
    from bridge.bridge import Bridge
    from agent.registry import get_agent_registry

    try:
        names = [profile.name for profile in get_agent_registry().list()]
    except Exception as e:
        logger.debug(f"[LiveASR] no agent names: {e}")
        names = []
    # The first choice decides, so a vendor further down never gets the audio just because it streams.
    provider = Bridge().voice_to_text_providers()[0]
    session = LiveSession(transcriber_factory(provider, names), _recognise_file, keep_audio)
    with _sessions_lock:
        # Finished ones stay until here too, for a client that asks again.
        abandoned = [s for s in _sessions.values() if s.idle]
        for old in abandoned:
            del _sessions[old.id]
        _sessions[session.id] = session
    for old in abandoned:
        old.close()
    return session


def get_session(session_id: str) -> Optional[LiveSession]:
    with _sessions_lock:
        return _sessions.get(session_id)


def drop_session(session: LiveSession) -> None:
    with _sessions_lock:
        _sessions.pop(session.id, None)
    session.close()


def write_wav(path: str, pcm: bytes) -> None:
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm)


def _recognise_file(pcm: bytes) -> str:
    import os
    from bridge.bridge import Bridge
    from bridge.reply import ReplyType
    from common.tmp_dir import TmpDir

    path = os.path.join(TmpDir().path(), f"live_asr_{uuid.uuid4().hex}.wav")
    try:
        write_wav(path, pcm)
        reply = Bridge().fetch_voice_to_text(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if reply is not None and reply.type == ReplyType.TEXT:
        return (reply.content or "").strip()
    if reply is not None and reply.no_speech:
        return ""
    raise LiveError((reply.content if reply is not None else "") or "ASR failed")
