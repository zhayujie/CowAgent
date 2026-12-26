"""The recycle bin: sessions moved aside instead of deleted for good.

Moving a session to the bin is a soft delete — the row stays in the sessions
table with ``deleted_at``/``expires_at`` set, so a restore puts the conversation
back unchanged. Each binned session carries a countdown that started the moment
it entered the bin; when it runs out the session is purged for good (messages
and all) by :func:`purge_expired_sessions`, which runs on the hourly janitor
thread and again whenever the bin is opened.

The retention that new binned sessions get lives in the shared conversation
store, so one setting covers every Agent.
"""

from typing import Dict, List, Optional
import json

import web

from channel.web.core._common import _agent_badge, _require_auth, _request_agent_id
from common.log import logger

# Purge when the countdown runs out AND when the bin is opened / sessions listed.
# The periodic sweep lives in channel.py's janitor.


def _store_for(agent_id: Optional[str]):
    from agent.memory import get_conversation_store
    from channel.web.core._common import _get_workspace_root

    return get_conversation_store(_get_workspace_root(agent_id=agent_id))


def _profiles():
    from agent.registry import get_agent_registry

    return get_agent_registry().list(include_disabled=False)


def _retention_options() -> List[int]:
    from agent.memory.conversation_store import RECYCLE_RETENTION_OPTIONS

    # 0 at the end is "never auto-delete" — the store accepts it as a setting.
    return list(RECYCLE_RETENTION_OPTIONS) + [0]


def purge_expired_sessions(now: Optional[int] = None) -> int:
    """Permanently delete every recycled session whose countdown has run out.

    Walks each Agent's store; an unreadable one is skipped rather than allowed
    to block the others. Returns how many sessions were purged.
    """
    from channel.web.api.sessions import _hard_delete_session

    purged = 0
    for profile in _profiles():
        try:
            from agent.memory import get_conversation_store

            store = get_conversation_store(profile.workspace)
            expired = store.list_expired_recycled_sessions(now)
        except Exception as e:
            logger.warning(
                f"[RecycleBin] Could not check expired sessions for agent={profile.id}: {e}"
            )
            continue
        for row in expired:
            sid = row.get("session_id")
            if not sid:
                continue
            try:
                _hard_delete_session(sid, profile.id)
                purged += 1
            except Exception as e:
                logger.warning(f"[RecycleBin] Purge failed for {sid}: {e}")
    if purged:
        logger.info(f"[RecycleBin] Purged {purged} expired session(s)")
    return purged


def _list_recycled() -> Dict:
    """Every Agent's recycled sessions, merged, newest removal first.

    A session that exists in more than one Agent's store is shown once, keeping
    the copy with more messages (the same rule the session list applies).
    """
    from agent.memory import get_conversation_store

    merged: List[Dict] = []
    for profile in _profiles():
        try:
            store = get_conversation_store(profile.workspace)
            chunk = store.list_recycled_sessions(page=1, page_size=100000)
        except Exception as e:
            logger.warning(
                f"[RecycleBin] Skipping sessions for agent={profile.id}: {e}"
            )
            continue
        badge = _agent_badge(profile)
        for session in chunk.get("sessions") or []:
            session["agent"] = badge
            session["agent_id"] = profile.id
            merged.append(session)

    by_id: Dict[str, Dict] = {}
    for session in merged:
        sid = session.get("session_id")
        kept = by_id.get(sid)
        if kept is None or int(session.get("msg_count") or 0) > int(kept.get("msg_count") or 0):
            by_id[sid] = session
    sessions = list(by_id.values())
    sessions.sort(key=lambda s: (-int(s.get("deleted_at") or 0), -int(s.get("last_active") or 0)))
    return {"sessions": sessions, "total": len(sessions)}


def _default_store():
    """Any store writes the shared retention setting; the default one is fine."""
    return _store_for(None)


