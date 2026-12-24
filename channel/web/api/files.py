"""Everything that moves bytes: uploads, downloads, preview, voice.

Attachments on the way in, workspace files and uploads on the way out, the
sandboxed preview iframe, and the two voice routes. The preview and file
routes are the ones a path traversal would hurt, so both gate on
_is_path_allowed.
"""

import base64
import datetime
import hashlib
import hmac
import itertools
import json
import mimetypes
import os
import random
import re
import subprocess
import sys
import wave
from email.utils import formatdate, parsedate_to_datetime

import web

# ReplyType was never actually in scope here: web_channel.py reached for it
# through "from bridge.context import *", which does not export it, so a TTS
# reply raised NameError instead of being checked.
from bridge.reply import ReplyType
from channel.web.core._common import (
    _can_reveal_in_file_manager,
    _is_path_allowed,
    _get_preview_secret,
    _get_query_token,
    _get_upload_dir,
    _is_within_directory,
    _raw_web_input,
    _request_agent_id,
    _require_auth,
    _scoped_agent_id,
)
from channel.web.core.channel import WebChannel
from common.log import logger
from common.moved_paths import rebase_moved_path
from common.utils import constant_time_equals


_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")

# Types a browser runs scripts in when the file is opened directly. Agents
# write files from untrusted input, and such a page would otherwise run as the
# console's origin.
_ACTIVE_TYPES = {"text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml"}
_PAGE_SANDBOX = "sandbox allow-scripts allow-popups allow-forms allow-modals"


def _sandbox_active_content(content_type: str) -> None:
    """Give script-capable files an opaque origin; non-HTML ones get no scripts at all.

    A `?token=` stays readable from `location` even inside the sandbox, so a
    page opened with one gets no scripts either.
    """
    ct = content_type.split(";")[0].strip().lower()
    if ct not in _ACTIVE_TYPES and not ct.endswith("+xml"):
        return
    scripts = ct == "text/html" and not _get_query_token()
    web.header('X-Content-Type-Options', 'nosniff')
    web.header('Content-Security-Policy', _PAGE_SANDBOX if scripts else "sandbox")


def _file_body(path: str) -> bytes:
    """The file, or the one byte range the request asks for.

    Media players seek, and on phones even start some MP4s, with Range
    requests; without 206 answers a video can only be played straight
    through. Multi-range requests are rare enough to get the whole file.

    Conditional requests are what make an interrupted download resumable: a
    client only splices the tail onto the bytes it already holds when the file
    is provably the one they came from. That identity is a strong ETag derived
    from the file alone - a value that varied per request, or carried the query
    token, would make every client discard its partial copy.
    """
    stat = os.stat(path)
    size = stat.st_size
    etag = f'"{size:x}-{stat.st_mtime_ns:x}"'
    env = web.ctx.get('env') or {}
    web.header('Accept-Ranges', 'bytes')
    web.header('ETag', etag)
    web.header('Last-Modified', formatdate(stat.st_mtime, usegmt=True))

    # The client already holds this exact file: answer without the body.
    if _not_modified(env, etag, stat.st_mtime):
        web.ctx.status = '304 Not Modified'
        return b''

    m = _RANGE_RE.match((env.get('HTTP_RANGE') or '').strip())
    # A range only makes sense while the bytes the client holds are still this
    # file's. Otherwise the whole file is the answer, which clients read as a
    # signal to start over instead of splicing two versions together.
    if m and not _if_range_matches(env, etag, stat.st_mtime):
        m = None
    if not m or not (m.group(1) or m.group(2)):
        with open(path, 'rb') as f:
            return f.read()
    first, last = m.groups()
    if first:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
    else:
        start, end = max(size - int(last), 0), size - 1
    if start >= size or start > end:
        web.ctx.status = '416 Range Not Satisfiable'
        web.header('Content-Range', f'bytes */{size}')
        return b''
    web.ctx.status = '206 Partial Content'
    web.header('Content-Range', f'bytes {start}-{end}/{size}')
    web.header('Content-Length', str(end - start + 1))
    with open(path, 'rb') as f:
        f.seek(start)
        return f.read(end - start + 1)


