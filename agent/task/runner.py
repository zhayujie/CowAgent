"""Background execution of tasks.

A single dispatcher thread moves queued tasks to running, up to
``max_concurrency`` at a time, and runs each on its own thread through the
normal ``agent_reply`` path in an isolated ``task_<id>`` session. Scheduled
runs are outside that limit: they start the moment they fire, as they did
before they ran here. A run ends in
one of: done, failed, waiting for an approval the run asked for, or straight
back in the queue when a decision arrived while it was still going.

A task found running at startup was cut off by the previous process: it goes
back to the queue with a note to check what was already done before carrying
on. Waiting tasks stay as they are.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from common import i18n
from common.log import logger

from agent.task import store as st
from agent.task.settings import task_settings

ORIGIN_CONTEXT_LIMIT = 1500
FOLLOW_CONTEXT_LIMIT = 800
RESULT_MEMORY_LIMIT = 4000
TASK_CHANNEL_TYPE = "task"
_POLL_SECONDS = 3.0
# Scheduled runs started per dispatcher pass; they are not held back by the
# concurrency limit, this only bounds a single pass.
_SCHEDULED_BATCH = 20
# How deep tasks may split (1: a task's run may split off tasks, those may
# not split again) and how many tasks one task may split off in all.
MAX_SPLIT_DEPTH = 1
MAX_SPLIT_CHILDREN = 20
# Origin fields that belong to the parent's own run, not to its split-offs.
_PARENT_ONLY_ORIGIN = ("follow_up", "trigger", "context_summary", "silent")


class TaskRunner:
    def __init__(self):
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active: Dict[int, str] = {}  # task id -> cancel token of its run
        self._scheduled: set = set()  # ids in _active that are scheduled runs
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            try:
                store = st.get_task_store()
                requeued = store.requeue_interrupted(
                    input_stored=_input_stored, recovery_note=_recovery_message,
                )
                if requeued:
                    logger.info(f"[Task] Re-queued {requeued} task(s) interrupted by the last shutdown")
            except Exception as e:
                logger.warning(f"[Task] Could not re-queue interrupted tasks: {e}")
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="task-runner")
            self._thread.start()
            logger.info("[Task] Runner started")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def is_active(self, task_id: int) -> bool:
        with self._lock:
            return task_id in self._active

    def cancel(self, task_id: int) -> None:
        """Stop the run of a task, if it has one in flight."""
        with self._lock:
            token = self._active.get(task_id)
        if not token:
            return
        try:
            from agent.protocol import get_cancel_registry

            get_cancel_registry().cancel_request(token)
        except Exception as e:
            logger.debug(f"[Task] Cancel signal for #{task_id} failed: {e}")

    def is_stopping(self, task_id: int) -> bool:
        """Whether the run in flight was told to stop (by the task or its reply)."""
        with self._lock:
            token = self._active.get(task_id)
        if not token:
            return False
        from agent.protocol import get_cancel_registry

        event = get_cancel_registry().get_event(token)
        return bool(event and event.is_set())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                store = st.get_task_store()
                # A follow-up can requeue a task while the previous worker is
                # still delivering its result. Let that worker release its
                # cancel key before another round takes over the same id.
                with self._lock:
                    scheduled = self._scheduled.copy()
                for task in store.claim_next(_SCHEDULED_BATCH, scheduled=True, exclude_ids=scheduled):
                    self._launch(task)
                with self._lock:
                    busy = self._active.keys() - self._scheduled
                free = task_settings()["max_concurrency"] - len(busy)
                for task in store.claim_next(free, scheduled=False, exclude_ids=busy):
                    self._launch(task)
            except Exception as e:
                logger.error(f"[Task] Dispatcher error: {e}")
            self._wake.wait(_POLL_SECONDS)
            self._wake.clear()

    def _launch(self, task: dict) -> None:
        try:
            self._start_worker(task)
        except Exception:
            # The rest of this batch is already RUNNING. Give each its turn
            # even if this worker could not start or recovery itself fails.
            logger.exception(f"[Task] Could not launch #{task['id']}")
            self._release_worker(task["id"])
            try:
                st.get_task_store().release_unstarted(task)
            except Exception:
                logger.exception(f"[Task] Could not release claim for #{task['id']}")

    def _release_worker(self, task_id: int) -> None:
        with self._lock:
            self._active.pop(task_id, None)
            self._scheduled.discard(task_id)

    def _start_worker(self, task: dict) -> None:
        agent_bridge = _get_bridge()
        agent_id = task.get("agent_id") or agent_bridge.agent_registry.default_agent_id
        token = f"task_{task['id']}_{uuid.uuid4().hex[:8]}"
        default_id = agent_bridge.agent_registry.default_agent_id
        cancel_key = agent_bridge._cancel_key(agent_id, token, default_id)
        with self._lock:
            self._active[task["id"]] = cancel_key
            if task.get("source") == st.SOURCE_SCHEDULE:
                self._scheduled.add(task["id"])

        def run():
            try:
                from agent.protocol import get_cancel_registry

                registry = get_cancel_registry()
                session_id = task.get("session_id") or st.task_session_id(task["id"])
                session_key = agent_bridge._cancel_key(agent_id, session_id, default_id)
                registry.register(cancel_key, session_id=session_key)
                try:
                    self._run(task, agent_id, token)
                finally:
                    registry.unregister(cancel_key)
            except Exception:
                logger.exception(f"[Task] Unhandled error in worker for #{task['id']}")
            finally:
                # A failed stop update or approval expiry must not tie up a slot.
                self._release_worker(task["id"])
                self._wake.set()

        threading.Thread(
            target=run, daemon=True,
            name=f"task-{task['id']}",
        ).start()

    def _run(self, task: dict, agent_id: str, token: str) -> None:
        task_id = task["id"]
        store = st.get_task_store()
        try:
            # Stops before registration are already in the store. Later stops
            # set the same event the bridge will get when it registers this run.
            current = store.get_task(task_id)
            if current is None or current["status"] != st.RUNNING:
                return
            task["run_id"] = uuid.uuid4().hex
            task["pending_input"], task["pending_display"] = store.take_pending_input(task_id, task["run_id"])
            self._find_member_chat(task)
            prompt = _build_prompt(task)
            logger.info(f"[Task] #{task_id} running (round {task.get('run_count')})")
            outcome = {}
            reply = _run_agent(task, agent_id, prompt, token, outcome)
            self._finish(task, reply, step_limit=outcome.get("step_limit", 0))
        except Exception as e:
            logger.error(f"[Task] #{task_id} crashed: {e}", exc_info=True)
            self._fail(task_id, str(e))
        finally:
            # However the run ended, a stop asked for while it ran is now done.
            if store.update_task(task_id, expect_status=[st.STOPPING],
                                 status=st.CANCELLED, finished_at=time.time()):
                # Approvals the round raised while winding down die with it.
                store.expire_for_task(task_id)
                logger.info(f"[Task] #{task_id} cancelled")

    @staticmethod
    def _find_member_chat(task: dict) -> None:
        """A member may have linked an account, or moved to another, since the
        task was set up."""
        from agent.task.targets import reroute

        origin = task.get("origin") or {}
        if not origin.get("notify_member"):
            return
        try:
            fresh = reroute(origin)
            if fresh != origin:
                st.get_task_store().update_task(task["id"], origin=fresh)
                task["origin"] = fresh
        except Exception as e:
            logger.warning(f"[Task] Could not look up who #{task['id']} is for: {e}")

    def _finish(self, task: dict, reply, step_limit: int = 0) -> None:
        from bridge.reply import ReplyType

        task_id = task["id"]
        if reply is None or reply.type == ReplyType.ERROR:
            current = st.get_task_store().get_task(task_id)
            if current and current["status"] == st.RUNNING:
                send_round_files(current.get("origin"), current, _split_files(reply)[1])
            self._fail(task_id, str(getattr(reply, "content", "") or "no reply"))
            return
        content = _reply_text(reply)
        quiet = False
        if (
            task.get("source") == st.SOURCE_SCHEDULE
            and not (task.get("origin") or {}).get("follow_up")
            and reply.type in (ReplyType.TEXT, ReplyType.TEXT_)
        ):
            from agent.tools.scheduler.integration import _is_empty_scheduled_content

            quiet = _is_empty_scheduled_content(content)
            if quiet:
                content = ""

        # The user stopped this reply, not the task: it is not delivered, and
        # the task waits for them to carry it on (complete_round decides).
        cancelled = bool(getattr(reply, "cancelled", False))
        step_error, kind = "", ""
        if step_limit and not cancelled:
            # A run cut off by the step limit has not done its work; the user
            # decides whether it goes on (a reply to the failure carries it on).
            # Where it stopped is the run's last reply, kept as its result.
            step_error = i18n.t(
                f"达到单次运行的步数上限（{step_limit} 步），任务没有做完。回复补充要求可以让它接着做。",
                f"Hit the per-run step limit ({step_limit} steps) before finishing. Reply to carry it on.",
            )
            kind = st.ERROR_STEP_LIMIT
        # Settled in the round's own transaction, so a follow-up or approval that
        # lands while it finishes is seen: queued input goes to the next round.
        task = st.get_task_store().complete_round(
            task_id, content, step_error, kind=kind, cancelled=cancelled, read_on_done=quiet,
        )
        if task is None:
            return  # cancelled or deleted while the round was running
        if task["status"] != st.DONE and not cancelled:
            send_round_files(task.get("origin"), task, _split_files(reply)[1])
        if task["status"] == st.DONE:
            logger.info(f"[Task] #{task_id} done")
            deliver_result(task, reply=reply)
        elif task["status"] == st.WAITING:
            logger.info(f"[Task] #{task_id} " + ("reply stopped, waiting for the user" if cancelled
                                                 else "waiting for approval"))
        elif task["status"] == st.FAILED:
            self._notify_failure(task, step_error)

    def _fail(self, task_id: int, error: str, kind: str = "", result: Optional[str] = None) -> None:
        # A failed run's approval cards are no longer actionable, so settle it
        # through complete_round: it expires them, keeps ``result`` (where a
        # step-limit cut stopped) and records ``error_kind`` in one transaction.
        task = st.get_task_store().complete_round(task_id, result=result, error=error, kind=kind)
        if task and task["status"] == st.FAILED:
            self._notify_failure(task, error)

    def _notify_failure(self, task: dict, error: str) -> None:
        if task.get("source") == st.SOURCE_SCHEDULE:
            _record_schedule_run(task, status="error", error=error)
        try:
            from agent.task.notify import notify_task_failed

            notify_task_failed(task, error)
        except Exception as e:
            logger.warning(f"[Task] Failure notice for #{task['id']} failed: {e}")


_bridge_ref = None


def _get_bridge():
    if _bridge_ref is not None:
        return _bridge_ref
    from bridge.bridge import Bridge

    return Bridge().get_agent_bridge()


def _reply_text(reply) -> str:
    """The text of a run's reply; files it produced are listed by path."""
    from bridge.reply import ReplyType

    if reply.type not in (ReplyType.FILE, ReplyType.IMAGE_URL, ReplyType.VIDEO_URL):
        return str(reply.content or "").strip()
    parts = [str(getattr(reply, "text_content", "") or "").strip()]
    for item in [reply] + list(getattr(reply, "extra_replies", None) or []):
        ref = str(item.content or "")
        if ref:
            parts.append(ref[len("file://"):] if ref.startswith("file://") else ref)
    return "\n".join(p for p in parts if p)


