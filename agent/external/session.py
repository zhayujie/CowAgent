"""One running external agent and the conversation it holds.

A session is one child process with one ACP session in it, kept for as long
as the team conversation it serves stays active, so the agent remembers
earlier turns the way any teammate does. Each prompt's progress is relayed
as the events a teammate's turn produces anyway: prose, reasoning and tool
steps for a delegated turn, stream chunks for a turn the user addressed to it.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from common.log import logger

from agent.external import permission, resume
from agent.external.acp import AUTH_REQUIRED, PROTOCOL_VERSION, AcpConnection, AcpError, text_of
from agent.external.spec import ExternalAgentSpec, find_program, get_preset, outdated

STARTUP_TIMEOUT = 180.0
CANCEL_GRACE = 10.0
_POLL = 0.25
_RESULT_LIMIT = 2000
_EXCHANGE_LIMIT = 40


def _client_version() -> str:
    # Gemini CLI refuses an initialize whose clientInfo has no version.
    try:
        from cli import __version__
        return str(__version__ or "0")
    except Exception:
        return "0"


class Stopped(Exception):
    """The prompt was cut short: ``reason`` is "cancelled" or "timeout"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Turn:
    """What one prompt produced, relayed to ``on_event`` as it arrives."""

    def __init__(self, speak: bool, on_event: Optional[Callable[[dict], None]] = None):
        self.speak = speak
        self.on_event = on_event
        self._text: List[str] = []
        self._tools: Dict[str, dict] = {}
        # Text and tool steps in the order shown: ("text", str) | ("tool", id).
        self._log: List[Tuple[str, str]] = []
        self._segment = 0
        self.denied: List[str] = []
        self._lock = threading.Lock()

    def _emit(self, event_type: str, data: dict) -> None:
        if self.on_event is None:
            return
        try:
            self.on_event({"type": event_type, "data": data})
        except Exception as e:
            logger.debug(f"[ExternalAgent] event relay failed: {e}")

    def _chunk(self, chunk: dict) -> None:
        self._emit("chunk", chunk)

    # ---- ACP session/update ---------------------------------------------

    def update(self, update: dict) -> None:
        kind = update.get("sessionUpdate")
        with self._lock:
            if kind == "agent_message_chunk":
                self._message(text_of(update.get("content")))
            elif kind == "agent_thought_chunk":
                self._thought(text_of(update.get("content")))
            elif kind in ("tool_call", "tool_call_update"):
                self._tool(update)

    def _message(self, text: str) -> None:
        if not text:
            return
        self._text.append(text)
        if self._log and self._log[-1][0] == "text":
            self._log[-1] = ("text", self._log[-1][1] + text)
        else:
            self._log.append(("text", text))
        if self.speak:
            self._chunk({"chunk_type": "content", "delta": text, "segment_id": self._segment})
        else:
            self._emit("message_update", {"delta": text})

    def _thought(self, text: str) -> None:
        if not text:
            return
        if self.speak:
            self._chunk({"chunk_type": "reasoning", "delta": text, "segment_id": self._segment})
        else:
            self._emit("reasoning_update", {"delta": text})

    def _tool(self, update: dict) -> None:
        tool_id = str(update.get("toolCallId") or "")
        if not tool_id:
            return
        entry = self._tools.get(tool_id)
        if entry is None:
            entry = {
                "kind": update.get("kind"),
                "title": update.get("title"),
                "raw_input": update.get("rawInput"),
                "started": time.monotonic(),
                "content": update.get("content") or [],
                "raw_output": update.get("rawOutput"),
                "shown": False,
                "done": False,
            }
            self._tools[tool_id] = entry
        else:
            for key, field in (("kind", "kind"), ("title", "title"), ("raw_input", "rawInput")):
                if update.get(field):
                    entry[key] = update[field]
            if update.get("content") is not None:
                entry["content"] = update.get("content") or []
            if update.get("rawOutput") is not None:
                entry["raw_output"] = update.get("rawOutput")
        status = update.get("status")
        # The first report often comes before the input is written (a command
        # titled just "Terminal"); the step is shown once it says what it does.
        if not entry["shown"] and (entry["raw_input"] or status in ("in_progress", "completed", "failed")):
            self._tool_start(tool_id, entry)
        if status in ("completed", "failed") and not entry["done"]:
            self._tool_end(tool_id, entry, "success" if status == "completed" else "error")

    def _tool_start(self, tool_id: str, entry: dict) -> None:
        entry["shown"] = True
        self._log.append(("tool", tool_id))
        step = {"kind": entry["kind"], "title": entry["title"], "rawInput": entry["raw_input"]}
        entry["name"] = _step_name(step)
        entry["arguments"] = _tool_arguments(step)
        if self.speak:
            self._chunk({"chunk_type": "tool_start", "tool": entry["name"],
                         "arguments": entry["arguments"], "tool_id": tool_id})
        else:
            self._emit("tool_execution_start", {"tool_call_id": tool_id, "tool_name": entry["name"],
                                                "arguments": entry["arguments"]})

    def _tool_end(self, tool_id: str, entry: dict, status: str) -> None:
        if not entry["shown"]:
            self._tool_start(tool_id, entry)
        entry["done"] = True
        entry["status"] = status
        elapsed = time.monotonic() - entry["started"]
        result = _tool_result(entry)
        if self.speak:
            self._chunk({"chunk_type": "tool_end", "tool_id": tool_id, "tool": entry["name"],
                         "status": status, "result": result, "elapsed": f"{elapsed:.2f}s"})
            self._segment += 1
        else:
            self._emit("tool_execution_end", {"tool_call_id": tool_id, "tool_name": entry["name"],
                                              "status": status, "result": result,
                                              "execution_time": elapsed})

    # ---- end of turn ----------------------------------------------------

    def refused(self, tool_call: dict, reason: str) -> None:
        title = str((tool_call or {}).get("title") or (tool_call or {}).get("kind") or "action")
        with self._lock:
            self.denied.append(f"{title}: {reason.splitlines()[0] if reason else 'refused'}")

    def finish(self, failed: bool = False) -> None:
        """Settle every tool step still open, so no card is left spinning."""
        with self._lock:
            for tool_id, entry in self._tools.items():
                if not entry["done"]:
                    self._tool_end(tool_id, entry, "error" if failed else "success")

    def content(self) -> str:
        with self._lock:
            return "".join(self._text).strip()

    def messages(self, reply: str) -> List[dict]:
        """The turn as transcript messages, the way a local run records one:
        each stretch of tool steps as an assistant ``tool_use`` message and a
        user ``tool_result`` message, then ``reply``'s closing text. Empty when
        no tool ran, as a plain reply needs no more than its text."""
        with self._lock:
            if not any(kind == "tool" for kind, _ in self._log):
                return []
            out: List[dict] = []
            blocks: List[dict] = []
            results: List[dict] = []
            trailing = ""
            for kind, value in self._log:
                if kind == "text":
                    if results:
                        out += [{"role": "assistant", "content": blocks},
                                {"role": "user", "content": results}]
                        blocks, results = [], []
                    trailing = value
                    continue
                if trailing.strip():
                    blocks.append({"type": "text", "text": trailing.strip()})
                trailing = ""
                entry = self._tools[value]
                blocks.append({"type": "tool_use", "id": value, "name": entry["name"],
                               "input": entry["arguments"]})
                results.append({"type": "tool_result", "tool_use_id": value,
                                "content": _tool_result(entry),
                                "is_error": entry.get("status") == "error"})
            if results:
                out += [{"role": "assistant", "content": blocks},
                        {"role": "user", "content": results}]
            # What the reply adds past the streamed text (e.g. refused steps).
            streamed = "".join(self._text).strip()
            extra = reply[len(streamed):] if reply.startswith(streamed) else ""
            closing = (trailing.strip() + extra).strip() or ("" if streamed else reply)
        if closing:
            out.append({"role": "assistant", "content": [{"type": "text", "text": closing}]})
        return out


