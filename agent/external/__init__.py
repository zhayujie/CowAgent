"""Agents whose turns run on an external engine.

An Agent in the team roster may carry an ``engine``: a program that speaks
the Agent Client Protocol (ACP) over stdio, such as Claude Code or Codex
through their ACP adapters, Gemini CLI, OpenCode, or a command of your own.
Such an Agent is listed, addressed and talked to like any other, but its
turns are answered by that program instead of CowAgent's own runtime.

The program is started on this machine, signs in with its own account, and
asks before it edits files or runs commands; those requests are answered by
the session's permission mode, and the process runs under the OS sandbox
when that is on. Nothing starts until a conversation first turns to it.
"""

from __future__ import annotations

import threading
from typing import Optional

from common.log import logger

TRANSPORT_NAME = "external_agents"

_transport = None
_lock = threading.Lock()


def ensure_installed():
    """The transport that runs external-engine Agents, installed on first use."""
    global _transport
    with _lock:
        if _transport is None:
            from agent.external.transport import ExternalAgentTransport
            from agent.multiagent import add_transport

            _transport = ExternalAgentTransport()
            add_transport(TRANSPORT_NAME, _transport)
        return _transport


def install() -> bool:
    """Make the roster's external-engine Agents reachable; True when there are any.

    Nothing is installed for a roster without them, so a deployment that
    never uses an external engine routes exactly as before. Creating one
    later installs the transport on its first turn.
    """
    from agent.external.spec import registry_specs

    specs = registry_specs()
    if not specs:
        return False
    ensure_installed()
    logger.info(f"[ExternalAgent] agents on an external engine: {', '.join(specs)}")
    return True


def peer_for(profile):
    """The peer that runs ``profile``'s turns, or None for a built-in Agent."""
    if profile is None or not getattr(profile, "is_external", False):
        return None
    from agent.multiagent import PeerAgent

    ensure_installed()
    return PeerAgent(id=profile.id, name=profile.name or profile.id,
                     description=profile.description or "")


def external_profile(agent_id: Optional[str]):
    """The roster profile for ``agent_id`` when it runs on an external engine."""
    if not agent_id:
        return None
    try:
        from agent.registry import get_agent_registry

        profile = get_agent_registry().get_addressed(agent_id, require_enabled=False)
    except Exception:
        return None
    return profile if profile.is_external else None


def session_mode(session_id: str, owner_id: str) -> str:
    """The permission mode a conversation runs under, for a turn it hands over."""
    try:
        from agent.permission import global_mode, normalize_mode
        from agent.workspace import session_prefs

        mode = session_prefs.get_prefs(session_id, owner_id or None).get("permission")
        return normalize_mode(mode, global_mode()) if mode else global_mode()
    except Exception as e:
        logger.debug(f"[ExternalAgent] session mode unavailable: {e}")
        return ""


def end_session(agent_id: str, session_id: str) -> None:
    """Stop ``agent_id``'s engine session for one conversation, e.g. on /clear."""
    with _lock:
        transport = _transport
    if transport is not None and agent_id:
        transport.pool.discard(agent_id, session_id)


def flush_daily() -> None:
    """The nightly memory pass for every Agent on an external engine."""
    from agent.external import assets
    from agent.external.spec import registry_specs

    specs = registry_specs()
    if not specs:
        return
    with _lock:
        transport = _transport
    sessions = transport.pool.sessions() if transport is not None else []
    assets.daily(sessions, [assets.memory_root(spec) for spec in specs.values()])


def reset(agent_id: str) -> None:
    """Stop every running session of ``agent_id``, e.g. after its engine changed."""
    with _lock:
        transport = _transport
    if transport is not None:
        transport.pool.discard_agent(agent_id)