def _not_modified(env: dict, etag: str, mtime: float) -> bool:
    """Whether the client's copy is still current, by ETag or by date.

    ``If-None-Match`` wins when both are present, as RFC 7232 requires: a date
    only resolves to the second, while an ETag identifies the bytes.
    """
    if_none_match = (env.get('HTTP_IF_NONE_MATCH') or '').strip()
    if if_none_match:
        if if_none_match == '*':
            return True
        # A list of tags, each optionally weak; the comparison ignores the weak
        # prefix, not the tag it precedes. Written out because the project still
        # runs on Python 3.7, where str.removeprefix does not exist.
        for tag in if_none_match.split(','):
            tag = tag.strip()
            if tag == etag or (tag.startswith('W/') and tag[2:] == etag):
                return True
        return False
    if_modified_since = (env.get('HTTP_IF_MODIFIED_SINCE') or '').strip()
    if if_modified_since:
        return _not_newer_than(mtime, if_modified_since)
    return False


def _if_range_matches(env: dict, etag: str, mtime: float) -> bool:
    """Whether a resumed range may be answered, judged by ``If-Range``.

    Without the header no resumption is being attempted, so the range stands on
    its own. With it, only the same version qualifies: an ETag has to match
    exactly (weak tags never do), and a date means the file is not newer.
    """
    if_range = (env.get('HTTP_IF_RANGE') or '').strip()
    if not if_range:
        return True
    if if_range.startswith(('"', 'W/')):
        return if_range == etag
    return _not_newer_than(mtime, if_range)