class RecycleBinHandler:
    """GET /api/recycle — list the bin and the retention setting.
    PUT /api/recycle — set the retention for sessions entering from now on."""

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            purge_expired_sessions()
            store = _default_store()
            result = _list_recycled()
            return json.dumps(
                {
                    "status": "success",
                    **result,
                    "retention_months": store.get_recycle_retention_months(),
                    "retention_options": _retention_options(),
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"[RecycleBin] List error: {e}")
            return json.dumps({"status": "error", "message": str(e)})

    def PUT(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            body = json.loads(web.data())
            months = body.get("retention_months")
            store = _default_store()
            stored = store.set_recycle_retention_months(months)
            return json.dumps(
                {
                    "status": "success",
                    "retention_months": stored,
                    "retention_options": _retention_options(),
                }
            )
        except ValueError as e:
            return json.dumps({"status": "error", "message": str(e)})
        except Exception as e:
            logger.error(f"[RecycleBin] Settings error: {e}")
            return json.dumps({"status": "error", "message": str(e)})


class SessionRecycleHandler:
    """POST /api/sessions/<id>/recycle — move a session into the recycle bin."""

    def POST(self, session_id: str):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            if not session_id:
                return json.dumps({"status": "error", "message": "session_id required"})
            params = web.input(agent_id='')
            agent_id = _request_agent_id(params) or _body_agent_id()
            store = _store_for(agent_id)
            moved = store.recycle_session(session_id)
            if not moved:
                return json.dumps({"status": "error", "message": "session not found"})
            return json.dumps(
                {
                    "status": "success",
                    "deleted_at": moved["deleted_at"],
                    "expires_at": moved["expires_at"],
                    "retention_months": store.get_recycle_retention_months(),
                }
            )
        except Exception as e:
            logger.error(f"[RecycleBin] Move error: {e}")
            return json.dumps({"status": "error", "message": str(e)})


class RecycleRestoreHandler:
    """POST /api/recycle/restore — take one session back out of the bin."""

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            body = _json_body()
            session_id = (body.get("session_id") or "").strip()
            if not session_id:
                return json.dumps({"status": "error", "message": "session_id required"})
            agent_id = _request_agent_id(body)
            store = _store_for(agent_id)
            found = store.restore_recycled_session(session_id)
            if not found:
                return json.dumps({"status": "error", "message": "session not in recycle bin"})
            return json.dumps({"status": "success"})
        except Exception as e:
            logger.error(f"[RecycleBin] Restore error: {e}")
            return json.dumps({"status": "error", "message": str(e)})


class RecycleDeleteHandler:
    """POST /api/recycle/delete — permanently delete one recycled session."""

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            body = _json_body()
            session_id = (body.get("session_id") or "").strip()
            if not session_id:
                return json.dumps({"status": "error", "message": "session_id required"})
            agent_id = _request_agent_id(body)
            store = _store_for(agent_id)
            if not store.is_session_recycled(session_id):
                return json.dumps({"status": "error", "message": "session not in recycle bin"})
            from channel.web.api.sessions import _hard_delete_session

            _hard_delete_session(session_id, agent_id)
            return json.dumps({"status": "success"})
        except Exception as e:
            logger.error(f"[RecycleBin] Delete error: {e}")
            return json.dumps({"status": "error", "message": str(e)})


class RecycleEmptyHandler:
    """POST /api/recycle/empty — permanently delete everything in the bin."""

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.memory import get_conversation_store
            from channel.web.api.sessions import _hard_delete_session

            purged = 0
            for profile in _profiles():
                try:
                    store = get_conversation_store(profile.workspace)
                    chunk = store.list_recycled_sessions(page=1, page_size=100000)
                except Exception as e:
                    logger.warning(
                        f"[RecycleBin] Could not empty bin for agent={profile.id}: {e}"
                    )
                    continue
                for row in chunk.get("sessions") or []:
                    sid = row.get("session_id")
                    if not sid:
                        continue
                    try:
                        _hard_delete_session(sid, profile.id)
                        purged += 1
                    except Exception as e:
                        logger.warning(f"[RecycleBin] Empty failed for {sid}: {e}")
            return json.dumps({"status": "success", "deleted": purged})
        except Exception as e:
            logger.error(f"[RecycleBin] Empty error: {e}")
            return json.dumps({"status": "error", "message": str(e)})


def _json_body() -> Dict:
    """The JSON body (or the merged web.input dict when it is not JSON)."""
    raw = web.data()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            pass
    try:
        return dict(web.input())
    except Exception:
        return {}


def _body_agent_id() -> Optional[str]:
    try:
        return _request_agent_id(_json_body())
    except Exception:
        return None
