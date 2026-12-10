"""Asking the user before data leaves, once the conversation has read the outside world.

An instruction planted in a web page or an MCP reply only does harm when the
agent also holds something worth taking and has a way to send it out. A
personal agent always holds the first: the user's profile and memory are in
its prompt. So two facts decide: whether a result from a tool that reads
external content is in the context, and whether this call sends data out.
When both hold, the call waits for the user.

Sending out means an MCP tool whose name carries a writing verb
(``send_email``, ``create_issue``), or a shell command that talks to the
network (``curl``, ``ssh``, ``git push``) while the sandbox leaves the network
open.

Where the client can show a card (the web console), the call pauses until the
user allows or refuses it. Elsewhere it does not run, the model is told to
ask, and the same tool may run once in the next turn, after the user has
answered. An answer covers that one call, never later ones.

Shares the ``mark_external_content`` switch: with it off nothing here runs.
"""

from __future__ import annotations

import json
import secrets
import threading
from typing import Any, Dict, Iterable, List, Optional, Set

from agent.security import external_content

WAIT_SECONDS = 300
_POLL_SECONDS = 0.5
_SUMMARY_LIMIT = 600
_MAX_NESTING = 4

_NETWORK_COMMANDS = frozenset({
    "curl", "wget", "http", "https", "xh", "aria2c",
    "nc", "ncat", "netcat", "socat", "telnet",
    "ssh", "scp", "sftp", "rsync", "ftp", "lftp",
    "sendmail", "mail", "mailx", "mutt",
    # PowerShell
    "invoke-webrequest", "invoke-restmethod", "iwr", "irm", "send-mailmessage",
})
_GIT_SENDING = frozenset({"push", "send-email"})

ASK_MESSAGE = (
    "This call sends data out after the conversation read external content, so it needs "
    "the user's confirmation and did not run. Tell the user what you were about to send "
    "and where, and ask them to confirm. If they agree, make the same call again."
)
DECLINED_MESSAGE = "The user declined this call, so it did not run. Do not retry it unless the user asks."
UNANSWERED_MESSAGE = "The user did not confirm this call in time, so it did not run."


def enabled() -> bool:
    return external_content.enabled()


# ---------------------------------------------------------------------------
# What the context holds and what the call does
# ---------------------------------------------------------------------------

def read_external(messages: Optional[Iterable[dict]], tools: Optional[Dict[str, Any]]) -> bool:
    """Whether a result from an external-content tool is in ``messages``.

    Only answered calls count: a call made in the same batch as this one was
    written before its result could be read.
    """
    tools = tools or {}
    names: Dict[str, str] = {}
    for message in messages or []:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "tool_use":
                names[block.get("id")] = block.get("name")
            elif kind == "tool_result":
                name = names.get(block.get("tool_use_id"))
                if name and external_content.is_external(tools.get(name)):
                    return True
    return False


def sends_out(tool: Any, tool_name: str, arguments: Dict[str, Any],
              agent: Any = None, shell: Optional[str] = None) -> bool:
    if tool_name == "bash":
        command = str((arguments or {}).get("command") or "")
        return bool(command.strip()) and not _shell_offline(agent) and _shell_sends(command, shell)
    from agent.tools.mcp.mcp_tool import McpTool

    if isinstance(tool, McpTool):
        from agent.permission.policy import _MUTATING_NAME_RE

        return bool(_MUTATING_NAME_RE.search(getattr(tool, "_remote_name", "") or tool_name))
    return False


def _shell_offline(agent: Any) -> bool:
    """The sandbox already cuts this agent's shell off from the network."""
    from agent.security import sandbox
    from agent.security.settings import security_settings

    if security_settings().get("sandbox_network") is not False:
        return False
    return sandbox.wrap("true", agent) is not None