def _learning_note() -> str:
    """Asks a task to keep what the user's feedback teaches for later work."""
    return i18n.t(
        "用户在追问或审批中给出的要求、偏好或纠正，如果对以后的同类任务也有帮助，"
        "选择合适的方式记录下来（例如更新相关的技能、规则、记忆或知识）；一次性的、没有沉淀价值的不用记。",
        "When a follow-up or an approval brings a requirement, preference or correction that would "
        "also help later work of this kind, record it in whichever way fits (for example by updating "
        "the relevant skill, rule, memory or knowledge). Skip one-off details that are not worth keeping.",
    )


def _build_prompt(task: dict) -> str:
    """The message for this round: the brief on the first one, after that
    whatever the user decided in between."""
    from agent.task.notify import task_url_note

    pending = (task.get("pending_input") or "").strip()
    if task.get("run_count", 1) > 1 and pending:
        return pending
    if task.get("source") == st.SOURCE_SCHEDULE:
        from agent.tools.scheduler.integration import SCHEDULED_TASK_DIRECTIVE

        brief = SCHEDULED_TASK_DIRECTIVE + (
            "若任务描述要求某一步先征得用户同意，到那一步时调用 request_approval 请用户确认，然后结束本轮；"
            "请用户确认只能用 request_approval，不要通过发消息、邮件、命令行工具或其他机器人联系用户、等待回复。"
        )
        parts = [brief, f"任务描述：\n{task.get('prompt') or ''}", _learning_note()]
        if task_url_note(task):
            parts.append(task_url_note(task))
        if pending:
            parts.append(pending)
        return "\n\n".join(parts)
    brief = i18n.t(
        f"[后台任务 #{task['id']}] {task.get('title') or ''}\n"
        "你正在后台执行用户委托的任务，用户此刻不在线等待。请独立完成，直接产出最终结果"
        "（结果会原样转交给用户）；确实无法完成时，说明原因。不要中途向用户提问，"
        "除非任务内容或下面的确认节点要求先问用户：那时调用 request_approval 请用户确认，然后结束本轮。"
        "请用户确认只能用 request_approval，不要通过发消息、邮件、命令行工具或其他机器人联系用户。",
        f"[Background task #{task['id']}] {task.get('title') or ''}\n"
        "You are running a task the user handed off; they are not waiting online. Work it "
        "through on your own and produce the final result (it is passed to the user as is); if "
        "it cannot be done, say why. Do not stop to ask the user anything unless the task or the "
        "checkpoints below say to check with them first: then call request_approval and end the "
        "turn. Ask only through request_approval, never by messages, email, CLIs or other bots.",
    )
    context = (task.get("origin") or {}).get("context_summary") or ""
    parts = [brief]
    if context:
        parts.append(i18n.t("发起任务时的对话摘录：\n", "Excerpt of the conversation it came from:\n") + context)
    parts.append(i18n.t("任务内容：\n", "Task:\n") + (task.get("prompt") or ""))
    parts.append(_learning_note())
    if task_url_note(task):
        parts.append(task_url_note(task))
    from agent.task.checkpoints import brief_note

    note = brief_note(task.get("checkpoints") or [])
    if note:
        parts.append(note)
    if pending:
        parts.append(pending)
    return "\n\n".join(parts)


