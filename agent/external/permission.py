"""Answering an external agent's permission requests with the permission modes.

The agent asks before it edits a file or runs a command; the request names
what kind of action it is and, usually, the paths or command line. Those go
through the same checks CowAgent's own tools go through, so a session in
workspace-write lets the agent work inside its directory and nowhere else.

Reading is never gated, as for CowAgent's own tools. Anything the checks
cannot judge (no paths given, a mode switch, an unknown kind) is refused
unless the session is in full-access mode. A grant is only ever for this
one call: "always allow" options are never chosen, so every later call is
asked about again.
"""

from __future__ import annotations

import os
import shlex
import sys
from dataclasses import dataclass
from typing import Iterable, List, Optional

from agent.permission import FULL_ACCESS, check_tool_call, check_write_path, normalize_mode

_READ_KINDS = frozenset({"read", "search", "think", "fetch"})
_WRITE_KINDS = frozenset({"edit", "delete", "move"})
_PATH_KEYS = ("file_path", "path", "notebook_path", "new_path", "old_path",
              "destination", "target", "source", "abs_path")
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "fish"})


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    reason: str = ""


def _paths(tool_call: dict) -> List[str]:
    found: List[str] = []
    for loc in tool_call.get("locations") or []:
        if isinstance(loc, dict) and loc.get("path"):
            found.append(str(loc["path"]))
    raw = tool_call.get("rawInput")
    if isinstance(raw, dict):
        for key in _PATH_KEYS:
            value = raw.get(key)
            if isinstance(value, str) and value.strip():
                found.append(value)
        changes = raw.get("changes")
        if isinstance(changes, dict):
            found += [str(p) for p in changes.keys()]
        elif isinstance(changes, list):
            found += [str(c.get("path")) for c in changes if isinstance(c, dict) and c.get("path")]
    seen, out = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _command(tool_call: dict) -> Optional[str]:
    raw = tool_call.get("rawInput")
    if not isinstance(raw, dict):
        return None
    command = raw.get("command", raw.get("cmd"))
    if isinstance(command, str):
        return command.strip() or None
    if isinstance(command, list) and command:
        argv = [str(a) for a in command]
        # ["bash", "-lc", "<script>"]: judge the script, not the wrapper.
        if len(argv) == 3 and os.path.basename(argv[0]) in _SHELLS and argv[1] in ("-c", "-lc", "-ic"):
            return argv[2]
        return shlex.join(argv)
    return None


def _command_cwd(raw: dict, session_cwd: str) -> str:
    raw_cwd = raw.get("cwd")
    if not isinstance(raw_cwd, str) or not raw_cwd.strip():
        return session_cwd or ""
    expanded = os.path.expanduser(raw_cwd.strip())
    if os.path.isabs(expanded):
        return expanded
    return os.path.join(session_cwd or os.getcwd(), expanded)


def _tool_names(tool_call: dict) -> List[str]:
    names = [tool_call.get("name"), tool_call.get("title")]
    meta = tool_call.get("_meta")
    if isinstance(meta, dict):
        names += [v.get("toolName") for v in meta.values() if isinstance(v, dict)]
    return [str(n) for n in names if n]


def decide(
    mode: str,
    tool_call: dict,
    cwd: str,
    protected_paths: Iterable[str] = (),
    read_only_tools: Iterable[str] = (),
    extra_roots: Iterable[str] = (),
) -> Verdict:
    """``read_only_tools`` are tool names (as the agent reports them) that only
    read, such as the memory tools CowAgent serves it; they pass like reads.
    ``extra_roots`` are writable besides ``cwd`` in workspace-write mode."""
    mode = normalize_mode(mode)
    if mode == FULL_ACCESS:
        return Verdict(True)
    tool_call = tool_call if isinstance(tool_call, dict) else {}
    kind = str(tool_call.get("kind") or "other")
    protected = list(protected_paths)
    roots = ([cwd] if cwd else []) + [r for r in extra_roots if r]

    if kind in _READ_KINDS:
        return Verdict(True)

    own = set(read_only_tools)
    if own and kind not in _WRITE_KINDS and kind != "execute" and own & set(_tool_names(tool_call)):
        return Verdict(True)

    if kind in _WRITE_KINDS:
        paths = _paths(tool_call)
        if not paths:
            return Verdict(False, f"'{kind}' without a file path cannot be checked in mode '{mode}'")
        for path in paths:
            full = path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path)
            decision = check_write_path(mode, full, cwd=cwd, write_roots=roots, protected_paths=protected)
            if not decision.allowed:
                return Verdict(False, decision.reason)
        return Verdict(True)

    if kind == "execute":
        command = _command(tool_call)
        if not command:
            return Verdict(False, f"a command that cannot be read is not run in mode '{mode}'")
        raw = tool_call.get("rawInput") if isinstance(tool_call.get("rawInput"), dict) else {}
        run_cwd = _command_cwd(raw, cwd)
        decision = check_tool_call(
            mode, "bash", {"command": command},
            cwd=run_cwd or None, write_roots=roots, protected_paths=protected,
            shell="pwsh" if sys.platform == "win32" else None,
            include_cwd_in_roots=False,
        )
        return Verdict(decision.allowed, "" if decision.allowed else decision.reason)

    return Verdict(False, f"'{kind}' actions need full-access mode")


def pick_option(options, allowed: bool) -> Optional[str]:
    """The option id that answers the request, or None to cancel it."""
    by_kind = {}
    for opt in options or []:
        if isinstance(opt, dict) and opt.get("optionId") is not None:
            by_kind.setdefault(str(opt.get("kind") or ""), opt["optionId"])
    order = ("allow_once",) if allowed else ("reject_once", "reject_always")
    for kind in order:
        if kind in by_kind:
            return by_kind[kind]
    return None
