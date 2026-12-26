"""What an Agent running on an external engine is configured with.

An Agent's ``engine`` (in the team roster) names a program that speaks the
Agent Client Protocol over stdio, either through a preset
(``{"protocol": "acp", "preset": "claude-code"}``) or a command of its own
(``{"protocol": "acp", "command": ["opencode", "acp"]}``), plus where it
works and the most it may do. The Agent keeps its id, name, avatar and
workspace like any other.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from common.log import logger

PROTOCOL = "acp"
MAX_TIMEOUT = 4 * 3600.0

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ENV_REF_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")

# ``command`` is tried first (an adapter installed on PATH starts instantly);
# ``fallback`` fetches it on demand. ``install`` puts ``command`` on PATH.
# ``writable`` is where the program keeps its own state, which it must be
# able to write under the OS sandbox. ``modes`` lists, per permission mode,
# the agent's own session modes that still ask before acting, best first:
# left in a mode that approves on its own, the agent would never send the
# requests the permission mode answers. ``env`` is what the program needs to
# run unattended; the engine's own env overrides it. ``login`` and
# ``env_keys`` tell the user how to sign it in; ``sign_in`` names a sign-in
# the console can run for it instead. ``config_env`` maps the
# variables it reads to CowAgent's own model settings, offered when one is set;
# ``model`` is CowAgent's model, passed only when it is of ``model_prefix``.
# A program without a package CowAgent can install has ``install_hint``
# instead: the vendor's own command per ``os.name``, shown and never run.
# ``search_dirs`` is where that installer puts it, looked in besides PATH.
# ``min_version`` is the oldest one that works, ``update`` how to get a newer.
_ASKING = ["default"]
PRESETS: Dict[str, dict] = {
    "claude-code": {
        "name": "Claude Code",
        "description": "Coding agent: reads and edits code, runs commands, works through multi-step changes.",
        "command": ["claude-agent-acp"],
        "fallback": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
        "install": ["npm", "install", "-g", "@agentclientprotocol/claude-agent-acp"],
        "writable": ["~/.claude", "~/.claude.json", "~/.npm", "~/.cache"],
        "modes": {"read-only": _ASKING, "workspace-write": _ASKING, "full-access": _ASKING},
        # The adapter bundles Claude Code without putting `claude` on PATH.
        "login": "npx @anthropic-ai/claude-code",
        "env_keys": ["ANTHROPIC_API_KEY"],
        "config_env": {"ANTHROPIC_API_KEY": "claude_api_key", "ANTHROPIC_BASE_URL": "claude_api_base",
                       "ANTHROPIC_MODEL": "model"},
        "model_prefix": "claude",
    },
    "codex": {
        "name": "Codex",
        "description": "Coding agent: reads and edits code, runs commands, reviews changes.",
        "command": ["codex-acp"],
        "fallback": ["npx", "-y", "@agentclientprotocol/codex-acp"],
        "install": ["npm", "install", "-g", "@agentclientprotocol/codex-acp"],
        "writable": ["~/.codex", "~/.npm", "~/.cache"],
        "modes": {
            "read-only": ["read-only"],
            "workspace-write": ["auto", "agent"],
            "full-access": ["auto", "agent"],
        },
        "login": "npx @openai/codex login --device-auth",
        "sign_in": "chatgpt",
        "env_keys": ["OPENAI_API_KEY", "CODEX_API_KEY"],
        "config_env": {"OPENAI_API_KEY": "open_ai_api_key", "OPENAI_BASE_URL": "open_ai_api_base"},
    },
    "gemini": {
        "name": "Gemini CLI",
        "description": "Coding agent: reads and edits code, runs commands.",
        "command": ["gemini", "--acp"],
        "install": ["npm", "install", "-g", "@google/gemini-cli"],
        "writable": ["~/.gemini", "~/.npm", "~/.cache"],
        "modes": {"read-only": _ASKING, "workspace-write": _ASKING, "full-access": _ASKING},
        # Without it Gemini CLI waits for an interactive trust prompt in a new folder.
        "env": {"GEMINI_CLI_TRUST_WORKSPACE": "true"},
        "login": "gemini",
        "env_keys": ["GEMINI_API_KEY"],
        "config_env": {"GEMINI_API_KEY": "gemini_api_key", "GOOGLE_GEMINI_BASE_URL": "gemini_api_base"},
    },
    "opencode": {
        "name": "OpenCode",
        "description": "Coding agent: reads and edits code, runs commands.",
        "command": ["opencode", "acp"],
        "install": ["npm", "install", "-g", "opencode-ai"],
        "writable": ["~/.local/share/opencode", "~/.config/opencode", "~/.cache"],
        "login": "opencode auth login",
        "env_keys": [],
    },
    # Reached only through its own ACP server: Google's terms rule out using
    # its credentials, or the program as a plain model proxy, from elsewhere.
    # No ``env_keys``: it ignores GEMINI_API_KEY until ACP ``authenticate``
    # selects it, which would replace the user's own saved sign-in.
    "antigravity": {
        "name": "Antigravity",
        "description": "Coding agent: reads and edits code, runs commands, works through multi-step changes.",
        "command": ["agy", "acp"],
        "install_hint": {
            "posix": "curl -fsSL https://antigravity.google/cli/install.sh | bash",
            "nt": "irm https://antigravity.google/cli/install.ps1 | iex",
        },
        "search_dirs": ["~/.local/bin", "$LOCALAPPDATA/agy/bin"],
        # Before it, a turn stalled when a sub agent asked for permission.
        "min_version": "1.5.16",
        "update": "agy update",
        "writable": ["~/.gemini"],
        "modes": {"read-only": _ASKING, "workspace-write": _ASKING, "full-access": _ASKING},
        "login": "agy acp --login",
        "env_keys": [],
    },
}


def get_preset(name: str) -> dict:
    """A built-in preset, or one a plugin provides; {} when there is none."""
    if not name:
        return {}
    if name in PRESETS:
        return PRESETS[name]
    from agent import plugin

    return plugin.agent_engines().get(name) or {}


def all_presets() -> Dict[str, dict]:
    """Built-in presets, then those plugins provide."""
    from agent import plugin

    presets = dict(PRESETS)
    for name, preset in plugin.agent_engines().items():
        presets.setdefault(name, preset)
    return presets


def find_program(name: str, preset: Optional[Mapping] = None) -> Optional[str]:
    """Where ``name`` is: on PATH, or where its preset's installer puts it.

    A desktop app or a service often runs without the shell profile that
    installer extends, so PATH alone would miss an installed program.
    """
    found = shutil.which(name)
    preset = preset or {}
    if found or name != (preset.get("command") or [""])[0]:
        return found
    dirs = [os.path.expanduser(os.path.expandvars(d)) for d in preset.get("search_dirs") or []]
    dirs = [d for d in dirs if os.path.isabs(d)]
    return shutil.which(name, path=os.pathsep.join(dirs)) if dirs else None


def _version(text) -> Optional[tuple]:
    match = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(text or "").strip())
    return tuple(int(part or 0) for part in match.groups()) if match else None


def outdated(preset: Mapping, version) -> str:
    """Why a program reporting ``version`` is too old for its preset, or "".

    One that reports no readable version is given the benefit of the doubt.
    """
    wanted, have = _version(preset.get("min_version")), _version(version)
    if not wanted or not have or have >= wanted:
        return ""
    how = f"; run `{preset['update']}` in a terminal" if preset.get("update") else ""
    return f"{preset.get('name')} {version} is too old, {preset['min_version']} or later is needed{how}"


@dataclass(frozen=True)
class ExternalAgentSpec:
    id: str
    name: str
    command: List[str]
    description: str = ""
    preset: str = ""
    cwd: str = ""
    workspace: str = ""
    permission_mode: str = ""
    # 0 leaves the caller's budget (the delegation timeout) in force.
    timeout_seconds: float = 0.0
    env: Dict[str, str] = field(default_factory=dict)
    writable: List[str] = field(default_factory=list)
    # The agent's own session mode, set by hand; overrides ``modes``.
    mode: str = ""
    modes: Dict[str, List[str]] = field(default_factory=dict)
    # Whether it reads CowAgent's memory and knowledge (context and tools).
    share_assets: bool = True

    def profile(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description}

    def preferred_modes(self, permission_mode: str) -> List[str]:
        if self.mode:
            return [self.mode]
        return list(self.modes.get(permission_mode) or [])


def _str_list(value) -> List[str]:
    if isinstance(value, str):
        return shlex.split(value) if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return []


def _resolve_command(raw: Mapping, preset: dict) -> List[str]:
    command = _str_list(raw.get("command"))
    if command:
        return command + _str_list(raw.get("args"))
    primary = list(preset.get("command") or [])
    if primary and shutil.which(primary[0]):
        return primary + _str_list(raw.get("args"))
    fallback = list(preset.get("fallback") or primary)
    return fallback + _str_list(raw.get("args"))


def _timeout(value) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return 0.0
    return min(max(seconds, 0.0), MAX_TIMEOUT)


def parse_spec(raw) -> Optional[ExternalAgentSpec]:
    """One engine configuration as a spec, or None (with a warning) when unusable."""
    if not isinstance(raw, Mapping) or raw.get("enabled") is False:
        return None
    agent_id = str(raw.get("id") or "").strip()
    if not _ID_RE.match(agent_id):
        logger.warning(f"[ExternalAgent] skipped entry with invalid id: {agent_id!r}")
        return None
    preset_name = str(raw.get("preset") or "").strip()
    preset = get_preset(preset_name)
    if preset_name and not preset:
        logger.warning(f"[ExternalAgent] {agent_id}: unknown preset {preset_name!r}")
        return None
    command = _resolve_command(raw, preset)
    if not command:
        logger.warning(f"[ExternalAgent] {agent_id}: no preset or command configured")
        return None
    env = raw.get("env") if isinstance(raw.get("env"), Mapping) else {}
    return ExternalAgentSpec(
        id=agent_id,
        name=str(raw.get("name") or preset.get("name") or agent_id).strip() or agent_id,
        description=str(raw.get("description") or preset.get("description") or "").strip(),
        command=command,
        preset=preset_name,
        cwd=os.path.expanduser(str(raw.get("cwd") or "").strip()),
        workspace=str(raw.get("workspace") or ""),
        permission_mode=str(raw.get("permission_mode") or "").strip(),
        timeout_seconds=_timeout(raw.get("timeout_seconds")),
        env={str(k): str(v) for k, v in {**(preset.get("env") or {}), **env}.items()},
        writable=_str_list(preset.get("writable")) + _str_list(raw.get("writable")),
        mode=str(raw.get("mode") or "").strip(),
        modes={k: list(v) for k, v in (preset.get("modes") or {}).items()},
        share_assets=raw.get("share_assets") is not False,
    )


def load_specs(raw_list) -> Dict[str, ExternalAgentSpec]:
    """Specs by id from a list of raw entries; later duplicates are dropped."""
    specs: Dict[str, ExternalAgentSpec] = {}
    for raw in raw_list if isinstance(raw_list, list) else []:
        spec = parse_spec(raw)
        if spec is None:
            continue
        if spec.id in specs:
            logger.warning(f"[ExternalAgent] duplicate id ignored: {spec.id}")
            continue
        specs[spec.id] = spec
    return specs


_spec_cache: Dict[str, Optional[ExternalAgentSpec]] = {}
_spec_cache_lock = threading.Lock()


def spec_from_profile(profile) -> Optional[ExternalAgentSpec]:
    """The spec for a roster Agent on an external engine, or None."""
    engine = getattr(profile, "engine", None)
    if not engine:
        return None
    raw = dict(engine)
    raw.update(id=profile.id, name=profile.name, description=profile.description or "",
               workspace=profile.workspace)
    key = json.dumps(raw, sort_keys=True, default=str)
    with _spec_cache_lock:
        if key in _spec_cache:
            return _spec_cache[key]
    spec = parse_spec(raw)
    with _spec_cache_lock:
        if len(_spec_cache) > 256:
            _spec_cache.clear()
        _spec_cache[key] = spec
    return spec


def clear_cache() -> None:
    """Forget resolved commands, e.g. after an adapter was installed."""
    with _spec_cache_lock:
        _spec_cache.clear()


def registry_specs() -> Dict[str, ExternalAgentSpec]:
    """Every enabled roster Agent on an external engine, by id."""
    try:
        from agent.registry import get_agent_registry

        profiles = get_agent_registry().list(include_disabled=False)
    except Exception as e:
        logger.debug(f"[ExternalAgent] roster unavailable: {e}")
        return {}
    specs: Dict[str, ExternalAgentSpec] = {}
    for profile in profiles:
        spec = spec_from_profile(profile)
        if spec is not None:
            specs[spec.id] = spec
    return specs


# ---------------------------------------------------------------------------
# Editing an engine from the console
# ---------------------------------------------------------------------------

def normalise_engine(raw: Any) -> Dict[str, Any]:
    """An engine as the console submitted it, checked and trimmed to known keys.

    Raises ValueError with a message meant for the user.
    """
    if not isinstance(raw, Mapping):
        raise ValueError("engine must be an object")
    protocol = str(raw.get("protocol") or PROTOCOL).strip()
    if protocol != PROTOCOL:
        raise ValueError(f"unsupported engine protocol: {protocol}")
    out: Dict[str, Any] = {"protocol": PROTOCOL}
    preset = str(raw.get("preset") or "").strip()
    if preset:
        if not get_preset(preset):
            raise ValueError(f"unknown engine preset: {preset}")
        out["preset"] = preset
    command = _str_list(raw.get("command"))
    if command:
        out["command"] = command
    if not preset and not command:
        raise ValueError("choose a preset or enter a command")
    args = _str_list(raw.get("args"))
    if args:
        out["args"] = args
    cwd = str(raw.get("cwd") or "").strip()
    if cwd:
        out["cwd"] = cwd
    mode = str(raw.get("permission_mode") or "").strip().lower()
    if mode:
        from agent.permission import MODES

        if mode not in MODES:
            raise ValueError("permission_mode must be read-only, workspace-write or full-access")
        out["permission_mode"] = mode
    timeout = _timeout(raw.get("timeout_seconds"))
    if timeout:
        out["timeout_seconds"] = timeout
    env = raw.get("env")
    if env:
        if not isinstance(env, Mapping):
            raise ValueError("env must be an object")
        out["env"] = {str(k).strip(): str(v) for k, v in env.items() if str(k).strip()}
    for key in ("mode",):
        value = str(raw.get(key) or "").strip()
        if value:
            out[key] = value
    writable = _str_list(raw.get("writable"))
    if writable:
        out["writable"] = writable
    if raw.get("share_assets") is False:
        out["share_assets"] = False
    return out


_SECRET_NAME_RE = re.compile(r"key|token|secret|passw|credential|auth", re.IGNORECASE)


def _mask(name: str, value: str) -> str:
    if not _SECRET_NAME_RE.search(name or "") or _ENV_REF_RE.match(value or ""):
        return value
    from config import _mask_value

    return _mask_value(value, full=False)


def masked_engine(engine: Optional[Mapping]) -> Optional[Dict[str, Any]]:
    """The engine with secret-looking env values masked, for showing in the console."""
    if not engine:
        return None
    out = dict(engine)
    if isinstance(out.get("env"), Mapping):
        out["env"] = {k: _mask(k, str(v)) for k, v in out["env"].items()}
    return out


def keep_masked_env(new: Dict[str, Any], old: Optional[Mapping]) -> Dict[str, Any]:
    """Keep the stored value for every env entry the console sent back masked."""
    old_env = (old or {}).get("env") or {}
    env = new.get("env")
    if not isinstance(env, dict) or not old_env:
        return new
    for key, value in list(env.items()):
        if key in old_env and value == _mask(key, str(old_env[key])) and value != old_env[key]:
            env[key] = old_env[key]
    return new


# These programs add the API version to the address themselves.
_BASE_SUFFIX_RE = re.compile(r"/v1(beta)?/?$")


def config_env(preset_name: str) -> Dict[str, str]:
    """The env a preset can take from CowAgent's own model settings.

    A key is passed as a ``${NAME}`` reference resolved when the program
    starts, so it is never copied into the roster or shown in the console;
    an address is passed as is, and only when it is not the vendor's default.
    """
    from config import CONFIG_TO_ENV, available_setting, conf

    preset = PRESETS.get(preset_name, {})
    out: Dict[str, str] = {}
    for env_key, config_key in (preset.get("config_env") or {}).items():
        value = str(conf().get(config_key) or "").strip()
        if not value:
            continue
        if config_key == "model":
            if preset.get("model_prefix") and value.lower().startswith(preset["model_prefix"]):
                out[env_key] = value
        elif config_key.endswith("_base"):
            if value.rstrip("/") == str(available_setting.get(config_key) or "").rstrip("/"):
                continue
            # A third-party OpenAI address rarely serves Codex's own models
            # (e.g. gpt-5.4-mini); leave it unset so Codex uses its sign-in.
            if env_key == "OPENAI_BASE_URL" and preset_name == "codex":
                continue
            if env_key != "OPENAI_BASE_URL":
                value = _BASE_SUFFIX_RE.sub("", value.rstrip("/"))
            out[env_key] = value
        elif config_key in CONFIG_TO_ENV:
            out[env_key] = "${%s}" % CONFIG_TO_ENV[config_key]
    return out


def linked_model_env(preset_name: str, env: Dict[str, str]) -> Dict[str, str]:
    """CowAgent's model for an engine handed CowAgent's key without one.

    The program would otherwise use the model from its own settings, which
    the key's provider may not serve.
    """
    model_keys = [k for k, c in (PRESETS.get(preset_name, {}).get("config_env") or {}).items() if c == "model"]
    if not model_keys or any(k in env for k in model_keys):
        return {}
    linked = config_env(preset_name)
    if not any(v.startswith("${") and linked.get(k) == v for k, v in env.items()):
        return {}
    return {k: linked[k] for k in model_keys if k in linked}


def preset_catalog() -> List[dict]:
    """What the console offers when choosing an engine."""
    return [
        {
            "id": key,
            "name": p["name"],
            "description": p.get("description", ""),
            "command": " ".join(p.get("command") or []),
            "install": " ".join(p.get("install") or []),
            "login": p.get("login", ""),
            "env_keys": list(p.get("env_keys") or []),
            "env_names": sorted({*(p.get("env_keys") or []), *(p.get("config_env") or {})}),
            "config_env": config_env(key),
        }
        for key, p in all_presets().items()
    ]
