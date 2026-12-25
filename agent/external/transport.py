"""Agents on an external engine, reached over the multi-agent seam.

Each roster Agent with an ``engine`` is answered here rather than by
CowAgent's own runtime: delegated to, addressed with @, or talked to
directly, its turns render like any other Agent's. Behind it is one
:class:`ExternalSession` per conversation, started on first use and stopped
when the conversation is cleared or has sat idle.
"""

from __future__ import annotations

import atexit
import os
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from common.log import logger

from agent.external import resume
from agent.external.acp import AcpError
from agent.external.session import ExternalSession, Stopped, Turn
from agent.external.spec import ExternalAgentSpec, linked_model_env, registry_specs
from agent.multiagent.transport import (
    MODE_CLEAR,
    MODE_SPEAK,
    InvokeRequest,
    InvokeResult,
    PeerAgent,
    PeerTransport,
)

MAX_SESSIONS = 8
IDLE_SECONDS = 1800.0
_REAP_INTERVAL = 60.0
_HISTORY_ENTRIES = 12
_HISTORY_CHARS = 12000
_DEFAULT_TIMEOUT = 600.0
_ENV_REF_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def effective_mode(spec: ExternalAgentSpec, caller_mode: str = "") -> str:
    """The stricter of the agent's own ceiling and the caller's mode.

    An entry without ``permission_mode`` is held to workspace-write: it works
    in its directory, and anything wider has to be granted on purpose.
    """
    from agent.permission import MODES, WORKSPACE_WRITE, normalize_mode

    ceiling = normalize_mode(spec.permission_mode, WORKSPACE_WRITE) if spec.permission_mode else WORKSPACE_WRITE
    if not caller_mode:
        return ceiling
    caller = normalize_mode(caller_mode, ceiling)
    return min(ceiling, caller, key=MODES.index)


def protected_paths() -> List[str]:
    """Files no external agent may write outside full-access mode."""
    paths: List[str] = [os.path.expanduser("~/.cow/.env")]
    try:
        from config import get_data_root

        paths.append(os.path.join(get_data_root(), "config.json"))
    except Exception:
        pass
    try:
        from common.state_dir import shared_root
        from agent.workspace import project_store, session_prefs

        base = str(shared_root())
        paths += [os.path.join(base, "mcp.json"), os.path.join(base, ".env"),
                  session_prefs._store_file(), project_store._store_file()]
    except Exception:
        pass
    return paths


def _config_value(env_name: str) -> Optional[str]:
    """The config setting mirrored into ``env_name`` (see CONFIG_TO_ENV), if set."""
    try:
        from config import CONFIG_TO_ENV, conf

        for config_key, name in CONFIG_TO_ENV.items():
            if name == env_name:
                value = conf().get(config_key)
                return str(value) if value else None
    except Exception:
        pass
    return None


def child_env(spec: ExternalAgentSpec) -> Dict[str, str]:
    """The process environment minus CowAgent's own credentials.

    Keys from ``~/.cow/.env`` and variables holding a credential from the
    config are dropped; the agent signs in with its own account. ``env`` in
    the entry adds variables back on purpose; a value written as ``${NAME}``
    is taken from ``~/.cow/.env``, the environment or the config setting
    mirrored into it, so a key handed over this way is never copied.
    """
    from agent.tools.utils.credentials import _config_secrets, _dotenv_pairs

    dotenv = dict(_dotenv_pairs(os.path.expanduser("~/.cow/.env")))
    extra: Dict[str, str] = {}
    wanted = dict(spec.env)
    if spec.preset:
        wanted.update(linked_model_env(spec.preset, spec.env))
    for key, value in wanted.items():
        ref = _ENV_REF_RE.match(value)
        if ref is None:
            extra[key] = value
            continue
        resolved = dotenv.get(ref.group(1), os.environ.get(ref.group(1)))
        if resolved is None:
            resolved = _config_value(ref.group(1))
        if resolved is None:
            logger.warning(f"[ExternalAgent] {spec.id}: env {key} refers to unset variable {ref.group(1)}")
        else:
            extra[key] = resolved

    env = dict(os.environ)
    for key in dotenv:
        env.pop(key, None)
    secrets: List[str] = []
    try:
        from config import conf

        _config_secrets(dict(conf()), secrets)
    except Exception:
        pass
    secret_values = {s for s in secrets if isinstance(s, str) and len(s) >= 8}
    for key in [k for k, v in env.items() if v in secret_values]:
        env.pop(key, None)
    env.update(extra)
    return env