def _not_newer_than(mtime: float, http_date: str) -> bool:
    """A resource is unchanged when it was last modified no later than the date given.

    ``Last-Modified`` carries whole seconds, so the comparison is at that
    resolution; a sub-second mtime is truncated rather than rounded up.
    """
    try:
        return int(mtime) <= int(parsedate_to_datetime(http_date).timestamp())
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def _decode_dir_token(token: str) -> str:
    """Verify and decode a /preview directory token. Raises ValueError if invalid."""
    body, _, sig = (token or "").partition(".")
    if not body or not sig:
        raise ValueError("Malformed preview token")
    padding = "=" * (-len(body) % 4)
    try:
        real = base64.urlsafe_b64decode(body + padding).decode("utf-8")
    except Exception:
        raise ValueError("Malformed preview token")
    expected = hmac.new(_get_preview_secret(), real.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    if not constant_time_equals(sig, expected):
        raise ValueError("Bad preview token signature")
    return real


class UploadHandler:
    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        return WebChannel().upload_file()


class VoiceAsrHandler:
    """Receive a mic recording, persist it under uploads/ and run ASR.
    Returns {status, text, audio_url} so the UI can render a playback bubble."""
    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')

        saved_path = None
        try:
            params = _raw_web_input()
            agent_id = _scoped_agent_id(params)
            file_obj = params.get("file")
            if file_obj is None:
                return json.dumps({"status": "error", "message": "no audio file"})

            filename = getattr(file_obj, "filename", "") or "recording.webm"
            ext = os.path.splitext(filename)[1].lower() or ".webm"
            if ext not in (".webm", ".ogg", ".opus", ".mp4", ".m4a", ".mp3", ".wav"):
                ext = ".webm"

            upload_dir = _get_upload_dir(agent_id)
            os.makedirs(upload_dir, exist_ok=True)
            ts = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
            saved_name = f"voice_input_{ts}_{random.randint(0, 9999)}{ext}"
            saved_path = os.path.join(upload_dir, saved_name)
            with open(saved_path, "wb") as f:
                f.write(file_obj.file.read() if hasattr(file_obj, "file") else file_obj.value)

            suffix = f"?agent_id={agent_id}" if agent_id else ""
            audio_url = f"/uploads/{saved_name}{suffix}"

            from bridge.bridge import Bridge
            reply = Bridge().fetch_voice_to_text(saved_path)
            if reply is None:
                return json.dumps({
                    "status": "error",
                    "message": "ASR returned no reply",
                    "audio_url": audio_url,
                })

            from bridge.reply import ReplyType
            if reply.type == ReplyType.TEXT:
                return json.dumps({
                    "status": "success",
                    "text": reply.content or "",
                    "audio_url": audio_url,
                })
            return json.dumps({
                "status": "error",
                "message": reply.content or "ASR failed",
                "audio_url": audio_url,
            })
        except Exception as e:
            logger.exception(f"[VoiceAsrHandler] failed: {e}")
            return json.dumps({"status": "error", "message": str(e)})


def _assistant_snapshot(session_id, message_seq, agent_id):
    """The conversation store and assistant message a clip belongs to, or (None, None).

    Captured before synthesis: seq can be reused after a deletion, and a
    message can change while its audio is made.
    """
    if not (session_id and isinstance(message_seq, int)
            and not isinstance(message_seq, bool) and message_seq >= 0):
        return None, None
    try:
        from agent.memory import get_conversation_store
        from agent.registry import get_agent_registry
        profile = get_agent_registry().get(agent_id)
        store = get_conversation_store(profile.workspace)
        return store, store.get_assistant_message_snapshot(session_id, message_seq)
    except Exception as e:
        logger.debug(f"[VoiceTtsHandler] snapshot skipped: {e}")
        return None, None


def _attach_audio(store, snapshot, session_id, message_seq, url):
    """Keep the clip on its message, unless that message is gone or changed."""
    if store is None or snapshot is None:
        return
    try:
        store.attach_extras_to_assistant(
            session_id, message_seq, {"audio": {"url": url, "kind": "tts"}}, snapshot,
        )
    except Exception as e:
        logger.debug(f"[VoiceTtsHandler] persist skipped: {e}")


class VoiceTtsHandler:
    """On-demand TTS for the in-chat "read aloud" button. Returns the
    audio URL and (when session_id is given) persists it onto the message."""

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            data = json.loads(web.data() or b"{}")
            return self.speak(
                (data.get("text") or "").strip(),
                (data.get("session_id") or "").strip(),
                data.get("message_seq"),
                data.get("agent_id"),
            )
        except Exception as e:
            logger.exception(f"[VoiceTtsHandler] failed: {e}")
            return json.dumps({"status": "error", "message": str(e)})

    def speak(self, text, session_id, message_seq, agent_id) -> str:
        """Synthesise the whole clip; the JSON answer names where it was published."""
        if not text:
            return json.dumps({"status": "error", "message": "empty text"})
        channel = WebChannel()
        if not channel._tts_provider_ready():
            return json.dumps({"status": "error", "message": "tts not configured"})
        store, snapshot = _assistant_snapshot(session_id, message_seq, agent_id)

        from bridge.bridge import Bridge
        reply = Bridge().fetch_text_to_voice(text)
        if reply is None or reply.type != ReplyType.VOICE or not reply.content:
            msg = getattr(reply, "content", "") or "tts failed"
            return json.dumps({"status": "error", "message": str(msg)})

        url = channel._publish_tts_audio(reply.content, agent_id)
        if not url:
            return json.dumps({"status": "error", "message": "publish failed"})
        _attach_audio(store, snapshot, session_id, message_seq, url)
        return json.dumps({"status": "success", "audio_url": url})


class VoiceTtsStreamHandler:
    """Speak `text` as it is synthesised: raw PCM under chunked transfer encoding.

    A client that plays PCM itself starts on the first chunk instead of
    waiting for the whole clip. The same audio is written to uploads/ as a
    WAV whose URL is in `X-Audio-Url`, so history replays it without asking
    again. A vendor that cannot stream gets the buffered answer instead.
    """

    def POST(self):
        _require_auth()
        try:
            data = json.loads(web.data() or b"{}")
            text = (data.get("text") or "").strip()
            session_id = (data.get("session_id") or "").strip()
            message_seq, agent_id = data.get("message_seq"), data.get("agent_id")
            first, chunks, fmt = b"", None, None
            if text:
                from bridge.bridge import Bridge
                try:
                    bot = Bridge().get_bot("text_to_voice")
                    chunks, fmt = bot.textToVoiceStream(text), bot.STREAM_PCM_FORMAT
                    # Committed only once audio is in hand, so a vendor that
                    # refuses to stream still gets the JSON answer below.
                    first = next(chunks, b"") if chunks else b""
                except Exception as e:
                    logger.warning(f"[VoiceTtsStreamHandler] not streamed: {e}")
            if not first:
                if chunks is not None:
                    chunks.close()
                web.header('Content-Type', 'application/json; charset=utf-8')
                return VoiceTtsHandler().speak(text, session_id, message_seq, agent_id)

            upload_dir = _get_upload_dir(agent_id)
            os.makedirs(upload_dir, exist_ok=True)
            name = f"voice_reply_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}_{random.randint(0, 9999)}.wav"
            url = f"/uploads/{name}" + (f"?agent_id={agent_id}" if agent_id else "")
            web.header('Content-Type', 'audio/pcm')
            web.header('X-Audio-Format', f"pcm;rate={fmt[0]};channels={fmt[1]};bits={fmt[2] * 8}")
            web.header('X-Audio-Url', url)
            web.header('Cache-Control', 'no-store')
            web.header('X-Accel-Buffering', 'no')
            store, snapshot = _assistant_snapshot(session_id, message_seq, agent_id)
            return self._relay(first, chunks, fmt, os.path.join(upload_dir, name), url,
                               store, snapshot, session_id, message_seq)
        except Exception as e:
            logger.exception(f"[VoiceTtsStreamHandler] failed: {e}")
            web.header('Content-Type', 'application/json; charset=utf-8')
            return json.dumps({"status": "error", "message": str(e)})

    @staticmethod
    def _relay(first, chunks, fmt, wav_path, url, store, snapshot, session_id, message_seq):
        """Forward every chunk to the client and into the WAV kept for replay."""
        rate, channels, width = fmt
        complete = False
        try:
            with wave.open(wav_path, "wb") as wav:
                wav.setparams((channels, width, rate, 0, "NONE", "not compressed"))
                for chunk in itertools.chain([first], chunks):
                    wav.writeframes(chunk)
                    yield chunk
            complete = True
            _attach_audio(store, snapshot, session_id, message_seq, url)
        except Exception as e:
            # A stream that died half way is no clip to keep.
            logger.warning(f"[VoiceTtsStreamHandler] stream ended early: {e}")
        finally:
            chunks.close()
            if not complete:
                try:
                    os.remove(wav_path)
                except OSError:
                    pass


class UploadsHandler:
    def GET(self, file_name):
        _require_auth()
        try:
            params = web.input(agent_id='')
            upload_dir = _get_upload_dir(_request_agent_id(params))
            full_path = os.path.realpath(os.path.join(upload_dir, file_name))
            if not _is_within_directory(os.path.realpath(upload_dir), full_path):
                raise web.notfound()
            if not os.path.isfile(full_path):
                raise web.notfound()
            content_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
            web.header('Content-Type', content_type)
            web.header('Cache-Control', 'public, max-age=86400')
            _sandbox_active_content(content_type)
            return _file_body(full_path)
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Error serving upload: {e}")
            raise web.notfound()


class FileServeHandler:
    def GET(self):
        _require_auth()
        try:
            params = web.input(path="")
            file_path = params.path
            if not file_path or not os.path.isabs(file_path):
                raise web.notfound()
            # Resolve symlinks and confine access to the allowed root dirs,
            # so this endpoint can't be abused to read arbitrary files (e.g. /etc/passwd, ~/.ssh).
            # Defaults to the user home dir plus the agent workspace; set web_file_serve_root="/"
            # to allow the whole filesystem.
            file_path = os.path.realpath(rebase_moved_path(file_path))
            if not _is_path_allowed(file_path):
                raise web.notfound()
            if not os.path.isfile(file_path):
                raise web.notfound()
            content_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
            file_name = os.path.basename(file_path)
            from urllib.parse import quote
            web.header('Content-Type', content_type)
            web.header('Content-Disposition', f"inline; filename*=UTF-8''{quote(file_name)}")
            # Workspace outputs can be regenerated at the same path, including
            # twice within an artifact URL's timestamp second. Revalidate the
            # current bytes instead of hiding an update behind an hour of cache.
            web.header('Cache-Control', 'no-cache')
            _sandbox_active_content(content_type)
            return _file_body(file_path)
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Error serving file: {e}")
            raise web.notfound()


class FileRevealHandler:
    """POST /api/file/reveal {path}: show a file in the system file manager.

    Local-only (see _can_reveal_in_file_manager), and confined to the same
    roots /api/file serves from.
    """

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            if not _can_reveal_in_file_manager():
                return json.dumps({"status": "error", "message": "Only available on this machine"})
            data = json.loads(web.data() or b"{}")
            path = str(data.get("path") or "")
            if not path or not os.path.isabs(path):
                return json.dumps({"status": "error", "message": "path must be absolute"})
            path = os.path.realpath(path)
            if not _is_path_allowed(path) or not os.path.exists(path):
                return json.dumps({"status": "error", "message": "File not found"})
            _reveal_path(path)
            return json.dumps({"status": "success"})
        except Exception as e:
            logger.error(f"[WebChannel] Reveal in file manager failed: {e}")
            return json.dumps({"status": "error", "message": str(e)})


def _reveal_path(path: str) -> None:
    """Open the file manager on ``path``, selecting it where the OS can."""
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path], **quiet)
    elif sys.platform == "win32":
        # explorer wants the quotes inside its own /select, argument, which a
        # list argv would wrap the wrong way. Windows paths can't contain '"'.
        subprocess.Popen(f'explorer /select,"{path}"', **quiet)
    else:
        target = path if os.path.isdir(path) else os.path.dirname(path)
        subprocess.Popen(["xdg-open", target], start_new_session=True, **quiet)


