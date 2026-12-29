"""Voice input that is transcribed while the user talks.

``POST /api/voice/live`` starts a recording. ``POST /api/voice/live/<id>``
adds audio to it and answers with the text so far, so any HTTP client can
follow along without a socket. See voice/live.py for what happens in between.
"""

import base64
import binascii
import json
import os

import web

from channel.web.core._common import _get_upload_dir, _require_auth, _scoped_agent_id
from common.log import logger


def _body() -> dict:
    data = json.loads(web.data() or b"{}")
    return data if isinstance(data, dict) else {}


def _answer(**fields) -> str:
    return json.dumps({"status": "success", **fields}, ensure_ascii=False)


def _failure(message) -> str:
    return json.dumps({"status": "error", "message": str(message)}, ensure_ascii=False)


class VoiceLiveHandler:
    """Start a recording. ``live`` in the answer is false when the speech
    provider can't stream: the text then only comes with the end.
    ``keep`` stores the recording and returns its ``audio_url`` at the end."""
    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from voice.live import start_session
            body = _body()
            session = start_session(_scoped_agent_id(body), keep_audio=bool(body.get("keep")))
            return _answer(id=session.id, live=session.live)
        except Exception as e:
            logger.exception(f"[VoiceLiveHandler] failed to start: {e}")
            return _failure(e)


class VoiceLiveAudioHandler:
    """Add ``audio`` (base64, 16 kHz mono 16-bit PCM), which starts at byte
    ``offset`` of the recording. ``end`` finishes it, ``cancel`` drops it."""
    def POST(self, session_id):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        from voice.live import LiveError, drop_session, get_session
        session = get_session(session_id)
        if session is None:
            return _failure("no such recording")
        try:
            body = _body()
            if body.get("cancel"):
                drop_session(session)
                return _answer(sentences=[])
            audio = base64.b64decode(body.get("audio") or "", validate=True)
            if audio:
                session.add(int(body.get("offset") or 0), audio)
            if not body.get("end"):
                return _answer(**session.state())
            session.end()
            if session.audio_url is None:
                session.audio_url = _keep(session.audio(), _scoped_agent_id(body))
            state = session.state()
            mic = f" (mic ready after {int(body['mic_ms'])} ms)" if body.get("mic_ms") else ""
            logger.info(f"[VoiceLive]{mic} {' '.join(s['text'] for s in state['sentences'])}")
            return _answer(**state, audio_url=session.audio_url)
        except (LiveError, ValueError, TypeError, binascii.Error) as e:
            logger.warning(f"[VoiceLive] {e}")
            return _failure(e)


def _keep(pcm: bytes, agent_id) -> str:
    if not pcm:
        return ""
    from voice import recordings
    from voice.live import write_wav
    try:
        folder = _get_upload_dir(agent_id)
        os.makedirs(folder, exist_ok=True)
        recordings.prune(folder)
        name = recordings.new_name(".wav")
        write_wav(os.path.join(folder, name), pcm)
        return recordings.url_for(name, agent_id)
    except OSError as e:
        logger.warning(f"[VoiceLive] could not keep the recording: {e}")
        return ""