def default_cwd(spec: ExternalAgentSpec, request: InvokeRequest) -> str:
    """Where the agent works: its configured directory, else the project the
    conversation is bound to, else its own workspace."""
    if spec.cwd:
        return os.path.realpath(spec.cwd)
    try:
        from agent.workspace import project_store

        bound = project_store.get_project_dir(request.root_session_id, request.source_id or None)
        if bound and os.path.isdir(bound):
            return os.path.realpath(bound)
    except Exception:
        pass
    if spec.workspace:
        path = spec.workspace
    else:
        from common.state_dir import state_root_str

        path = os.path.join(state_root_str(), "external", spec.id)
    os.makedirs(path, exist_ok=True)
    return os.path.realpath(path)


def build_prompt(spec: ExternalAgentSpec, request: InvokeRequest, session: ExternalSession) -> str:
    if request.mode != MODE_SPEAK:
        from agent.tools.agent_delegate.agent_delegate import delegated_prompt

        return delegated_prompt(request.source_name or request.source_id, request.source_id, request.task)
    history = list(request.history or ())
    if session.prompts or session.resumed:
        # It already saw everything up to its own last reply.
        last_own = max(
            (i for i, h in enumerate(history)
             if h.get("role") == "assistant" and h.get("agent_id") == spec.id),
            default=-1,
        )
        history = history[last_own + 1:]
    history = history[-_HISTORY_ENTRIES:]
    lines: List[str] = []
    budget = _HISTORY_CHARS
    for entry in reversed(history):
        who = "User" if entry.get("role") == "user" else (entry.get("agent_id") or "assistant")
        line = f"[{who}]: {str(entry.get('text') or '').strip()}"
        if len(line) > budget:
            break
        budget -= len(line)
        lines.insert(0, line)
    if not lines:
        return request.task
    return (
        "Recent messages in this conversation, for context:\n\n"
        + "\n\n".join(lines)
        + f"\n\nThe user now addresses you ({spec.name}):\n\n{request.task}"
    )


class _SessionPool:
    """``on_retire`` is called with each session stopped for good (cleared,
    idle, evicted), but not with those still running at exit."""

    def __init__(self, max_sessions: int = MAX_SESSIONS, idle_seconds: float = IDLE_SECONDS,
                 on_retire: Optional[Callable[[ExternalSession], None]] = None):
        self.max_sessions = max_sessions
        self.idle_seconds = idle_seconds
        self.on_retire = on_retire
        self._sessions: Dict[Tuple[str, str], ExternalSession] = {}
        self._lock = threading.Lock()
        self._reaper: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _retire(self, sessions: List[ExternalSession]) -> None:
        for session in sessions:
            session.retire()
            if self.on_retire is not None:
                try:
                    self.on_retire(session)
                except Exception as e:
                    logger.warning(f"[ExternalAgent] {session.spec.id}: after-session step failed: {e}")

    def acquire(self, spec: ExternalAgentSpec, root: str, mode: str, cwd: str,
                factory: Callable[[], ExternalSession], context: Optional[str] = None) -> ExternalSession:
        key = (spec.id, root or "")
        retired: List[ExternalSession] = []
        with self._lock:
            session = self._sessions.get(key)
            if session is not None and not session.busy and not session.matches(spec, mode, cwd, context):
                retired.append(self._sessions.pop(key))
                session = None
            if session is None:
                while len(self._sessions) >= self.max_sessions:
                    idle = [(s.last_used, k) for k, s in self._sessions.items() if not s.busy]
                    if not idle:
                        break
                    retired.append(self._sessions.pop(min(idle)[1]))
                session = factory()
                self._sessions[key] = session
            self._ensure_reaper()
        self._retire(retired)
        return session

    def discard(self, spec_id: str, root: str, forget: bool = True) -> None:
        """End one conversation's session. ``forget`` also drops the engine
        session it would resume, so the next turn starts afresh."""
        with self._lock:
            session = self._sessions.pop((spec_id, root or ""), None)
        if forget:
            resume.forget(spec_id, root or "")
        self._retire([session] if session is not None else [])

    def discard_agent(self, spec_id: str) -> None:
        with self._lock:
            keys = [k for k in self._sessions if k[0] == spec_id]
            retired = [self._sessions.pop(k) for k in keys]
        resume.forget(spec_id)
        self._retire(retired)

    def sessions(self) -> List[ExternalSession]:
        with self._lock:
            return list(self._sessions.values())

    def _ensure_reaper(self) -> None:
        if self._reaper is None or not self._reaper.is_alive():
            self._reaper = threading.Thread(target=self._reap_loop, name="ext-agent-reaper", daemon=True)
            self._reaper.start()

    def _reap_loop(self) -> None:
        while not self._stop.wait(_REAP_INTERVAL):
            self.reap()

    def reap(self, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            stale = [k for k, s in self._sessions.items()
                     if not s.busy and now - s.last_used > self.idle_seconds]
            retired = [self._sessions.pop(k) for k in stale]
        self._retire(retired)

    def close_all(self) -> None:
        self._stop.set()
        with self._lock:
            retired = list(self._sessions.values())
            self._sessions.clear()
        for session in retired:
            session.retire()

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)


