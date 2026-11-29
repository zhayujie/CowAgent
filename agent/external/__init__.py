"""Agents that run as separate programs, joined to the team as teammates.

Any program that speaks the Agent Client Protocol (ACP) over stdio can be
listed under ``external_agents`` in the config: coding agents such as
Claude Code or Codex through their ACP adapters, Gemini CLI, OpenCode, or a
command of your own. Each entry becomes a teammate that can be delegated to
or addressed with @ in a team conversation.

The program is started on this machine, signs in with its own account, and
asks before it edits files or runs commands; those requests are answered by
the session's permission mode, and the process runs under the OS sandbox
when that is on. Nothing starts until a conversation first turns to it.
"""

from __future__ import annotations

from common.log import logger

TRANSPORT_NAME = "external_agents"

_transport = None


def install() -> bool:
    """Make configured external agents reachable; True when any are listed.

    Safe to call again: the transport reads the config on every turn, so it
    is installed once and later edits apply without reinstalling.
    """
    global _transport
    from agent.external.spec import load_specs

    specs = load_specs()
    if not specs and _transport is None:
        return False
    if _transport is None:
        from agent.external.transport import ExternalAgentTransport
        from agent.multiagent import add_transport

        _transport = ExternalAgentTransport()
        add_transport(TRANSPORT_NAME, _transport)
    _warn_shadowed(specs)
    logger.info(f"[ExternalAgent] configured: {', '.join(specs) or 'none'}")
    return bool(specs)


def peers() -> list:
    """Profiles of the configured external agents, for pickers."""
    if _transport is None:
        return []
    return list(_transport.peers().values())


def _warn_shadowed(specs) -> None:
    try:
        from agent.registry import get_agent_registry

        registry = get_agent_registry()
    except Exception:
        return
    for agent_id in specs:
        try:
            registry.get_addressed(agent_id, require_enabled=False)
        except Exception:
            continue
        logger.warning(f"[ExternalAgent] '{agent_id}' is also a local agent id; the local agent wins")
