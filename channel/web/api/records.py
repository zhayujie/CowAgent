"""The records view's endpoints: /api/records.

Every conversation the instance has had, whichever Agent, channel or guest
page it came through: listed with the person behind it, read back as turns
with their trace, deleted, and counted for the dashboard.

Two stores hold them. The conversation store has every Agent's sessions
(console, channels, the chat API); guest.db has guest pages' conversations
and those of people a channel answers as guests.
"""

import json
import time
from typing import Any, Dict, List, Optional, Tuple

import web

from channel.web.core._common import _agent_badge, _get_workspace_root, _require_auth
from common.log import logger

STORE_MAIN = "main"
STORE_GUEST = "guest"

# Sources a conversation is filed under: a channel type, or one of these.
SOURCE_CONSOLE = "console"
SOURCE_API = "api"
SOURCE_GUEST = "guest"
_CHANNEL_SOURCES = {"web": SOURCE_CONSOLE, "openai_api": SOURCE_API}
_SOURCE_CHANNELS = {v: k for k, v in _CHANNEL_SOURCES.items()}

LIST_LIMIT_MAX = 1000
DELETE_MAX = 500
DAY = 86400
RANGES = {"today": 1, "7d": 7, "30d": 30}


def _json(data: Dict[str, Any]) -> str:
    web.header("Content-Type", "application/json; charset=utf-8")
    web.header("Cache-Control", "no-store")
    return json.dumps(data, ensure_ascii=False)


def _error(message: str) -> str:
    return _json({"status": "error", "message": message})


