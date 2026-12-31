"""Variables in three layers: the instance's, an Agent's and a person's own.

A name set in several takes the most specific: **person > Agent > instance**.
The instance's live in its env file and the process environment. The other two
are in the members database (``agent.members``) and never enter ``os.environ``,
since turns of different Agents and people run at once: they are laid over it
for one command or one tool call.
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Optional

from common.log import logger

GLOBAL, AGENT, PERSONAL = "global", "agent", "personal"

# What a variable may be for: credentials and where they are used.
_ALLOWED_RE = re.compile(
    r"[A-Z][A-Z0-9_]*_(KEY|SECRET|TOKEN|PASSWORD|PASSWD|COOKIE|ID|USER|USERNAME|ACCOUNT|EMAIL"
    r"|API_BASE|API_URL|BASE_URL|URL|ENDPOINT|REGION|MODEL|PROVIDER|HOST|PORT|DATABASE|DB|DSN)"
)
# Tools that take where to load code from, or where to run it, this way.
_TOOL_PREFIXES = ("PIP_", "NPM_", "YARN_", "UV_", "CARGO_", "DOCKER_", "KUBE", "JAVA_", "MAVEN_", "GOPRIVATE")
_GROUP_RE = re.compile(
    r"^(.+?)_(HOST|PORT|USER|USERNAME|PASSWORD|PASSWD|DATABASE|DB|KEY|SECRET|ID|API_BASE|BASE_URL|URL|ENDPOINT)$")

_current: ContextVar[Dict[str, str]] = ContextVar("env_overrides", default={})


def name_blocked(name: str) -> bool:
    """Whether a variable of this name would change how programs run, in
    whichever layer."""
    from agent.permission import policy

    upper = str(name or "").strip().upper()
    if upper in policy._GIT_IDENTITY:
        return False
    if (upper in policy._PROCESS_ENV or upper.startswith(policy._PROCESS_ENV_PREFIXES + _TOOL_PREFIXES)
            or upper.endswith(policy._PROCESS_ENV_SUFFIXES) or not _ALLOWED_RE.fullmatch(upper)):
        return True
    from config import available_setting

    lower = upper.lower()
    return lower in available_setting and not policy._CREDENTIAL_SETTING_RE.search(lower)


def agent_id_of(agent) -> str:
    """The Agent whose variables apply to what ``agent`` runs."""
    from common.runtime_identity import current_agent_id

    found = str(getattr(agent, "_current_agent_id", "") or current_agent_id() or "")
    if found:
        return found
    try:
        from agent.registry import get_agent_registry

        return get_agent_registry().default_agent_id
    except Exception:
        return ""


def overrides(agent) -> Dict[str, str]:
    """What a turn of ``agent`` gets on top of the instance's variables."""
    from agent import members

    try:
        found = members.agent_env_of(agent_id_of(agent))
        person = members.turn_member(agent)
        if person is not None:
            found.update(members.env_of(person.id))
        return found
    except Exception as e:
        logger.warning(f"[Env] Agent and personal variables unavailable: {e}")
        return {}


@contextmanager
def scoped(agent):
    """For built-in tools, which read variables with ``override``."""
    token = _current.set(overrides(agent))
    try:
        yield
    finally:
        _current.reset(token)


def override(name: str) -> str:
    """The Agent's or person's value for this tool call, else ""."""
    return (_current.get().get(name) or "").strip()


def override_base(key_name: str, base_name: str) -> str:
    """An address set next to the key it goes with. Alone it is ignored: the
    instance's key would be sent wherever it points."""
    return override(base_name) if override(key_name) else ""


def group_warnings(layers: Dict[str, Dict[str, str]]) -> list:
    """Variables that go together but come from different layers, such as a
    database host of one's own with the shared password."""
    source = {}
    for layer in (GLOBAL, AGENT, PERSONAL):
        source.update({name: layer for name in layers.get(layer) or {}})
    groups: Dict[str, Dict[str, str]] = {}
    for name, layer in source.items():
        match = _GROUP_RE.match(name)
        if match:
            groups.setdefault(match.group(1), {})[name] = layer
    return [
        {"group": prefix, "names": [{"name": n, "layer": l} for n, l in sorted(found.items())]}
        for prefix, found in sorted(groups.items()) if len(set(found.values())) > 1
    ]


# --- the instance's file, edited outside the program -------------------------

_seen: Optional[tuple] = None


def env_file_path() -> str:
    from agent.tools.utils.credentials import _credential_file

    return _credential_file()


def sync_env_file() -> None:
    """Take up what was changed in the instance's env file since it was last
    read. The first call only notes what is there: startup has loaded it."""
    global _seen
    from dotenv import dotenv_values

    path = env_file_path()
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        mtime = 0
    if _seen is not None and _seen[:2] == (path, mtime):
        return
    values = {k: v for k, v in dotenv_values(path).items() if v is not None} if mtime else {}
    before = _seen[2] if _seen is not None and _seen[0] == path else None
    _seen = (path, mtime, values)
    if before is None:
        return
    for name, value in values.items():
        if before.get(name) != value and not name_blocked(name):
            os.environ[name] = value
    for name, value in before.items():
        if name not in values and not name_blocked(name) and os.environ.get(name) == value:
            os.environ.pop(name, None)
