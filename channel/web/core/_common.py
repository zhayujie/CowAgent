"""Shared plumbing behind the web console.

What both sides of the channel need: the request-scoped helpers (auth, the
agent a request is addressed to, upload and workspace paths), the small value
types, and the module-level state that has to be one object per process.

It lives here because ``WebChannel`` and the request handlers both reach for
it. Nothing in this module knows about a handler or about the channel, so it
can be imported from either without a cycle -- which is the whole point:
before, the handlers and the channel had to share a module to share a helper.
"""

import base64
import contextlib
import errno
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from urllib.parse import quote

import web

from bridge.context import ContextType
from channel.chat_message import ChatMessage
from common.channel_registry import get_channel_manager
from common.deployment import is_app_bundled
from common.log import logger
from common.utils import constant_time_equals
from config import conf, get_data_root, get_device_dir, read_config_template


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".avi", ".mov", ".mkv"}

# Cap for a file the desktop client asks us to import by path. Matches the
# multipart body cap on the HTTP server so both upload routes agree.
MAX_LOCAL_IMPORT_BYTES = 512 * 1024 * 1024


def _is_loopback_request(env: Optional[dict] = None) -> bool:
    """True when the current request came straight from this machine.

    A request that went through a reverse proxy carries forwarding headers even
    if the proxy itself sits on localhost, so those disqualify it.
    """
    if env is None:
        env = getattr(web.ctx, "env", {}) or {}
    if env.get("HTTP_X_FORWARDED_FOR") or env.get("HTTP_X_REAL_IP"):
        return False
    addr = (env.get("REMOTE_ADDR") or "").strip()
    return addr in ("::1", "::ffff:127.0.0.1") or addr.startswith("127.")


def _can_reveal_in_file_manager() -> bool:
    """Whether opening a folder here lands in front of the person asking.

    Only when the browser is on this very machine and the machine has a
    desktop: for a remote or proxied console, or a headless server, the file
    manager would open somewhere nobody is looking, if at all.
    """
    if not _is_loopback_request():
        return False
    if sys.platform in ("darwin", "win32"):
        return True
    has_display = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    return bool(has_display and shutil.which("xdg-open"))


def _desktop_token_matches(env: Optional[dict] = None) -> bool:
    """Whether the request carries the secret the desktop shell handed us.

    The shell generates a random token per launch and passes it in via
    COW_DESKTOP_TOKEN when it spawns the backend, then sends it back on its own
    requests. A browser tab talking to the same port never sees the env of the
    process, so it can't forge this; a source run without the shell has no
    token, and the check simply fails closed.
    """
    expected = os.environ.get("COW_DESKTOP_TOKEN", "")
    if not expected:
        return False
    if env is None:
        env = getattr(web.ctx, "env", {}) or {}
    provided = env.get("HTTP_X_COW_DESKTOP_TOKEN", "")
    return bool(provided) and constant_time_equals(provided, expected)


@dataclass
class SSEStreamState:
    """Bounded, replayable event log for one web request."""

    condition: threading.Condition = field(default_factory=threading.Condition)
    events: deque = field(default_factory=deque)
    next_seq: int = 1
    total_bytes: int = 0
    last_active: float = field(default_factory=time.monotonic)
    main_done: bool = False
    main_done_at: Optional[float] = None
    # Auto speech is being made for the answer, which a long one can take minutes.
    tts_pending: bool = False
    stream_complete: bool = False
    completed_at: Optional[float] = None
    closed: bool = False
    # Where the stored transcript and this log last lined up: messages up to
    # ``stored_seq`` hold exactly what events up to ``stored_event_seq`` showed.
    stored_seq: Optional[int] = None
    stored_event_seq: int = 0