def _input_stored(task: dict, run_id: str) -> bool:
    """Opening a run alone does not mean its user message reached the transcript."""
    try:
        history = _get_bridge().get_conversation_store(task.get("agent_id") or None)
        return history.has_user_message_for_run(task["session_id"], run_id)
    except Exception as e:
        logger.warning(f"[Task] Could not verify input for #{task['id']}, retaining it: {e}")
        return False


def _recovery_message(task: dict) -> tuple:
    return _recovery_note(task), i18n.t("↻ 服务重启，继续执行", "↻ Service restarted, carrying on")


def _recovery_note(task: dict) -> str:
    """The next round's message for a task the last shutdown cut off. Its
    finished steps are in the session, but a first round may have stopped
    before any were stored, so that one carries its brief again."""
    note = i18n.t(
        "服务在执行这个任务时重启了，上一轮只保存了部分进度。继续之前先核对已经做过的事"
        "（文件、已发出的消息、对外的改动），已经完成的对外操作不要重复；然后把任务做完，给出最终结果。",
        "The service restarted while this task was running, so only part of the last round "
        "was saved. Before carrying on, check what is already done (files, messages sent, "
        "external changes) and do not repeat an external action that already completed; "
        "then finish the task and give the final result.",
    )
    if task.get("run_count", 1) > 1:
        return note
    return f"{_build_prompt({**task, 'run_count': 1, 'pending_input': ''})}\n\n{note}"


