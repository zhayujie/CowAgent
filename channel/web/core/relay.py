"""The web console's connection to a relay (``relay_url``), if it has one."""

import hashlib
import hmac
import threading
from typing import Optional

from common.deployment import is_managed, is_mobile
from common.log import logger
from config import conf

_client = None
_lock = threading.Lock()


def _settings() -> tuple:
    return tuple(str(conf().get(key) or "").strip() for key in ("relay_url", "relay_key"))


def _instance_secret() -> str:
    """What this instance claims its relay address with. It stays the same
    across restarts, so paired devices keep finding it."""
    from channel.web.core._common import _get_auth_secret

    return hmac.new(_get_auth_secret(), b"relay-instance", hashlib.sha256).hexdigest()


def start() -> None:
    """Connect to the configured relay in the background. Without one, or with
    settings that would expose the console, only says why."""
    global _client
    url, key = _settings()
    # The phone's own agent serves that phone only, and a managed instance is
    # published by whoever runs it.
    if not url or is_mobile() or is_managed():
        return
    from channel.web.api.integrations import local_url
    from channel.web.core._common import _is_password_enabled
    from common.relay.protocol import relay_url_problem

    problem = relay_url_problem(url)
    if problem:
        logger.error(f"[Relay] relay_url is not used: {problem}")
        return
    if not key:
        logger.error("[Relay] relay_url is not used: relay_key is empty")
        return
    if not _is_password_enabled():
        logger.error("[Relay] relay_url is not used: set web_password first, "
                     "or anyone with the address could use the console")
        return
    from common.relay.client import RelayClient

    with _lock:
        if _client is None:
            _client = RelayClient(url, key, _instance_secret(), local_url, _is_password_enabled)
            _client.start()


def stop() -> None:
    global _client
    with _lock:
        client, _client = _client, None
    if client is not None:
        client.stop()


def public_url() -> str:
    """The address other devices reach this one at through the relay, or ""
    while it is not connected."""
    client: Optional[object] = _client
    return client.public_url if client is not None and client.connected else ""


def is_relay_address(url: str) -> bool:
    """Whether ``url`` is on the relay, where only the full address of an
    instance leads anywhere."""
    relay = _settings()[0].rstrip("/").lower()
    return bool(relay) and (url or "").strip().lower().startswith(relay + "/")
