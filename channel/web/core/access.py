"""What the person signed in to the console may do.

The owner and admins may do everything but open someone else's conversations. A
member may only use the endpoints listed here, on their own conversations. ``_require_auth`` asks for
every protected handler, so an endpoint added later stays closed to members
until it is listed.
"""

import json
import os
import re
from typing import Callable, Iterable, List, Optional
from urllib.parse import parse_qs

import web

from agent import members
from agent.members import Member

_READ = (
    r"/config",
    r"/stream",
    r"/uploads/.*",
    r"/api/file",
    r"/api/agents",
    r"/api/agents/[^/]+/avatar",
    r"/api/artifacts",
    r"/api/approvals",
    r"/api/devices",
    r"/api/history(?:/user_messages)?",
    r"/api/knowledge/(?:list|read|graph)",
    r"/api/members(?:/[^/]+/link)?",
    r"/api/memory(?:/content)?",
    r"/api/menu",
    r"/api/pairing/[^/]+",
    r"/api/projects",
    r"/api/running_sessions",
    r"/api/scheduler(?:/(?:runs|runs/detail|upcoming|calendar|instances))?",
    r"/api/sessions(?:/.*)?",
    r"/api/skills",
    r"/api/tasks(?:/(?:summary|inbox|targets|models|settings|\d+))?",
    r"/api/themes(?:/asset)?",
    r"/api/workspace/(?:tree|search|resolve|meta|read)",
)
_WRITE = (
    r"/message",
    r"/poll",
    r"/cancel",
    r"/upload",
    r"/api/tool_confirm",
    r"/api/approvals/\d+/decide",
    r"/api/artifacts/(?:add|pin|rename|delete)",
    r"/api/devices/d_[0-9a-f]+",
    r"/api/devices/revoke_others",
    r"/api/knowledge/(?:action|import)",
    r"/api/members/[^/]+(?:/link|/identities/\d+|/env(?:/[^/]+)?)?",
    r"/api/messages/delete",
    r"/api/pairing",
    r"/api/projects/(?:select|create)",
    r"/api/prompt/optimize",
    r"/api/sessions/.*",
    r"/api/tasks",
    r"/api/tasks/inbox",
    r"/api/tasks/\d+/(?:cancel|retry|delete|reply|update|read)",
    r"/api/voice/(?:asr|tts)",
    r"/api/workspace/write",
)


def _any(patterns: Iterable[str]) -> "re.Pattern":
    return re.compile("(?:" + "|".join(patterns) + ")/?")


_READ_RE, _WRITE_RE = _any(_READ), _any(_WRITE)
_SESSION_PATH_RE = re.compile(
    r"/api/sessions/(.+?)(?:/(?:generate_title|clear_context|context_usage|compact_context|settings))?/?")
# Files a member has no business opening through the console: they hold the
# instance's keys, or everybody's conversations.
_PRIVATE_NAMES = frozenset({"config.json", "mcp.json", ".env"})
_PRIVATE_SUFFIXES = (".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3")


def current() -> Member:
    """Who this request comes from. Without a password that is the owner."""
    from channel.web.core import _common

    if not _common._is_password_enabled():
        return members.owner()
    person = members.active(_common._signed_in_as() or "")
    # Someone removed while their request was running gets no rights at all.
    return person or Member(id="", name="", username="", role=members.MEMBER)


def forbidden(message: str = "Admin permission required"):
    return web.HTTPError("403 Forbidden", {"Content-Type": "application/json; charset=utf-8"},
                         json.dumps({"status": "error", "reason": "forbidden", "message": message}))


def require_admin() -> Member:
    person = current()
    if not person.is_admin:
        raise forbidden()
    return person


def authorize() -> None:
    """Refuse what a member may not do. Called once the caller is signed in."""
    if not members.has_members():
        return
    person = current()
    env = web.ctx.env
    method = env.get("REQUEST_METHOD", "GET").upper()
    path = env.get("PATH_INFO", "") or ""
    if not person.is_admin and not (_READ_RE if method in ("GET", "HEAD") else _WRITE_RE).fullmatch(path):
        raise forbidden()
    params = _params(env)
    for session_id in _sessions_named(path, params):
        if not may_use_session(person, session_id):
            raise forbidden("This conversation belongs to someone else")
    # Files holding keys are nobody's to open here: everyone has full rights.
    if path == "/api/file" or path.startswith("/api/workspace/"):
        for value in params.get("path", ()):
            if is_private_path(value):
                raise forbidden()