def _run_agent(task: dict, agent_id: str, prompt: str, token: str, outcome: dict = None):
    """Run one round. ``outcome`` gets ``step_limit`` when the run was cut off."""
    from agent.guest.contacts import created_by_admin
    from bridge.context import Context, ContextType
    from common.runtime_identity import identity_scope

    session_id = task.get("session_id") or st.task_session_id(task["id"])
    from agent.task.model import pin

    pin(task, session_id, agent_id)
    context = Context(ContextType.TEXT, prompt)
    context["session_id"] = session_id
    context["receiver"] = session_id
    context["agent_id"] = agent_id
    context["channel_type"] = TASK_CHANNEL_TYPE
    context["request_id"] = token
    if task.get("run_id"):
        context["run_id"] = task["run_id"]
    context["is_task"] = True
    context["task_id"] = str(task["id"])
    context["task_source"] = "task"
    permission_mode = (task.get("origin") or {}).get("permission_mode")
    if permission_mode:
        context["delegated_permission_mode"] = permission_mode
    if task.get("source") == st.SOURCE_SCHEDULE:
        # Lets the run end with nothing to report, as scheduled runs may.
        context["is_scheduled_task"] = True
    context["by_admin"] = created_by_admin(task.get("origin"))
    context["member_id"] = (task.get("origin") or {}).get("member_id") or ""
    context["display"] = _round_display(task, prompt)
    from agent.task.origin import serving_web_channel

    web = serving_web_channel()
    on_event = None
    if web is not None:
        try:
            on_event = web.open_background_stream(token, session_id, agent_id)
        except Exception as e:
            logger.debug(f"[Task] #{task['id']} runs without a live stream: {e}")
            web = None
    reply = None
    try:
        with identity_scope(agent_id=agent_id):
            reply = _get_bridge().agent_reply(prompt, context=context, on_event=on_event)
        if outcome is not None:
            outcome["step_limit"] = int(context.get("step_limit_reached") or 0)
        return reply
    finally:
        if web is not None:
            web.close_background_stream(token, _reply_text(reply) if reply is not None else "")


def _round_display(task: dict, prompt: str) -> str:
    """What the transcript shows for this round's message: the brief as the
    user wrote it, then whatever was sent in between."""
    shown = (task.get("pending_display") or "").strip()
    if task.get("run_count", 1) <= 1:
        return "\n\n".join(p for p in ((task.get("prompt") or "").strip(), shown) if p)
    if shown:
        return shown
    first = prompt.strip().splitlines()[0] if prompt.strip() else ""
    return first[:120]


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

def deliver_result(task: Optional[dict], reply=None) -> None:
    """Hand a finished task's result back to where it came from. ``reply`` is
    the final run's reply when there is one, so a scheduled run can deliver
    its files and images the way the scheduler always has."""
    if not task:
        return
    result = task.get("result") or ""
    origin = task.get("origin") or {}
    try:
        from agent.task.notify import can_quote_reply, done_text, notify_task_done, split_notice
        from agent.task.origin import is_deliverable, send_text_to_origin

        if task.get("source") == st.SOURCE_SCHEDULE:
            # A follow-up asked for on the board is read there; the schedule's
            # receiver already got this firing's result.
            if not origin.get("follow_up"):
                _deliver_scheduled(task, result, reply)
        else:
            _remember_in_origin(task, result)
            level = task.get("notify_level") or "all"
            if level == "all" and is_deliverable(origin):
                if origin.get("channel_type") == "web":
                    # An open chat shows it live; the stored copy covers the rest.
                    send_text_to_origin(origin, _web_result_text(task, result))
                else:
                    text = _split_files(reply)[0] if reply is not None else result
                    notice = done_text(task, text, quote_hint=can_quote_reply(task))
                    for part in split_notice(notice, origin.get("channel_type")):
                        send_text_to_origin(origin, part)
                    _send_files(origin, _split_files(reply)[1])
        notify_task_done(task, result)
    except Exception as e:
        logger.warning(f"[Task] Delivering result of #{task.get('id')} failed: {e}")


def _split_files(reply) -> tuple:
    """A reply as its words and, each a reply of its own, the files it carries."""
    from bridge.reply import Reply, ReplyType

    if reply is None:
        return "", []
    kinds = (ReplyType.FILE, ReplyType.IMAGE_URL, ReplyType.VIDEO_URL, ReplyType.IMAGE, ReplyType.VIDEO)
    words = getattr(reply, "text_content", "") if reply.type in kinds else reply.content
    files = []
    for item in [reply] + list(getattr(reply, "extra_replies", None) or []):
        if item.type not in kinds or not item.content:
            continue
        single = Reply(item.type, item.content)
        for key in ("file_type", "file_name"):
            if getattr(item, key, None):
                setattr(single, key, getattr(item, key))
        files.append(single)
    return str(words or "").strip(), files


def _send_files(origin: dict, files: list) -> None:
    """Each file is a message of its own, so one that cannot be sent does not
    hold up the rest."""
    from agent.task.origin import send_to_origin

    for item in files:
        send_to_origin(origin, item)