_KIND_NAMES = {"execute": "bash", "fetch": "web_fetch"}
_NAME_CHARS = 60


def _step_name(update: dict) -> str:
    """What a tool step is called in the chat, like a local tool: by what it
    does, with its input (the command, the file) left to the step's details.
    A step of no particular kind goes by the agent's own name for the tool."""
    kind = str(update.get("kind") or "").strip()
    if kind and kind != "other":
        return _KIND_NAMES.get(kind, kind)
    title = str(update.get("title") or "").replace("`", "").strip()
    if title and len(title) <= _NAME_CHARS and " " not in title:
        return title
    return "tool"


def _tool_arguments(update: dict) -> dict:
    args: dict = {}
    if update.get("title"):
        args["title"] = str(update["title"])
    raw = update.get("rawInput")
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key not in args:
                args[key] = value
    return args


def _tool_result(entry: dict) -> str:
    parts: List[str] = []
    for block in entry.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "diff":
            parts.append(f"edited {block.get('path') or 'a file'}")
        elif block.get("type") == "terminal":
            parts.append("ran in a terminal")
        else:
            text = text_of(block)
            if text:
                parts.append(text)
    if not parts and entry.get("raw_output") is not None:
        raw = entry["raw_output"]
        parts.append(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str))
    result = "\n".join(parts)
    return result[:_RESULT_LIMIT] + ("…" if len(result) > _RESULT_LIMIT else "")


