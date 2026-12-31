"""task: let a conversation run and manage its background tasks."""

from typing import Any, Dict

from agent.task.runner import MAX_SPLIT_CHILDREN
from agent.tools.base_tool import BaseTool, ToolResult
from common import i18n
from common.log import logger

ACTIONS = ("list", "get", "create", "follow", "cancel", "delete")

_INTRO = (
    "Manage this conversation's background tasks: work that runs on its own, apart "
    "from this chat, and sends its result back here when it finishes. A task's status "
    "changes outside this chat, so when the user asks how one is going, check it with "
    "list or get instead of answering from earlier messages.\n\n"
    "Actions:\n"
    "- list: this conversation's unfinished tasks and those finished in the last 6 hours.\n"
    "- get (task_id): one task in detail: times, what it is waiting on, its latest "
    "steps while running, and its result or error once finished. It reads any of this "
    "conversation's tasks, however long ago it ended: when the user names a number, "
    "get it even if list does not show it.\n"
)
_CREATE = (
    "- create (title, prompt): start a task for long-running work, or for waiting on "
    "something you don't control before acting on it, so this chat is not blocked; also "
    "whenever the user asks for background work. Not for work you can finish right now in "
    "this reply; waiting does not count as that. For a set time or a repeat, use the "
    "scheduler instead; for background work, use this, not a one-off scheduled job, and "
    "put any check-ins the user wants in `checkpoints` rather than in the brief. The task "
    "cannot see this chat, so `prompt` must be a complete, "
    "self-contained brief: goal, inputs (paths, links, names), constraints and the "
    "expected output.\n"
)
_SPLIT = (
    "- create inside a background task (title, prompt, key): split the work into separate "
    "tasks, one per item it is about (an issue, a pull request, an email), so each runs and "
    "reports on its own. `key` names the item, e.g. \"github:owner/repo#123\": an item whose "
    "key already has a task is not created again and its existing task is returned, so going "
    "over the same list again is safe. Add a version to the key (\"github:owner/repo#123@<head "
    "sha>\") when an item that changed should be handled again. Each `prompt` must stand on "
    "its own. A task can split off at most {limit} tasks, and those cannot split further."
)
_SPLIT_ONLY = " This is the only action available inside a background task.\n"
_IN_TASK = "Actions available inside this background task:\n"
_END_SCHEDULE = (
    "- end_schedule: in a run of a schedule, stop the schedule from running again. Only "
    "when its brief says to stop once something happens and that has now happened.\n"
)
_MANAGE = (
    "- follow (task_id, message): pass the user's new instruction to an existing task, "
    "e.g. \"add a chart to #3\". A running task reads it after its current step and a "
    "finished one carries on with its full context.\n"
    "- cancel (task_id): stop a task the user wants stopped. If they would rather have "
    "it done here (\"do it now\", \"直接做\"), cancel it and do the work in this reply.\n"
    "- delete (task_id): remove a task and its record; only when the user explicitly "
    "asks to delete it.\n\n"
    "When the user is talking about an existing task, act on that task with follow or "
    "cancel; do not do its work here yourself or create a new task for it. A message "
    "quoting a task's notice (\"【任务 #3 …】\", \"[Task #3 …]\", or an approval card naming "
    "task #3) is about that task, though a question about the result can just be "
    "answered. If it is unclear which task they mean, ask. After {after}, tell the "
    "user in one sentence what happens next and end the turn."
)
_CREATE_PARAMS = {
    "title": {
        "type": "string",
        "description": "For create: short title shown on the task board (under 30 characters).",
    },
    "prompt": {
        "type": "string",
        "description": "For create: the complete brief, written for someone who has not seen this conversation: "
                       "what is wanted, what has already been decided or ruled out here, and the paths of files it needs.",
    },
    "checkpoints": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "For create: points where the task must stop and check with the user before "
            "going on, in the user's words, e.g. [\"show me the PR summary before merging\"]. "
            "Only those the user asked for."
        ),
    },
    "key": {
        "type": "string",
        "description": (
            "For create inside a background task (required there): a stable name for the item "
            "the new task handles, e.g. \"github:owner/repo#123\"."
        ),
    },
    "notify_to": {
        "type": "string",
        "description": (
            "For create: only when the user names somewhere else for the result and approvals, "
            "e.g. \"飞书\", \"产品群\", \"Feishu Alice\". Leave empty to report back here."
        ),
    },
    "model": {
        "type": "string",
        "description": "For create: only when the user names a model to run the task on. Leave empty for the Agent's own.",
    },
}


