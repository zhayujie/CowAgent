"""The plugins tab endpoints: /api/plugins and per-plugin lifecycle, config and source routes.

Plugins run Python code in the kernel's process, so every route here requires
both console authentication (``_require_auth``) and an owner console channel
guard matching ``agent.plugin.admin._can_manage``. Source reads and writes are
strictly confined to the plugin's own directory, built-in plugins stay
read-only, and manifest edits are validated before writing atomically to disk.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import web

from agent.plugin.admin import _can_manage
from agent.plugin.manifest import ID_RE, MANIFEST_FILES, find_manifest
from channel.web.core._common import _require_auth
from common.atomic_write import write_text_atomic
from common.log import logger

MAX_SOURCE_BYTES = 512 * 1024
MAX_TREE_FILES = 500
MAX_TREE_DEPTH = 6
_SKIP_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", "node_modules", ".venv"})
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


def _json_response(payload: dict, status: Optional[str] = None) -> str:
    web.header("Content-Type", "application/json; charset=utf-8")
    if status:
        web.ctx.status = status
    return json.dumps(payload, ensure_ascii=False)


def _error(message: str, status: str = "400 Bad Request", code: Optional[str] = None) -> str:
    payload: Dict[str, Any] = {"status": "error", "message": message}
    if code:
        payload["code"] = code
    return _json_response(payload, status=status)


def _require_owner_console() -> None:
    """Enforce console auth and owner-console channel guard matching admin._can_manage."""
    _require_auth()
    from agent.guest.contacts import BLOCKED, GUEST, current_access

    access = current_access()
    if access is not None:
        allowed = (
            _can_manage(access)
            and access.role not in (GUEST, BLOCKED)
            and not access.guest_profile
        )
    else:
        env = getattr(web.ctx, "env", {}) or {}
        channel_type = env.get("cow.channel_type") or "web"
        is_group = bool(env.get("cow.is_group", False))
        allowed = _can_manage(SimpleNamespace(channel_type=channel_type, is_group=is_group))

    if not allowed:
        raise web.HTTPError(
            "403 Forbidden",
            {"Content-Type": "application/json; charset=utf-8"},
            json.dumps({
                "status": "error",
                "message": "Plugins can only be managed from the web console, the desktop app or the terminal.",
            }),
        )


def _get_plugin_host():
    from agent.plugin import get_host

    host = get_host()
    if not host.loaded:
        host.load_all()
    return host


def _parse_json_body() -> Tuple[Optional[dict], Optional[str]]:
    raw = web.data()
    if not raw:
        return {}, None
    try:
        data = json.loads(raw)
    except Exception:
        return None, "invalid JSON body"
    if not isinstance(data, dict):
        return None, "request body must be a JSON object"
    return data, None


def _validate_plugin_id(plugin_id: str) -> Tuple[Optional[str], Optional[str]]:
    cleaned = (plugin_id or "").strip().lower()
    if not ID_RE.match(cleaned):
        return None, f"invalid plugin id: {plugin_id!r}"
    return cleaned, None


def _lookup_record(host, plugin_id: str):
    rec = host.records.get(plugin_id)
    if rec is None:
        host.discover()
        rec = host.records.get(plugin_id)
    return rec


def _normalize_rel_path(raw: str) -> str:
    """Validate and normalize a relative path within a plugin directory."""
    if not isinstance(raw, str):
        raise ValueError("path must be a string")
    if "\x00" in raw:
        raise ValueError("path contains null byte")
    normalized = raw.replace("\\", "/").strip()
    if not normalized:
        raise ValueError("path is required")
    if normalized.startswith(("/", "~")) or _DRIVE_PREFIX_RE.match(normalized):
        raise ValueError("absolute paths are not allowed")
    parts: List[str] = []
    for part in normalized.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError("path traversal is not allowed")
        parts.append(part)
    if not parts:
        raise ValueError("path is required")
    return "/".join(parts)


def _resolve_plugin_file(plugin_dir: Path, rel_path: str) -> Tuple[Path, str]:
    """Resolve ``rel_path`` strictly inside ``plugin_dir``, rejecting escapes and symlinks."""
    safe_rel = _normalize_rel_path(rel_path)
    root = plugin_dir.resolve()

    # Check every path component for symlinks before resolving so a symlinked
    # child cannot escape the plugin directory.
    cursor = root
    for part in safe_rel.split("/"):
        cursor = cursor / part
        if cursor.is_symlink():
            raise PermissionError("symlinks inside plugin directories are not accessible")

    target = cursor.resolve()
    try:
        if os.path.commonpath([str(root), str(target)]) != str(root) or target == root:
            raise PermissionError("path escapes plugin directory")
    except ValueError as e:
        raise PermissionError("path escapes plugin directory") from e
    return target, safe_rel


def _default_plugin_file(host, rec) -> str:
    entry = host.entry_relpath(rec)
    try:
        target, safe_rel = _resolve_plugin_file(rec.dir, entry)
        if target.is_file():
            return safe_rel
    except (ValueError, PermissionError):
        pass
    manifest = find_manifest(rec.dir)
    if manifest is not None:
        return manifest.name
    return entry


def _is_binary(sample: bytes) -> bool:
    return b"\x00" in sample


def _list_plugin_files(host, rec) -> Tuple[List[dict], bool]:
    """Enumerate files inside ``rec.dir``, skipping symlinks and build/cache dirs."""
    manifest = find_manifest(rec.dir)
    manifest_name = manifest.name if manifest else ""
    entry_rel = host.entry_relpath(rec).replace("\\", "/")

    files: List[dict] = []
    truncated = False

    def _file_sort_key(entry: os.DirEntry, rel: str):
        if rel == manifest_name:
            return (0, entry.name.lower())
        if rel == entry_rel:
            return (1, entry.name.lower())
        return (2, entry.name.lower())

    def walk(directory: Path, prefix: str, depth: int) -> None:
        nonlocal truncated
        dirs: List[os.DirEntry] = []
        plain: List[os.DirEntry] = []
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                        continue
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append(entry)
                    else:
                        plain.append(entry)
        except OSError:
            return

        dirs.sort(key=lambda e: e.name.lower())
        plain.sort(key=lambda e: _file_sort_key(e, f"{prefix}{e.name}"))

        for entry in plain + dirs:
            if len(files) >= MAX_TREE_FILES:
                truncated = True
                return
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            rel = f"{prefix}{entry.name}"
            is_text = False
            if not is_dir:
                try:
                    with open(entry.path, "rb") as f:
                        is_text = not _is_binary(f.read(4096))
                except OSError:
                    is_text = False
            files.append({
                "path": rel,
                "name": entry.name,
                "depth": depth,
                "is_dir": is_dir,
                "size": 0 if is_dir else st.st_size,
                "mtime": st.st_mtime,
                "text": is_text,
            })
            if is_dir:
                if depth + 1 > MAX_TREE_DEPTH:
                    truncated = True
                    continue
                walk(Path(entry.path), f"{rel}/", depth + 1)

    walk(rec.dir, "", 0)
    return files, truncated


def _read_plugin_file(host, rec, rel_path: Optional[str] = None) -> dict:
    chosen = (rel_path or "").strip() or _default_plugin_file(host, rec)
    target, safe_rel = _resolve_plugin_file(rec.dir, chosen)
    if not target.is_file():
        raise FileNotFoundError(f"file not found: {safe_rel}")
    st = target.stat()
    size = st.st_size
    truncated = size > MAX_SOURCE_BYTES
    with open(target, "rb") as f:
        raw = f.read(MAX_SOURCE_BYTES + 1)
    if len(raw) > MAX_SOURCE_BYTES:
        truncated = True
        raw = raw[:MAX_SOURCE_BYTES]

    if _is_binary(raw[:8192]):
        return {
            "path": safe_rel,
            "content": "",
            "size": size,
            "mtime": st.st_mtime,
            "binary": True,
            "truncated": truncated,
            "lossy": False,
            "editable": False,
            "builtin": rec.builtin,
        }

    lossy = False
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
        lossy = True

    editable = (not rec.builtin) and (not truncated) and (not lossy)
    return {
        "path": safe_rel,
        "content": text,
        "size": size,
        "mtime": st.st_mtime,
        "binary": False,
        "truncated": truncated,
        "lossy": lossy,
        "editable": editable,
        "builtin": rec.builtin,
    }


def _validate_manifest_content(plugin_id: str, rel_path: str, content: str) -> None:
    """Validate manifest YAML/JSON before saving to disk."""
    if "/" in rel_path or rel_path not in MANIFEST_FILES:
        return
    try:
        if rel_path.endswith(".json"):
            data = json.loads(content)
        else:
            import yaml
            data = yaml.safe_load(content)
    except Exception as e:
        raise ValueError(f"invalid manifest syntax in {rel_path}: {e}") from e

    if not isinstance(data, dict):
        raise ValueError(f"{rel_path} must be a mapping")

    declared_id = str(data.get("id") or plugin_id).strip().lower()
    if not ID_RE.match(declared_id):
        raise ValueError(
            f"invalid plugin id {declared_id!r}: use lowercase letters, digits, '-' or '_'"
        )
    if declared_id != plugin_id:
        raise ValueError(
            f"manifest id {declared_id!r} must match plugin directory id {plugin_id!r}"
        )

    for key in ("permissions", "requires"):
        val = data.get(key)
        if val is not None and not isinstance(val, (list, str)):
            raise ValueError(f"'{key}' must be a list")

    cfg = data.get("config")
    if cfg is not None and not isinstance(cfg, dict):
        raise ValueError("'config' must be a mapping")


class PluginsHandler:
    """``GET /api/plugins`` - list discovered plugins with gates, triggers and logic."""

    def GET(self):
        _require_owner_console()
        try:
            host = _get_plugin_host()
            host.discover()
            return _json_response({
                "status": "success",
                "plugins": host.describe_all_details(),
                "plugin_dir": str(host.user_dir),
            })
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Plugins list error: {e}")
            return _error(str(e), status="500 Internal Server Error")


class PluginDetailHandler:
    """``GET /api/plugins/<id>`` and ``DELETE /api/plugins/<id>``."""

    def GET(self, plugin_id: str):
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            params = web.input(path="")
            req_path = (params.path or "").strip() or None
            files, truncated = _list_plugin_files(host, rec)
            source = None
            if req_path is not None:
                source = _read_plugin_file(host, rec, req_path)
            else:
                try:
                    source = _read_plugin_file(host, rec, None)
                except FileNotFoundError:
                    source = None
            return _json_response({
                "status": "success",
                "plugin": host.describe_detail(pid),
                "files": files,
                "files_truncated": truncated,
                "source": source,
            })
        except web.HTTPError:
            raise
        except PermissionError as e:
            return _error(str(e), status="403 Forbidden")
        except ValueError as e:
            return _error(str(e), status="400 Bad Request")
        except FileNotFoundError as e:
            return _error(str(e), status="404 Not Found")
        except Exception as e:
            logger.error(f"[WebChannel] Plugin detail error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")

    def DELETE(self, plugin_id: str):
        return _handle_remove(plugin_id)


def _handle_remove(plugin_id: str) -> str:
    _require_owner_console()
    pid, err = _validate_plugin_id(plugin_id)
    if err:
        return _error(err, status="400 Bad Request")
    try:
        host = _get_plugin_host()
        rec = _lookup_record(host, pid)
        if rec is None:
            return _error(f"plugin '{pid}' not found", status="404 Not Found")
        if rec.builtin:
            return _error(f"'{pid}' is built in; disable it instead", status="400 Bad Request")
        ok, msg = host.remove(pid)
        if not ok:
            return _error(msg, status="400 Bad Request")
        return _json_response({"status": "success", "id": pid})
    except web.HTTPError:
        raise
    except Exception as e:
        logger.error(f"[WebChannel] Plugin remove error for {pid}: {e}")
        return _error(str(e), status="500 Internal Server Error")


class PluginRemoveHandler:
    """``POST /api/plugins/<id>/remove``."""

    def POST(self, plugin_id: str):
        return _handle_remove(plugin_id)


class PluginEnableHandler:
    """``POST /api/plugins/<id>/enable``."""

    def POST(self, plugin_id: str):
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            ok, msg = host.enable(pid)
            detail = host.describe_detail(pid)
            if not ok:
                return _json_response({
                    "status": "error",
                    "message": msg,
                    "plugin": detail,
                }, status="400 Bad Request")
            return _json_response({"status": "success", "plugin": detail})
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Plugin enable error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")


class PluginDisableHandler:
    """``POST /api/plugins/<id>/disable``."""

    def POST(self, plugin_id: str):
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            ok, msg = host.disable(pid)
            if not ok:
                return _error(msg, status="400 Bad Request")
            return _json_response({"status": "success", "plugin": host.describe_detail(pid)})
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Plugin disable error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")


class PluginReloadHandler:
    """``POST /api/plugins/<id>/reload``."""

    def POST(self, plugin_id: str):
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            ok, msg = host.reload(pid)
            detail = host.describe_detail(pid)
            if not ok:
                return _json_response({
                    "status": "error",
                    "message": msg,
                    "plugin": detail,
                }, status="400 Bad Request")
            return _json_response({"status": "success", "plugin": detail})
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Plugin reload error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")


class PluginConfigHandler:
    """``PUT /api/plugins/<id>/config`` and ``POST /api/plugins/<id>/config``."""

    def _update(self, plugin_id: str) -> str:
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        body, parse_err = _parse_json_body()
        if parse_err:
            return _error(parse_err, status="400 Bad Request")
        cfg = body.get("config")
        if not isinstance(cfg, dict):
            return _error("config must be a JSON object", status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            ok, msg = host.set_config(pid, cfg)
            detail = host.describe_detail(pid)
            if not ok:
                return _json_response({
                    "status": "error",
                    "message": msg,
                    "plugin": detail,
                }, status="400 Bad Request")
            return _json_response({"status": "success", "plugin": detail})
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Plugin config error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")

    def PUT(self, plugin_id: str):
        return self._update(plugin_id)

    def POST(self, plugin_id: str):
        return self._update(plugin_id)


class PluginSourceHandler:
    """Read and write files strictly inside one plugin's directory."""

    def GET(self, plugin_id: str):
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            params = web.input(path="")
            req_path = (params.path or "").strip() or None
            source = _read_plugin_file(host, rec, req_path)
            return _json_response({"status": "success", "id": pid, "source": source})
        except web.HTTPError:
            raise
        except PermissionError as e:
            return _error(str(e), status="403 Forbidden")
        except ValueError as e:
            return _error(str(e), status="400 Bad Request")
        except FileNotFoundError as e:
            return _error(str(e), status="404 Not Found")
        except Exception as e:
            logger.error(f"[WebChannel] Plugin source read error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")

    def _save(self, plugin_id: str) -> str:
        _require_owner_console()
        pid, err = _validate_plugin_id(plugin_id)
        if err:
            return _error(err, status="400 Bad Request")
        body, parse_err = _parse_json_body()
        if parse_err:
            return _error(parse_err, status="400 Bad Request")
        content = body.get("content")
        if not isinstance(content, str):
            return _error("content must be a string", status="400 Bad Request")
        if len(content.encode("utf-8")) > MAX_SOURCE_BYTES:
            return _error(f"file exceeds maximum editable size ({MAX_SOURCE_BYTES} bytes)", status="400 Bad Request")

        try:
            host = _get_plugin_host()
            rec = _lookup_record(host, pid)
            if rec is None:
                return _error(f"plugin '{pid}' not found", status="404 Not Found")
            if rec.builtin:
                return _error(f"built-in plugin '{pid}' is read-only", status="403 Forbidden")

            rel_raw = (body.get("path") or "").strip()
            chosen = rel_raw or _default_plugin_file(host, rec)
            target, safe_rel = _resolve_plugin_file(rec.dir, chosen)
            if not target.is_file():
                return _error(f"file not found: {safe_rel}", status="404 Not Found")

            expected_mtime = body.get("expected_mtime")
            if expected_mtime is not None:
                try:
                    expected_val = float(expected_mtime)
                except (TypeError, ValueError):
                    return _error("expected_mtime must be a number", status="400 Bad Request")
                actual_mtime = target.stat().st_mtime
                if abs(actual_mtime - expected_val) > 1e-3:
                    return _error(
                        "file was modified on disk since it was opened",
                        status="409 Conflict",
                        code="conflict",
                    )

            _validate_manifest_content(pid, safe_rel, content)
            write_text_atomic(target, content)
            host.discover()

            reloaded = False
            reload_error = ""
            if body.get("reload") and rec.enabled:
                ok, msg = host.reload(pid)
                reloaded = ok
                if not ok:
                    reload_error = msg

            updated_rec = _lookup_record(host, pid)
            source = _read_plugin_file(host, updated_rec, safe_rel)
            payload: Dict[str, Any] = {
                "status": "success",
                "id": pid,
                "source": source,
                "plugin": host.describe_detail(pid),
                "reloaded": reloaded,
            }
            if reload_error:
                payload["reload_error"] = reload_error
            return _json_response(payload)
        except web.HTTPError:
            raise
        except PermissionError as e:
            return _error(str(e), status="403 Forbidden")
        except ValueError as e:
            return _error(str(e), status="400 Bad Request")
        except FileNotFoundError as e:
            return _error(str(e), status="404 Not Found")
        except Exception as e:
            logger.error(f"[WebChannel] Plugin source save error for {pid}: {e}")
            return _error(str(e), status="500 Internal Server Error")

    def PUT(self, plugin_id: str):
        return self._save(plugin_id)

    def POST(self, plugin_id: str):
        return self._save(plugin_id)