def send_round_files(origin: Optional[dict], task: dict, files: list) -> bool:
    """Send what a round has made when it stops short of a result (approval,
    failure, more input queued), ahead of the notice. False when nothing is
    pushed to this origin."""
    from agent.task.origin import is_deliverable

    origin = origin or {}
    if (not files or (task.get("notify_level") or "all") == "silent"
            or origin.get("channel_type") == "web" or not is_deliverable(origin)):
        return False
    _send_files(origin, files)
    return True


def _web_result_text(task: dict, result: str) -> str:
    from agent.task.notify import done_heading

    return f"{done_heading(task['id'], task.get('title') or '', link=True)}\n\n{result}"


def _remember_in_origin(task: dict, result: str) -> None:
    """Put the result into the conversation that asked for it, and any other
    that followed up, so a question there can build on it."""
    origin = task.get("origin") or {}
    followers = origin.get("followers") or []
    chats = [origin] + followers
    if not result:
        return
    remember = None
    for chat in chats:
        session_id = chat.get("session_id")
        if not session_id:
            continue
        try:
            remember = remember or getattr(_get_bridge(), "remember_task_output", None)
            if remember:
                remember(
                    session_id, task["id"], task.get("title") or "", result,
                    channel_type=chat.get("channel_type") or "",
                    agent_id=task.get("agent_id") or None,
                )
        except Exception as e:
            logger.warning(f"[Task] Could not write result of #{task['id']} back: {e}")
    if followers:
        st.get_task_store().clear_followers(task["id"])


def _schedule_of(task: dict) -> dict:
    """Describe this firing from the board task captured at handoff.

    The schedule may have been edited or removed while the task ran. Run
    history and conversation write-back must follow the same origin as delivery.
    """
    origin = task.get("origin") or {}
    return {
        "id": task.get("schedule_id"), "name": task.get("title"),
        "action": {
            "type": "agent_task", "channel_type": origin.get("channel_type"),
            "receiver": origin.get("receiver"), "notify_session_id": origin.get("session_id"),
            "instance_id": origin.get("instance_id"), "task_description": task.get("prompt"),
        },
    }


def _record_schedule_run(task: dict, status: str, error: str = "", output: str = "",
                         sched_task: Optional[dict] = None) -> str:
    """Log the firing in the scheduler's run history, as the old path did."""
    from agent.tools.scheduler import integration as sched

    sched_task = sched_task or _schedule_of(task)
    trigger = (task.get("origin") or {}).get("trigger") or "scheduled"
    run = sched._record_scheduler_run(sched_task, task.get("agent_id") or "", trigger=trigger,
                                      started_at=task.get("started_at") or task.get("created_at"))
    if run is None:
        return ""
    run_store, run_id = run
    extras = {"background_task_id": task["id"]}
    output = (output or "").strip()
    if output:
        if len(output) > sched._OUTPUT_PREVIEW_LIMIT:
            output = output[:sched._OUTPUT_PREVIEW_LIMIT].rstrip() + "…"
        extras["output_preview"] = output
    try:
        run_store.finish_run(run_id, status=status, error=error[:500], extras=extras)
    except Exception as e:
        logger.debug(f"[Task] Could not close scheduler run for #{task['id']}: {e}")
    return run_id


def _deliver_scheduled(task: dict, result: str, reply=None) -> None:
    """A scheduled run delivers its reply without a task heading, plus a record
    in the scheduler's run history."""
    from agent.task.origin import send_text_to_origin, send_to_origin
    from agent.tools.scheduler import integration as sched

    sched_task = _schedule_of(task)
    origin = dict(task.get("origin") or {}, schedule_task_id=sched_task.get("id") or "")
    # A stored result from an older runner can still contain the marker.
    if reply is None and sched._is_empty_scheduled_content(result):
        result = ""
    # No chat to send to: the result is read on the board and in the run history.
    kept = sched.is_console_only(sched_task.get("action"))
    delivered = False
    text, files = _split_files(reply) if reply is not None else (result, [])
    if result and not origin.get("silent") and not kept:
        if reply is None:
            delivered = send_text_to_origin(origin, result)
        elif origin.get("channel_type") == "web":
            delivered = send_to_origin(origin, reply)
        else:
            if text and files:
                delivered = send_text_to_origin(origin, text)
            else:
                delivered = send_to_origin(origin, reply)
                files = files[1:]
            _send_files(origin, files)
    ok = delivered or kept or not result or origin.get("silent")
    run_id = _record_schedule_run(
        task, status="done" if ok else "error",
        error="" if ok else "delivery failed",
        output=result if delivered or kept else "", sched_task=sched_task,
    )
    if delivered:
        sched._remember_delivered_output(
            _get_bridge(), sched_task, origin.get("channel_type") or "",
            text or (reply.content if reply is not None else result),
            task.get("agent_id") or "", run_id=run_id,
        )


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

_runner: Optional[TaskRunner] = None
_runner_lock = threading.Lock()


def get_runner() -> TaskRunner:
    global _runner
    if _runner is None:
        with _runner_lock:
            if _runner is None:
                _runner = TaskRunner()
    return _runner


def ensure_runner(agent_bridge=None) -> TaskRunner:
    """Start the runner if it is not going. Pass the bridge when calling from
    its own constructor, before ``Bridge`` can hand it out."""
    global _bridge_ref
    if agent_bridge is not None:
        _bridge_ref = agent_bridge
    runner = get_runner()
    if not runner.running:
        runner.start()
    return runner