# Injected into previewed HTML so the iframe's scrollbars match the app chrome
# instead of falling back to the platform default (wide, opaque track).
# Placed at the top of <head> so a page that styles its own scrollbars still wins.
_PREVIEW_SCROLLBAR_CSS = (
    "<style>"
    "html{scrollbar-width:thin;scrollbar-color:rgba(128,128,128,.45) transparent}"
    "::-webkit-scrollbar{width:8px;height:8px}"
    "::-webkit-scrollbar-track{background:transparent}"
    "::-webkit-scrollbar-corner{background:transparent}"
    "::-webkit-scrollbar-thumb{background:rgba(128,128,128,.45);border-radius:4px;"
    "border:2px solid transparent;background-clip:padding-box}"
    "::-webkit-scrollbar-thumb:hover{background:rgba(128,128,128,.7);"
    "background-clip:padding-box}"
    "</style>"
)

# Injected ahead of the page's own scripts, so a framed page scrolls only
# itself. A native scrollIntoView() or focus() inside an iframe also scrolls
# every scrollable ancestor of the frame in the host page: a page that
# brings "today" into view on load would drag the artifacts list, or the
# chat, along with it. Here both scroll the frame's own containers and
# viewport, and nothing above it. Opened as a tab, the page keeps the natives.
_PREVIEW_SCROLL_GUARD_JS = """<script>(function(){
if(window.top===window)return;
var E=Element.prototype,root=function(){return document.scrollingElement||document.documentElement;};
function delta(start,size,viewStart,viewSize,mode){
if(mode==='start')return start-viewStart;
if(mode==='end')return start+size-viewStart-viewSize;
if(mode==='center')return start+size/2-viewStart-viewSize/2;
if(start<viewStart)return start-viewStart;
if(start+size>viewStart+viewSize)return Math.min(start-viewStart,start+size-viewStart-viewSize);
return 0;}
function scrollable(n){var s=getComputedStyle(n);return /auto|scroll|overlay/.test(s.overflowX+s.overflowY)&&(n.scrollHeight>n.clientHeight||n.scrollWidth>n.clientWidth);}
E.scrollIntoView=function(arg){
var o=arg===false?{block:'end'}:(arg&&typeof arg==='object'?arg:{block:'start'});
var block=o.block||'start',inline=o.inline||'nearest',behavior=o.behavior||'auto',top=root();
for(var n=this.parentElement;n;n=n.parentElement){
var isRoot=n===top;if(!isRoot&&!scrollable(n))continue;
var r=this.getBoundingClientRect(),v=isRoot?{top:0,left:0}:n.getBoundingClientRect();
var vt=v.top+(isRoot?0:n.clientTop),vl=v.left+(isRoot?0:n.clientLeft);
var dy=delta(r.top,r.height,vt,isRoot?innerHeight:n.clientHeight,block);
var dx=delta(r.left,r.width,vl,isRoot?innerWidth:n.clientWidth,inline);
if(dx||dy)(isRoot?window:n).scrollBy({top:dy,left:dx,behavior:behavior});
if(isRoot)break;}};
var focus=HTMLElement.prototype.focus;
HTMLElement.prototype.focus=function(o){
var keep=o&&o.preventScroll;focus.call(this,Object.assign({},o,{preventScroll:true}));
if(!keep&&this.isConnected)this.scrollIntoView({block:'nearest'});};
})();</script>"""

