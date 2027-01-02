"""The user's assets across devices: /api/assets/*.

Their change history (every version, its diff, undoing one, putting a file
back), where this device syncs them, and the git endpoint other devices
sync through. The console endpoints need a signed-in console; the git ones
take only a device token with the "sync" scope, from ``Authorization:
Basic`` (what git clients send) or ``Bearer``.
"""

import base64
import json
import re

import web

from channel.web.core._common import _require_auth
from common.log import logger

_SHA = re.compile(r"^[0-9a-f]{40}$")


def _json(payload) -> str:
    web.header("Content-Type", "application/json; charset=utf-8")
    return json.dumps(payload, ensure_ascii=False)


def _ok(**fields) -> str:
    return _json({"status": "success", **fields})


def _error(message: str, reason: str = "", **fields) -> str:
    return _json({"status": "error", "message": message, "reason": reason, **fields})


def _body() -> dict:
    try:
        data = json.loads(web.data() or b"{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _service():
    from agent.assets.service import get_service

    return get_service()


def _unavailable() -> str:
    return _error("Asset history is not available on this device", "unavailable")


def _history(service, scope):
    """The history a request is about: the assets', or with ``scope=workspace``
    that of the other workspace files the user listed."""
    from agent.assets.repo import AssetError

    if not scope:
        return service.repo
    if scope != "workspace":
        raise AssetError("Unknown scope", "invalid")
    repo = service.workspace()
    if repo is None:
        raise AssetError("No workspace paths are recorded; set assets_workspace_paths", "workspace_off")
    return repo


def _sha(value: str) -> bytes:
    value = str(value or "").strip().lower()
    if not _SHA.match(value):
        raise ValueError("bad version id")
    return value.encode("ascii")


def _int(value, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _status(service) -> dict:
    return service.status()


class AssetsStatusHandler:
    def GET(self):
        _require_auth()
        service = _service()
        if service is None:
            return _ok(sync={"enabled": False})
        return _ok(sync=_status(service))


class AssetsSyncHandler:
    """POST {action: host|join|git|leave|remove|now, ...}."""

    def POST(self):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        from agent.assets.sync import SyncError

        data = _body()
        action = data.get("action")
        try:
            if action == "host":
                service.prepare_hub()
            elif action == "join":
                service.join(link=str(data.get("link") or ""), url=str(data.get("url") or ""),
                             code=str(data.get("code") or ""))
            elif action == "git":
                service.use_git(str(data.get("url") or ""), str(data.get("username") or ""),
                                str(data.get("token") or ""))
            elif action == "leave":
                service.leave()
            elif action == "remove":
                service.remove_device(str(data.get("device") or ""))
            elif action == "now":
                service.sync_now()
            else:
                return _error("Unknown action", "invalid")
        except SyncError as e:
            return _error(str(e), e.reason or "error")
        except Exception as e:
            logger.error(f"[Assets] {action} failed: {e}")
            return _error(str(e), "error")
        return _ok(sync=_status(service))


class AssetsLogHandler:
    """GET ?limit=&offset=&path=&scope=: versions, newest first. ``workspace``
    tells whether there is a history of other workspace files to ask for."""

    def GET(self):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        params = web.input(limit="30", offset="0", path="", scope="")
        limit = _int(params.limit, 30, 1, 100)
        offset = _int(params.offset, 0, 0, 100000)
        path = str(params.path or "").strip()
        from agent.assets.repo import AssetError

        try:
            repo = _history(service, params.scope)
            if offset == 0:
                repo.snapshot()
            versions, more = repo.log(limit=limit, offset=offset, path=path)
            workspace = service.workspace() is not None
        except AssetError as e:
            return _error(str(e), e.reason or "error")
        except Exception as e:
            logger.error(f"[Assets] History failed: {e}")
            return _error(str(e), "error")
        return _ok(versions=versions, more=more, workspace=workspace)


class AssetsVersionHandler:
    """GET: one version with its diff (?diffs=0: only the files it changed;
    ?path=: how that one file changed). POST {action: revert}: undo it.
    Both take the log's ``scope``."""

    def GET(self, sha):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        params = web.input(path="", diffs="1", scope="")
        path = str(params.path or "").strip()
        try:
            repo = _history(service, params.scope)
            if path:
                return _ok(file=repo.file_diff(_sha(sha), path))
            return _ok(version=repo.detail(_sha(sha), diffs=params.diffs != "0"))
        except Exception as e:
            return _error(str(e), "not_found")

    def POST(self, sha):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        from agent.assets.repo import AssetError, LocalChanged

        data = _body()
        if data.get("action") != "revert":
            return _error("Unknown action", "invalid")
        try:
            new = _history(service, data.get("scope")).revert(_sha(sha))
        except AssetError as e:
            return _error(str(e), e.reason, paths=e.paths)
        except LocalChanged:
            return _error("A file changed just now; try again", "busy")
        except Exception as e:
            logger.error(f"[Assets] Revert failed: {e}")
            return _error(str(e), "error")
        if not data.get("scope"):
            service.after_local_change()
        return _ok(version=new.decode("ascii") if new else "")


class AssetsRestoreHandler:
    """POST {path, version, scope}: put one file back as it was in that version."""

    def POST(self):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        from agent.assets.repo import AssetError, LocalChanged

        data = _body()
        try:
            new = _history(service, data.get("scope")).restore(
                str(data.get("path") or ""), _sha(data.get("version")))
        except AssetError as e:
            return _error(str(e), e.reason)
        except LocalChanged:
            return _error("A file changed just now; try again", "busy")
        except Exception as e:
            logger.error(f"[Assets] Restore failed: {e}")
            return _error(str(e), "error")
        if not data.get("scope"):
            service.after_local_change()
        return _ok(version=new.decode("ascii") if new else "")


class AssetsCompareHandler:
    """GET ?path=&blob=: how the file would change if it became that version."""

    def GET(self):
        _require_auth()
        service = _service()
        if service is None:
            return _unavailable()
        from agent.assets.repo import AssetError

        params = web.input(path="", blob="")
        try:
            return _ok(compare=service.repo.compare(str(params.path or ""), _sha(params.blob)))
        except AssetError as e:
            return _error(str(e), e.reason)
        except ValueError as e:
            return _error(str(e), "invalid")
        except Exception as e:
            logger.error(f"[Assets] Compare failed: {e}")
            return _error(str(e), "error")


# ---------------------------------------------------------------- devices syncing here

def _sync_device():
    """The sync-scoped device this request authenticates as, or None."""
    from channel.web.core import devices
    from channel.web.core._common import _client_ip

    auth = web.ctx.env.get("HTTP_AUTHORIZATION", "") or ""
    token = ""
    if auth.startswith("Basic "):
        try:
            token = base64.b64decode(auth[6:].strip()).decode("utf-8").partition(":")[2]
        except Exception:
            token = ""
    elif auth.startswith("Bearer "):
        token = auth[7:].strip()
    device = devices.verify(token, ip=_client_ip()) if token else None
    return device if device is not None and device.get("scope") == "sync" else None


def _deny():
    web.ctx.status = "401 Unauthorized"
    web.header("WWW-Authenticate", 'Basic realm="CowAgent assets"')
    web.header("Content-Type", "text/plain; charset=utf-8")
    return "Unauthorized"


class AssetsGitHandler:
    """git smart HTTP for devices that joined this one's sync."""

    def GET(self, suffix):
        return self._serve(suffix)

    def POST(self, suffix):
        return self._serve(suffix)

    def _serve(self, suffix):
        suffix = suffix or ""
        device = _sync_device()
        if device is None:
            return _deny()
        service = _service()
        from agent.assets.service import MODE_HUB

        if service is None or service.mode() != MODE_HUB:
            web.ctx.status = "404 Not Found"
            return "Not syncing here"
        from agent.assets import hub

        pushing = suffix.endswith("git-receive-pack") and web.ctx.method == "POST"
        fetching = suffix.endswith("git-upload-pack") and web.ctx.method == "POST"
        before = hub.head(service.hub_path) if pushing else None
        status, headers, body = hub.serve(service.hub_path, web.ctx.env, suffix)
        web.ctx.status = status
        for name, value in headers:
            web.header(name, value)
        if status.startswith("200") and (pushing or fetching):
            service.note_transfer(device, "up" if pushing else "down", before)
        if pushing and status.startswith("200"):
            logger.info(f"[Assets] Received changes from {device.get('name')}")
            service.kick()
        return body


class AssetsPeersHandler:
    """GET, for a device syncing here: who else does, and what went where."""

    def GET(self):
        device = _sync_device()
        if device is None:
            return _deny()
        service = _service()
        from agent.assets.service import MODE_HUB

        if service is None or service.mode() != MODE_HUB:
            web.ctx.status = "404 Not Found"
            return _error("Not syncing here", "not_found")
        return _ok(group=service.group())


class AssetsLeaveHandler:
    """A device that stops syncing gives its token back."""

    def POST(self):
        device = _sync_device()
        if device is None:
            return _deny()
        from channel.web.core import devices

        devices.remove(device["id"])
        logger.info(f"[Assets] {device.get('name')} stopped syncing with this device")
        return _ok()