def wake_runner() -> None:
    ensure_runner().wake()


def create_task(
    title: str,
    prompt: str,
    agent_id: str = "",
    source: str = st.SOURCE_MANUAL,
    origin: Optional[dict] = None,
    checkpoints: Optional[List[str]] = None,
    notify_level: str = "all",
    schedule_id: str = "",
    session_id: str = "",
    dedupe_key: str = "",
    parent_id: int = 0,
    model: str = "",
    provider: str = "",
) -> dict:
    """Create and queue a task. With ``dedupe_key`` the task already made for
    that key is returned instead, marked ``deduped``. ``model`` runs it on
    that model instead of its Agent's own, while the model can be used."""
    title = (title or "").strip() or ((prompt or "").strip().splitlines() or [""])[0][:40]
    task = st.get_task_store().create_task(
        title=title, prompt=prompt, agent_id=agent_id, source=source, origin=origin,
        checkpoints=checkpoints, notify_level=notify_level, schedule_id=schedule_id,
        session_id=session_id, dedupe_key=dedupe_key, parent_id=parent_id,
        model=model, provider=provider,
    )
    if task.get("deduped"):
        logger.info(f"[Task] #{task['id']} already exists for key {dedupe_key!r}")
        return task
    logger.info(f"[Task] #{task['id']} created ({source}): {title}")
    try:
        wake_runner()
    except Exception as e:
        if source != st.SOURCE_SCHEDULE:
            raise
        # The board already owns this firing. Propagating the wake error
        # would also run it inline, leaving the queued copy for a later poll.
        logger.warning(f"[Task] Schedule {schedule_id} queued as #{task['id']} but could not wake runner: {e}")
    return task


class SplitRefused(ValueError):
    """A task may not split off another one; the message says why."""


def task_depth(task: dict) -> int:
    """How many tasks up the chain of ``parent_id`` this one sits."""
    store = st.get_task_store()
    depth, seen = 0, {task.get("id")}
    parent_id = task.get("parent_id") or 0
    while parent_id and parent_id not in seen and depth <= MAX_SPLIT_DEPTH:
        seen.add(parent_id)
        depth += 1
        parent = store.get_task(parent_id)
        parent_id = (parent or {}).get("parent_id") or 0
    return depth


def split_task(parent: dict, title: str, prompt: str, dedupe_key: str,
               checkpoints: Optional[List[str]] = None, model: str = "") -> dict:
    """Split one item of ``parent``'s work off into a task of its own.

    The new task runs as the same Agent with the same permissions, on
    ``model`` or else the parent's, reports where the parent reports and is
    queued like any other. ``dedupe_key`` names the item, so splitting the
    same item off again (a schedule finding it on its next run, a retried
    parent) returns the task made the first time, marked ``deduped``.

    Raises:
        SplitRefused: the parent may not split (too deep, or too many already).
    """
    dedupe_key = (dedupe_key or "").strip()
    if not dedupe_key:
        raise SplitRefused("a key naming the item is required")
    if task_depth(parent) + 1 > MAX_SPLIT_DEPTH:
        raise SplitRefused("a task split off from another one cannot split again")
    store = st.get_task_store()
    origin = {k: v for k, v in (parent.get("origin") or {}).items() if k not in _PARENT_ONLY_ORIGIN}
    if parent.get("source") == st.SOURCE_SCHEDULE:
        # A schedule delivers its run's reply itself; each split-off item
        # reports its own result, unless the schedule is set to stay quiet.
        level = "silent" if (parent.get("origin") or {}).get("silent") else "all"
    else:
        level = parent.get("notify_level") or "all"
    if store.count_children(parent["id"]) >= MAX_SPLIT_CHILDREN:
        found = store.find_by_key(dedupe_key)
        if found is not None:
            found["deduped"] = True
            return found
        raise SplitRefused(
            f"task #{parent['id']} has already split off {MAX_SPLIT_CHILDREN} tasks, the most one task may"
        )
    model = (model or "").strip()
    return create_task(
        title=title, prompt=prompt, agent_id=parent.get("agent_id") or "",
        source=st.SOURCE_TASK, origin=origin, checkpoints=checkpoints,
        notify_level=level, dedupe_key=dedupe_key, parent_id=parent["id"],
        model=model or parent.get("model") or "",
        provider="" if model else parent.get("provider") or "",
    )


def cancel_task(task_id: int) -> bool:
    """Stop a task. A run in flight here is told to stop and the task shows
    as stopping until it has (``TaskRunner._run`` then marks it cancelled);
    one with nothing running is cancelled at once."""
    store = st.get_task_store()
    runner = get_runner()
    if runner.is_active(task_id) and store.update_task(
            task_id, expect_status=[st.RUNNING], status=st.STOPPING):
        store.expire_for_task(task_id)
        runner.cancel(task_id)
        logger.info(f"[Task] #{task_id} stopping")
        return True
    if not store.update_task(task_id, expect_status=[st.QUEUED, st.RUNNING, st.WAITING],
                             status=st.CANCELLED, finished_at=time.time()):
        task = store.get_task(task_id)
        return bool(task and task["status"] == st.STOPPING)
    store.expire_for_task(task_id)
    runner.cancel(task_id)
    logger.info(f"[Task] #{task_id} cancelled")
    return True


