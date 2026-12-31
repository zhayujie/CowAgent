"""The settings view's endpoint: /api/config.

Reads and writes the subset of config.json the console is allowed to touch
(EDITABLE_KEYS), masking API keys on the way out. The model catalogue this
page also renders is served by api/models.py.
"""

import json
import os
import threading

import web

from agent.permission import (
    available_modes as permission_modes,
    global_mode as permission_global_mode,
    normalize_mode as permission_normalize_mode,
)
from channel.web.core._common import (
    _can_reveal_in_file_manager,
    _is_password_enabled,
    _read_config_file_for_write,
    _require_auth,
    _write_config_file_for_write,
)
from channel.web.core import access, appearance, identity
from channel.web.core.providers import (
    PROVIDER_MODELS,
    chat_provider_ids,
    legacy_custom_in_use,
    mask_key,
    provider_model_names,
)
from common import i18n
from common.log import logger
from config import conf, get_data_root
from models.reasoning_capabilities import provider_reasoning_metadata
from common.deployment import is_desktop, is_managed


_settings_save_lock = threading.Lock()


class ConfigHandler:

    EDITABLE_KEYS = {
        "cow_lang",
        "model", "bot_type", "use_linkai",
        "open_ai_api_base", "deepseek_api_base", "qianfan_api_base", "claude_api_base", "gemini_api_base",
        "zhipu_ai_api_base", "moonshot_base_url", "ark_base_url", "custom_api_base", "mimo_api_base",
        "cowagent_api_base",
        "open_ai_api_key", "deepseek_api_key", "qianfan_api_key", "claude_api_key", "gemini_api_key",
        "zhipu_ai_api_key", "dashscope_api_key", "moonshot_api_key",
        "ark_api_key", "volcengine_speech_api_key", "minimax_api_key", "linkai_api_key", "custom_api_key", "mimo_api_key",
        "cowagent_api_key",
        "custom_providers",
        "agent_max_context_tokens", "agent_max_context_turns", "agent_max_steps",
        "enable_thinking", "reasoning_effort", "reasoning_effort_by_model", "self_evolution_enabled", "web_password",
        "agent_permission_mode",
        "skill_hub_url", "skill_hub_api_key",
    }

    # Switches the API exposes flat - one key, one control - while the config
    # file keeps a feature's settings together under one object.
    NESTED_BOOLS = {
        "subagent_enabled": ("subagent", "enabled"),
    }

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.subagent import SubagentSettings
            from agent.evolution.config import get_evolution_config

            local_config = conf()
            use_agent = local_config.get("agent", True)
            title = appearance.name() if use_agent else "AI Assistant"

            api_bases = {}
            api_keys_masked = {}
            for pid, pinfo in PROVIDER_MODELS.items():
                base_key = pinfo.get("api_base_key")
                if base_key:
                    # A vendor with site presets reports an unset base as empty, so the
                    # console can pick the site that matches the UI language.
                    fallback = "" if pinfo.get("api_base_presets") else pinfo["api_base_default"]
                    api_bases[base_key] = local_config.get(base_key) or fallback
                key_field = pinfo.get("api_key_field")
                if key_field and key_field not in api_keys_masked:
                    raw = local_config.get(key_field, "")
                    api_keys_masked[key_field] = mask_key(raw) if raw else ""

            providers = {}
            provider_model = local_config.get("model", "")
            for pid in chat_provider_ids():
                p = PROVIDER_MODELS[pid]
                models = provider_model_names(pid)
                reasoning_by_model = {
                    model: provider_reasoning_metadata(pid, model)
                    for model in models
                }
                providers[pid] = {
                    "label": p["label"],
                    "models": models,
                    "api_base_key": p["api_base_key"],
                    "api_base_default": p["api_base_default"],
                    "api_base_placeholder": p.get("api_base_placeholder", ""),
                    "api_base_presets": p.get("api_base_presets") or [],
                    "api_key_field": p.get("api_key_field"),
                    "reasoning": provider_reasoning_metadata(pid, provider_model),
                    "reasoning_by_model": reasoning_by_model,
                }

            # Expose user-defined custom providers as "custom:<id>" entries so
            # the legacy config page can display and select them. Credentials
            # are managed on the Models page, hence the null key/base fields.
            # Mirrors the Models page: when expanded entries exist, the bare
            # legacy "custom" entry is hidden — unless the flat single-provider
            # custom config is still active or filled in.
            try:
                from models.custom_provider import get_custom_providers
                custom_list = get_custom_providers()
                keep_legacy_custom = legacy_custom_in_use(local_config)
                if custom_list and not keep_legacy_custom:
                    providers.pop("custom", None)
                for cp in custom_list:
                    cid = f"custom:{cp.get('id')}"
                    cname = cp.get("name") or cp.get("id")
                    providers[cid] = {
                        "label": {"zh": cname, "en": cname},
                        "models": [cp["model"]] if cp.get("model") else [],
                        "api_base_key": None,
                        "api_base_default": None,
                        "api_base_placeholder": "",
                        "api_key_field": None,
                        "reasoning": provider_reasoning_metadata(cid, cp.get("model") or ""),
                        "reasoning_by_model": (
                            {cp["model"]: provider_reasoning_metadata(cid, cp["model"])}
                            if cp.get("model") else {}
                        ),
                    }
            except Exception as cp_err:
                logger.warning(f"[ConfigHandler] failed to expand custom providers: {cp_err}")

            raw_pwd = str(local_config.get("web_password", "") or "")
            masked_pwd = ("*" * len(raw_pwd)) if raw_pwd else ""

            result = {
                "status": "success",
                "use_agent": use_agent,
                "title": title,
                "device": {"id": identity.device_id(), "name": identity.device_name(),
                           "managed": is_managed()},
                "model": local_config.get("model", ""),
                "bot_type": "openai" if local_config.get("bot_type") == "chatGPT" else local_config.get("bot_type", ""),
                "use_linkai": bool(local_config.get("use_linkai", False)),
                "channel_type": local_config.get("channel_type", ""),
                # Manual cap on the input budget (compact once reached); 0
                # disables the cap and follows the model window.
                "agent_max_context_tokens": local_config.get("agent_max_context_tokens", 200000),
                "agent_max_context_turns": local_config.get("agent_max_context_turns", 30),
                "agent_max_steps": local_config.get("agent_max_steps", 100),
                "enable_thinking": bool(local_config.get("enable_thinking", False)),
                "reasoning_effort": local_config.get("reasoning_effort", "high"),
                "reasoning_effort_by_model": local_config.get("reasoning_effort_by_model", {}),
                # Read through the feature's own loader so the default it
                # applies to an absent setting is the one shown here.
                "self_evolution_enabled": get_evolution_config().enabled,
                "subagent_enabled": SubagentSettings.from_config().enabled,
                # Tells the console this instance has the task board.
                "task_enabled": True,
                # Default permission mode for sessions that have not pinned one.
                "agent_permission_mode": permission_global_mode(),
                "permission_modes": list(permission_modes()),
                "api_bases": api_bases,
                "api_keys": api_keys_masked,
                "providers": providers,
                "web_password_masked": masked_pwd,
                "managed": is_managed(),
                "skill_hub_url": local_config.get("skill_hub_url", ""),
                # Whether "show in folder" can open this machine's file manager.
                "can_reveal_files": _can_reveal_in_file_manager(),
            }
            if not access.current().is_admin:
                # Members chat with the Agents; how the models are reached is
                # not theirs to see.
                result.update(api_bases={}, api_keys={}, providers={}, web_password_masked="",
                              can_reveal_files=False)
            # The desktop app runs on the local trusted machine, so it can edit
            # the real password in place (cursor at the end, delete to clear).
            # Browser access only ever sees the masked value.
            if is_desktop() and access.current().is_owner:
                result["web_password"] = raw_pwd
            return json.dumps(result, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error getting config: {e}")
            return json.dumps({"status": "error", "message": str(e)})

    def POST(self):
        # Serialized so the file and the live config are updated in the same order.
        with _settings_save_lock:
            return self._save_settings()

    def _save_settings(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            data = json.loads(web.data())
            updates = data.get("updates", {})
            if not updates:
                return json.dumps({"status": "error", "message": "no updates provided"})

            local_config = conf()
            applied = {}
            nested = {}
            for key, value in updates.items():
                if key in self.NESTED_BOOLS:
                    section, leaf = self.NESTED_BOOLS[key]
                    nested.setdefault(section, {})[leaf] = bool(value)
                    continue
                if key not in self.EDITABLE_KEYS:
                    continue
                if key in ("agent_max_context_tokens", "agent_max_context_turns", "agent_max_steps"):
                    value = int(value)
                if key in ("use_linkai", "enable_thinking", "self_evolution_enabled"):
                    value = bool(value)
                # Never persist an unknown mode: every later read would silently
                # fall back and the UI would show a setting that does nothing.
                if key == "agent_permission_mode":
                    value = permission_normalize_mode(value)
                # reasoning_effort_by_model is a dict that must be *merged* with
                # the persisted map, not replaced. A frontend submits only the
                # entries it changed (merged locally), so whole-key replacement
                # here would drop other models' saved efforts on a concurrent or
                # sequential save (or a second open settings page).
                if key == "reasoning_effort_by_model":
                    if not isinstance(value, dict):
                        # Reject malformed payloads explicitly instead of
                        # persisting a non-dict that the resolver would choke on.
                        return json.dumps({
                            "status": "error",
                            "message": "reasoning_effort_by_model must be a JSON object",
                        })
                    merged = dict(local_config.get("reasoning_effort_by_model") or {})
                    merged.update(value)
                    value = merged
                applied[key] = value

            # It signs the owner in, so only the owner changes it.
            if "web_password" in applied and not access.current().is_owner:
                raise access.forbidden()

            if "web_password" in applied and not applied["web_password"]:
                from agent import members

                if members.has_members():
                    # Without a password everyone who gets here is the owner.
                    return json.dumps({
                        "status": "error", "reason": "has_members",
                        "message": i18n.t("团队中还有其他成员，不能清除访问密码",
                                          "The access password is needed while there are other members"),
                    }, ensure_ascii=False)

            if not applied and not nested:
                return json.dumps({"status": "error", "message": "no valid keys to update"})

            config_path = os.path.join(get_data_root(), "config.json")
            file_cfg = _read_config_file_for_write()
            # Capture old password before updating
            old_password = file_cfg.get("web_password", "") if "web_password" in applied else ""
            was_open = not _is_password_enabled()
            file_cfg.update(applied)
            # Merged rather than assigned: the UI sends the one switch it owns,
            # and the rest of the section is the user's to keep.
            for section, values in nested.items():
                merged = dict(file_cfg.get(section) or {})
                merged.update(values)
                file_cfg[section] = merged
                applied[section] = merged
            _write_config_file_for_write(config_path, file_cfg)

            # Looked up under the old password: under the new one the caller's
            # device no longer verifies.
            caller_device = ""
            if "web_password" in applied:
                from channel.web.api.devices import current_device_id

                caller_device = current_device_id()

            # Publish only after the file is saved, so a failed save changes nothing.
            from agent.tools.env_config.config_sync import update_mirrored_env
            update_mirrored_env(local_config, applied)
            for key, value in applied.items():
                local_config[key] = value

            logger.info(f"[WebChannel] Config updated: {list(applied.keys())}")

            # Apply a language change immediately so backend logs, agent
            # replies and CLI output switch without a restart.
            if "cow_lang" in applied:
                try:
                    i18n.resolve_language(applied["cow_lang"])
                    logger.info(f"[WebChannel] Language switched to: {i18n.get_language()}")
                except Exception as lang_err:
                    logger.warning(f"[WebChannel] Failed to apply language: {lang_err}")

            # Clearing the password does not move the server back to this
            # machine, so warn while it still listens beyond it.
            password_warning = None
            if "web_password" in applied and not applied["web_password"] and old_password:
                from channel.web.api.integrations import is_loopback_host, listen_host

                if not is_loopback_host(listen_host()):
                    password_warning = "password_cleared_with_public_host"
                    logger.warning(
                        "[WebChannel] Password cleared while the server still listens beyond this machine; "
                        "set a password again or change the listen address to 127.0.0.1"
                    )

            # Reset Bridge so that bot routing reflects the new config.
            # Without this, Bridge keeps its cached bot instance (e.g. LinkAIBot)
            # even after the user switches bot_type / use_linkai / model in UI.
            bridge_routing_keys = {"bot_type", "use_linkai", "model"}
            if any(k in applied for k in bridge_routing_keys):
                try:
                    from bridge.bridge import Bridge
                    Bridge().reset_bot()
                    logger.info("[WebChannel] Bridge bot routing reset due to config change")
                except Exception as reset_err:
                    logger.warning(f"[WebChannel] Failed to reset bridge: {reset_err}")

            # The context budget and step cap are cached on each Agent at build
            # time, so push them onto the live agents (agent_max_context_turns
            # is read per run and needs nothing).
            if any(k in applied for k in ("agent_max_context_tokens", "agent_max_steps")):
                try:
                    from bridge.bridge import Bridge
                    agent_bridge = Bridge().get_agent_bridge()
                    if agent_bridge is not None:
                        agent_bridge.apply_runtime_limits()
                except Exception as limits_err:
                    logger.warning(f"[WebChannel] Failed to apply runtime limits: {limits_err}")

            result = {"status": "success", "applied": applied, "warning": password_warning}
            # A new password signs out everyone who got in with the old one;
            # devices that were paired never knew it and stay. The first
            # password signs out every device: without one, anybody who
            # reached the console could have paired. The caller keeps its
            # device, or gets one if it had none (no password before, or an
            # old session token).
            if applied.get("web_password") and applied["web_password"] != old_password:
                from channel.web.api.devices import issue_password_device
                from channel.web.core import devices

                current = caller_device
                removed = devices.remove_where(
                    lambda d: d.get("id") != current and (
                        was_open or (d.get("via") == "password" and not d.get("member_id"))))
                if removed:
                    logger.info(f"[WebChannel] Password changed, signed out {removed} device(s)")
                if current:
                    devices.retag(current)
                else:
                    result["auth_token"] = issue_password_device(data.get("device"))
            return json.dumps(result, ensure_ascii=False)
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"Error updating config: {e}")
            return json.dumps({"status": "error", "message": str(e)})


class ExternalApiHandler:
    """/api/external_api: the OpenAI-compatible chat API's switch and key.

    Turning the API off keeps its key, so callers keep working once it is
    back on; only regenerating replaces the key.
    """

    ACTIONS = ("enable", "disable", "regenerate")

    @staticmethod
    def _state() -> dict:
        local_config = conf()
        token = str(local_config.get("external_api_token", "") or "")
        enabled = bool(local_config.get("external_api_enabled")) and bool(token)
        return {"status": "success", "enabled": enabled, "api_key": token}

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        return json.dumps(self._state(), ensure_ascii=False)

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            import secrets

            action = (json.loads(web.data() or b"{}") or {}).get("action")
            if action not in self.ACTIONS:
                return json.dumps({"status": "error", "message": f"unknown action: {action!r}"})
            local_config = conf()
            token = str(local_config.get("external_api_token", "") or "")
            if action == "regenerate" or (action == "enable" and not token):
                token = "sk-cow-" + secrets.token_hex(24)
            updates = {"external_api_token": token}
            if action != "regenerate":
                updates["external_api_enabled"] = action == "enable"
            file_cfg = _read_config_file_for_write()
            file_cfg.update(updates)
            _write_config_file_for_write(os.path.join(get_data_root(), "config.json"), file_cfg)
            for key, value in updates.items():
                local_config[key] = value
            logger.info(f"[WebChannel] Chat API {action}d")
            return json.dumps(self._state(), ensure_ascii=False)
        except Exception as e:
            logger.error(f"[WebChannel] Chat API setting failed: {e}")
            return json.dumps({"status": "error", "message": str(e)})
