"""Sign in to a CowAgent account to get a model API key without copying one.

Runs the OAuth 2.0 device authorization grant (RFC 8628) against the model
API's host: the app shows a short code, the user approves it in a browser,
and the next poll returns an API key for this device. Nothing is sent until
the user starts a sign-in, and the key is saved like one typed by hand.
"""

import hashlib
import platform
import time
from threading import Event, Lock, Thread
from urllib.parse import urlsplit

import requests

from common.log import logger

_TIMEOUT = 15
_NETWORK_RETRIES = 5


def _origin(api_base: str) -> str:
    parts = urlsplit(api_base)
    return f"{parts.scheme}://{parts.netloc}"


def _key_hash(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest() if api_key else ""


class CowAgentLogin:
    """One sign-in at a time; the console polls ``dispatch("status")`` for progress."""

    def __init__(self):
        self._lock = Lock()
        # Each sign-in has its own event, so a cancelled one can't overwrite the next one's state.
        self._cancel = Event()
        self._state = {"phase": "idle"}

    def dispatch(self, action, params=None, apply=None):
        """``apply(api_key, api_base)`` saves the key once the user approves."""
        with self._lock:
            phase = self._state["phase"]
            if action == "cancel" and phase in ("starting", "waiting"):
                self._cancel.set()
                self._state = {"phase": "idle"}
            elif action == "start" and phase not in ("starting", "waiting"):
                self._cancel = Event()
                self._state = {"phase": "starting"}
                Thread(target=self._run, args=(self._cancel, dict(params or {}), apply), daemon=True).start()
            elif action == "status" and phase in ("done", "denied", "expired", "error") and (params or {}).get("ack"):
                self._state = {"phase": "idle"}
            return dict(self._state)

    def _update(self, cancel, phase, **fields):
        with self._lock:
            if cancel.is_set():
                return
            self._state = {"phase": phase, **fields}

    def _run(self, cancel, params, apply):
        api_base = (params.get("api_base") or "").rstrip("/")
        try:
            grant = self._request_code(api_base, params)
            interval = max(1, int(grant.get("interval") or 3))
            expires_at = time.time() + int(grant.get("expires_in") or 600)
            self._update(
                cancel,
                "waiting",
                user_code=grant.get("user_code", ""),
                verification_uri=grant.get("verification_uri", ""),
                verification_uri_complete=grant.get("verification_uri_complete") or grant.get("verification_uri", ""),
                expires_at=int(expires_at),
            )
            result = self._poll(cancel, api_base, grant["device_code"], interval, expires_at)
            if result is None:
                return
            api_key = result.get("api_key") or ""
            if not api_key:
                self._update(cancel, "error", message_key="cowagent_login_failed")
                return
            if apply:
                apply(api_key, (result.get("api_base") or api_base).rstrip("/"))
            account = result.get("account") or {}
            self._update(cancel, "done", account_name=account.get("name") or "")
        except _LoginStopped as stop:
            self._update(cancel, stop.phase, **stop.fields)
        except Exception as e:
            logger.warning(f"[CowAgentLogin] sign-in failed: {e}")
            self._update(cancel, "error", message_key="cowagent_login_failed")

    def _request_code(self, api_base, params):
        body = {
            "name": (params.get("name") or f"CowAgent · {platform.system() or 'Device'}")[:60],
            "platform": (params.get("platform") or "server")[:32],
        }
        if params.get("app_version"):
            body["app_version"] = str(params["app_version"])[:64]
        previous = _key_hash(params.get("previous_key") or "")
        if previous:
            body["previous_key_hash"] = previous
        resp = requests.post(f"{_origin(api_base)}/auth/device/code", json=body, timeout=_TIMEOUT)
        if resp.status_code == 429:
            raise _LoginStopped("error", message_key="cowagent_login_rate_limited")
        if resp.status_code != 200:
            raise _LoginStopped("error", message_key="cowagent_login_unavailable")
        data = resp.json()
        if not data.get("device_code") or not data.get("user_code"):
            raise _LoginStopped("error", message_key="cowagent_login_unavailable")
        return data

    def _poll(self, cancel, api_base, device_code, interval, expires_at):
        url = f"{_origin(api_base)}/auth/device/token"
        failures = 0
        while time.time() < expires_at:
            if cancel.wait(interval):
                return None
            try:
                resp = requests.post(url, json={"device_code": device_code}, timeout=_TIMEOUT)
                data = resp.json()
            except (requests.RequestException, ValueError) as e:
                failures += 1
                if failures >= _NETWORK_RETRIES:
                    raise _LoginStopped("error", message_key="cowagent_login_network") from e
                continue
            failures = 0
            if resp.status_code == 200:
                return data
            error = data.get("error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += 2
                continue
            if error == "access_denied":
                raise _LoginStopped("denied")
            if error == "quota_exceeded":
                raise _LoginStopped("error", message_key="cowagent_login_quota")
            if error == "expired_token":
                raise _LoginStopped("expired")
            raise _LoginStopped("error", message_key="cowagent_login_failed")
        raise _LoginStopped("expired")


class _LoginStopped(Exception):
    def __init__(self, phase, **fields):
        super().__init__(phase)
        self.phase = phase
        self.fields = fields


cowagent_login = CowAgentLogin()