def _new_session(spec: ExternalAgentSpec, mode: str, cwd: str, root: str, context: str,
                 write_roots: Optional[List[str]] = None, speaker: str = "") -> ExternalSession:
    from agent.external import assets, tools

    session = ExternalSession(spec, mode, cwd, child_env(spec), protected_paths(), root=root,
                              context=context, tools=tools.bridge(), memory_root=assets.memory_root(spec),
                              write_roots=write_roots)
    session.speaker = speaker
    return session


def _introduce(spec: ExternalAgentSpec, person: str) -> str:
    """The name of the member a turn is from, whose USER.md is made ready."""
    if not person:
        return ""
    from agent import members, user_profile
    from agent.external import assets

    name, workspace = members.name_of(person), spec.workspace or assets._default_workspace()
    if workspace:
        user_profile.ensure(workspace, person, name)
    return name


def _inside(path: str, root: str) -> bool:
    path, root = (os.path.normcase(os.path.realpath(p)) for p in (path, root))
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def _write_back(session: ExternalSession) -> None:
    from agent.external import assets

    root = assets.memory_root(session.spec)
    if root:
        assets.write_back(root, session.exchanges())


class ExternalAgentTransport(PeerTransport):
    """Reaches the roster Agents that run on an external engine.

    The roster is read on every lookup, so an Agent created or edited in the
    console is picked up on its next turn.
    """

    def __init__(self, loader: Callable[[], Dict[str, ExternalAgentSpec]] = registry_specs):
        super().__init__()
        self._loader = loader
        self.pool = _SessionPool(on_retire=_write_back)
        atexit.register(self.pool.close_all)

    def specs(self) -> Dict[str, ExternalAgentSpec]:
        try:
            return self._loader()
        except Exception as e:
            logger.warning(f"[ExternalAgent] roster unreadable: {e}")
            return {}

    def register_peers(self, peers) -> None:
        return

    def get_peer(self, agent_id: Optional[str]) -> Optional[PeerAgent]:
        if not agent_id:
            return None
        spec = self.specs().get(str(agent_id).strip())
        return PeerAgent.from_any(spec.profile()) if spec is not None else None

    def peers(self) -> Dict[str, PeerAgent]:
        return {k: PeerAgent.from_any(s.profile()) for k, s in self.specs().items()}

    def invoke(self, request: InvokeRequest, on_event=None) -> InvokeResult:
        spec = self.specs().get(request.target_id)
        if spec is None:
            return InvokeResult.failed(f"External agent '{request.target_id}' is not configured",
                                       request.target_id)
        if request.mode == MODE_CLEAR:
            self.pool.discard(spec.id, request.root_session_id)
            return InvokeResult(status="done", agent_id=spec.id, agent_name=spec.name)
        from common.deployment import is_mobile

        if is_mobile():
            return InvokeResult.failed(
                f"{spec.name} runs on {spec.preset or 'an external engine'}, which this phone cannot start; "
                "chat with it from CowAgent on a computer, or a phone connected to one",
                spec.id, spec.name,
            )

        started = time.monotonic()
        mode = effective_mode(spec, request.permission_mode)
        try:
            cwd = default_cwd(spec, request)
            logger.info(f"[ExternalAgent] -> {spec.id} on {spec.preset or os.path.basename(spec.command[0])} "
                        f"({request.mode}, conversation={request.root_session_id}, mode={mode}, cwd={cwd})")
            from agent.external import assets

            # Read every turn, so an edited persona or a new memory reaches it
            # on the next turn rather than whenever the session ends.
            speaker = _introduce(spec, request.profile_of)
            context = assets.session_context(spec, request.profile_of)
            # Its web pages go to its websites/ dir (see session_context), which
            # lies outside cwd when the conversation works in a project.
            publish = assets.publish_dir(spec)
            extra_roots = [publish] if publish and not _inside(publish, cwd) else []
            session = self.pool.acquire(
                spec, request.root_session_id, mode, cwd,
                factory=lambda: _new_session(spec, mode, cwd, request.root_session_id, context, extra_roots,
                                             speaker),
                context=context,
            )
        except Exception as e:
            logger.warning(f"[ExternalAgent] <- {spec.id} could not start: {e}")
            return InvokeResult.failed(f"{spec.name} could not start: {e}", spec.id, spec.name)

        turn = Turn(speak=request.mode == MODE_SPEAK, on_event=on_event)
        timeout = spec.timeout_seconds or request.timeout_seconds or _DEFAULT_TIMEOUT
        from agent.protocol.artifact import files_changed_in_dir, snapshot_dir_files

        # The engine writes through tools of its own (a shell, a JS REPL, a
        # patch), so what it produced is read off its directory, not its steps.
        files_before = {root: snapshot_dir_files(root) for root in [cwd, *extra_roots]}
        try:
            # Started first: whether it resumed decides what the prompt repeats.
            session.ensure_started()
            stop_reason = session.run(build_prompt(spec, request, session), turn, timeout, request.cancel)
        except Stopped as s:
            turn.finish(failed=True)
            what = "was cancelled" if s.reason == "cancelled" else f"timed out after {int(timeout)}s"
            return self._failed(spec, turn, f"{spec.name} {what}", started)
        except (AcpError, TimeoutError, OSError) as e:
            turn.finish(failed=True)
            if not session.alive:
                self.pool.discard(spec.id, request.root_session_id, forget=False)
            return self._failed(spec, turn, f"{spec.name} failed: {e}", started)
        turn.finish()

        if stop_reason == "refusal":
            return self._failed(spec, turn, f"{spec.name} declined the request", started)
        content = turn.content() or f"({spec.name} finished without a reply: {stop_reason})"
        if turn.denied:
            content += "\n\nNot allowed by the permission mode:\n" + "\n".join(
                f"- {d}" for d in turn.denied[:5]
            )
        session.record(request.task, content)
        files = list(dict.fromkeys(
            f for root, before in files_before.items() for f in files_changed_in_dir(root, before)
        ))
        duration = time.monotonic() - started
        logger.info(f"[ExternalAgent] <- {spec.id} done in {duration:.1f}s "
                    f"(stop={stop_reason}, {len(content)} chars, {len(files)} files)")
        return InvokeResult(status="done", content=content, agent_id=spec.id, agent_name=spec.name,
                            duration_seconds=duration, messages=turn.messages(content), files=files)

    @staticmethod
    def _failed(spec: ExternalAgentSpec, turn: Turn, error: str, started: float) -> InvokeResult:
        logger.warning(f"[ExternalAgent] <- {spec.id} failed in {time.monotonic() - started:.1f}s: "
                       f"{error.splitlines()[0] if error else ''}")
        partial = turn.content()
        if partial:
            error += f"\n\nPartial output:\n{partial[-_HISTORY_CHARS // 4:]}"
        result = InvokeResult.failed(error, spec.id, spec.name)
        result.duration_seconds = time.monotonic() - started
        return result
