"""Instance-wide browser tool settings for the capabilities view."""

import json
import os

import web

from agent.tools.browser import browser_settings as settings
from channel.web.api.config import _settings_save_lock
from channel.web.core._common import (
    _read_config_file_for_write, _require_auth, _write_config_file_for_write,
)
from config import conf, get_data_root

_PARSERS = {"max_tabs": settings.parse_max_tabs, "idle_timeout": settings.parse_idle_timeout}


def _settings_payload():
    browser = (conf().get("tools") or {}).get("browser") or {}
    return {
        "status": "success",
        "runtime": "container" if settings.is_container_runtime() else "local",
        "max_tabs": settings.max_tabs(),
        "idle_timeout": settings.idle_timeout(),
        "configured": {key: browser.get(key) is not None for key in _PARSERS},
        "defaults": settings.defaults(),
        "limits": {"max_tabs": settings.MAX_TABS_CEILING, "idle_timeout": settings.IDLE_TIMEOUT_CEILING_S},
        "scope": "instance",
    }


def _parse_update(data):
    """Validated {key: value-or-None}; None removes the key so the default applies.

    Other keys are ignored: the console adds agent_id to every JSON body.
    """
    if not isinstance(data, dict) or not set(data) & set(_PARSERS):
        raise ValueError("Expected a JSON object with max_tabs and/or idle_timeout")
    update = {}
    for key, value in data.items():
        if key not in _PARSERS:
            continue
        if value is None or value == "":
            update[key] = None
            continue
        parsed = _PARSERS[key](value)
        if parsed is None:
            raise ValueError(f"invalid {key}")
        update[key] = int(parsed) if key == "max_tabs" or float(parsed).is_integer() else parsed
    return update


class BrowserSettingsHandler:
    def GET(self):
        _require_auth()
        web.header("Content-Type", "application/json; charset=utf-8")
        try:
            return json.dumps(_settings_payload(), ensure_ascii=False)
        except Exception:
            return json.dumps({"status": "error", "code": "settings_unavailable",
                               "message": "Unable to read browser settings"})

    def POST(self):
        _require_auth()
        web.header("Content-Type", "application/json; charset=utf-8")
        try:
            update = _parse_update(json.loads(web.data()))
        except (ValueError, TypeError) as e:
            return json.dumps({"status": "error", "code": "invalid_request",
                               "message": f"{e}: max_tabs is 1-{settings.MAX_TABS_CEILING}, "
                                          f"idle_timeout is 0-{settings.IDLE_TIMEOUT_CEILING_S} seconds"})
        try:
            with _settings_save_lock:
                file_cfg = _read_config_file_for_write()
                tools = dict(file_cfg.get("tools") or {})
                browser = dict(tools.get("browser") or {})
                for key, value in update.items():
                    if value is None:
                        browser.pop(key, None)
                    else:
                        browser[key] = value
                tools["browser"] = browser
                file_cfg["tools"] = tools
                _write_config_file_for_write(os.path.join(get_data_root(), "config.json"), file_cfg)
                # Publish only after persistence succeeds; the browser reads these live.
                live_tools = dict(conf().get("tools") or {})
                live_browser = dict(live_tools.get("browser") or {})
                for key, value in update.items():
                    if value is None:
                        live_browser.pop(key, None)
                    else:
                        live_browser[key] = value
                live_tools["browser"] = live_browser
                conf()["tools"] = live_tools
            return json.dumps(_settings_payload(), ensure_ascii=False)
        except Exception:
            return json.dumps({"status": "error", "code": "save_failed",
                               "message": "Unable to save browser settings"})
