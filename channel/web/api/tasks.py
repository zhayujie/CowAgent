"""The task board's endpoints: /api/tasks/* and /api/approvals/*.

Background tasks (list, create, cancel, retry, delete, reply, update, read),
where they can report, the approvals they are waiting on, the settings the
board edits, a light summary the console polls for its bell and the unread
results its inbox lists.
"""

import json
import re
import time

import web

from agent import members
from channel.web.core import access
from channel.web.core._common import _attachment_refs, _get_workspace_root, _request_agent_id, _require_auth
from common.log import logger

_RESULT_PREVIEW = 240


def _json(payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _ok(**fields) -> str:
    return _json({"status": "success", **fields})


def _error(message: str) -> str:
    return _json({"status": "error", "message": message})


def _body() -> dict:
    try:
        data = json.loads(web.data() or b"{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _default_agent_id() -> str:
    try:
        from agent.registry import get_agent_registry

        return get_agent_registry().default_agent_id
    except Exception:
        return ""


def _inbox():
    """Whose results and approvals the caller's bell is about: their own. An
    admin finds everyone's on the board."""
    return members.inbox_of(access.current())


def _may_settle(task: dict) -> bool:
    """The board is shared to look at; acting on a task takes an admin, whoever
    set it up or whoever it is for."""
    return members.may_settle(access.current(), task)


def _creator(origin: dict) -> dict:
    """Who set a task up. Empty while the instance has a single user."""
    if not members.has_members():
        return {}
    person = members.get(origin.get("member_id") or "") or members.owner()
    return {"id": person.id, "name": person.name}


def _person(member_id: str) -> dict:
    """Someone as a task's activity shows them; empty once they are gone."""
    from channel.web.api.members import avatar_of

    person = members.get(member_id)
    return {"id": person.id, "name": person.name, "avatar": avatar_of(person.id)} if person else {}


def _approvers(origin: dict) -> list:
    """Who settles what a task asks; empty while there is a single user."""
    if not members.has_members():
        return []
    found = (members.get(i) for i in members.approvers_of(origin))
    return [{"id": p.id, "name": p.name} for p in found if p is not None]


def _may_decide(approval: dict) -> bool:
    from agent.task.approval import refusal

    return not refusal(access.current(), approval, True)


def _task_card(task: dict) -> dict:
    """A task as the board shows it: no transcript, a short result."""
    from agent.task.targets import describe

    card = dict(task)
    origin = card.pop("origin", None) or {}
    card["origin_channel"] = origin.get("channel_type") or ""
    card["target"] = describe(origin)
    card["creator"] = _creator(origin)
    card["can_manage"] = _may_settle(task)
    card["can_approve"] = not members.has_members() or members.may_approve(access.current(), task)
    card["can_change_approvers"] = members.may_change_approvers(access.current(), origin)
    card["approvers"] = _approvers(origin)
    card["named_approvers"] = members.named_approvers(origin)
    card["agent_id"] = card.get("agent_id") or _default_agent_id()
    result = card.get("result") or ""
    card["result_preview"] = " ".join(result.split())[:_RESULT_PREVIEW]
    card.pop("result", None)
    card.pop("pending_input", None)
    card.pop("pending_display", None)
    return card


def _task_ref(task: dict) -> dict:
    """Enough of a related task to list and link it."""
    return {"id": task["id"], "title": task.get("title") or "", "status": task["status"]}


def _plain_preview(text: str) -> str:
    """A result's opening words as plain text: Markdown marks dropped, one line."""
    lines = []
    for line in str(text or "").splitlines():
        line = re.sub(r"^\s*(#{1,6}\s+|>\s*|[-*+]\s+|\d+\.\s+)", "", line)
        line = re.sub(r"\*\*|__|`+|!?\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", line)
        if line.strip():
            lines.append(line.strip())
    return " ".join(" ".join(lines).split())[:_RESULT_PREVIEW]


def _approval_view(approval: dict, titles: dict = None) -> dict:
    view = dict(approval)
    origin = view.pop("origin", None) or {}
    view["origin_channel"] = origin.get("channel_type") or ""
    view["origin_session_id"] = origin.get("session_id") or approval.get("session_id") or ""
    if members.has_members():
        from agent.task.store import get_task_store

        view["can_decide"] = _may_decide(approval)
        task = get_task_store().get_task(approval["task_id"]) if approval.get("task_id") else None
        view["approvers"] = _approvers(task.get("origin") or {}) if task else []
    if titles is not None and approval.get("task_id"):
        view["task_title"] = titles.get(approval["task_id"], "")
    return view


def _target_from(data: dict):
    """The directory entry or member a request names as ``target``: None for
    the console, False when it names one nobody knows."""
    from agent.task.targets import get_target, member_target

    raw = data.get("target")
    if not raw:
        return None
    if not isinstance(raw, dict):
        return False
    if raw.get("member_id"):
        return member_target(str(raw["member_id"])) or False
    return get_target(str(raw.get("instance_id") or ""), str(raw.get("receiver") or "")) or False


def _approvers_from(data: dict) -> list:
    """The members a request names as ``approvers`` (or one ``approver``)."""
    from agent.task.targets import member_target

    wanted = data.get("approvers")
    if not isinstance(wanted, list):
        wanted = [data.get("approver")]
    found = ((member_target(str(i or "")) or {}).get("member_id") for i in wanted)
    return list(dict.fromkeys(i for i in found if i))


def _cursor(row: dict, field: str) -> str:
    """Where the next page starts: the last row's ``field`` and id."""
    return f"{float(row.get(field) or 0)!r}:{int(row['id'])}"


def _parse_cursor(raw: str):
    try:
        at, _, row_id = str(raw or "").partition(":")
        return (float(at), int(row_id)) if at and row_id else None
    except ValueError:
        return None


def _int_param(raw, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(raw)))
    except (TypeError, ValueError):
        return default


def _settings_view() -> dict:
    from agent.task.settings import task_settings

    return task_settings()


class TasksHandler:
    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st
            from agent.task.store import get_task_store

            params = web.input(agent_id='', limit='200', status='', source='', offset='0', before='',
                               finished_after='')
            store = get_task_store()
            try:
                finished_after = float(params.finished_after or 0) or None
            except ValueError:
                finished_after = None
            filters = {
                "statuses": [s for s in str(params.status or "").split(",") if s] or None,
                "agent_id": _request_agent_id(params),
                "source": params.source or None,
                "finished_after": finished_after,
            }
            limit = _int_param(params.limit, 200, 1, 500)
            before = _parse_cursor(params.before)
            offset = 0 if before else _int_param(params.offset, 0, 0, 1_000_000)
            tasks = store.list_tasks(limit=limit, offset=offset, before=before, **filters)
            awaiting = store.tasks_awaiting_approval(t["id"] for t in tasks if t["status"] == st.WAITING)
            cards = [_task_card(t) for t in tasks]
            for card in cards:
                if card["status"] == st.WAITING:
                    card["awaiting_approval"] = card["id"] in awaiting
            return _ok(
                enabled=True,
                tasks=cards,
                cursor=_cursor(tasks[-1], "updated_at") if len(tasks) >= limit else None,
                total=store.count_tasks(**filters),
                counts=store.count_by_status(),
                pending_approvals=store.count_pending(_inbox()),
            )
        except Exception as e:
            logger.error(f"[WebChannel] Tasks API error: {e}")
            return _error(str(e))

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st
            from agent.task.runner import create_task

            data = _body()
            prompt = str(data.get("prompt") or "").strip()
            if not prompt:
                return _error("prompt is required")
            from agent.task.checkpoints import normalize_checkpoints
            from agent.task.targets import apply_target

            target = _target_from(data)
            if target is False:
                return _error("unknown notify target")
            agent_id = _request_agent_id(data) or _default_agent_id()
            person = access.current()
            origin = {"agent_id": agent_id, "by_admin": person.is_admin, "member_id": person.id}
            if _approvers_from(data):
                origin["approvers"] = _approvers_from(data)
            notify_level = data.get("notify_level") or "all"
            title = str(data.get("title") or "").strip()[:60]
            attachments = data.get("attachments")
            if isinstance(attachments, list) and attachments:
                # The same reference lines a follow-up gets, for the Agent to open.
                refs = _attachment_refs(attachments, _get_workspace_root(None, agent_id))
                prompt = "\n".join([prompt, *refs])
            task = create_task(
                title=title,
                prompt=prompt,
                agent_id=agent_id,
                source=st.SOURCE_MANUAL,
                origin=apply_target(origin, target),
                checkpoints=normalize_checkpoints(data.get("checkpoints")),
                notify_level=notify_level if notify_level in st.NOTIFY_LEVELS else "all",
                dedupe_key=str(data.get("key") or "").strip()[:200],
                model=str(data.get("model") or "").strip()[:100],
                provider=str(data.get("provider") or "").strip()[:100],
            )
            return _ok(task=_task_card(task), deduped=bool(task.get("deduped")))
        except Exception as e:
            logger.error(f"[WebChannel] Task create error: {e}")
            return _error(str(e))


class TaskTargetsHandler:
    """Where a task can report: running chat bots and their chats, picked in
    two steps."""

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            # Avatars come in a request of their own so the picker never
            # waits on them.
            if web.input(avatars='').avatars:
                from agent.task.targets import chat_avatars

                return _ok(avatars=chat_avatars())
            from agent.task.targets import list_bots, list_people

            return _ok(bots=list_bots(), people=list_people())
        except Exception as e:
            logger.error(f"[WebChannel] Task targets error: {e}")
            return _error(str(e))


class TaskModelsHandler:
    """The models a new task can be set to run on."""

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task.model import available_models

            return _ok(providers=available_models())
        except Exception as e:
            logger.error(f"[WebChannel] Task models error: {e}")
            return _error(str(e))


class TaskSettingsHandler:
    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            return _ok(settings=_settings_view())
        except Exception as e:
            return _error(str(e))

    def POST(self):
        """What the board edits: whether chat may create tasks and how many run at once."""
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task.runner import wake_runner
            from agent.task.settings import save_task_settings

            data = _body()
            updates = {}
            if "chat_create" in data:
                if not isinstance(data["chat_create"], bool):
                    return _error("chat_create must be true or false")
                updates["chat_create"] = data["chat_create"]
            if "max_concurrency" in data:
                value = data["max_concurrency"]
                if isinstance(value, bool) or not isinstance(value, int):
                    return _error("max_concurrency must be an integer")
                updates["max_concurrency"] = value
            if not updates:
                return _error("nothing to update")
            settings = save_task_settings(updates)
            # A higher limit lets queued tasks start now rather than on the next poll.
            wake_runner()
            return _ok(settings=settings)
        except Exception as e:
            logger.error(f"[WebChannel] Task settings save error: {e}")
            return _error(str(e))


class TaskSummaryHandler:
    """What the bell needs: the pending count and anything new since ``since``.

    ``wait`` (seconds, at most 25) with the ``etag`` of the last answer holds the
    request until the counts change, so a client watching the board needs no
    timer of its own.
    """

    _MAX_WAIT = 25

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st

            params = web.input(since='0', wait='0', etag='')
            try:
                since = float(params.since or 0)
            except ValueError:
                since = 0.0
            wait = _int_param(params.wait, 0, 0, self._MAX_WAIT)
            etag = str(params.etag or "").strip()
            store = st.get_task_store()
            mine = _inbox()

            def read():
                pending, unread = store.count_pending(mine), store.count_unread_results(mine)
                counts = store.count_by_status()
                tag = f"{pending}|{unread}|" + ",".join(f"{k}:{counts[k]}" for k in sorted(counts))
                return pending, unread, counts, tag

            pending, unread, counts, tag = read()
            deadline = time.monotonic() + wait
            while etag and tag == etag and time.monotonic() < deadline:
                time.sleep(1)
                pending, unread, counts, tag = read()
            # Taken before the lists are read, so what lands while they are is in the next answer.
            now = time.time()
            events = []
            if since > 0:
                for appr in store.list_approvals(status=st.PENDING, limit=50, inbox=mine):
                    if appr.get("created_at", 0) > since:
                        events.append({
                            "type": "approval", "id": appr["id"],
                            "task_id": appr.get("task_id"), "label": appr.get("label") or "",
                            "summary": appr.get("summary") or "",
                            "options": appr.get("options") or [],
                            "note_hint": appr.get("note_hint") or "",
                        })
                for task in store.list_tasks(statuses=(st.DONE, st.FAILED), limit=30):
                    if (task.get("finished_at") or 0) > since and st.in_inbox(task, mine):
                        events.append({
                            "type": "task_" + task["status"], "id": task["id"],
                            "title": task.get("title") or "", "source": task.get("source") or "",
                            "notify_level": task.get("notify_level") or "all",
                            "origin_channel": (task.get("origin") or {}).get("channel_type") or "",
                        })
            return _ok(
                enabled=True,
                pending_approvals=pending,
                unread_results=unread,
                counts=counts,
                events=events,
                now=now,
                etag=tag,
            )
        except Exception as e:
            logger.error(f"[WebChannel] Task summary error: {e}")
            return _error(str(e))


class TaskInboxHandler:
    """Results the user has not opened yet, for the inbox under the bell.
    POST marks them all read."""

    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st

            params = web.input(limit='30', before='')
            limit = _int_param(params.limit, 30, 1, 100)
            store = st.get_task_store()
            mine = _inbox()
            tasks = store.list_unread_results(limit=limit, before=_parse_cursor(params.before), inbox=mine)
            results = []
            for task in tasks:
                text = task.get("error") if task["status"] == st.FAILED else task.get("result")
                results.append({
                    "id": task["id"], "title": task.get("title") or "", "status": task["status"],
                    "source": task.get("source") or "", "finished_at": task.get("finished_at") or 0,
                    "agent_id": task.get("agent_id") or _default_agent_id(),
                    "preview": _plain_preview(text),
                })
            return _ok(
                results=results,
                cursor=_cursor(tasks[-1], "finished_at") if len(tasks) >= limit else None,
                unread=store.count_unread_results(mine),
            )
        except Exception as e:
            logger.error(f"[WebChannel] Task inbox error: {e}")
            return _error(str(e))

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task.store import get_task_store

            return _ok(marked=get_task_store().mark_read(inbox=_inbox()))
        except Exception as e:
            logger.error(f"[WebChannel] Task inbox read error: {e}")
            return _error(str(e))


class TaskDetailHandler:
    def GET(self, task_id):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st
            from agent.task.store import get_task_store

            store = get_task_store()
            task = store.get_task(int(task_id))
            if task is None:
                return _error("task not found")
            approvals = store.list_approvals(task_id=task["id"], limit=100)
            view = _task_card(task)
            view["result"] = task.get("result") or ""
            view["pending_display"] = task.get("pending_display") or ""
            if members.has_members():
                view["me"] = _person(access.current().id)
                view["replies"] = [{"text": r["text"], "created_at": r["created_at"], "by": _person(r["member_id"])}
                                   for r in store.list_replies(task["id"])]
            view["origin"] = task.get("origin") or {}
            view["origin"].pop("context_summary", None)
            if task["status"] == st.WAITING:
                view["awaiting_approval"] = bool(store.tasks_awaiting_approval([task["id"]]))
            parent = store.get_task(task["parent_id"]) if task.get("parent_id") else None
            view["parent"] = _task_ref(parent) if parent else None
            view["children"] = [_task_ref(t) for t in store.list_children(task["id"])]
            return _ok(task=view, approvals=[_approval_view(a) for a in reversed(approvals)])
        except Exception as e:
            logger.error(f"[WebChannel] Task detail error: {e}")
            return _error(str(e))


class TaskActionHandler:
    def POST(self, task_id, action):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import runner
            from agent.task.store import get_task_store

            task_id = int(task_id)
            if not access.current().is_admin and not _may_settle(get_task_store().get_task(task_id)):
                if action == "read":
                    return _ok()  # unread is its creator's to clear
                raise access.forbidden()
            if action == "cancel":
                ok = runner.cancel_task(task_id)
            elif action == "retry":
                ok = runner.retry_task(task_id)
            elif action == "delete":
                ok = runner.delete_task(task_id)
            elif action == "read":
                # Already read (or not finished) is not an error.
                get_task_store().mark_read(task_id)
                return _ok()
            elif action == "update":
                data = _body()
                changes = {}
                if "target" in data:
                    target = _target_from(data)
                    if target is False:
                        return _error("unknown notify target")
                    changes["target"] = target
                if "checkpoints" in data:
                    changes["checkpoints"] = data.get("checkpoints") or []
                if "approvers" in data or "approver" in data:
                    current = get_task_store().get_task(task_id) or {}
                    if members.has_members() and not members.may_change_approvers(
                            access.current(), current.get("origin")):
                        raise access.forbidden("Only whoever started the task or an approver can change this")
                    changes["approvers"] = _approvers_from(data)
                task = runner.configure_task(task_id, **changes)
                if task is None:
                    return _error("task not found")
                return _ok(task=_task_card(task))
            elif action == "reply":
                data = _body()
                message = str(data.get("message") or "").strip()
                attachments = data.get("attachments") or []
                if attachments and isinstance(attachments, list):
                    task = get_task_store().get_task(task_id)
                    root = _get_workspace_root(task["session_id"], task.get("agent_id") or None) if task else ""
                    refs = _attachment_refs(attachments, root)
                    if refs:
                        message = "\n".join([message, *refs] if message else refs)
                mode = runner.reply_to_task(task_id, message, access.current())
                if not mode:
                    return _error("task cannot take a message right now")
                return _ok(mode=mode)
            else:
                return _error("unknown action")
            if not ok:
                return _error("task is not in a state that allows this")
            return _ok()
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Task {action} error: {e}")
            return _error(str(e))


class ApprovalsHandler:
    def GET(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task import store as st

            params = web.input(status='pending', limit='100', before='')
            limit = _int_param(params.limit, 100, 1, 500)
            try:
                before_id = int(params.before) if params.before else None
            except ValueError:
                before_id = None
            store = st.get_task_store()
            approvals = store.list_approvals(status=params.status or None, limit=limit, before_id=before_id,
                                             inbox=_inbox())
            task_ids = {a["task_id"] for a in approvals if a.get("task_id")}
            titles = {}
            for tid in task_ids:
                task = store.get_task(tid)
                if task:
                    titles[tid] = task.get("title") or ""
            return _ok(
                approvals=[_approval_view(a, titles) for a in approvals],
                cursor=str(approvals[-1]["id"]) if len(approvals) >= limit else None,
            )
        except Exception as e:
            logger.error(f"[WebChannel] Approvals API error: {e}")
            return _error(str(e))


class ApprovalDecideHandler:
    def POST(self, approval_id):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        try:
            from agent.task.approval import DecisionError, decide

            from agent.task.store import get_task_store

            person = access.current()
            approval = get_task_store().get_approval(int(approval_id))
            if approval is not None:
                from agent.task.approval import refusal

                refused = refusal(person, approval, True)
                if refused:
                    raise access.forbidden(refused)
            data = _body()
            decision = data.get("decision")
            if decision not in ("approve", "reject"):
                return _error("decision must be approve or reject")
            choice = data.get("choice")
            if choice is not None:
                try:
                    choice = int(choice)
                except (TypeError, ValueError):
                    return _error("choice must be an option index")
            try:
                outcome = decide(
                    int(approval_id), decision,
                    note=str(data.get("note") or "").strip(),
                    via="web",
                    choice=choice,
                    member=person,
                )
            except DecisionError as e:
                return _error(str(e))
            return _ok(approval=_approval_view(outcome["approval"]))
        except web.HTTPError:
            raise
        except Exception as e:
            logger.error(f"[WebChannel] Approval decide error: {e}")
            return _error(str(e))