def _body() -> Dict[str, Any]:
    try:
        data = json.loads(web.data() or b"{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _main_store(agent_id: Optional[str] = None):
    """The conversation store, scoped to ``agent_id`` ("" or None: the default Agent)."""
    from agent.memory import get_conversation_store
    return get_conversation_store(_get_workspace_root(agent_id=agent_id or None))


def _instances() -> Dict[str, Any]:
    try:
        from agent import team
        from channel.channel_instances import resolve_channel_instances
        from config import conf
        return {inst.instance_id: inst for inst in resolve_channel_instances(team.resolve(conf()))}
    except Exception as e:
        logger.warning(f"[Records] Could not read channel instances: {e}")
        return {}


class _Context:
    """What labelling a page of records needs, read once per request."""

    def __init__(self):
        from agent.guest.contacts import CHANNEL_SLUG_PREFIX, channel_slug, conversation_index
        self.instances = _instances()
        self.slug_prefix = CHANNEL_SLUG_PREFIX
        self.slugs = {channel_slug(iid): inst for iid, inst in self.instances.items()}
        try:
            self.people = conversation_index()
        except Exception as e:
            logger.warning(f"[Records] Could not read contacts: {e}")
            self.people = {"sessions": {}, "visitors": {}}
        self._badges: Dict[str, Dict[str, Any]] = {}
        self._pages: Optional[Dict[str, str]] = None

    def badge(self, agent_id: str) -> Dict[str, Any]:
        if agent_id not in self._badges:
            from agent.registry import get_agent_registry
            try:
                self._badges[agent_id] = _agent_badge(
                    get_agent_registry().get(agent_id or None, require_enabled=False))
            except Exception:
                self._badges[agent_id] = {"id": agent_id, "name": agent_id or "default", "avatar": ""}
        return self._badges[agent_id]

    def page_name(self, slug: str) -> str:
        if self._pages is None:
            try:
                from agent.guest.contacts import guest_pages
                self._pages = {p["slug"]: p["name"] for p in guest_pages()}
            except Exception:
                self._pages = {}
        return self._pages.get(slug, slug)

    def instance_of(self, session_id: str, channel_type: str):
        """The channel instance a conversation-store session came through."""
        from channel.channel_instances import _SESSION_PREFIX
        if session_id.startswith(_SESSION_PREFIX):
            try:
                iid, _ = json.loads(session_id[len(_SESSION_PREFIX):])
                return self.instances.get(str(iid))
            except (ValueError, TypeError):
                return None
        same = [i for i in self.instances.values() if i.channel_type == channel_type]
        return same[0] if len(same) == 1 else None

    def channel_slugs(self, channel_type: str) -> List[str]:
        return [slug for slug, inst in self.slugs.items() if inst.channel_type == channel_type]

    def guest_source(self, slug: str) -> Tuple[str, Any]:
        if slug.startswith(self.slug_prefix):
            inst = self.slugs.get(slug)
            return (inst.channel_type if inst else "channel"), inst
        return SOURCE_GUEST, None

    def main_item(self, row: Dict[str, Any]) -> Dict[str, Any]:
        channel_type = row["channel_type"]
        inst = None if channel_type in _CHANNEL_SOURCES else self.instance_of(row["session_id"], channel_type)
        return {
            "store": STORE_MAIN,
            "agent_id": row["agent_id"],
            "session_id": row["session_id"],
            "source": _CHANNEL_SOURCES.get(channel_type, channel_type or "other"),
            "instance": {"id": inst.instance_id, "name": inst.name or inst.instance_id} if inst else None,
            "agent": self.badge(row["agent_id"]),
            "title": row["title"],
            "created_at": row["created_at"],
            "last_active": row["last_active"],
            "messages": row["msg_count"],
            "pinned": row["pinned"],
            "person": self.people["sessions"].get(row["session_id"]),
        }

    def guest_item(self, row: Dict[str, Any]) -> Dict[str, Any]:
        source, inst = self.guest_source(row["slug"])
        return {
            "store": STORE_GUEST,
            "slug": row["slug"],
            "session_id": row["session_id"],
            "source": source,
            "guest": True,
            "instance": ({"id": inst.instance_id, "name": inst.name or inst.instance_id} if inst
                         else {"id": row["slug"], "name": self.page_name(row["slug"])}),
            "title": row["title"],
            "created_at": int(row["created_at"]),
            "last_active": int(row["updated_at"]),
            "turns": row["questions"],
            "deleted": row["deleted"],
            "person": self.people["visitors"].get(row["visitor_id"]),
        }

    def matching_people(self, query: str) -> Tuple[List[str], List[str]]:
        """Session ids and visitor ids of the contacts whose name or id matches."""
        query = (query or "").strip().lower()
        if not query:
            return [], []

        def hit(view):
            return any(query in str(view.get(k) or "").lower() for k in ("name", "alias", "channel_name", "id"))

        return ([sid for sid, v in self.people["sessions"].items() if hit(v)],
                [vid for vid, v in self.people["visitors"].items() if hit(v)])


def _list(source: str, agent_id: Optional[str], query: str, limit: int) -> Dict[str, Any]:
    from agent.guest import store as guest_store
    ctx = _Context()
    session_ids, visitor_ids = ctx.matching_people(query)
    main_rows: List[Dict[str, Any]] = []
    guest_rows: List[Dict[str, Any]] = []
    total = 0

    if source != SOURCE_GUEST:
        channel = _SOURCE_CHANNELS.get(source, source)
        result = _main_store().list_all_sessions(
            channel_types=[channel] if source else None, agent_id=agent_id, query=query,
            session_ids=session_ids, limit=limit,
        )
        main_rows, total = result["sessions"], result["total"]

    if agent_id is None and source not in (SOURCE_CONSOLE, SOURCE_API):
        if source == SOURCE_GUEST:
            options = {"exclude_prefix": ctx.slug_prefix}
        elif source:
            options = {"slugs": ctx.channel_slugs(source)}
        else:
            options = {}
        try:
            result = guest_store.all_sessions(query=query, visitor_ids=visitor_ids, limit=limit, **options)
            guest_rows = result["sessions"]
            total += result["total"]
        except Exception as e:
            logger.warning(f"[Records] Could not read guest conversations: {e}")

    items = [ctx.main_item(r) for r in main_rows] + [ctx.guest_item(r) for r in guest_rows]
    items.sort(key=lambda item: item["last_active"] or 0, reverse=True)
    return {"records": items[:limit], "total": total, "has_more": total > limit}


def _sources() -> List[str]:
    sources = {_CHANNEL_SOURCES.get(ct, ct) for ct in _main_store().all_channel_types()}
    sources.update(inst.channel_type for inst in _instances().values())
    sources.add(SOURCE_CONSOLE)
    sources.add(SOURCE_GUEST)
    return sorted(sources, key=lambda s: (s != SOURCE_CONSOLE, s == SOURCE_GUEST, s))


def _agents() -> List[Dict[str, Any]]:
    from agent.registry import get_agent_registry
    return [_agent_badge(profile) for profile in get_agent_registry().list(include_disabled=True)]


def _agent_scope(agent_id: str) -> Optional[str]:
    """The rows an ``agent_id`` filter selects: empty is every Agent, and the
    default Agent's rows carry "" rather than its id."""
    if not agent_id:
        return None
    from agent.registry import get_agent_registry
    return "" if agent_id == get_agent_registry().default_agent_id else agent_id


class RecordsHandler:
    def GET(self):
        _require_auth()
        params = web.input(source="", agent_id="", q="", limit="50", meta="")
        try:
            data = _list(
                str(params.source or "").strip(), _agent_scope(str(params.agent_id or "")), str(params.q or ""),
                _int(params.limit, 50, 1, LIST_LIMIT_MAX),
            )
            if params.meta:
                data["sources"] = _sources()
                data["agents"] = _agents()
            return _json({"status": "success", **data})
        except Exception as e:
            logger.exception(f"[Records] List failed: {e}")
            return _error(str(e))


def _summary(turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    real = [t for t in turns if not t.get("event")]
    models = sorted({s["model"] for t in real for s in t["spans"] if s.get("model")})
    return {
        "turns": len(real),
        "tokens": sum(int((t.get("usage") or {}).get("total_tokens") or 0) for t in real),
        "llm_ms": sum(t.get("llm_ms", 0) for t in real),
        "tool_ms": sum(t.get("tool_ms", 0) for t in real),
        "tool_calls": sum(t.get("tool_calls", 0) for t in real),
        "tool_errors": sum(t.get("tool_errors", 0) for t in real),
        "models": models,
    }


class RecordDetailHandler:
    def GET(self):
        _require_auth()
        params = web.input(store=STORE_MAIN, agent_id="", slug="", session_id="", page="1", page_size="20")
        session_id = str(params.session_id or "").strip()
        if not session_id:
            return _error("session_id required")
        try:
            from agent.memory.records import guest_turns, session_turns
            if params.store == STORE_GUEST:
                from agent.guest import store as guest_store
                turns = guest_turns(guest_store.read_messages(str(params.slug), session_id, limit=5000))
            else:
                agent_id = str(params.agent_id or "")
                store = _main_store(agent_id)
                runs = {r["run_id"]: r for r in store.list_runs(session_id=session_id, agent_id=agent_id,
                                                               limit=10000)}
                turns = session_turns(store.session_rows(session_id), runs)
            page = _int(params.page, 1, 1, 10 ** 6)
            size = _int(params.page_size, 20, 1, 200)
            end = max(0, len(turns) - (page - 1) * size)
            start = max(0, end - size)
            return _json({
                "status": "success",
                "turns": turns[start:end],
                "has_more": start > 0,
                "summary": _summary(turns),
            })
        except Exception as e:
            logger.exception(f"[Records] Detail failed for {session_id}: {e}")
            return _error(str(e))


def _delete(items: List[Dict[str, Any]]) -> int:
    from agent.guest.runtime import get_service
    from channel.web.api.sessions import delete_session
    deleted = 0
    for item in items[:DELETE_MAX]:
        if not isinstance(item, dict):
            continue
        session_id = str(item.get("session_id") or "").strip()
        if not session_id:
            continue
        try:
            if item.get("store") == STORE_GUEST:
                get_service().purge_session(str(item.get("slug") or ""), session_id)
            else:
                delete_session(session_id, str(item.get("agent_id") or "") or None)
            deleted += 1
        except Exception as e:
            logger.warning(f"[Records] Could not delete {session_id}: {e}")
    return deleted


class RecordsDeleteHandler:
    def POST(self):
        _require_auth()
        items = _body().get("items")
        if not isinstance(items, list) or not items:
            return _error("items required")
        deleted = _delete(items)
        logger.info(f"[Records] Deleted {deleted} conversation(s)")
        return _json({"status": "success", "deleted": deleted})


class RecordTurnDeleteHandler:
    def POST(self):
        _require_auth()
        data = _body()
        item = data.get("item") if isinstance(data.get("item"), dict) else {}
        session_id = str(item.get("session_id") or "").strip()
        agent_id = str(item.get("agent_id") or "")
        try:
            seq = int(data.get("seq"))
        except (TypeError, ValueError):
            return _error("session_id and seq required")
        if not session_id:
            return _error("session_id and seq required")
        try:
            deleted = _main_store(agent_id).delete_message_pair(session_id, seq, delete_user=True)
            try:
                from bridge.bridge import Bridge
                Bridge().get_agent_bridge().sync_session_messages_from_store(
                    session_id, agent_id=agent_id or None)
            except Exception as e:
                logger.warning(f"[Records] Could not sync Agent memory after a turn delete: {e}")
            return _json({"status": "success", "deleted": deleted})
        except Exception as e:
            logger.exception(f"[Records] Turn delete failed: {e}")
            return _error(str(e))


def _inactive(days: int, source: str) -> List[Dict[str, Any]]:
    """Conversations of ``source`` ("" for all) idle for ``days`` days, as delete items."""
    from agent.guest import store as guest_store
    before = int(time.time()) - days * DAY
    items = []
    if source != SOURCE_GUEST:
        for agent_id, session_id, channel_type in _main_store().inactive_sessions(before):
            if not source or _CHANNEL_SOURCES.get(channel_type, channel_type) == source:
                items.append({"store": STORE_MAIN, "agent_id": agent_id, "session_id": session_id})
    if source not in (SOURCE_CONSOLE, SOURCE_API):
        ctx_source = _Context().guest_source
        try:
            for slug, session_id in guest_store.inactive_sessions(before):
                if not source or ctx_source(slug)[0] == source:
                    items.append({"store": STORE_GUEST, "slug": slug, "session_id": session_id})
        except Exception as e:
            logger.warning(f"[Records] Could not read guest conversations: {e}")
    return items


class RecordsCleanupHandler:
    def GET(self):
        _require_auth()
        params = web.input(days="30", source="")
        try:
            items = _inactive(_int(params.days, 30, 1, 3650), str(params.source or "").strip())
            return _json({"status": "success", "count": len(items)})
        except Exception as e:
            logger.exception(f"[Records] Cleanup preview failed: {e}")
            return _error(str(e))

    def POST(self):
        _require_auth()
        data = _body()
        days = _int(data.get("days"), 30, 1, 3650)
        source = str(data.get("source") or "").strip()
        try:
            items = _inactive(days, source)
            deleted = 0
            for start in range(0, len(items), DELETE_MAX):
                deleted += _delete(items[start:start + DELETE_MAX])
            logger.info(f"[Records] Cleaned up {deleted} conversation(s) idle for {days}+ days")
            return _json({"status": "success", "deleted": deleted})
        except Exception as e:
            logger.exception(f"[Records] Cleanup failed: {e}")
            return _error(str(e))


# --- dashboard ---------------------------------------------------------------

def _day_start(ts: float) -> int:
    t = time.localtime(ts)
    return int(time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1)))