def context_key(context: str) -> str:
    return hashlib.sha256((context or "").encode("utf-8")).hexdigest()[:16]


def _session_model(created: dict) -> str:
    """The model a new or resumed session reports, if it says."""
    models = created.get("models")
    if isinstance(models, dict) and models.get("currentModelId"):
        return str(models["currentModelId"])
    for option in created.get("configOptions") or []:
        if isinstance(option, dict) and option.get("category") == "model" and option.get("currentValue"):
            return str(option["currentValue"])
    return ""


class _Boundary:
    """What the OS sandbox reads off an Agent, for the external process.

    The process must always be able to write its own state (session files,
    caches), so read-only is enforced as "writable only there".
    """

    def __init__(self, mode: str, cwd: str, state_dirs: List[str], protected: List[str],
                 work_dirs: Optional[List[str]] = None):
        from agent.permission import READ_ONLY, WORKSPACE_WRITE

        self._mode = WORKSPACE_WRITE if mode == READ_ONLY else mode
        self._roots = list(state_dirs) if mode == READ_ONLY else [cwd, *(work_dirs or []), *state_dirs]
        self._protected = protected

    def effective_permission_mode(self) -> str:
        return self._mode

    def write_roots(self) -> list:
        return self._roots

    def protected_paths(self) -> list:
        return self._protected


