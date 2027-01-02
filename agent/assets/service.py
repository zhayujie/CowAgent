"""History of the user's assets on every install, sync once devices join.

Every install keeps a version history of its assets, so any change can be
seen and undone. Sync is off until the user turns it on, in one of two ways:

- **Join another CowAgent.** That device becomes the place the others sync
  with (``hub``): it serves its history to devices holding a sync token,
  which a pairing code is traded for. Only that device consolidates memory
  (the nightly deep dream rewrites MEMORY.md wholesale, and two devices doing
  so would conflict every night).
- **A git repository of the user's own.** No device has to stay on; whoever
  set the repository up first consolidates.

Any device can still consolidate by hand (``/memory dream``).

Where this device syncs is in ``system/assets/sync.json``; the credential is
kept with the device's other secrets, out of reach of the Agent's file tools.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlsplit, urlunsplit

from common.log import logger

MODE_LOCAL, MODE_HUB, MODE_KERNEL, MODE_GIT = "local", "hub", "kernel", "git"
GIT_PATH = "/api/assets/git"
# Seconds between rounds. Without sync only local edits are recorded, which
# a stat pass does cheaply; the history view records on opening anyway.
INTERVALS = {MODE_LOCAL: 300, MODE_HUB: 60, MODE_KERNEL: 60, MODE_GIT: 120}
FIRST_ROUND_DELAY = 20


class AssetsUnavailable(Exception):
    pass


def _identity():
    from channel.web.core import identity

    return identity.device_id(), identity.device_name()


def _author() -> bytes:
    device_id, name = _identity()
    name = (name or "CowAgent").replace("<", "").replace(">", "").strip() or "CowAgent"
    return f"{name} <{device_id}@cowagent>".encode("utf-8")


def _strip_auth(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if "@" not in parts.netloc:
        return url
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[1], parts.path, parts.query, parts.fragment))


class AssetService:
    def __init__(self, root: Path, base: Path):
        from agent.assets.activity import Activity
        from agent.assets.repo import AssetRepo

        self.root = Path(root)
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        self.repo = AssetRepo(self.root, self.base / "repo.git", author=_author())
        self.hub_path = self.base / "hub.git"
        self.activity = Activity(self.base / "activity.json")
        self._settings_path = self.base / "sync.json"
        self._event = threading.Event()
        self._stop = threading.Event()
        self._round_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._bridge = None
        self._held = 0
        self._held_lock = threading.Lock()
        self._retrying = False
        self._workspace = None
        self._workspace_lock = threading.Lock()
        # ``group``: the devices syncing with the one this device joined, as
        # that device last described them. Kept in the settings, so a restart
        # shows them before its first round reaches that device.
        group = self.settings().get("group")
        self.state = {"syncing": False, "last_sync_at": 0, "error": "", "reason": "",
                      "group": group if isinstance(group, dict) else None}

    # ------------------------------------------------------------ settings

    def settings(self) -> dict:
        try:
            with open(self._settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_settings(self, data: Optional[dict]) -> None:
        from common.atomic_write import write_json_atomic

        if data is None:
            try:
                self._settings_path.unlink()
            except FileNotFoundError:
                pass
            return
        write_json_atomic(str(self._settings_path), data, indent=2)

    @staticmethod
    def _credential_path() -> str:
        from config import get_device_dir

        return os.path.join(get_device_dir(), "assets_sync.json")

    def _credential(self) -> dict:
        try:
            with open(self._credential_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_credential(self, data: Optional[dict]) -> None:
        from common.atomic_write import write_json_atomic

        path = self._credential_path()
        if data is None:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            return
        write_json_atomic(path, data, indent=2)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def mode(self) -> str:
        mode = self.settings().get("mode")
        if mode in (MODE_KERNEL, MODE_GIT):
            return mode
        return MODE_HUB if (self.hub_path / "HEAD").is_file() else MODE_LOCAL

    def may_consolidate(self) -> bool:
        mode = self.mode()
        if mode in (MODE_LOCAL, MODE_HUB):
            return True
        return bool(self.settings().get("consolidate"))

    def _remote(self):
        from agent.assets.sync import Remote

        mode = self.mode()
        if mode == MODE_HUB:
            return Remote(str(self.hub_path))
        if mode == MODE_LOCAL:
            return None
        data, cred = self.settings(), self._credential()
        url = data.get("url") or ""
        if mode == MODE_KERNEL:
            url = url.rstrip("/") + GIT_PATH
        return Remote(url, cred.get("username") or "", cred.get("password") or "")

    # ------------------------------------------------------------ workspace files

    def workspace(self):
        """History of the other workspace files the user listed, or None while
        none are. Read from the config each time, so a change takes effect
        without a restart."""
        from agent.assets.workspace import WorkspaceRepo, parse_paths
        from config import conf

        paths = parse_paths(conf().get("assets_workspace_paths"))
        if not paths:
            return None
        with self._workspace_lock:
            if self._workspace is None:
                self._workspace = WorkspaceRepo(self.root, self.base / "workspace.git", paths, author=self.repo.author)
            elif self._workspace.paths != paths:
                self._workspace.set_paths(paths)
            return self._workspace

    def record_workspace(self) -> None:
        """Record the listed workspace files; a failure here never stops sync."""
        try:
            repo = self.workspace()
            if repo is not None:
                repo.snapshot()
        except Exception as e:
            logger.warning(f"[Assets] Could not record workspace files: {e}")

    # ------------------------------------------------------------ running

    def start(self, bridge=None) -> None:
        if bridge is not None:
            self._bridge = bridge
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="assets-sync")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._event.set()

    def kick(self) -> None:
        """Run a round soon; several asks close together make one round."""
        self._event.set()

    def after_local_change(self) -> None:
        if self.mode() != MODE_LOCAL:
            self.kick()

    def _loop(self) -> None:
        delay = FIRST_ROUND_DELAY
        while not self._stop.is_set():
            woken = self._event.wait(delay)
            if self._stop.is_set():
                return
            if woken:
                self._event.clear()
                time.sleep(2)
            try:
                self.tick()
            except Exception as e:
                logger.warning(f"[Assets] Round failed: {e}")
            delay = INTERVALS.get(self.mode(), 300)

    def hold(self) -> None:
        """A change the system makes on its own starts: what was edited
        before it is recorded now, and rounds wait until it is done."""
        with self._held_lock:
            self._held += 1
        try:
            with self._round_lock:
                self.repo.snapshot()
        except Exception:
            with self._held_lock:
                self._held -= 1
            raise

    def release(self, kind: str) -> None:
        """The change started by ``hold`` is done; record it as ``kind``."""
        try:
            with self._round_lock:
                self.repo.snapshot(kind)
        finally:
            with self._held_lock:
                self._held = max(0, self._held - 1)
        self.after_local_change()

    def tick(self) -> None:
        if self._held:
            return
        if self.mode() == MODE_LOCAL:
            with self._round_lock:
                self.repo.snapshot()
        else:
            self.sync_now()
        self.record_workspace()
        with self._round_lock:
            self.repo.compact()
            if self._workspace is not None:
                self._workspace.compact()
            if (self.hub_path / "HEAD").is_file():
                from agent.assets.repo import compact
                from dulwich.repo import Repo

                with Repo(str(self.hub_path)) as hub_repo:
                    compact(hub_repo.object_store)

    def sync_now(self) -> dict:
        from agent.assets.repo import AssetError
        from agent.assets.sync import LocalChanged, SyncError, sync_round

        remote = None
        synced = False
        if not self._round_lock.acquire(blocking=False):
            return self.status()
        try:
            remote = self._remote()
            if remote is None:
                self.repo.snapshot()
                return self.status()
            data = self.settings()
            self.state["syncing"] = True
            joining = data.get("mode") in (MODE_KERNEL, MODE_GIT) and not data.get("joined")
            result = sync_round(self.repo, remote, joining=joining,
                                remote_name=data.get("remote_name") or "", on_applied=self._on_applied)
            self.state.update(last_sync_at=int(time.time()), error="", reason="")
            synced = True
            self._retrying = False
            if result.rebuild:
                self._rebuild(result.rebuild)
            if joining:
                data = self.settings()
                data["joined"] = True
                self._save_settings(data)
        except LocalChanged:
            # A file changed while a sync was writing; it is picked up next
            # round. Soon once, then at the usual pace, should it keep changing.
            if not self._retrying:
                self._retrying = True
                self.kick()
        except SyncError as e:
            reason = e.reason or "unreachable"
            # Rounds keep coming every minute; say it once, not each time.
            if reason != self.state["reason"]:
                logger.info(f"[Assets] Sync failed ({reason}): {e}")
            self.state.update(error=str(e)[:300], reason=reason)
        except AssetError as e:
            self.state.update(error=str(e)[:300], reason=e.reason or "error")
            logger.warning(f"[Assets] Sync paused: {e}")
        except Exception as e:
            self.state.update(error=str(e)[:300], reason="error")
            logger.warning(f"[Assets] Sync failed: {e}")
        finally:
            self.state["syncing"] = False
            self._round_lock.release()
        if synced and self.mode() == MODE_KERNEL:
            self._refresh_group()
        return self.status()

    def _refresh_group(self) -> None:
        import requests

        data, cred = self.settings(), self._credential()
        try:
            resp = requests.get((data.get("url") or "").rstrip("/") + "/api/assets/peers",
                                auth=(cred.get("username") or "cow", cred.get("password") or ""), timeout=10)
            body = resp.json()
        except Exception as e:
            logger.debug(f"[Assets] Could not read the sync group: {e}")
            return
        if body.get("status") == "success" and isinstance(body.get("group"), dict):
            self.state["group"] = body["group"]
            data = self.settings()
            if data.get("mode") == MODE_KERNEL and data.get("group") != body["group"]:
                data["group"] = body["group"]
                self._save_settings(data)

    def note_transfer(self, device: dict, direction: str, before: Optional[bytes] = None) -> None:
        """A device syncing here sent changes ("up") or took them ("down")."""
        from agent.assets import hub

        try:
            head = hub.head(self.hub_path)
            old = before if direction == "up" else self.activity.known_head(device["id"])
            paths = hub.changed(self.hub_path, old, head)
            self.activity.record(device["id"], device.get("name") or "", direction, paths, head)
        except Exception as e:
            logger.debug(f"[Assets] Could not note a transfer with {device.get('name')}: {e}")

    def group(self) -> dict:
        """This device and those syncing with it, with what went between them."""
        device_id, name = _identity()
        view = self.activity.view()
        devices = []
        for d in hub_devices():
            a = view["devices"].get(d["id"], {})
            devices.append({
                "id": d["id"], "instance_id": d.get("instance_id") or "", "name": d.get("name") or "",
                "platform": d.get("platform") or "other", "online": bool(d.get("online")),
                "last_seen_at": d.get("last_seen_at") or 0,
                "up_at": a.get("up_at", 0), "up_files": a.get("up_files", 0),
                "down_at": a.get("down_at", 0), "down_files": a.get("down_files", 0),
            })
        by_id = {d["id"]: d for d in devices}
        events = []
        for e in view["events"]:
            d = by_id.get(e.get("device"))
            if d is None:
                continue
            events.append({**e, "name": d["name"], "instance_id": d["instance_id"]})
            if len(events) >= 12:
                break
        return {"hub": {"id": device_id, "name": name, "platform": _platform()},
                "devices": devices, "events": events}

    def _on_applied(self, result) -> None:
        if result.changed:
            logger.info(f"[Assets] Updated {len(result.changed)} file(s) from sync")
            self._mark_memory_dirty()
        if result.conflicts:
            from agent.assets import conflicts

            for conflict in result.conflicts:
                try:
                    conflicts.record(conflict)
                except Exception as e:
                    logger.warning(f"[Assets] Could not file conflict on {conflict.path}: {e}")

    def _rebuild(self, paths: list) -> None:
        """Generate again, from the files now here, what a merge put together
        from both devices' copies; the next round sends it out."""
        from agent.assets import manifest
        from agent.knowledge.service import KnowledgeService

        for path in paths:
            prefix = manifest.generated_in(path)
            workspace = self.root / prefix if prefix else self.root
            if prefix is None or not (workspace / "knowledge").is_dir():
                continue
            try:
                KnowledgeService(str(workspace)).rebuild_index_md()
            except Exception as e:
                logger.warning(f"[Assets] Could not rebuild {path}: {e}")
        self.kick()

    def _mark_memory_dirty(self) -> None:
        bridge = self._bridge
        if bridge is None:
            return
        try:
            for _agent_id, _session, agent in bridge.iter_agent_instances():
                manager = getattr(agent, "memory_manager", None)
                if manager is not None:
                    manager.mark_dirty()
        except Exception as e:
            logger.debug(f"[Assets] Could not refresh memory indexes: {e}")

    # ------------------------------------------------------------ status

    def status(self) -> dict:
        data = self.settings()
        mode = self.mode()
        head = self.repo.head()
        pending = 0
        try:
            from agent.assets.conflicts import KIND
            from agent.task.store import get_task_store

            pending = get_task_store().count_pending_kind(KIND)
        except Exception:
            pass
        device_id, name = _identity()
        out = {
            "enabled": True,
            "mode": mode,
            "self": {"id": device_id, "name": name, "platform": _platform()},
            "head": head.decode("ascii")[:8] if head else "",
            "syncing": self.state["syncing"],
            "last_sync_at": self.state["last_sync_at"],
            "error": self.state["error"],
            "reason": self.state["reason"],
            "conflicts": pending,
        }
        if mode in (MODE_KERNEL, MODE_GIT):
            out["remote"] = {"url": _strip_auth(data.get("url") or ""), "name": data.get("remote_name") or "",
                             "id": data.get("remote_id") or ""}
        if mode == MODE_HUB:
            out["group"] = self.group()
        elif mode == MODE_KERNEL:
            out["group"] = self.state["group"]
        elif mode == MODE_GIT:
            out["authors"] = self.repo.authors()
        return out

    # ------------------------------------------------------------ joining

    def _ensure_free(self) -> None:
        """Before syncing elsewhere: not already doing so, and not the device
        others sync with (they would be left behind)."""
        import shutil

        from agent.assets.sync import SyncError

        if self.mode() in (MODE_KERNEL, MODE_GIT):
            raise SyncError("This device already syncs; leave first", "already_syncing")
        if self.hub_path.exists():
            if hub_devices():
                raise SyncError("Other devices sync with this one", "is_hub")
            shutil.rmtree(self.hub_path, ignore_errors=True)

    def prepare_hub(self) -> None:
        """Let other devices sync with this one. Its own history seeds the
        shared one, so what this device has is the starting point."""
        from agent.assets import hub
        from agent.assets.sync import Remote, SyncError

        if not _can_host():
            raise SyncError("Other devices cannot reach this one; join one of them instead", "local_only")
        if self.mode() in (MODE_KERNEL, MODE_GIT):
            raise SyncError("This device syncs with another one", "is_client")
        if (self.hub_path / "HEAD").is_file():
            return
        with self._round_lock:
            hub.init(self.hub_path)
            self.repo.snapshot()
            head = self.repo.head()
            if head:
                Remote(str(self.hub_path)).push(self.repo, None, head)
        logger.info("[Assets] This device now hosts sync for other devices")
        self.kick()

    def join(self, link: str = "", url: str = "", code: str = "") -> dict:
        """Join another CowAgent with a pairing code made on it."""
        import requests

        from agent.assets.sync import SyncError

        self._ensure_free()
        urls, code = _parse_join(link, url, code)
        if not urls or not code:
            raise SyncError("Enter the address and the pairing code", "invalid")
        device_id, name = _identity()
        body = {"code": code, "scope": "sync",
                "device": {"name": name, "platform": _platform(), "app_version": _version(),
                           "instance_id": device_id}}
        last_error = None
        for base in urls:
            try:
                about = requests.get(f"{base}/.well-known/cowagent", timeout=10).json()
                if about.get("id") and about.get("id") == device_id:
                    raise SyncError("That is this device", "self")
                resp = requests.post(f"{base}/auth/pair", json=body, timeout=15)
                data = resp.json()
            except SyncError:
                raise
            except Exception as e:
                last_error = SyncError(str(e), "unreachable")
                continue
            if data.get("status") != "success":
                raise SyncError(data.get("message") or "Pairing failed", data.get("reason") or "invalid_code")
            instance = data.get("instance") or {}
            if (data.get("device") or {}).get("scope") != "sync":
                # An older version ignores the scope and hands out a token
                # that drives the console; give it straight back.
                _sign_out(base, data.get("token") or "")
                raise SyncError("That device needs a newer CowAgent to sync", "sync_unavailable")
            if instance.get("id") and instance.get("id") == device_id:
                _sign_out(base, data.get("token") or "")
                raise SyncError("That is this device", "self")
            self._save_credential({"username": "cow", "password": data.get("token") or ""})
            self._save_settings({
                "mode": MODE_KERNEL, "url": base, "remote_name": instance.get("name") or "",
                "remote_id": instance.get("id") or "", "consolidate": False, "joined": False,
                "since": int(time.time()),
            })
            logger.info(f"[Assets] Joined sync with {instance.get('name') or base}")
            self.state.update(error="", reason="")
            self.kick()
            return self.status()
        raise last_error or SyncError("Could not reach that device", "unreachable")

    def use_git(self, url: str, username: str = "", token: str = "") -> dict:
        from agent.assets.sync import Remote, SyncError

        self._ensure_free()
        url = (url or "").strip()
        if not url.startswith(("https://", "http://")):
            raise SyncError("Use the repository's https address", "invalid")
        parts = urlsplit(url)
        if parts.username and not username:
            username = parts.username
        if not token and parts.password:
            token = parts.password
        url = _strip_auth(url)
        if not username and token:
            username = _git_username_fallback(url)
        remote = Remote(url, username or ("git" if token else ""), token or "")
        try:
            head = remote.head()
        except SyncError as e:
            logger.warning(f"[Assets] Cannot use git repository {url}: {e}")
            if e.reason == "unreachable":
                raise SyncError(str(e), "git_unreachable") from e
            raise
        self._save_credential({"username": username or ("git" if token else ""), "password": token or ""})
        self._save_settings({
            "mode": MODE_GIT, "url": _strip_auth(url), "remote_name": _git_name(url),
            # The first device in the repository consolidates.
            "consolidate": head is None, "joined": head is None, "since": int(time.time()),
        })
        logger.info(f"[Assets] Syncing with git repository {_strip_auth(url)}")
        self.state.update(error="", reason="")
        self.kick()
        return self.status()

    def remove_device(self, device_id: str) -> dict:
        """The device others sync with turns one of them away. It keeps
        what it has and, on its next round, finds it was removed."""
        from agent.assets.sync import SyncError
        from channel.web.core import devices

        device = next((d for d in hub_devices() if d.get("id") == device_id), None)
        if self.mode() != MODE_HUB or device is None:
            raise SyncError("That device does not sync with this one", "not_found")
        with self._round_lock:
            devices.remove(device_id)
            self.activity.forget(device_id)
        logger.info(f"[Assets] Removed {device.get('name') or device_id} from sync")
        return self.status()

    def leave(self) -> dict:
        """Stop syncing. The device others sync with turns them all away."""
        if self.mode() == MODE_HUB:
            import shutil

            from channel.web.core import devices

            with self._round_lock:
                devices.remove_where(lambda d: d.get("scope") == "sync")
                shutil.rmtree(self.hub_path, ignore_errors=True)
                self.activity.clear()
            self.state.update(error="", reason="", last_sync_at=0)
            logger.info("[Assets] Stopped hosting sync; history stays on this device")
            return self.status()
        data = self.settings()
        if data.get("mode") == MODE_KERNEL:
            cred = self._credential()
            try:
                import requests

                requests.post(data.get("url", "").rstrip("/") + "/api/assets/leave",
                              auth=(cred.get("username") or "cow", cred.get("password") or ""), timeout=10)
            except Exception:
                pass
        self._save_settings(None)
        self._save_credential(None)
        self.state.update(error="", reason="", last_sync_at=0, group=None)
        logger.info("[Assets] Stopped syncing; history stays on this device")
        return self.status()