def follow_text(mode, tid: int):
    """What the user is told after the instruction reached the task, by how
    ``reply_to_task`` took it; None when it did not."""
    text = _follow_line(mode, tid)
    if not text:
        return None
    from agent.task import store as st
    from agent.task.notify import noted_heading

    task = st.get_task_store().get_task(tid) or {}
    return f"{noted_heading(tid, task.get('title') or '')}\n{text}"


def _follow_line(mode, tid: int):
    if mode == "steer":
        return i18n.t(f"已补充给正在执行的任务 #{tid}。", f"Passed on to task #{tid}, which is running.")
    if mode == "queued":
        return i18n.t(f"已记下，任务 #{tid} 接着做时会一并处理。",
                      f"Noted; task #{tid} takes it up when it carries on.")
    if mode == "reopened":
        return i18n.t(f"任务 #{tid} 接着处理中，完成后结果会发回这个对话。",
                      f"Task #{tid} is carrying on; its result will be sent back to this conversation.")
    return None


def _model_note(model: str) -> str:
    """Tells the caller when the model it named cannot be used here."""
    if not model:
        return ""
    from agent.task.model import available_models, resolve

    if resolve(model):
        return ""
    names = ", ".join(n for g in available_models() for n in g.get("models") or [])[:300]
    return (f"\nModel \"{model}\" is not available here, so the task runs on the Agent's own model."
            + (f" Available: {names}." if names else ""))


def created_display(task: Dict[str, Any]) -> str:
    """What the chat shows for a started task; the web UI turns it into a card."""
    from agent.task.notify import task_link

    return i18n.t(
        f"已转到后台执行：{task_link(task)}",
        f"Running in the background: {task_link(task)}",
    )


def _is_background(context) -> bool:
    return context is not None and bool(context.get("is_task") or context.get("is_scheduled_task"))


def _is_schedule_run(context) -> bool:
    """A run the task runner started for a schedule's firing."""
    return bool(context and context.get("is_scheduled_task") and context.get("task_id"))


