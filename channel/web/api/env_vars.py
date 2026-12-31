"""/api/env: the three layers of variables, as the team page keeps them.

Values go in and never come back out: every answer is masked.
"""

import json
import os

import web

from agent import env_layers, members
from agent.members import MemberError
from channel.web.core import access
from channel.web.core._common import _require_auth
from common import i18n
from common.log import logger
from config import _mask_value


def _tool():
    from agent.tools.env_config.env_config import EnvConfig

    return EnvConfig()


def _view(agent_id: str) -> dict:
    person = access.current()
    layers = {
        env_layers.GLOBAL: _tool()._read_env_file(),
        env_layers.AGENT: members.agent_env_of(agent_id),
        env_layers.PERSONAL: members.env_of(person.id),
    }
    order = (env_layers.GLOBAL, env_layers.AGENT, env_layers.PERSONAL)
    shown = {}
    for i, layer in enumerate(order):
        shown[layer] = [{
            "name": name, "value": _mask_value(value),
            # The most specific layer that wins over this one.
            "overridden_by": next((o for o in reversed(order[i + 1:]) if name in layers[o]), ""),
        } for name, value in sorted(layers[layer].items())]
    return {"status": "success", "agent_id": agent_id, "layers": shown,
            "warnings": env_layers.group_warnings(layers)}


def _agent_id(raw: str) -> str:
    from agent.registry import get_agent_registry

    registry = get_agent_registry()
    return registry.get(raw or registry.default_agent_id, require_enabled=False).id


def _change_instance(name: str, value) -> None:
    """``value`` None removes it."""
    from agent.tools.env_config.env_config import ENV_FILE_LOCK

    tool = _tool()
    tool._ensure_env_file()
    with ENV_FILE_LOCK:
        found = tool._read_env_file()
        if value is None:
            found.pop(name, None)
        else:
            found[name] = value
        tool._write_env_file(found)
    # In effect at once, as with a change made through the env_config tool.
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


def _require_members() -> None:
    if not members.has_members():
        raise access.forbidden("Variables are kept here once the instance has members")


class EnvVarsHandler:
    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        _require_members()
        try:
            return json.dumps(_view(_agent_id(web.input(agent_id="").agent_id)), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        _require_members()
        try:
            data = json.loads(web.data() or b"{}")
            layer, name = data.get("layer"), str(data.get("name") or "").strip()
            remove = bool(data.get("delete"))
            value = None if remove else str(data.get("value") or "").strip()
            agent_id = _agent_id(str(data.get("agent_id") or ""))
            if not remove:
                members.check_var(name, value)
            if layer == env_layers.GLOBAL:
                if remove and env_layers.name_blocked(name):
                    raise MemberError("env_reserved", i18n.t(f"{name} 不能在这里删除", f"{name} cannot be removed here"))
                _change_instance(name, value)
            elif layer == env_layers.AGENT:
                if remove:
                    members.delete_agent_env(agent_id, name)
                else:
                    members.set_agent_env(agent_id, name, value)
            elif layer == env_layers.PERSONAL:
                if remove:
                    members.delete_env(access.current().id, name)
                else:
                    members.set_env(access.current().id, name, value)
            else:
                return json.dumps({"status": "error", "message": "unknown layer"})
            logger.info(f"[Env] {'Removed' if remove else 'Set'} {name} ({layer}) by {access.current().id}")
            try:
                from bridge.bridge import Bridge

                Bridge().get_agent_bridge().refresh_all_skills()
            except Exception as e:
                logger.warning(f"[Env] Failed to refresh skills: {e}")
            return json.dumps(_view(agent_id), ensure_ascii=False)
        except MemberError as e:
            return json.dumps({"status": "error", "reason": e.reason, "message": str(e)}, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[Env] Change failed: {type(e).__name__}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)