def _sign_out(base: str, token: str) -> None:
    if not token:
        return
    try:
        import requests

        requests.post(f"{base}/auth/logout", headers={"Authorization": f"Bearer {token}"}, timeout=10)
        requests.post(f"{base}/api/assets/leave", auth=("cow", token), timeout=10)
    except Exception:
        pass


def hub_devices() -> list:
    """Devices holding a sync token for this one."""
    try:
        from channel.web.core import devices

        return [d for d in devices.list_devices() if d.get("scope") == "sync"]
    except Exception:
        return []


def _parse_join(link: str, url: str, code: str):
    link = (link or "").strip()
    if link.startswith("cowagent://"):
        query = parse_qs(urlsplit(link).query)
        return [u.rstrip("/") for u in query.get("u", []) if u.startswith(("http://", "https://"))], \
            (query.get("c") or [""])[0]
    url = (url or link).strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "http://" + url
    return ([url] if url else []), (code or "").strip()



def _git_username_fallback(url: str) -> str:
    """Gitee rejects Basic Auth unless the username is the account name.

    GitHub accepts any username with a token, so the historical default "git"
    stays for every other host. For gitee.com, the repository owner in the path
    is the usual account name when the client did not send one.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "gitee.com" or host.endswith(".gitee.com"):
        owner = parts.path.strip("/").split("/", 1)[0]
        if owner:
            return owner
    return "git"


def _git_name(url: str) -> str:
    path = urlsplit(url).path.strip("/")
    return path[:-4] if path.endswith(".git") else path


def _platform() -> str:
    try:
        from common.deployment import is_mobile

        if is_mobile():
            import sys

            # HarmonyOS builds its Python as Linux; the mobile kernel runs nowhere else.
            return sys.platform if sys.platform in ("android", "ios") else "harmony"
    except Exception:
        pass
    return "desktop"


def _can_host() -> bool:
    """The phone's kernel listens on loopback only and sleeps with the app."""
    try:
        from common.deployment import is_mobile

        return not is_mobile()
    except Exception:
        return True