def _buckets(range_key: str, now: float) -> List[int]:
    """The start of each chart bucket: hours for today, else local days."""
    days = RANGES[range_key]
    today = _day_start(now)
    if days == 1:
        return [today + h * 3600 for h in range(24)]
    starts = []
    day = today
    for _ in range(days):
        starts.append(day)
        day = _day_start(day - DAY / 2)
    starts.reverse()
    return starts


def _turn_rows(since: int, until: int, ctx: "_Context") -> List[Dict[str, Any]]:
    """Every answered question in the window, from both stores, in one shape."""
    from agent.guest import store as guest_store
    rows = []
    for run in _main_store().runs_between(since, until):
        extras = run["extras"]
        usage = extras.get("usage") if isinstance(extras.get("usage"), dict) else {}
        rows.append({
            "ts": run["started_at"],
            "session": f"{run['agent_id']}\x00{run['session_id']}",
            "source": _CHANNEL_SOURCES.get(run["channel_type"], run["channel_type"] or "other"),
            "tokens": int(usage.get("total_tokens") or 0),
            "tool_calls": int(extras.get("tool_calls") or 0),
            "tool_errors": int(extras.get("tool_errors") or 0),
            "failed": run["status"] == "failed",
        })
    try:
        for reply in guest_store.replies_between(since, until):
            rows.append({
                "ts": reply["ts"],
                "session": f"{reply['slug']}\x00{reply['session_id']}",
                "source": ctx.guest_source(reply["slug"])[0],
                "tokens": int(reply["tokens"] or 0),
                "tool_calls": reply["tool_calls"],
                "tool_errors": reply["tool_errors"],
                "failed": reply["status"] == "failed",
            })
    except Exception as e:
        logger.warning(f"[Records] Could not read guest replies: {e}")
    return rows