class TaskTool(BaseTool):
    """With chat creation off a conversation still reads and acts on existing
    tasks; ``create`` just drops out of what the model is shown there."""

    name: str = "task"

    def __init__(self, config: dict = None):
        self.config = config or {}

    def _offers_create(self) -> bool:
        agent = getattr(self, "context", None)
        if _is_background(getattr(agent, "_current_context", None)):
            return True
        from agent.task.settings import chat_create_enabled

        return chat_create_enabled()

    def _run_context(self):
        return getattr(getattr(self, "context", None), "_current_context", None)

    @property
    def description(self) -> str:
        context = self._run_context()
        split = _SPLIT.format(limit=MAX_SPLIT_CHILDREN)
        if _is_background(context):
            return _IN_TASK + split + "\n" + (_END_SCHEDULE if _is_schedule_run(context) else "")
        if self._offers_create():
            return _INTRO + _CREATE + split + _SPLIT_ONLY + _MANAGE.format(after="create or follow")
        return _INTRO + _MANAGE.format(after="follow")

    @property
    def params(self) -> dict:
        context = self._run_context()
        if _is_background(context):
            actions = ["create"] + (["end_schedule"] if _is_schedule_run(context) else [])
            return {
                "type": "object",
                "properties": {"action": {"type": "string", "enum": actions}, **_CREATE_PARAMS},
                "required": ["action"],
            }
        can_create = self._offers_create()
        actions = [a for a in ACTIONS if can_create or a != "create"]
        return {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": actions},
                "task_id": {
                    "type": "integer",
                    "description": "The task number, e.g. 3 for #3. For get, follow, cancel and delete.",
                },
                **(_CREATE_PARAMS if can_create else {}),
                "message": {
                    "type": "string",
                    "description": "For follow: the user's instruction for the task, in full, with any conclusion "
                                   "reached here and the paths of files it refers to.",
                },
            },
            "required": ["action"],
        }

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        context = getattr(self.context, "_current_context", None)
        action = str(args.get("action") or "").strip()
        if _is_background(context):
            if action == "create" and context.get("task_id"):
                return self._split(args, context)
            if action == "end_schedule" and _is_schedule_run(context):
                return self._end_schedule(context)
            return ToolResult.fail("Error: a background run can only split off tasks (create with a key)")
        if action not in ACTIONS:
            return ToolResult.fail(f"Error: action must be one of {', '.join(ACTIONS)}")
        if action == "list":
            return self._list(context)
        if action == "create":
            if not self._offers_create():
                return ToolResult.fail(i18n.t(
                    "对话中创建后台任务已关闭，请直接在这次回复里完成。",
                    "Creating background tasks from a conversation is turned off; do the work in this reply.",
                ))
            return self._create(args, context)
        task = self._own_task(args.get("task_id"), context)
        if isinstance(task, ToolResult):
            return task
        if context is not None and context.get("task_refs") is not None:
            context["task_refs"].add(task["id"])
        if action == "get":
            from agent.task.overview import task_detail

            return ToolResult.success(task_detail(task))
        if action == "follow":
            return self._follow(task, str(args.get("message") or "").strip())
        if action == "cancel":
            return self._cancel(task)
        return self._delete(task)

    def _list(self, context) -> ToolResult:
        from agent.task import overview

        tasks = overview.conversation_tasks(overview.conversation_of(context))
        if not tasks:
            return ToolResult.success(i18n.t(
                "这个对话没有进行中的任务，6 小时内也没有结束的。更早的任务可以用 get 按编号查。",
                "This conversation has no unfinished task and none finished in the last 6 hours. "
                "An older one can still be read with get and its number.",
            ))
        return ToolResult.success("\n".join(overview.task_lines(tasks)))

    def _own_task(self, raw_id, context):
        """The task the call names, if this conversation may act on it. The
        console sees every task on its board; a chat only its own."""
        from agent.task import overview
        from agent.task import store as st

        try:
            task_id = int(str(raw_id).strip().lstrip("#"))
        except (TypeError, ValueError):
            return ToolResult.fail("Error: task_id is required and must be a number")
        task = st.get_task_store().get_task(task_id)
        conversation = overview.conversation_of(context)
        if not task or (conversation.get("channel_type") != "web"
                        and not overview.belongs_to(task, conversation)):
            return ToolResult.fail(i18n.t(
                f"没有找到这个对话的任务 #{task_id}。",
                f"No task #{task_id} in this conversation.",
            ))
        return task

    def _create(self, args: Dict[str, Any], context) -> ToolResult:
        from agent.task import store as st
        from agent.task.checkpoints import normalize_checkpoints
        from agent.task import targets
        from agent.guest.contacts import is_admin_turn
        from agent.task.origin import origin_from_context
        from agent.task.runner import create_task, origin_context_summary

        title = str(args.get("title") or "").strip()
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return ToolResult.fail("Error: prompt is required for create")
        agent = self.context
        origin = origin_from_context(context)
        origin["by_admin"] = is_admin_turn(context)
        # The task runs in its own session, which has no prefs: without this it
        # would get the global mode, possibly more than this conversation has.
        if getattr(agent, "permission_mode", None):
            origin["permission_mode"] = agent.permission_mode
        try:
            with agent.messages_lock:
                messages = list(agent.messages)
            origin["context_summary"] = origin_context_summary(messages)
        except Exception as e:
            logger.debug(f"[task] No conversation excerpt: {e}")

        notify_to = str(args.get("notify_to") or "").strip()
        target = targets.find_target(notify_to) if notify_to else None
        if target is not None:
            origin = targets.apply_target(origin, target)
        checkpoints = normalize_checkpoints(args.get("checkpoints"))

        agent_id = str(getattr(agent, "_current_agent_id", "") or origin.get("agent_id") or "")
        model = str(args.get("model") or "").strip()
        task = create_task(
            title=title[:60],
            prompt=prompt,
            agent_id=agent_id,
            source=st.SOURCE_CHAT,
            origin=origin,
            checkpoints=checkpoints,
            model=model,
        )
        if target is not None:
            where = targets.describe(task.get("origin"))["label"]
            dest_zh, dest_en = f"发到「{where}」", f"sent to \"{where}\""
        else:
            dest_zh, dest_en = "发回这个对话", "sent back to this conversation"
        text = i18n.t(
            f"已创建后台任务 #{task['id']}「{task['title']}」，完成后结果会{dest_zh}。"
            "现在用一句话回复用户：说清楚要做的具体事情和完成后会拿到什么，并带上任务编号，"
            f"例如「好的，后台整理本周周报，完成后发给你（#{task['id']}）」。然后结束本轮，不要自己再做这件事。",
            f"Background task #{task['id']} \"{task['title']}\" is created; its result will be "
            f"{dest_en}. Reply to the user in one sentence naming the concrete "
            "work and what they will get when it is done, with the task number, e.g. \"Sure, I'll "
            f"put together this week's report in the background and send it to you (#{task['id']}).\" "
            "Then end this turn; do not do the work yourself as well.",
        )
        if checkpoints:
            labels = i18n.t("；", "; ").join(checkpoints)
            text += i18n.t(f"\n这些地方会先请用户确认：{labels}。可以顺带告诉用户。",
                           f"\nIt will check with the user at: {labels}. You may mention this.")
        text += _model_note(model)
        from agent.task.notify import created_heading, task_url_note

        if origin.get("channel_type") not in ("", "web"):
            heading = created_heading(task["id"], task["title"])
            text += i18n.t(f"\n回复的第一行原样写：{heading}", f"\nStart the reply with this exact line: {heading}")
        if task_url_note(task):
            text += "\n" + task_url_note(task)
        if notify_to and target is None:
            known = "、".join(targets.describe(targets.apply_target({}, t))["label"]
                             for t in targets.list_targets()[:8])
            text += i18n.t(
                f"\n没能确定「{notify_to}」是哪个会话，结果仍会发回这个对话。告诉用户这一点，"
                + (f"并说明可选的有：{known}；" if known else "并说明需要先在那个渠道给机器人发一条消息；")
                + "用户也可以在任务详情里修改「通知到」。",
                f"\nCould not tell which chat \"{notify_to}\" means, so the result still comes back "
                "here. Tell the user, "
                + (f"listing the options: {known}; " if known else
                   "and that they need to message the bot in that channel first; ")
                + "they can also change \"Notify\" in the task's details.",
            )
        return ToolResult.success(text, display=created_display(task))

    def _split(self, args: Dict[str, Any], context) -> ToolResult:
        from agent.task import store as st
        from agent.task.checkpoints import normalize_checkpoints
        from agent.task.runner import SplitRefused, split_task

        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return ToolResult.fail("Error: prompt is required for create")
        try:
            parent = st.get_task_store().get_task(int(context.get("task_id")))
        except (TypeError, ValueError):
            parent = None
        if parent is None:
            return ToolResult.fail("Error: the task this run belongs to is gone")
        model = str(args.get("model") or "").strip()
        try:
            task = split_task(
                parent, title=str(args.get("title") or "").strip()[:60], prompt=prompt,
                dedupe_key=str(args.get("key") or ""),
                checkpoints=normalize_checkpoints(args.get("checkpoints")),
                model=model,
            )
        except SplitRefused as e:
            return ToolResult.fail(f"Error: {e}")
        if task.get("deduped"):
            from agent.task.overview import task_line

            return ToolResult.success(
                f"Not created: this key already has task {task_line(task)}. Move on to the next item.",
                display=created_display(task),
            )
        return ToolResult.success(
            f"Created task #{task['id']} \"{task['title']}\"; it runs and reports on its own. "
            "Do not do its work in this run." + _model_note(model),
            display=created_display(task),
        )

    def _end_schedule(self, context) -> ToolResult:
        """Turn off the schedule this run fired from. The schedule comes from the
        run's own record, never from the model, and is only disabled: it stays
        listed and the user can turn it back on."""
        from agent.task import store as st
        from agent.tools.scheduler.integration import get_task_store

        try:
            run = st.get_task_store().get_task(int(context.get("task_id")))
        except (TypeError, ValueError):
            run = None
        schedule_id = (run or {}).get("schedule_id") or ""
        if not run or run.get("source") != st.SOURCE_SCHEDULE or not schedule_id:
            return ToolResult.fail("Error: this run does not belong to a schedule")
        sched_store = get_task_store()
        schedule = sched_store.get_task(schedule_id) if sched_store else None
        if not schedule:
            return ToolResult.fail("Error: the schedule this run belongs to no longer exists")
        name = schedule.get("name") or schedule_id
        if (schedule.get("schedule") or {}).get("type") == "once":
            return ToolResult.success(f"Schedule \"{name}\" runs only once; there is nothing to end.")
        if not schedule.get("enabled", True):
            return ToolResult.success(f"Schedule \"{name}\" is already turned off.")
        sched_store.enable_task(schedule_id, False)
        logger.info(f"[task] Run #{run['id']} ended schedule {schedule_id}")
        return ToolResult.success(
            f"Schedule \"{name}\" is turned off and will not run again; the user can turn it "
            "back on. Say in your result that it has ended."
        )

    def _follow(self, task: dict, message: str) -> ToolResult:
        from agent.members import member_of
        from agent.task import store as st
        from agent.task.notify import task_link
        from agent.task.runner import reply_to_task

        if not message:
            return ToolResult.fail("Error: message is required for follow")
        if task.get("source") == st.SOURCE_SCHEDULE:
            return ToolResult.fail(i18n.t(
                f"任务 #{task['id']} 是定时任务的一次执行，它的后续结果不会发回这里。"
                "要改以后每次的执行内容，请修改对应的定时任务。",
                f"Task #{task['id']} is one run of a schedule; what it does next is not sent "
                "back here. To change future runs, edit the schedule instead.",
            ))
        from agent.task.overview import conversation_of

        context = self._run_context()
        mode = reply_to_task(task["id"], message, member_of(context), conversation_of(context))
        text = follow_text(mode, task["id"])
        if not text:
            return ToolResult.fail(i18n.t(
                f"任务 #{task['id']} 现在没能接收这条补充，请稍后再试。",
                f"Task #{task['id']} could not take this instruction right now; try again shortly.",
            ))
        return ToolResult.success(
            text + i18n.t("用一句话告诉用户，然后结束本轮。", " Tell the user in one sentence and end this turn."),
            display=f"{task_link(task)} ← {message[:80]}",
        )

    def _cancel(self, task: dict) -> ToolResult:
        from agent.task import store as st
        from agent.task.runner import cancel_task

        if task["status"] not in st.ACTIVE_STATUSES:
            return ToolResult.success(i18n.t(
                f"任务 #{task['id']} 已经结束，不需要停止。",
                f"Task #{task['id']} has already finished; nothing to stop.",
            ))
        if not cancel_task(task["id"]):
            return ToolResult.fail(i18n.t(f"没能停止任务 #{task['id']}。", f"Could not stop task #{task['id']}."))
        current = st.get_task_store().get_task(task["id"])
        if current and current["status"] == st.STOPPING:
            return ToolResult.success(i18n.t(
                f"任务 #{task['id']} 正在停止，当前这一步结束后会完全停止。",
                f"Task #{task['id']} is stopping; it stops fully once its current step ends.",
            ))
        return ToolResult.success(i18n.t(f"已停止任务 #{task['id']}。", f"Task #{task['id']} is stopped."))

    def _delete(self, task: dict) -> ToolResult:
        from agent.task.runner import delete_task

        if not delete_task(task["id"]):
            return ToolResult.fail(i18n.t(f"没能删除任务 #{task['id']}。", f"Could not delete task #{task['id']}."))
        return ToolResult.success(i18n.t(f"已删除任务 #{task['id']}。", f"Task #{task['id']} is deleted."))