def _version() -> str:
    try:
        from cli import __version__

        return __version__
    except Exception:
        return ""


# ---------------------------------------------------------------- singleton

_service: Optional[AssetService] = None
_lock = threading.Lock()
_failed = False


def get_service() -> Optional[AssetService]:
    """The service, or None where history is off or git support is missing."""
    global _service, _failed
    if _service is not None or _failed:
        return _service
    with _lock:
        if _service is not None or _failed:
            return _service
        try:
            from config import conf

            if not conf().get("assets_history", True):
                _failed = True
                return None
            import dulwich  # noqa: F401

            from common import state_dir

            _service = AssetService(state_dir.shared_root(), state_dir.assets_dir(ensure=True))
        except ImportError:
            logger.info("[Assets] dulwich is not installed; asset history is off")
            _failed = True
        except Exception as e:
            logger.warning(f"[Assets] History unavailable: {e}")
            _failed = True
    return _service


def start(bridge=None) -> None:
    service = get_service()
    if service is not None:
        try:
            from agent.assets import conflicts

            conflicts.retire_stale()
        except Exception as e:
            logger.debug(f"[Assets] Could not close stale conflict cards: {e}")
        service.start(bridge)


def renamed() -> None:
    """The device got a new name: versions recorded from now on carry it."""
    if _service is None:
        return
    try:
        _service.repo.author = _author()
        if _service._workspace is not None:
            _service._workspace.author = _service.repo.author
    except Exception as e:
        logger.debug(f"[Assets] Could not take the new device name: {e}")


