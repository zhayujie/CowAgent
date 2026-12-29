"""The remote hosts the user opened to the Agent, from ``tools.ssh.hosts``.

Read from the live config on every call, so taking a host out or narrowing it
applies to the next call of a running conversation. Anything unclear in an
entry gives less access, never more: no ``access`` means read-only, and an
entry that cannot be read is left out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from agent.permission import FULL_ACCESS, READ_ONLY
from common.log import logger

# An alias from ~/.ssh/config, or user@host. Never starts with a dash, which
# ssh would read as an option.
_TARGET_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]*")

_warned = set()


@dataclass(frozen=True)
class Host:
    name: str
    target: str
    access: str = READ_ONLY
    workdir: str = ""
    description: str = ""
    # Ids of the Agents that see this host; None for all of them.
    agents: Optional[Tuple[str, ...]] = None

    @property
    def read_only(self) -> bool:
        return self.access != FULL_ACCESS


def _skip(entry: Any, why: str) -> None:
    # Read on every model request: say it once, not every time.
    line = f"[SSH] Ignored an entry in tools.ssh.hosts ({why}): {entry!r}"
    if line not in _warned:
        _warned.add(line)
        logger.warning(line)


def _parse(entry: Any) -> Optional[Host]:
    raw = {"name": entry} if isinstance(entry, str) else entry
    if not isinstance(raw, dict):
        _skip(entry, "not a name or an object")
        return None
    name = raw.get("name")
    target = raw.get("target", name)
    for value in (name, target):
        if not isinstance(value, str) or not _TARGET_RE.fullmatch(value):
            _skip(entry, "name and target must be an SSH alias or user@host")
            return None
    access = raw.get("access", READ_ONLY)
    if access not in (READ_ONLY, FULL_ACCESS):
        _skip(entry, f"access must be '{READ_ONLY}' or '{FULL_ACCESS}'")
        return None
    agents = raw.get("agents")
    if agents is not None and not (isinstance(agents, list) and all(isinstance(a, str) for a in agents)):
        _skip(entry, "agents must be a list of Agent ids")
        return None
    workdir, description = raw.get("workdir") or "", raw.get("description") or ""
    if not isinstance(workdir, str) or not isinstance(description, str) or "\0" in workdir:
        _skip(entry, "workdir and description must be text")
        return None
    return Host(name, target, access, workdir, " ".join(description.split()),
                None if agents is None else tuple(agents))


def _current_agent_ids() -> set:
    from agent.registry import DEFAULT_AGENT_ALIAS, get_agent_registry
    from common.runtime_identity import current_agent_id

    default_id = get_agent_registry().default_agent_id
    agent_id = current_agent_id() or default_id
    return {agent_id, DEFAULT_AGENT_ALIAS} if agent_id == default_id else {agent_id}


def visible_hosts() -> List[Host]:
    """The hosts the current Agent may use, in the order they are configured."""
    from config import conf

    tools = conf().get("tools")
    settings = tools.get("ssh") if isinstance(tools, dict) else None
    entries = settings.get("hosts") if isinstance(settings, dict) else None
    if not isinstance(entries, list):
        return []
    hosts = {}
    for entry in entries:
        host = _parse(entry)
        if host is None:
            continue
        if host.name in hosts:
            _skip(entry, "the name is already taken")
            continue
        hosts[host.name] = host
    if not any(host.agents is not None for host in hosts.values()):
        return list(hosts.values())
    ids = _current_agent_ids()
    return [h for h in hosts.values() if h.agents is None or ids.intersection(h.agents)]