# The sandbox gives the page an opaque origin, where reading localStorage,
# sessionStorage or document.cookie throws. Pages commonly read a saved theme
# first thing, and the exception stops the rest of their script, leaving content
# that fades in on load invisible. In-memory stand-ins keep such pages working;
# nothing persists, and the console's own storage stays out of reach.
_PREVIEW_STORAGE_SHIM_JS = """<script>(function(){
function mem(){var d={};return Object.create(Storage.prototype,{
getItem:{value:function(k){k=String(k);return Object.prototype.hasOwnProperty.call(d,k)?d[k]:null;}},
setItem:{value:function(k,v){d[String(k)]=String(v);}},
removeItem:{value:function(k){delete d[String(k)];}},
clear:{value:function(){d={};}},
key:{value:function(i){var k=Object.keys(d);return i<k.length?k[i]:null;}},
length:{get:function(){return Object.keys(d).length;}}});}
['localStorage','sessionStorage'].forEach(function(n){
try{window[n];}catch(e){try{Object.defineProperty(window,n,{value:mem(),configurable:true});}catch(e2){}}});
try{document.cookie;}catch(e){var jar={};try{Object.defineProperty(document,'cookie',{configurable:true,
get:function(){return Object.keys(jar).map(function(k){return k+'='+jar[k];}).join('; ');},
set:function(v){var p=String(v).split(';')[0],i=p.indexOf('=');if(i>0)jar[p.slice(0,i).trim()]=p.slice(i+1).trim();}});}catch(e2){}}
})();</script>"""