def _read_config_file_for_write() -> dict:
    """Baseline dict for a partial write to config.json.

    When the file does not exist yet (fresh install), seed from
    config-template.json — the very config the running process loaded. Starting
    from an empty dict would persist a file missing every template default
    (model, agent limits, ...), silently changing behavior after a restart.
    """
    config_path = os.path.join(get_data_root(), "config.json")
    if os.path.exists(config_path):
        with open(config_path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    seed = read_config_template()
    if seed and not is_app_bundled():
        # Same as load_config: a deployment that ran without config.json keeps full-access.
        seed["agent_permission_mode"] = "full-access"
    return seed


@contextlib.contextmanager
def _config_write_guard():
    """Hold the console's config-save lock across a read-modify-write.

    Every console handler rewrites the whole file: it reads config.json, changes
    a few keys and writes the dict back. Two of those overlapping without a
    shared lock each write back the copy they read, so whichever finishes last
    silently drops everything the other changed -- a channel credential typed
    while another tab saved its settings simply disappears, and the file is
    still valid so nothing reports an error. ``channel/web/api/config.py`` owns
    the lock and ``integrations.save_config_values`` already takes it; this is
    the same guard for the channel handlers. Imported lazily because
    ``channel.web.api.config`` imports this module.
    """
    from channel.web.api.config import _settings_save_lock

    with _settings_save_lock:
        yield


def _write_config_file_for_write(config_path: str, data: dict) -> None:
    """Write ``data`` to ``config_path`` without truncating the old file first.

    Every console save reads config.json, changes a few keys and writes the whole
    dict back. Writing straight into ``config_path`` truncates it before the new
    bytes are there, so anything that fails while serialising -- a value json
    cannot encode, a full disk, the process being killed -- leaves a half-written
    file. That is worse here than for a cache: ``load_config`` treats an
    unparseable user config as corruption, and on the desktop client the self-heal
    path quarantines the file and replaces it with config-template.json, so every
    API key, channel credential and custom provider goes with it. A source
    deployment instead raises and never starts. Building the result beside the
    file and replacing it means a failed save leaves whatever was there before.
    """
    # Write through a symlinked config.json rather than replacing the link.
    config_path = os.path.realpath(config_path)
    # A unique temp name per save: the console handlers run on a thread pool
    # without a lock, and a shared name would let two overlapping saves truncate
    # and rename each other's file.
    try:
        fd, tmp_path = tempfile.mkstemp(
            prefix=".config.", suffix=".tmp", dir=os.path.dirname(config_path) or "."
        )
    except PermissionError as e:
        # A writable config.json in a directory that is not: nothing to rename
        # beside it, so serialise fully first and write in place.
        if not os.path.isfile(config_path):
            raise
        text = json.dumps(data, indent=4, ensure_ascii=False)
        logger.warning(f"[WebChannel] Cannot create a temp file beside config.json ({e}), writing in place")
        with open(config_path, "w", encoding="utf-8") as dst:
            dst.write(text)
            dst.flush()
            os.fsync(dst.fileno())
        return
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        # mkstemp creates the file 0600 and os.replace swaps the inode, so carry
        # over the mode config.json already had (e.g. a user-tightened 0600).
        try:
            os.chmod(tmp_path, os.stat(config_path).st_mode & 0o7777)
        except OSError:
            pass
        try:
            os.replace(tmp_path, config_path)
        except OSError as e:
            # Some targets cannot be renamed over even though they can be
            # written: a single-file bind mount (EBUSY / EXDEV), or on Windows a
            # file another handle still has open (PermissionError). The document
            # is already fully serialised, so writing it in place can no longer
            # leave a half-encoded file behind.
            if not (isinstance(e, PermissionError) or e.errno in (errno.EBUSY, errno.EXDEV)):
                raise
            logger.warning(f"[WebChannel] Atomic replace of config.json failed ({e}), writing in place")
            with open(tmp_path, "r", encoding="utf-8") as src:
                text = src.read()
            with open(config_path, "w", encoding="utf-8") as dst:
                dst.write(text)
                dst.flush()
                os.fsync(dst.fileno())
            os.remove(tmp_path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _get_web_password() -> str:
    # Coerce to str so non-string values in config.json (e.g. numeric password) won't break comparisons
    pwd = conf().get("web_password", "")
    if pwd is None:
        return ""
    return str(pwd)


def _is_password_enabled():
    return bool(_get_web_password())


def _client_ip() -> str:
    env = getattr(web.ctx, "env", {}) or {}
    addr = (env.get("REMOTE_ADDR") or "").strip()
    # Forwarding headers are only believed from a proxy on this machine;
    # anyone else could set them to dodge the per-client limits. Even then
    # only what the proxy wrote counts: X-Real-IP, or the last X-Forwarded-For
    # hop, since proxies append to whatever the client sent.
    if addr in ("::1", "::ffff:127.0.0.1") or addr.startswith("127."):
        real = (env.get("HTTP_X_REAL_IP") or "").strip()
        forwarded = (env.get("HTTP_X_FORWARDED_FOR") or "").split(",")[-1].strip()
        return real or forwarded or addr
    return addr or "unknown"


# Set once the console owns its socket. The desktop watchdog waits on this to
# tell "still starting" apart from "wedged and never going to answer".
SERVING = threading.Event()

_BIND_ERROR_CODE_RE = re.compile(r"\[(WinError|Errno) (\d+)\]")


def _bind_error_codes(err: OSError):
    """Return ``(winerror, errno)`` for a bind failure.

    cheroot swallows the original exception: it re-raises a bare
    ``socket.error(msg)`` with neither errno nor ``__cause__`` set, so on the
    path we actually care about the code only survives inside the message text.
    """
    winerror = getattr(err, "winerror", None)
    err_no = err.errno
    if winerror is None and err_no is None:
        for kind, code in _BIND_ERROR_CODE_RE.findall(str(err)):
            if kind == "WinError":
                winerror = int(code)
            else:
                err_no = int(code)
    return winerror, err_no


def _log_bind_failure(host: str, port: int, err: OSError):
    """Explain a failed bind in terms the user can act on.

    Windows needs its own branch: a port can be permanently unbindable because
    Hyper-V/WSL2/Docker reserved the range it falls in (WinError 10013), and
    nothing is listening on it, so the usual "kill the stale process" advice
    sends people looking for a process that doesn't exist.
    """
    winerror, err_no = _bind_error_codes(err)
    if winerror == 10013:
        logger.error(
            f"[WebChannel] 端口 {port} 被系统保留，无法绑定（WinError 10013）。"
            f"通常是 Hyper-V/WSL2/Docker 占用了该端口段，可执行 "
            f"`netsh interface ipv4 show excludedportrange protocol=tcp` 查看，"
            f"或在 config.json 中把 web_port 改成区间外的端口"
        )
    elif winerror == 10048 or err_no in (48, 98):  # WSAEADDRINUSE / macOS / Linux
        logger.error(
            f"[WebChannel] 端口 {port} 已被占用，可执行 `cow restart` 清理残留进程，"
            f"或在 config.json 中修改 web_port"
        )
    else:
        logger.error(f"[WebChannel] 无法在 {host}:{port} 上启动服务: {err}")


def _session_expire_seconds():
    return int(conf().get("web_session_expire_days", 30)) * 86400


def _password_tag() -> str:
    """Tag of the current password under the session secret: changes with the
    password without giving it away."""
    password = _get_web_password().encode("utf-8", "surrogatepass")
    return hmac.new(_get_auth_secret(), password, hashlib.sha256).hexdigest()[:16]


def _auth_signature(ts_hex: str) -> str:
    """Signature of a session token issued at ``ts_hex``.

    Keyed by a random secret rather than the password, so a token that leaks
    (a sniffed request, a log line) can't be used to guess the password
    offline. A tag of the password is signed in, so changing the password
    still signs every session out.
    """
    message = f"{ts_hex}.{_password_tag()}".encode()
    return hmac.new(_get_auth_secret(), message, hashlib.sha256).hexdigest()


def _create_auth_token() -> str:
    """Create a stateless signed token: ``<timestamp_hex>.<signature_hex>``."""
    ts_hex = format(int(time.time()), "x")
    return f"{ts_hex}.{_auth_signature(ts_hex)}"


def _verify_auth_token(token):
    """Verify a signed token is valid and not expired.

    Stateless, so it survives server restarts; it stops working when the
    password changes. A token signed with the password itself, the earlier
    form, verifies too until it expires.
    """
    if not token or "." not in token:
        return False
    ts_hex, sig = token.split(".", 1)
    try:
        ts = int(ts_hex, 16)
    except ValueError:
        return False
    if time.time() - ts > _session_expire_seconds():
        return False
    if constant_time_equals(sig, _auth_signature(ts_hex)):
        return True
    password = _get_web_password().encode("utf-8", "surrogatepass")
    if not password:
        return False
    password_sig = hmac.new(password, ts_hex.encode(), hashlib.sha256).hexdigest()
    return constant_time_equals(sig, password_sig)


def _get_bearer_token():
    """Extract the token from an `Authorization: Bearer <token>` header.

    The desktop client renders from a file:// origin, so cross-origin cookies
    to http://127.0.0.1 are unreliable (SameSite=Lax cookies aren't sent). It
    therefore authenticates via this header instead; browsers keep using the
    cookie set by /auth/login.
    """
    auth = web.ctx.env.get("HTTP_AUTHORIZATION", "") or ""
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


def _get_query_token():
    """Extract a token from the `token` query param.

    Needed for SSE endpoints: EventSource can't set an Authorization header,
    and file:// cookies are unreliable, so the desktop client passes the token
    in the query string for /stream and /api/logs.
    """
    # Read the query string alone: web.input() would also consume a multipart
    # body, leaving nothing for handlers that parse the form themselves.
    try:
        from urllib.parse import parse_qs

        values = parse_qs(web.ctx.env.get("QUERY_STRING") or "").get("token") or [""]
        return values[-1] or ""
    except Exception:
        return ""


def _get_cookie_token():
    return web.cookies().get("cow_auth_token", "") or ""


# The browser drops the cookie on the date it was given, while the device it
# holds stays valid as long as it is used; handing it out again now and then
# keeps a browser in use signed in.
_COOKIE_REFRESH_INTERVAL = 86400
_cookie_given_at: dict = {}


def _set_auth_cookie(token: str) -> None:
    from channel.web.core import devices

    web.setcookie("cow_auth_token", token, expires=_session_expire_seconds(),
                  path="/", httponly=True, samesite="Lax")
    _cookie_given_at[devices.device_id_of(token)] = time.time()


def _refresh_auth_cookie(token: str) -> None:
    from channel.web.core import devices

    given = _cookie_given_at.get(devices.device_id_of(token), 0)
    if time.time() - given >= _COOKIE_REFRESH_INTERVAL:
        _set_auth_cookie(token)


def _check_auth():
    """Return True if request is authenticated or password not enabled."""
    if not _is_password_enabled():
        return True
    return _signed_in_as() is not None


def _signed_in_as() -> Optional[str]:
    """The member id behind the credential this request carries, or None
    without a valid one."""
    from agent.members import OWNER_ID

    cookie = _get_cookie_token()
    for token in (cookie, _get_bearer_token(), _get_query_token()):
        if _verify_auth_token(token):
            return OWNER_ID
        device = _console_device(token)
        if device is not None:
            if token == cookie:
                _refresh_auth_cookie(token)
            return device.get("member_id") or OWNER_ID
    return None


def _current_device_token() -> str:
    """The device token this request signed in with, if any."""
    from channel.web.core import devices

    for token in (_get_bearer_token(), _get_query_token(), _get_cookie_token()):
        if token.startswith(devices.TOKEN_PREFIX):
            return token
    return ""


def _console_device(token: str) -> Optional[dict]:
    from channel.web.core import devices

    if not token or not token.startswith(devices.TOKEN_PREFIX):
        return None
    device = devices.verify(token, ip=_client_ip())
    # A sync token only syncs; it never signs in to the console.
    return device if device is not None and not device.get("scope") else None


def _verify_device_token(token: str) -> bool:
    return _console_device(token) is not None


def _qr_data_uri(data: str) -> str:
    """A QR code as a PNG data URI, or "" without the qrcode package."""
    try:
        import qrcode as qr_lib
    except ImportError:
        return ""
    import io

    qr = qr_lib.QRCode(error_correction=qr_lib.constants.ERROR_CORRECT_L, box_size=6, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _require_auth():
    """Raise 401 if not authenticated, 403 if a member asks for something only
    an admin may do. Call at the top of protected handlers."""
    if not _check_auth():
        # Log which credential the caller offered (never the value). A rejected
        # request is otherwise invisible in run.log, which makes client bugs —
        # e.g. an endpoint that forgets the Authorization header — undiagnosable.
        offered = []
        if _get_cookie_token():
            offered.append("cookie")
        if _get_bearer_token():
            offered.append("bearer")
        if _get_query_token():
            offered.append("query")
        logger.warning(
            "[WebChannel] 401 Unauthorized: %s %s (credentials offered: %s)",
            web.ctx.env.get("REQUEST_METHOD", "?"),
            web.ctx.env.get("PATH_INFO", "?"),
            ", ".join(offered) or "none",
        )
        raise web.HTTPError("401 Unauthorized",
                            {"Content-Type": "application/json; charset=utf-8"},
                            json.dumps({"status": "error", "message": "Unauthorized"}))
    from channel.web.core import access

    access.authorize()


# Localized text for /cancel system replies. Web is the only channel that
# honors a per-request `lang`; other channels reply in Chinese by default.
def _cancel_reply_text(cancelled: int, lang: str) -> str:
    en = lang.startswith("en")
    if cancelled > 0:
        return "🛑 Cancelled" if en else "🛑 已中止"
    return "Nothing to cancel." if en else "当前没有可中止的任务。"


def _steer_reply_text(status, lang: str) -> str:
    from agent.protocol import SteerStatus

    en = (lang or "").lower().startswith("en")
    messages = {
        SteerStatus.ACCEPTED: (
            "↪️ Active task redirected.", "↪️ 已引导当前任务。"
        ),
        SteerStatus.INACTIVE: (
            "No active task to steer.", "当前没有可引导的任务。"
        ),
        SteerStatus.CLOSING: (
            "The active task is already finishing.", "当前任务已结束，无法再引导。"
        ),
        SteerStatus.AMBIGUOUS: (
            "Multiple tasks are active in this session; the steering target is ambiguous.",
            "当前会话有多个任务在运行，无法确定引导目标。",
        ),
        SteerStatus.FULL: (
            "Too many steering updates are pending; try again after the agent processes them.",
            "引导指令过多，请等待当前任务处理后再试。",
        ),
        SteerStatus.INVALID: (
            "Usage: /steer <instruction>", "用法：/steer <引导指令>"
        ),
    }
    english, chinese = messages[status]
    return english if en else chinese


def _get_upload_dir(agent_id: str = None) -> str:
    from agent.registry import get_agent_registry

    workspace = get_agent_registry().get(agent_id).workspace
    upload_dir = os.path.join(workspace, "tmp")
    os.makedirs(upload_dir, exist_ok=True)
    return upload_dir


def _get_workspace_root(session_id: str = None, agent_id: str = None) -> str:
    """Resolve the working directory for this request.

    When a session has opened a project directory (or its channel instance has
    a default one), that project is the working directory the file panel /
    preview / ``@`` picker operate in. Otherwise it is the Agent's workspace
    (``state_root``, e.g. ``~/cow``). Memory and skills always stay in
    ``state_root`` regardless; only the working root moves.
    """
    if session_id:
        try:
            from channel.channel_instances import resolve_project_dir
            project_dir = resolve_project_dir(session_id, agent_id)
            if project_dir:
                return project_dir
        except Exception as e:
            logger.debug(f"[WebChannel] project_dir resolve failed: {e}")
    from agent.registry import get_agent_registry

    return get_agent_registry().get(agent_id).workspace


def _attachment_refs(attachments, root: str) -> List[str]:
    """One ``[Kind: path]`` line per attachment (paths from /upload, or
    ``workspace_ref`` paths relative to ``root``) for the agent to open."""
    from common import i18n

    refs = []
    for att in attachments or []:
        if not isinstance(att, dict):
            continue
        ftype = att.get("file_type", "file")
        fpath = att.get("file_path", "")
        if not fpath:
            continue
        if ftype == "workspace_ref":
            # Already lives in the workspace (dragged from the file panel or
            # picked with @); reference it in place so the agent opens the
            # original instead of an uploaded copy. Naming the kind tells the
            # agent whether to `read` it or `ls` into it.
            label = (
                i18n.t('工作空间目录', 'Workspace directory') if os.path.isdir(os.path.join(root, fpath))
                else i18n.t('工作空间文件', 'Workspace file')
            )
        elif ftype == "image":
            label = i18n.t('图片', 'Image')
        elif ftype == "video":
            label = i18n.t('视频', 'Video')
        elif ftype == "directory":
            label = i18n.t('目录', 'Directory')
        else:
            label = i18n.t('文件', 'File')
        refs.append(f"[{label}: {fpath}]")
    return refs


_SECRETS = {}
_SECRETS_LOCK = threading.Lock()


def _persistent_secret(path: str) -> bytes:
    """A random secret kept in a file, created on first use.

    It must survive restarts, or everything signed with it stops verifying.
    """
    filename = os.path.basename(path)
    secret = _SECRETS.get(path)
    if secret is not None:
        return secret
    with _SECRETS_LOCK:
        secret = _SECRETS.get(path)
        if secret is not None:
            return secret
        value = None
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8") as f:
                    value = (f.read() or "").strip() or None
        except Exception as e:
            logger.warning(f"[WebChannel] Could not read {filename}: {e}")
        if not value:
            value = uuid.uuid4().hex + uuid.uuid4().hex
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(value)
                os.chmod(path, 0o600)
            except Exception as e:
                logger.warning(f"[WebChannel] Could not persist {filename}: {e}")
        secret = value.encode()
        _SECRETS[path] = secret
        return secret


def _get_preview_secret() -> bytes:
    """
    Stable secret used to sign /preview directory tokens.

    Preview URLs can't rely on the auth cookie: the preview iframe is sandboxed
    without `allow-same-origin`, so its subresource requests come from an opaque
    origin and Chrome withholds the SameSite=Lax cookie. The signature in the
    URL is what authorizes the request instead.
    """
    return _persistent_secret(os.path.join(get_device_dir(), "preview_secret"))


def _get_auth_secret() -> bytes:
    """Stable secret used to sign console session tokens."""
    return _persistent_secret(os.path.join(get_device_dir(), "auth_secret"))


def _encode_dir_token(dir_path: str) -> str:
    """Encode a directory path into a signed, URL-safe token for /preview."""
    real = os.path.realpath(dir_path)
    body = base64.urlsafe_b64encode(real.encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(_get_preview_secret(), real.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    return f"{body}.{sig}"


def _build_preview_url(abs_path: str) -> str:
    """
    Preview URL that mounts the file's *directory*, so relative assets
    referenced by an HTML page (./style.css, ./img/a.png) resolve correctly.
    A file the rest of the team may not open gets a link to itself alone.
    """
    from channel.web.core import access

    directory = os.path.dirname(abs_path)
    if not access.may_preview(os.path.realpath(abs_path)):
        directory = abs_path
    name = os.path.basename(abs_path)
    return f"/preview/{_encode_dir_token(directory)}/{quote(name)}"


# Media links the agent embeds in its reply markdown are workspace-relative
# (e.g. `images/x.png`, saved under the agent workspace by the image/video
# skills). The browser would resolve those against the console URL and 404,
# so they only render for the default agent whose workspace happens to match
# the serve root. Rewriting them to an absolute /api/file URL makes them load
# for every agent. Only *relative* refs are touched — absolute paths, http(s)
# URLs, file:// and already-routed /api or /preview links are left untouched,
# so nothing that worked before (including the default agent) changes.
_MD_IMAGE_RE = re.compile(
    r"(!\[[^\]]*\]\()((?:[^()\s]|\([^()\s]*\))+)(\s*(?:\"[^\"]*\")?\s*\))"
)
_HTML_IMG_SRC_RE = re.compile(r"(<img\b[^>]*?\bsrc=[\"'])([^\"']+)([\"'])", re.IGNORECASE)


def _is_relative_media_ref(ref: str) -> bool:
    """True for a workspace-relative media ref that needs absolutizing."""
    if not ref:
        return False
    ref = ref.strip()
    # Scheme (http, https, data, file, mailto), protocol-relative, site-absolute
    # (/api/file, /preview), home (~) or Windows drive paths all resolve on their
    # own — leave them alone.
    if re.match(r"^[a-zA-Z][\w+.-]*:", ref):
        return False
    if ref.startswith(("//", "/", "~")):
        return False
    if re.match(r"^[A-Za-z]:[\\/]", ref):
        return False
    return True


def _rewrite_relative_media(content: str, workspace_root: str) -> str:
    """Rewrite workspace-relative media refs in markdown/HTML to /api/file URLs.

    ``workspace_root`` is the absolute root the relative refs are anchored to
    (the agent's workspace, or the open project dir). Refs that escape the root
    or don't resolve to an existing file are left untouched, so this never turns
    a harmless relative link into a broken absolute one.
    """
    if not content or not workspace_root:
        return content
    root_real = os.path.realpath(workspace_root)

    def _to_api_url(ref: str) -> Optional[str]:
        if not _is_relative_media_ref(ref):
            return None
        rel = ref.split("?", 1)[0].split("#", 1)[0]
        abs_path = os.path.realpath(os.path.join(root_real, rel))
        # Confine to the workspace root: a ref like `../../etc/passwd` must not
        # be turned into a servable URL.
        try:
            if os.path.commonpath([abs_path, root_real]) != root_real:
                return None
        except ValueError:
            return None
        if not os.path.isfile(abs_path):
            return None
        return f"/api/file?path={quote(abs_path)}"

    def _md_repl(m: re.Match) -> str:
        url = _to_api_url(m.group(2))
        return f"{m.group(1)}{url}{m.group(3)}" if url else m.group(0)

    def _img_repl(m: re.Match) -> str:
        url = _to_api_url(m.group(2))
        return f"{m.group(1)}{url}{m.group(3)}" if url else m.group(0)

    out = _MD_IMAGE_RE.sub(_md_repl, content)
    out = _HTML_IMG_SRC_RE.sub(_img_repl, out)
    return out


def _build_artifact_payload(data: dict) -> dict:
    """Turn an agent `artifact` event into an SSE payload for the web clients."""
    file_path = data.get("path", "")
    if not file_path:
        return None
    return {
        "type": "artifact",
        "abs_path": file_path,
        "rel_path": data.get("rel_path") or os.path.basename(file_path),
        "file_name": data.get("file_name") or os.path.basename(file_path),
        "kind": data.get("kind", "file"),
        "previewable": bool(data.get("previewable")),
        "size": data.get("size", 0),
        "raw_url": f"/api/file?path={quote(file_path)}",
        "preview_url": _build_preview_url(file_path),
    }


def _sanitize_upload_relative_path(relative_path: str) -> str:
    """Normalize relative upload path and reject escapes / absolute paths."""
    relative_path = (relative_path or "").replace("\\", "/").strip("/")
    if not relative_path:
        raise ValueError("Empty relative path")
    parts = []
    for part in relative_path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("Invalid relative path")
        parts.append(part)
    if not parts:
        raise ValueError("Invalid relative path")
    norm_path = "/".join(parts)
    if os.path.isabs(norm_path):
        raise ValueError("Invalid relative path")
    return norm_path


def _sanitize_upload_id(upload_id: str) -> str:
    """Allow only simple batch ids for directory uploads."""
    sanitized = "".join(ch for ch in (upload_id or "") if ch.isalnum() or ch in ("-", "_"))
    if not sanitized:
        raise ValueError("Invalid upload id")
    return sanitized[:80]


def _is_within_directory(root_path: str, target_path: str) -> bool:
    try:
        return os.path.commonpath([root_path, target_path]) == root_path
    except ValueError:
        return False


def _resolve_upload_path(upload_root: str, relative_path: str) -> Tuple[str, str]:
    """Resolve a relative upload path under upload_root and reject escapes."""
    safe_rel_path = _sanitize_upload_relative_path(relative_path)
    upload_root_real = os.path.realpath(upload_root)
    save_path = os.path.realpath(os.path.join(upload_root_real, *safe_rel_path.split("/")))
    if not _is_within_directory(upload_root_real, save_path):
        raise ValueError("Invalid directory upload path")
    return safe_rel_path, save_path


def _read_uploaded_file_bytes(file_obj, max_bytes: Optional[int] = None) -> bytes:
    """Return uploaded content as bytes across web.py upload object variants.

    With ``max_bytes`` given, the read stops one byte past the limit, so the
    caller can refuse an oversized upload without buffering all of it.
    """
    if isinstance(file_obj, bytes):
        return file_obj
    if isinstance(file_obj, str):
        return file_obj.encode("utf-8")

    # Passed through to ``read`` rather than as ``read(None)``: not every
    # file-like object a web.py upload wraps takes a size argument at all.
    size = () if max_bytes is None else (max_bytes + 1,)
    content = None

    if hasattr(file_obj, "file") and hasattr(file_obj.file, "read"):
        content = file_obj.file.read(*size)
    elif hasattr(file_obj, "read"):
        content = file_obj.read(*size)
    elif hasattr(file_obj, "value"):
        content = file_obj.value

    if content is None:
        raise ValueError("Unable to read uploaded file content")
    if isinstance(content, str):
        content = content.encode("utf-8")
    if not isinstance(content, bytes):
        raise TypeError(f"Unsupported uploaded content type: {type(content).__name__}")
    return content


def _read_uploaded_file_bytes_limited(file_obj, max_bytes: int) -> bytes:
    """Read uploaded content and fail once it exceeds ``max_bytes``."""
    content = _read_uploaded_file_bytes(file_obj, max_bytes)
    if len(content) > max_bytes:
        raise ValueError("file too large")
    return content


def _raw_web_input():
    """Return unprocessed multipart form data when web.py exposes rawinput."""
    rawinput = getattr(getattr(web, "webapi", None), "rawinput", None)
    if not callable(rawinput):
        raise RuntimeError("web.py rawinput is not available")
    try:
        return rawinput(method="post")
    except TypeError:
        return rawinput()


def _ensure_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _multipart_lists(max_parts: int) -> dict:
    """
    The request's multipart form, every field as a list of all its values.

    Newer web.py parses forms with the ``multipart`` package, keeps only the
    last value of a repeated field, and inherits that package's 128-part cap.
    A folder upload repeats ``files`` and ``paths`` once per file, so the body
    is parsed here directly whenever that package is what web.py relies on.
    """
    multipart = getattr(getattr(web, "webapi", None), "multipart", None)
    env = web.ctx.env
    content_type = (env.get("CONTENT_TYPE") or "").lower()
    if not hasattr(multipart, "parse_form_data") or not content_type.startswith("multipart/"):
        return {key: _ensure_list(value) for key, value in _raw_web_input().items()}
    forms, files = multipart.parse_form_data(
        environ=env, ignore_errors=False, part_limit=max_parts,
    )
    return {
        key: forms.getall(key) + files.getall(key)
        for key in set(forms.keys()) | set(files.keys())
    }


def _first_value(params: dict, key: str, default=None):
    """The single value of a field from ``_multipart_lists`` output."""
    values = params.get(key) or []
    return values[0] if values else default


class WebMessage(ChatMessage):
    def __init__(
            self,
            msg_id,
            content,
            ctype=ContextType.TEXT,
            from_user_id="User",
            to_user_id="Chatgpt",
            other_user_id="Chatgpt",
    ):
        self.msg_id = msg_id
        self.ctype = ctype
        self.content = content
        self.from_user_id = from_user_id
        self.to_user_id = to_user_id
        self.other_user_id = other_user_id


def _client_plays_growing_audio() -> bool:
    """Whether this request comes from a browser, which plays speech while it is
    still being synthesized. The mobile app's native player fails on it, so it
    is only handed speech once complete."""
    env = web.ctx.get("env") or {}
    return "Mozilla/" in (env.get("HTTP_USER_AGENT") or "")


def _request_agent_id(source) -> str:
    value = getattr(source, "agent_id", None)
    if value is None:
        value = getattr(source, "agent", None)
    if value is None and isinstance(source, dict):
        value = source.get("agent_id") or source.get("agent")
    # web.py merges query string and form body, so a field present in both
    # arrives as a list. Collapse it to a single id rather than letting an
    # unhashable list reach registry lookups.
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    return value or None


def _scoped_agent_id(source) -> str:
    """The Agent a request is scoped to: its payload, or the URL's query string.

    Clients put ``agent_id`` in the query string and deliberately keep it out of
    a multipart body — web.py merges the two, and a field present in both
    arrives as a list that breaks handlers expecting a string (see the console's
    fetch wrapper and the desktop client's ``postFormData``). So a body read on
    its own — ``rawinput("post")``, or a JSON payload the client did not inject
    the field into — misses the Agent unless the query string is read too, and
    the request quietly answers as the default Agent instead of the selected one.
    """
    agent_id = _request_agent_id(source)
    if agent_id:
        return agent_id
    try:
        from urllib.parse import parse_qs

        query = parse_qs(web.ctx.env.get("QUERY_STRING") or "")
    except Exception:
        return None
    return _request_agent_id(query)


def _agent_badge(profile) -> dict:
    return {"id": profile.id, "name": profile.name, "avatar": profile.avatar or ""}


def _roster_from_members(host_agent_id: str, members) -> List[dict]:
    """Badge every reachable member of a conversation, host first.

    Same rule as ``agent.team_addressing.roster_from_members``, reserved
    "default" alias included: the browser and an IM group have to agree on who
    is reachable. Deduped on the resolved id, because an alias and the id it
    resolves to name one teammate.
    """
    from agent.multiagent import peer as peer_of
    from agent.registry import get_agent_registry

    if not members:
        return []
    registry = get_agent_registry()
    roster: List[dict] = []
    seen: set = set()
    for agent_id in [host_agent_id, *members]:
        try:
            badge = _agent_badge(registry.get_addressed(agent_id))
        except Exception:
            # A teammate hosted elsewhere: it has no local profile, but it is on
            # the team and must be listed. It carries no avatar of its own here.
            found = peer_of(agent_id)
            if found is None:
                continue
            badge = {"id": found.id, "name": found.name or found.id, "avatar": ""}
        if badge["id"] in seen:
            continue
        seen.add(badge["id"])
        roster.append(badge)
    return roster


def _session_roster(session_id: str, host_agent_id: str) -> List[dict]:
    """Everyone who can be addressed in this conversation, host included.

    Empty for a conversation nobody was invited into, which is every
    conversation until the user says otherwise.
    """
    from agent.workspace import session_prefs

    try:
        members = session_prefs.get_prefs(session_id, host_agent_id).get("members")
    except Exception as e:
        logger.debug(f"[WebChannel] roster lookup failed for {session_id}: {e}")
        return []
    return _roster_from_members(host_agent_id, members)


def _addressed_agent_id(text: str, roster: List[dict]) -> str:
    from agent.team_addressing import addressed_agent_id

    return addressed_agent_id(text, roster)


def _addressed_agent_ids(text: str, roster: List[dict]) -> List[str]:
    from agent.team_addressing import addressed_agent_ids

    return addressed_agent_ids(text, roster)


def _live_channel_manager():
    """Return the running ChannelManager, or None if the app is not up yet.

    app.py runs as ``python app.py``, so ``__main__`` is a *distinct* module
    object from a later ``import app``; reading ``_channel_mgr`` off
    ``sys.modules['__main__']`` therefore always yielded None and the console
    silently refused to start a newly configured channel. The manager is
    published through ``common.channel_registry`` instead (issue #3120).
    """
    try:
        return get_channel_manager()
    except Exception:
        return None


def _serve_allowed_roots() -> list:
    """Roots that /api/file and /preview may read from (symlinks resolved).

    Includes the configured serve root, all configured Agent workspaces
    (including disabled Agents), and any project directory a session has
    opened. Project dirs may live outside the serve root (e.g. ``/tmp/foo``),
    so previewing files in an opened project would otherwise be denied.
    """
    serve_root = conf().get("web_file_serve_root", "~") or "~"
    roots = [
        os.path.realpath(os.path.expanduser(serve_root)),
        os.path.realpath(_get_workspace_root()),
    ]
    # Artifact URLs are global, and the artifact index includes disabled
    # Agents too. Their explicitly configured workspaces remain readable.
    try:
        from agent.registry import get_agent_registry
        for profile in get_agent_registry().list(include_disabled=True):
            roots.append(os.path.realpath(profile.workspace))
    except Exception:
        pass
    try:
        from agent.workspace import project_store
        for rec in project_store.list_recents():
            roots.append(os.path.realpath(rec["path"]))
    except Exception:
        pass
    return roots


def _is_path_allowed(real_path: str) -> bool:
    roots = _serve_allowed_roots()
    if os.sep in roots:
        return True
    for root in roots:
        try:
            if os.path.commonpath([real_path, root]) == root:
                return True
        except ValueError:
            continue
    return False