def turn_ended() -> None:
    """An Agent finished a turn: record the workspace files it changed as a
    version of their own, whichever tool changed them. In the background, as
    a first pass over a large workspace takes a while."""
    service = _service
    if service is None:
        return
    try:
        from config import conf

        if conf().get("assets_workspace_paths"):
            threading.Thread(target=service.record_workspace, daemon=True, name="assets-workspace").start()
    except Exception as e:
        logger.debug(f"[Assets] Could not record a turn: {e}")


def hold() -> bool:
    """Before the system rewrites assets on its own (dreaming, evolving).
    Only a running service records, so callers never set history up."""
    service = _service
    if service is None:
        return False
    try:
        service.hold()
        return True
    except Exception as e:
        logger.debug(f"[Assets] Could not record before a change: {e}")
        return False


def release(kind: str) -> None:
    """After the change ``hold`` announced; it shows in history as ``kind``."""
    service = _service
    if service is None:
        return
    try:
        service.release(kind)
    except Exception as e:
        logger.debug(f"[Assets] Could not record a {kind} change: {e}")


def may_consolidate() -> bool:
    """Whether this device does the wholesale memory rewrites. Read from the
    settings file, so asking never sets history up."""
    if _service is not None:
        return _service.may_consolidate()
    try:
        from common import state_dir

        with open(state_dir.assets_dir() / "sync.json", "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return True
    if not isinstance(data, dict) or data.get("mode") not in (MODE_KERNEL, MODE_GIT):
        return True
    return bool(data.get("consolidate"))