_HEAD_OPEN_RE = re.compile(rb"<head\b[^>]*>", re.IGNORECASE)
_HTML_OPEN_RE = re.compile(rb"<html\b[^>]*>", re.IGNORECASE)


def _inject_preview_chrome(raw: bytes) -> bytes:
    """Insert the storage shim, the scrollbar stylesheet and the scroll guard into a previewed HTML document."""
    chrome = (_PREVIEW_STORAGE_SHIM_JS + _PREVIEW_SCROLLBAR_CSS + _PREVIEW_SCROLL_GUARD_JS).encode("utf-8")
    for pattern in (_HEAD_OPEN_RE, _HTML_OPEN_RE):
        m = pattern.search(raw)
        if m:
            return raw[: m.end()] + chrome + raw[m.end():]
    return chrome + raw


class PreviewHandler:
    """
    Directory-mounted file server for the preview panel: /preview/<token>/<relpath>

    Unlike /api/file (single file, query param) this mounts the file's directory,
    so relative assets inside a generated HTML page resolve normally. The token is
    HMAC-signed, which is what authorizes the request - the sandboxed iframe can't
    send the auth cookie.
    """

    def GET(self, path_info):
        try:
            token, _, rel_path = (path_info or "").partition("/")
            if not token or not rel_path:
                raise web.notfound()

            from urllib.parse import unquote
            rel_path = unquote(rel_path)

            try:
                base_dir = rebase_moved_path(_decode_dir_token(token))
            except ValueError:
                raise web.notfound()

            full_path = os.path.realpath(os.path.join(base_dir, rel_path))
            base_real = os.path.realpath(base_dir)
            # Confine to the mounted directory, then to the globally allowed roots.
            if os.path.commonpath([full_path, base_real]) != base_real:
                raise web.notfound()
            if not _is_path_allowed(full_path) or not os.path.isfile(full_path):
                raise web.notfound()

            content_type = mimetypes.guess_type(full_path)[0] or "application/octet-stream"
            web.header('Content-Type', content_type)
            web.header('Cache-Control', 'no-cache')
            web.header('X-Content-Type-Options', 'nosniff')
            is_html = content_type.startswith("text/html")
            if is_html:
                # Agent-generated pages are untrusted. The CSP sandbox forces an
                # opaque origin even when the page is opened as a top-level tab,
                # so it can't read the console's localStorage auth token; the
                # panel's iframe already applies the same flags.
                #
                # No frame-ancestors here: the desktop renderer is loaded from
                # file:// (or the Vite dev server), so 'self' would block its
                # preview iframe outright. The sandbox is what carries the
                # security guarantee; framing alone reveals nothing extra.
                web.header('Content-Security-Policy', _PAGE_SANDBOX)
                with open(full_path, 'rb') as f:
                    return _inject_preview_chrome(f.read())
            _sandbox_active_content(content_type)
            return _file_body(full_path)
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Error serving preview: {e}")
            raise web.notfound()
