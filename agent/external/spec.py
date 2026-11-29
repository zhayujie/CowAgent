"""What an external agent entry in the config describes.

An entry names a program that speaks the Agent Client Protocol over stdio,
either through a preset (``"preset": "claude-code"``) or a command of its own
(``"command": "opencode", "args": ["acp"]``), plus how it joins the team:
the id and name it is addressed by, where it works, and the most it may do.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from common.log import logger

CONFIG_KEY = "external_agents"

MAX_TIMEOUT = 4 * 3600.0

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

# ``command`` is tried first (an adapter installed on PATH starts instantly);
# ``fallback`` fetches it on demand. ``writable`` is where the program keeps
# its own state, which it must be able to write under the OS sandbox.
# ``modes`` lists, per permission mode, the agent's own session modes that
# still ask before acting, best first: left in a mode that approves on its
# own, the agent would never send the requests the permission mode answers.
_ASKING = ["default"]
PRESETS: Dict[str, dict] = {
    "claude-code": {
        "name": "Claude Code",
        "description": "Coding agent: reads and edits code, runs commands, works through multi-step changes.",
        "command": ["claude-agent-acp"],
        "fallback": ["npx", "-y", "@agentclientprotocol/claude-agent-acp"],
        "writable": ["~/.claude", "~/.claude.json", "~/.npm", "~/.cache"],
        "modes": {"read-only": _ASKING, "workspace-write": _ASKING, "full-access": _ASKING},
    },
    "codex": {
        "name": "Codex",
        "description": "Coding agent: reads and edits code, runs commands, reviews changes.",
        "command": ["codex-acp"],
        "fallback": ["npx", "-y", "@agentclientprotocol/codex-acp"],
        "writable": ["~/.codex", "~/.npm", "~/.cache"],
        "modes": {
            "read-only": ["read-only"],
            "workspace-write": ["auto", "agent"],
            "full-access": ["auto", "agent"],
        },
    },
    "gemini": {
        "name": "Gemini CLI",
        "description": "Coding agent: reads and edits code, runs commands.",
        "command": ["gemini", "--acp"],
        "writable": ["~/.gemini", "~/.npm", "~/.cache"],
        "modes": {"read-only": _ASKING, "workspace-write": _ASKING, "full-access": _ASKING},
    },
    "opencode": {
        "name": "OpenCode",
        "description": "Coding agent: reads and edits code, runs commands.",
        "command": ["opencode", "acp"],
        "writable": ["~/.local/share/opencode", "~/.config/opencode", "~/.cache"],
    },
}


@dataclass(frozen=True)
class ExternalAgentSpec:
    id: str
    name: str
    command: List[str]
    description: str = ""
    preset: str = ""
    cwd: str = ""
    permission_mode: str = ""
    # 0 leaves the caller's budget (the delegation timeout) in force.
    timeout_seconds: float = 0.0
    env: Dict[str, str] = field(default_factory=dict)
    writable: List[str] = field(default_factory=list)
    # The agent's own session mode, set by hand; overrides ``modes``.
    mode: str = ""
    modes: Dict[str, List[str]] = field(default_factory=dict)

    def profile(self) -> dict:
        return {"id": self.id, "name": self.name, "description": self.description}

    def preferred_modes(self, permission_mode: str) -> List[str]:
        if self.mode:
            return [self.mode]
        return list(self.modes.get(permission_mode) or [])


def _str_list(value) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return []


def _resolve_command(raw: dict, preset: dict) -> List[str]:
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
    """One config entry as a spec, or None (with a warning) when unusable."""
    if not isinstance(raw, dict) or raw.get("enabled") is False:
        return None
    agent_id = str(raw.get("id") or "").strip()
    if not _ID_RE.match(agent_id):
        logger.warning(f"[ExternalAgent] skipped entry with invalid id: {agent_id!r}")
        return None
    preset_name = str(raw.get("preset") or "").strip()
    preset = PRESETS.get(preset_name, {})
    if preset_name and not preset:
        logger.warning(f"[ExternalAgent] {agent_id}: unknown preset {preset_name!r}")
        return None
    command = _resolve_command(raw, preset)
    if not command:
        logger.warning(f"[ExternalAgent] {agent_id}: no preset or command configured")
        return None
    env = raw.get("env") if isinstance(raw.get("env"), dict) else {}
    return ExternalAgentSpec(
        id=agent_id,
        name=str(raw.get("name") or preset.get("name") or agent_id).strip() or agent_id,
        description=str(raw.get("description") or preset.get("description") or "").strip(),
        command=command,
        preset=preset_name,
        cwd=os.path.expanduser(str(raw.get("cwd") or "").strip()),
        permission_mode=str(raw.get("permission_mode") or "").strip(),
        timeout_seconds=_timeout(raw.get("timeout_seconds")),
        env={str(k): str(v) for k, v in env.items()},
        writable=_str_list(preset.get("writable")) + _str_list(raw.get("writable")),
        mode=str(raw.get("mode") or "").strip(),
        modes={k: list(v) for k, v in (preset.get("modes") or {}).items()},
    )


def load_specs(raw_list=None) -> Dict[str, ExternalAgentSpec]:
    """Configured external agents by id; later duplicates are dropped."""
    if raw_list is None:
        try:
            from config import conf

            raw_list = conf().get(CONFIG_KEY) or []
        except Exception:
            raw_list = []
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