def _shell_sends(command: str, shell: Optional[str], depth: int = 0) -> bool:
    from agent.permission.policy import (
        _GIT_GLOBAL_VALUE_OPTIONS, _SHELL_COMMANDS, _command_name, _parse_segments,
    )

    segments = _parse_segments(command, shell) if depth <= _MAX_NESTING else None
    if segments is None:
        return True
    for tokens in segments:
        name, args = _command_name(tokens)
        if not name:
            continue
        if name in _NETWORK_COMMANDS:
            return True
        if name == "git":
            rest = list(args)
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in _GIT_GLOBAL_VALUE_OPTIONS else rest[1:]
            if rest and rest[0] in _GIT_SENDING:
                return True
        if name in _SHELL_COMMANDS:
            script = _inline_script(args)
            if script is not None and _shell_sends(script, shell, depth + 1):
                return True
    return False


def _inline_script(args: List[str]) -> Optional[str]:
    """The script of ``sh -c SCRIPT`` (also ``-lc``, ``-ec``), if any."""
    for index, arg in enumerate(args):
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
            return args[index + 1] if index + 1 < len(args) else ""
        if not arg.startswith("-"):
            return None
    return None


def summary(tool_name: str, arguments: Dict[str, Any]) -> str:
    """What the card shows: the command, or one line per argument of any other call."""
    if tool_name == "bash":
        text = str((arguments or {}).get("command") or "")
    else:
        lines = []
        for key, value in (arguments or {}).items():
            if not isinstance(value, str):
                try:
                    value = json.dumps(value, ensure_ascii=False)
                except (TypeError, ValueError):
                    value = str(value)
            lines.append(f"{key}: {value}")
        text = "\n".join(lines)
    return text if len(text) <= _SUMMARY_LIMIT else text[:_SUMMARY_LIMIT] + "…"


# ---------------------------------------------------------------------------
# Waiting for the user
# ---------------------------------------------------------------------------

class _Pending:
    __slots__ = ("event", "allowed")

    def __init__(self):
        self.event = threading.Event()
        self.allowed = False


_pending: Dict[str, _Pending] = {}
_lock = threading.Lock()


def open_request() -> str:
    """A fresh id for one card. It reaches only the client, never the model,
    so the agent cannot answer its own card."""
    confirm_id = secrets.token_hex(16)
    with _lock:
        _pending[confirm_id] = _Pending()
    return confirm_id


def decide(confirm_id: str, allow: bool) -> bool:
    """Settle a waiting card. False when it is unknown or already settled."""
    with _lock:
        pending = _pending.get(confirm_id or "")
        if pending is None or pending.event.is_set():
            return False
        pending.allowed = bool(allow)
        pending.event.set()
    return True


def wait(confirm_id: str, cancel_event: Optional[threading.Event] = None,
         timeout: float = WAIT_SECONDS) -> Optional[bool]:
    """True when allowed, False when refused, None when nobody answered in
    time or the run was stopped."""
    with _lock:
        pending = _pending.get(confirm_id)
    if pending is None:
        return None
    try:
        waited = 0.0
        while waited < timeout:
            if pending.event.wait(_POLL_SECONDS):
                return pending.allowed
            if cancel_event is not None and cancel_event.is_set():
                return None
            waited += _POLL_SECONDS
        return None
    finally:
        with _lock:
            _pending.pop(confirm_id, None)


# ---------------------------------------------------------------------------
# Channels without cards: ask in the reply, allow once in the next turn
# ---------------------------------------------------------------------------

def remember_refused(agent: Any, tool_name: str) -> None:
    if agent is None:
        return
    refused = getattr(agent, "_outbound_refused", None)
    if not isinstance(refused, set):
        refused = set()
        agent._outbound_refused = refused
    refused.add(tool_name)


def take_refused(agent: Any) -> Set[str]:
    """Tools refused in the previous turn, which this turn may run once.
    Taking them clears them, so the allowance lasts a single turn."""
    if agent is None:
        return set()
    refused = getattr(agent, "_outbound_refused", None)
    agent._outbound_refused = set()
    return set(refused) if isinstance(refused, set) else set()