def reply_to_task(task_id: int, message: str, member=None,
                  conversation: Optional[dict] = None) -> Optional[str]:
    """Hand a task more instructions (from its detail view, a quoted notice or
    the conversation's task tool). Returns how it was
    taken: ``steer`` (read by the running round), ``queued`` (read when the
    next round starts) or ``reopened`` (a finished task carries on with its
    full context). ``member`` is who sent it, where the instance knows its
    people. ``conversation`` is the chat they asked from, which gets the
    result too."""
    message = (message or "").strip()
    store = st.get_task_store()
    task = store.get_task(task_id)
    if not message or task is None:
        return None
    from agent import members

    told = message
    if member is not None and members.has_members():
        # The round runs as whoever set the task up; someone else speaking up
        # is named to the Agent.
        if member.id != ((task.get("origin") or {}).get("member_id") or members.OWNER_ID):
            told = f"{member.name}: {message}"
    else:
        member = None
    excerpt = _chat_excerpt(conversation)
    if excerpt:
        # For the task only: its transcript shows the message as it was sent.
        told += i18n.t("\n\n[补充这条时的对话摘录]\n", "\n\n[Excerpt of the chat this came from]\n") + excerpt
    if conversation and conversation.get("session_id"):
        # Before the hand-over: the round may finish as soon as it has the input.
        store.note_follow_up(task_id, conversation)
    mode = _hand_over(store, task, told, message)
    if mode and member is not None:
        store.add_reply(task_id, member.id, message)
    return mode


def _hand_over(store, task: dict, message: str, display: str) -> Optional[str]:
    task_id, status = task["id"], task["status"]
    # A round told to stop drops steered input as it exits; queued input is
    # what complete_round carries on with.
    if status == st.RUNNING and not get_runner().is_stopping(task_id):
        try:
            from agent.protocol.steer import SteerStatus

            result = _get_bridge().steer_session(task["session_id"], message, task.get("agent_id") or None)
            if result.status == SteerStatus.ACCEPTED:
                return "steer"
        except Exception as e:
            logger.debug(f"[Task] Steering #{task_id} failed, queueing instead: {e}")
    # Steering can close just as the task becomes done, and any other status can
    # settle meanwhile too. Resolve its current status in the same transaction
    # that records the follow-up: a task that just finished, or whose reply the
    # user stopped, reopens for it; one still stopping takes nothing.
    mode = store.append_pending_input(task_id, message, display, reopen_finished=True)
    if mode == "reopened":
        wake_runner()
        logger.info(f"[Task] #{task_id} reopened with a follow-up")
    return mode


_UNSET: Any = object()


def configure_task(task_id: int, target: Any = _UNSET, checkpoints: Any = _UNSET,
                   approvers: Any = _UNSET, background: bool = True) -> Optional[dict]:
    """Change where a task reports (``target``: a directory entry, a member, or
    None for the console), what it checks with the user about, or who settles
    that (``approvers``: member ids, or [] for whoever set it up). Open approvals follow and are announced there, off the caller's thread unless
    ``background`` is False. Returns the task, or None."""
    from agent.task.checkpoints import normalize_checkpoints
    from agent.task.approval_route import approval_origin, moved as moved_route
    from agent.task.targets import apply_target

    store = st.get_task_store()
    task = store.get_task(task_id)
    if task is None:
        return None
    changes: Dict[str, Any] = {}
    if target is not _UNSET:
        changes["origin"] = apply_target(task.get("origin"), target)
    if approvers is not _UNSET:
        origin = dict(changes.get("origin") or task.get("origin") or {})
        origin.pop("approver", None)
        origin.pop("approvers", None)
        changes["origin"] = {**origin, "approvers": list(approvers)} if approvers else origin
    if checkpoints is not _UNSET:
        changes["checkpoints"] = normalize_checkpoints(checkpoints)
    if not changes:
        return task
    store.update_task(task_id, **changes)
    task = store.get_task(task_id)
    if "origin" in changes and store.pending_for_task(task_id):
        moved = store.retarget_pending(task_id, approval_origin(task.get("origin")), merge=moved_route)
        if moved and background:
            threading.Thread(target=_announce_moved, args=(moved, task), daemon=True,
                             name=f"task-retarget-{task_id}").start()
        elif moved:
            _announce_moved(moved, task)
    logger.info(f"[Task] #{task_id} settings changed: {', '.join(changes)}")
    return task


def _announce_moved(approvals: List[dict], task: dict) -> None:
    from agent.task.notify import notify_approval_pending

    for approval in approvals:
        try:
            notify_approval_pending(approval, task)
        except Exception as e:
            logger.warning(f"[Task] Re-sending approval #{approval['id']} failed: {e}")


def retry_task(task_id: int) -> bool:
    """Run a finished task again from its original brief."""
    store = st.get_task_store()
    task = store.get_task(task_id)
    if task is None or task["status"] not in st.FINISHED_STATUSES:
        return False
    origin = dict(task.get("origin") or {})
    origin.pop("follow_up", None)
    if not store.update_task(task_id, expect_status=st.FINISHED_STATUSES, status=st.QUEUED,
                             error="", error_kind="", result="", pending_input="", pending_display="",
                             run_count=0, finished_at=0, origin=origin):
        return False
    _clear_task_session(task)
    wake_runner()
    return True