def _totals(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "turns": len(rows),
        "sessions": len({r["session"] for r in rows}),
        "tokens": sum(r["tokens"] for r in rows),
        "tool_calls": sum(r["tool_calls"] for r in rows),
        "tool_errors": sum(r["tool_errors"] for r in rows),
        "failed": sum(1 for r in rows if r["failed"]),
    }


def stats(range_key: str, now: Optional[float] = None) -> Dict[str, Any]:
    """The dashboard's numbers for a period, against the same span just before it."""
    now = now or time.time()
    starts = _buckets(range_key, now)
    start = starts[0]
    length = int(now) - start
    ctx = _Context()
    rows = _turn_rows(start - length, int(now) + 1, ctx)
    current = [r for r in rows if r["ts"] >= start]
    previous = [r for r in rows if r["ts"] < start]

    edges = starts + [int(now) + 1]
    trend = []
    for i, bucket_start in enumerate(starts):
        inside = [r for r in current if bucket_start <= r["ts"] < edges[i + 1]]
        trend.append({"t": bucket_start, **_totals(inside)})

    by_source: Dict[str, Dict[str, int]] = {}
    for r in current:
        entry = by_source.setdefault(r["source"], {"turns": 0, "tokens": 0})
        entry["turns"] += 1
        entry["tokens"] += r["tokens"]
    return {
        "range": range_key,
        "current": _totals(current),
        "previous": _totals(previous),
        "trend": trend,
        "sources": sorted(({"source": k, **v} for k, v in by_source.items()), key=lambda e: -e["turns"]),
    }


class RecordsStatsHandler:
    def GET(self):
        _require_auth()
        params = web.input(range="7d")
        range_key = params.range if params.range in RANGES else "7d"
        try:
            return _json({"status": "success", **stats(range_key)})
        except Exception as e:
            logger.exception(f"[Records] Stats failed: {e}")
            return _error(str(e))