class ExternalSession:
    """``root`` is the conversation it serves. ``context`` opens the session:
    as its system prompt where the agent takes one, else ahead of the first
    prompt. ``tools`` (a :class:`~agent.external.tools.ToolBridge`) serves it
    CowAgent's memory tools where the agent reaches MCP servers over HTTP."""

    def __init__(self, spec: ExternalAgentSpec, mode: str, cwd: str,
                 env: Dict[str, str], protected: List[str], root: str = "",
                 context: str = "", tools=None, memory_root: str = "",
                 write_roots: Optional[List[str]] = None):
        self.spec = spec
        self.mode = mode
        self.cwd = cwd
        # Writable besides cwd unless read-only, e.g. the Agent's websites/
        # dir while it works in a project directory.
        self.write_roots = [p for p in (write_roots or []) if p]
        self.root = root or ""
        self._env = env
        self._protected = protected
        self._context = context
        self.context_key = context_key(context)
        self._context_pending = False
        # Whose memory the tools read; no tools without one.
        self._tools = tools if memory_root else None
        self._memory_root = memory_root
        self._grant = None
        self._conn: Optional[AcpConnection] = None
        self._session_id: Optional[str] = None
        self._start_lock = threading.Lock()
        self._busy = threading.Lock()
        self._turn: Optional[Turn] = None
        self._exchanges: List[dict] = []
        self._exchanges_lock = threading.Lock()
        self.prompts = 0
        self.resumed = False
        self.last_used = time.monotonic()
        self.agent_info: Dict[str, str] = {}

    @property
    def alive(self) -> bool:
        return self._conn is not None and self._conn.alive and self._session_id is not None

    @property
    def busy(self) -> bool:
        return self._busy.locked()

    def matches(self, spec: ExternalAgentSpec, mode: str, cwd: str, context: Optional[str] = None) -> bool:
        """Whether it can take a turn as configured now; a changed ``context``
        (persona, memory, skills) needs a session that opens on it."""
        return (self.spec == spec and self.mode == mode and self.cwd == cwd
                and (context is None or context_key(context) == self.context_key))

    # ---- start ----------------------------------------------------------

    def _argv(self) -> List[str]:
        argv = list(self.spec.command)
        exe = find_program(argv[0], get_preset(self.spec.preset))
        if exe is None:
            hint = " Install it from the Agent's engine settings." if self.spec.preset else ""
            raise AcpError(f"'{argv[0]}' was not found on PATH.{hint}")
        argv[0] = exe
        try:
            from agent.security import sandbox

            state_dirs = [os.path.expanduser(p) for p in self.spec.writable]
            boundary = _Boundary(self.mode, self.cwd, state_dirs, self._protected, self.write_roots)
            wrapped = sandbox.wrap(argv, boundary, cwd=self.cwd, network=True)
        except Exception as e:
            logger.debug(f"[ExternalAgent] sandbox unavailable: {e}")
            wrapped = None
        return wrapped or argv

    def ensure_started(self) -> None:
        with self._start_lock:
            if self.alive:
                return
            self.close()
            conn = AcpConnection(
                self._argv(), cwd=self.cwd, env=self._env,
                on_notification=self._on_notification, on_request=self._on_request,
                label=f"ext-{self.spec.id}",
            )
            conn.start()
            self._conn = conn
            try:
                init = conn.request("initialize", {
                    "protocolVersion": PROTOCOL_VERSION,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "cowagent", "title": "CowAgent", "version": _client_version()},
                }, timeout=STARTUP_TIMEOUT) or {}
                version = init.get("protocolVersion")
                if version != PROTOCOL_VERSION:
                    raise AcpError(f"unsupported protocol version {version!r}")
                info = init.get("agentInfo")
                self.agent_info = dict(info) if isinstance(info, dict) else {}
                too_old = outdated(get_preset(self.spec.preset), self.agent_info.get("version"))
                if too_old:
                    raise AcpError(too_old)
                caps = init.get("agentCapabilities")
                caps = caps if isinstance(caps, dict) else {}
                params = self._session_params(caps)
                resumed = self._resume(conn, caps, params)
                if resumed is not None:
                    session_id, created = resumed
                    self._context_pending = False
                else:
                    try:
                        created = conn.request("session/new", params, timeout=STARTUP_TIMEOUT) or {}
                    except AcpError as e:
                        raise self._explain(e)
                    session_id = created.get("sessionId")
                    if not session_id:
                        raise AcpError("agent returned no session id")
                    resume.remember(self.spec.id, self.root, self._command_key(), self.cwd, str(session_id),
                                    context=self.context_key)
                self._session_id = str(session_id)
                self.resumed = resumed is not None
                self._apply_mode(conn, created.get("modes"))
            except Exception:
                self.close()
                raise
            model = _session_model(created)
            info = self.agent_info
            program = " ".join(filter(None, [info.get("title") or info.get("name"), info.get("version")]))
            logger.info(f"[ExternalAgent] {self.spec.id} {'resumed' if self.resumed else 'started'} "
                        f"on {self.spec.preset or os.path.basename(self.spec.command[0])}"
                        f"{f' [{program}]' if program else ''} "
                        f"(mode={self.mode}, model={model or 'unknown'}, "
                        f"tools={'shared' if self._grant else 'none'}, cwd={self.cwd})")

    def _command_key(self) -> str:
        return " ".join(self.spec.command)

    def _session_params(self, caps: dict) -> dict:
        params: dict = {"cwd": self.cwd, "mcpServers": []}
        mcp = caps.get("mcpCapabilities")
        if self._tools is not None and isinstance(mcp, dict) and mcp.get("http"):
            if self._grant is None:
                self._grant = self._tools.grant(self._memory_root)
            if self._grant:
                params["mcpServers"] = [self._grant[0]]
        self._context_pending = False
        if self._context:
            session_caps = caps.get("sessionCapabilities")
            if isinstance(session_caps, dict) and "systemPrompt" in session_caps:
                params["systemPrompt"] = {"mode": "append",
                                          "content": [{"type": "text", "text": self._context}]}
            else:
                self._context_pending = True
        return params

    def _resume(self, conn: AcpConnection, caps: dict, params: dict):
        """The earlier session for this conversation, picked up again, or None.

        ``session/resume`` restores it without replaying the transcript;
        ``session/load`` replays it, and those updates are dropped because no
        session id is set until it returns.
        """
        saved = resume.recall(self.spec.id, self.root, self._command_key(), self.cwd, context=self.context_key)
        if not saved:
            return None
        session_caps = caps.get("sessionCapabilities")
        if isinstance(session_caps, dict) and "resume" in session_caps:
            method = "session/resume"
        elif caps.get("loadSession"):
            method = "session/load"
        else:
            return None
        try:
            result = conn.request(method, {**params, "sessionId": saved}, timeout=STARTUP_TIMEOUT) or {}
        except AcpError as e:
            if e.code == AUTH_REQUIRED:
                raise self._explain(e)
            logger.info(f"[ExternalAgent] {self.spec.id} could not resume its session, starting a new one: {e}")
            resume.forget(self.spec.id, self.root)
            return None
        return saved, result

    def _apply_mode(self, conn: AcpConnection, modes) -> None:
        """Put the agent in a session mode that asks before acting.

        A preset that names such modes refuses to start without one outside
        full-access: in a self-approving mode the permission mode would
        never be consulted.
        """
        from agent.permission import FULL_ACCESS

        wanted = self.spec.preferred_modes(self.mode)
        if not wanted:
            return
        modes = modes if isinstance(modes, dict) else {}
        current = str(modes.get("currentModeId") or "")
        available = [str(m.get("id")) for m in modes.get("availableModes") or [] if isinstance(m, dict)]
        target = next((m for m in wanted if m in available), None)
        if target is None:
            if self.mode == FULL_ACCESS or self.spec.mode:
                logger.warning(f"[ExternalAgent] {self.spec.id}: none of the modes {wanted} offered "
                               f"(has {available}); staying in '{current}'")
                return
            raise AcpError(f"{self.spec.name} offers no session mode that asks for permission "
                           f"(wanted one of {wanted}, has {available})")
        if target == current:
            return
        try:
            conn.request("session/set_mode", {"sessionId": self._session_id, "modeId": target},
                         timeout=STARTUP_TIMEOUT)
        except AcpError as e:
            if self.mode == FULL_ACCESS:
                logger.warning(f"[ExternalAgent] {self.spec.id}: could not switch to '{target}': {e}")
                return
            raise AcpError(f"{self.spec.name} could not switch to mode '{target}': {e}")
        logger.info(f"[ExternalAgent] {self.spec.id} mode: {current or '?'} -> {target}")

    # ---- prompt ---------------------------------------------------------

    def run(self, text: str, turn: Turn, timeout: float, cancel=None) -> str:
        """Send one prompt and wait for its stop reason."""
        if not self._busy.acquire(timeout=5):
            raise AcpError(f"{self.spec.name} is still working on another request")
        try:
            self.ensure_started()
            # A stop may have arrived during startup or while waiting for the previous turn.
            if cancel is not None and cancel.is_set():
                raise Stopped("cancelled")
            self._turn = turn
            self.prompts += 1
            if self._context_pending:
                text = f"{self._context}\n\n---\n\n{text}"
                self._context_pending = False
            pending = self._conn.begin("session/prompt", {
                "sessionId": self._session_id,
                "prompt": [{"type": "text", "text": text}],
            })
            deadline = time.monotonic() + max(timeout, 1.0)
            stopped = None
            while not pending.wait(_POLL):
                if cancel is not None and cancel.is_set():
                    stopped = "cancelled"
                elif time.monotonic() > deadline:
                    stopped = "timeout"
                if stopped:
                    break
            if stopped:
                self._cancel(pending)
                raise Stopped(stopped)
            try:
                result = pending.value() or {}
            except AcpError as e:
                raise self._explain(e)
            return str(result.get("stopReason") or "end_turn")
        finally:
            self._turn = None
            self.last_used = time.monotonic()
            self._busy.release()

    def _explain(self, error: AcpError) -> AcpError:
        if error.code == AUTH_REQUIRED or "authentication required" in str(error).lower():
            preset = get_preset(self.spec.preset)
            if preset.get("login") and not preset.get("env_keys"):
                return AcpError(f"{self.spec.name} is not signed in; run `{preset['login']}` in a terminal",
                                code=error.code)
            return AcpError(f"{self.spec.name} is not signed in; sign in with its own CLI "
                            f"or set its API key in the Agent's engine settings", code=error.code)
        return error

    def _cancel(self, pending) -> None:
        try:
            self._conn.notify("session/cancel", {"sessionId": self._session_id})
        except AcpError:
            pass
        if not pending.wait(CANCEL_GRACE):
            logger.warning(f"[ExternalAgent] {self.spec.id} ignored cancel; stopping it")
            self.close()

    # ---- incoming -------------------------------------------------------

    def _on_notification(self, method: str, params: dict) -> None:
        if method != "session/update" or params.get("sessionId") != self._session_id:
            return
        turn = self._turn
        update = params.get("update")
        if turn is not None and isinstance(update, dict):
            turn.update(update)

    def _read_only_tools(self) -> List[str]:
        if not self._grant:
            return []
        from agent.external.tools import reported_names

        return reported_names()

    def _on_request(self, method: str, params: dict):
        if method != "session/request_permission":
            raise AcpError(f"method not supported: {method}", code=-32601)
        tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        verdict = permission.decide(self.mode, tool_call, self.cwd, self._protected,
                                    read_only_tools=self._read_only_tools(),
                                    extra_roots=self.write_roots)
        option = permission.pick_option(params.get("options"), verdict.allowed)
        title = tool_call.get("title") or tool_call.get("kind") or "action"
        if verdict.allowed and option is not None:
            logger.info(f"[ExternalAgent] {self.spec.id} allowed: {title}")
        else:
            logger.info(f"[ExternalAgent] {self.spec.id} refused: {title} ({verdict.reason})")
            turn = self._turn
            if turn is not None:
                turn.refused(tool_call, verdict.reason or "no matching option")
        if option is None:
            return {"outcome": {"outcome": "cancelled"}}
        return {"outcome": {"outcome": "selected", "optionId": option}}

    # ---- what it leaves behind ------------------------------------------

    def record(self, task: str, reply: str) -> None:
        """Keep a finished turn for the memory write-back."""
        with self._exchanges_lock:
            self._exchanges += [{"role": "user", "content": task}, {"role": "assistant", "content": reply}]
            del self._exchanges[:-_EXCHANGE_LIMIT]

    def exchanges(self) -> List[dict]:
        with self._exchanges_lock:
            return list(self._exchanges)

    def close(self) -> None:
        conn, self._conn, self._session_id = self._conn, None, None
        if conn is not None:
            conn.close()

    def retire(self) -> None:
        """Stop for good: the process, and the tools it was served."""
        self.close()
        grant, self._grant = self._grant, None
        if grant and self._tools is not None:
            self._tools.revoke(grant[1])
