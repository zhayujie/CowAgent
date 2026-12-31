"""Keeps the config.json keys mirrored into the shared env file up to date.

env_config writes the same file, so a variable found there is not necessarily
a copy of a config value. Only a value equal to what the config held is treated
as one, and nothing else is ever removed.
"""

import os
from typing import Mapping

from agent.tools.env_config.env_config import ENV_FILE_LOCK
from common.atomic_write import write_text_atomic
from common.log import logger
from common.utils import expand_path

SYNCED_KEYS = {
    "open_ai_api_key": "OPENAI_API_KEY",
    "open_ai_api_base": "OPENAI_API_BASE",
    "gemini_api_key": "GEMINI_API_KEY",
    "claude_api_key": "CLAUDE_API_KEY",
    "linkai_api_key": "LINKAI_API_KEY",
}


def _env_file() -> str:
    return os.path.join(expand_path("~/.cow"), ".env")


def _clean(value) -> str:
    return str(value).strip() if value else ""


def _read(env_file: str) -> dict:
    env_vars = {}
    if os.path.exists(env_file):
        with open(env_file, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    env_vars[key.strip()] = val.strip()
    return env_vars


def _write(env_file: str, env_vars: dict) -> None:
    os.makedirs(os.path.dirname(env_file), exist_ok=True)
    # Readers run concurrently (every bash call loads this file), so it must
    # never be seen truncated or half-written.
    lines = [
        "# Environment variables for agent",
        "# Auto-managed - synced from config.json on startup",
        "",
    ]
    lines.extend(f"{key}={value}" for key, value in sorted(env_vars.items()))
    write_text_atomic(env_file, "\n".join(lines) + "\n")
    try:
        os.chmod(env_file, 0o600)
    except OSError:
        pass


def sync_config_to_env(config: Mapping) -> None:
    """Add or update the configured keys. The caller holds ENV_FILE_LOCK.

    An empty config value says nothing about the variable, which may have been
    set with env_config, so it is left alone.
    """
    try:
        env_file = _env_file()
        env_vars = _read(env_file)
        updated = False
        for config_key, env_key in SYNCED_KEYS.items():
            value = _clean(config.get(config_key))
            if not value or env_vars.get(env_key) == value:
                continue
            env_vars[env_key] = os.environ[env_key] = value
            updated = True
        if updated:
            _write(env_file, env_vars)
            logger.info("[EnvSync] Synced API keys from config.json")
    except Exception as e:
        logger.warning(f"[EnvSync] Failed to sync API keys: {e}")


def update_mirrored_env(old_config: Mapping, changes: Mapping) -> None:
    """Carry a config edit over to the copies of the values it replaces.

    Call before ``changes`` is applied to ``old_config``. A cleared key takes
    its copy with it; the startup sync alone could not tell that copy from a
    variable set with env_config.
    """
    try:
        with ENV_FILE_LOCK:
            env_file = _env_file()
            env_vars = _read(env_file)
            updated = False
            for config_key, env_key in SYNCED_KEYS.items():
                if config_key not in changes:
                    continue
                old = _clean(old_config.get(config_key))
                new = _clean(changes[config_key])
                if not old or old == new:
                    continue
                if env_vars.get(env_key) == old:
                    updated = True
                    if new:
                        env_vars[env_key] = new
                    else:
                        del env_vars[env_key]
                if os.environ.get(env_key) == old:
                    if new:
                        os.environ[env_key] = new
                    else:
                        del os.environ[env_key]
            if updated:
                _write(env_file, env_vars)
    except Exception as e:
        logger.warning(f"[EnvSync] Failed to update mirrored keys: {e}")