def _params(env: dict) -> dict:
    """Query values, and the fields of a JSON body, by name."""
    found = {k: list(v) for k, v in parse_qs(env.get("QUERY_STRING") or "").items()}
    # A form body is left for the handler, which reads the stream itself.
    if env.get("REQUEST_METHOD", "GET").upper() not in ("GET", "HEAD") \
            and not (env.get("CONTENT_TYPE") or "").startswith("multipart/"):
        try:
            body = json.loads(web.data() or b"{}")
        except (TypeError, ValueError):
            body = {}
        if isinstance(body, dict):
            for key, value in body.items():
                if isinstance(value, str):
                    found.setdefault(key, []).append(value)
    return found


def _sessions_named(path: str, params: dict) -> List[str]:
    from urllib.parse import unquote

    names = [v.strip() for key in ("session_id", "session") for v in params.get(key, ())]
    match = _SESSION_PATH_RE.fullmatch(path)
    if match:
        names.append(unquote(match.group(1)))
    requests = params.get("request_id", ())
    if requests:
        from channel.web.core.channel import WebChannel

        running = WebChannel().request_to_session
        names.extend(running.get(r) or "" for r in requests)
    return [n for n in names if n]


def may_use_session(person: Member, session_id: str) -> bool:
    """Their own, a task's (those are shared), or one that does not exist yet
    and becomes theirs with the first message. Being an admin opens no more;
    what nobody claimed is the owner's."""
    from agent.task.store import task_id_from_session

    if task_id_from_session(session_id) or session_id.startswith("scheduler_"):
        return True
    owner = members.session_owner(session_id)
    if owner:
        return owner == person.id
    return person.is_owner or not _session_exists(session_id)


def _session_exists(session_id: str) -> bool:
    from agent.memory import get_conversation_store
    from agent.registry import get_agent_registry

    return any(get_conversation_store(profile.workspace).has_session(session_id)
               for profile in get_agent_registry().list(include_disabled=True))


def claim_session(person: Member, session_id: str) -> None:
    """A conversation belongs to whoever starts it. The owner's need no record."""
    if person.is_owner or not session_id or members.session_owner(session_id) or _session_exists(session_id):
        return
    members.claim_session(session_id, person.id)


def require_owner() -> Member:
    """For handing someone's chat account to a member without their code:
    whoever holds it sees what that person says from then on."""
    person = current()
    if members.has_members() and not person.is_owner:
        raise forbidden("Only the owner can do this")
    return person


def require_self_or_owner(member_id: str) -> None:
    """For what would let the caller act as someone else: their password and
    the chat accounts linked to them."""
    person = current()
    if members.has_members() and not person.is_owner and member_id != person.id:
        raise forbidden("Only that member or the owner can do this")


def session_filter() -> Optional[Callable[[str], bool]]:
    """Which conversations to list for the caller: everyone sees their own.
    None when there is nothing to leave out."""
    if not members.has_members():
        return None
    person, owners = current(), members.session_owners()
    if person.is_owner:
        return (lambda sid: sid not in owners) if owners else None
    return lambda sid: owners.get(sid) == person.id


def credit(*paths: str) -> None:
    """The caller changed these files or folders through the console."""
    if members.has_members():
        from agent.assets import service as assets

        assets.credit(current().name, paths)


def is_private_path(path: str) -> bool:
    name = os.path.basename(str(path or "").rstrip("/\\")).lower()
    if name in _PRIVATE_NAMES or name.endswith(_PRIVATE_SUFFIXES):
        return True
    full = os.path.realpath(os.path.expanduser(str(path or "")))
    from agent.tools.utils.credentials import is_credential_path

    return os.path.isabs(os.path.expanduser(str(path or ""))) and is_credential_path(full)


def may_open(real_path: str) -> bool:
    """Whether the caller may see or change this file of the workspace or
    project they are in."""
    if not members.has_members():
        return True
    return not is_private_path(real_path)


def may_preview(real_path: str) -> bool:
    """Whether a link to a folder also opens this file. Such a link carries no
    caller, so it opens nothing that is not for everyone."""
    return not members.has_members() or not is_private_path(real_path)


def is_team_path(real_path: str) -> bool:
    """Whether a member may open a file by its full path: it sits where the team
    works, an Agent's workspace or a project, rather than elsewhere in the
    owner's home directory."""
    from channel.web.core._common import _serve_allowed_roots

    if not may_open(real_path):
        return False
    for root in _serve_allowed_roots()[1:]:
        try:
            if os.path.commonpath([real_path, root]) == root:
                return True
        except ValueError:
            continue
    return False