def delete_task(task_id: int) -> bool:
    store = st.get_task_store()
    task = store.get_task(task_id)
    if task is None:
        return False
    if task["status"] in st.ACTIVE_STATUSES:
        cancel_task(task_id)
    _clear_task_session(task)
    return store.delete_task(task_id)


def _clear_task_session(task: dict) -> None:
    if not st.task_id_from_session(task.get("session_id") or ""):
        return  # a schedule's shared session outlives any one firing
    agent_bridge = _get_bridge()
    agent_id = task.get("agent_id") or None
    try:
        agent_bridge.clear_session(task.get("session_id"), agent_id=agent_id)
        agent_bridge.get_conversation_store(agent_id).clear_session(task.get("session_id"))
    except Exception as e:
        logger.debug(f"[Task] Could not clear session of #{task.get('id')}: {e}")


def _schedule_busy(store, schedule_id: str) -> bool:
    """Whether an earlier firing of the schedule is still going. One whose
    reply the user stopped is not: it waits only on them, in a session of its
    own, and can be carried on while later firings run."""
    if store.count_tasks(statuses=[st.QUEUED, st.RUNNING, st.STOPPING], schedule_id=schedule_id):
        return True
    waiting = [t["id"] for t in store.list_tasks(statuses=[st.WAITING], schedule_id=schedule_id, limit=1000)]
    return bool(waiting) and bool(store.tasks_awaiting_approval(waiting))


def handoff_scheduled_task(sched_task: dict, agent_id: str, trigger: str = "scheduled") -> bool:
    """Turn one firing of an ``agent_task`` schedule into a task. Returns
    False to leave the scheduler on its old path."""
    from agent.task.origin import origin_from_scheduled_action

    action = sched_task.get("action") or {}
    description = action.get("task_description") or ""
    if not description:
        return False
    schedule_id = str(sched_task.get("id") or "")
    store = st.get_task_store()
    if schedule_id and _schedule_busy(store, schedule_id):
        # The scheduler never overlapped two runs of one schedule; a firing
        # that lands while the last one is still going is skipped.
        logger.info(f"[Task] Schedule {schedule_id}: previous run still in progress, skipping this firing")
        return True
    origin = origin_from_scheduled_action(action, agent_id)
    origin["trigger"] = trigger
    # Every firing is a task of its own and starts clean: what a schedule
    # carries from one run to the next lives in its description and files.
    create_task(
        title=sched_task.get("name") or description[:40],
        prompt=description,
        agent_id=agent_id,
        source=st.SOURCE_SCHEDULE,
        origin=origin,
        notify_level="action_only",
        schedule_id=schedule_id,
        model=action.get("model") or "",
        provider=action.get("provider") or "",
    )
    return True


def origin_context_summary(messages, limit: int = ORIGIN_CONTEXT_LIMIT) -> str:
    """The last few text turns of a conversation, newest kept, within ``limit``,
    then the files that came up in them."""
    lines = []
    for msg in reversed(list(messages or [])[-12:]):
        role = msg.get("role")
        content = msg.get("content")
        if isinstance(content, list):
            text = " ".join(
                b.get("text", "") for b in content
                if isinstance(b, dict) and b.get("type") == "text"
            )
        else:
            text = str(content or "")
        text = " ".join(text.split())
        if not text or role not in ("user", "assistant"):
            continue
        who = i18n.t("用户", "User") if role == "user" else i18n.t("助手", "Assistant")
        lines.append(f"{who}: {text[:400]}")
        if sum(len(x) for x in lines) > limit:
            break
    summary = "\n".join(reversed(lines))[-limit:]
    files = _attachments_in(list(messages or [])[-12:])
    if files:
        summary += "\n" + i18n.t("对话中的附件：", "Attachments in the conversation: ") + " ".join(files)
    return summary


# How channels and the console write an attached file into a message.
_ATTACHED_RE = re.compile(r"\[(?:图片|文件|视频|文件夹): [^\]\n]+\]")


def _attachments_in(messages, limit: int = 10) -> list:
    """Files the user attached or the Agent sent, newest last. Read from the
    whole text, which the excerpt's clipping would cut paths from."""
    found = []
    for msg in messages:
        content = msg.get("content")
        blocks = content if isinstance(content, list) else [{"type": "text", "text": str(content or "")}]
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                found += _ATTACHED_RE.findall(block.get("text") or "")
            elif block.get("type") == "tool_use" and block.get("name") == "send":
                path = (block.get("input") or {}).get("path")
                if path:
                    found.append(f"[{i18n.t('文件', 'file')}: {path}]")
    return list(dict.fromkeys(found))[-limit:]


def _chat_excerpt(conversation: Optional[dict]) -> str:
    """What was just said in the chat a follow-up came from, so "as we said"
    means something to the task. "" when it cannot be read."""
    session_id = (conversation or {}).get("session_id")
    if not session_id:
        return ""
    try:
        bridge, agent_id = _get_bridge(), conversation.get("agent_id") or None
        agent = bridge.get_cached_agent(session_id, agent_id=agent_id)
        if agent is not None:
            with agent.messages_lock:
                messages = list(agent.messages)
        else:
            messages = bridge.get_conversation_store(agent_id).load_messages(session_id, max_turns=4)
        return origin_context_summary(messages, FOLLOW_CONTEXT_LIMIT)
    except Exception as e:
        logger.debug(f"[Task] No excerpt for the follow-up: {e}")
        return ""
