"""
Scheduler tool for creating and managing scheduled tasks
"""

import uuid
from datetime import datetime, timedelta
from typing import Optional

from croniter import croniter
from common.timezone import configured_timezone, get_configured_timezone_name
from agent.tools.scheduler.time_utils import (
    display_local,
    format_scheduled_time,
    next_cron_occurrence,
    parse_scheduled_time,
    resolve_timezone,
    scheduled_reference_time,
    task_timezone,
    utc_now,
)

from agent.guest.contacts import created_by_admin, is_admin_turn
from agent.task.origin import origin_from_context
from agent.tools.base_tool import BaseTool, ToolResult
from bridge.context import Context
from common import i18n
from common.log import logger

SCHEDULE_LINK_PREFIX = "#schedule-"


class _SchedulerError(str):
    """A refused operation, retaining the helpers' existing text interface."""


class _SchedulerText(str):
    """A successful operation's text, with what the chat shows for it."""

    display = None


def schedule_display(task_id: str, name: str, updated: bool = False) -> str:
    """What the chat shows for a created or changed task; clients turn the
    link into a card the user can pause or edit it from."""
    title = (name or "").replace("[", "(").replace("]", ")")
    link = f"[{title}]({SCHEDULE_LINK_PREFIX}{task_id})"
    if updated:
        return i18n.t(f"已修改定时任务：{link}", f"Scheduled task updated: {link}")
    return i18n.t(f"已创建定时任务：{link}", f"Scheduled task created: {link}")


def _with_display(text: str, task_id: str, name: str, updated: bool = False) -> _SchedulerText:
    result = _SchedulerText(text)
    result.display = schedule_display(task_id, name, updated)
    return result


class SchedulerTool(BaseTool):
    """
    Tool for managing scheduled tasks (reminders, notifications, etc.)
    """
    
    name: str = "scheduler"
    description: str = (
        "创建、查询和管理定时任务（提醒、周期性任务等）。\n\n"
        "用于安排需要延后或周期执行的事项。除用户明确要求的提醒和周期任务外，"
        "对于当前无法完成、需要稍后重试或需要长周期反复检查的事项，也可主动创建。\n\n"
        "使用方法：\n"
        "- 创建：action='create', name='任务名', message/ai_task='内容', schedule_type='once/interval/cron', schedule_value='...'\n"
        "- 查询：action='list' / action='get', task_id='任务ID'\n"
        "- 修改：action='update', task_id='任务ID'，只传要改的字段（name / ai_task 或 message / schedule_type+schedule_value）\n"
        "- 管理：action='delete/enable/disable', task_id='任务ID'\n\n"
        "每次执行都从空白上下文开始，看不到创建它的对话，也看不到之前的执行。"
        "用户要求以后的执行按新要求来时，用 update 改任务本身，不要只在对话里答应。\n\n"
        "调度类型：\n"
        "- once: 一次性任务，支持相对时间(+5s,+10m,+1h,+1d)或ISO时间\n"
        "- interval: 固定间隔(秒)，如3600表示每小时\n"
        "- cron: cron表达式，如'0 8 * * *'表示每天8点\n\n"
        "注意：'X秒后'用once+相对时间，'每X秒'用interval\n"
        "For Web cross-channel delivery, call action='list_recipients' first, "
        "then create a task (fixed message or ai_task) using the returned channel_type and receiver."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "list", "list_recipients", "get", "update", "delete", "enable", "disable"],
                "description": "操作类型: create(创建), list(列表), get(查询), update(修改), delete(删除), enable(启用), disable(禁用)"
            },
            "task_id": {
                "type": "string",
                "description": "任务ID (用于 get/update/delete/enable/disable 操作)"
            },
            "name": {
                "type": "string",
                "description": "任务名称 (用于 create/update 操作)"
            },
            "message": {
                "type": "string",
                "description": "固定消息内容 (与ai_task二选一)"
            },
            "ai_task": {
                "type": "string",
                "description": (
                    "任务描述 (与message二选一)，描述到点时需要 Agent 执行的任务，例如执行什么操作、交付什么内容，"
                    "无需重复声明调度时间（由 schedule 决定）。"
                    "执行时看不到当前对话和之前的执行，描述需自包含，写清执行所需的信息和用户提过的要求。"
                    "达成某个条件后就不再需要执行的，写明该条件，执行时会自行结束任务。"
                )
            },
            "schedule_type": {
                "type": "string",
                "enum": ["cron", "interval", "once"],
                "description": "调度类型 (用于 create/update 操作): cron(cron表达式), interval(固定间隔秒数), once(一次性)"
            },
            "schedule_value": {
                "type": "string",
                "description": "调度值: cron表达式/间隔秒数/时间(+5s,+10m,+1h或ISO格式)"
            },
            "silent": {
                "type": "boolean",
                "default": False,
                "description": "Silent mode (default false): when true, the task runs normally but its result is not pushed. Set true only when the user explicitly says they don't need the result; reminder, notification and broadcast tasks must keep it false"
            },
            "channel_type": {
                "type": "string",
                "description": "Target channel type for a Web-created cross-channel task. Use list_recipients first."
            },
            "instance_id": {
                "type": "string",
                "description": "The specific channel instance the recipient belongs to, as returned by list_recipients. Required when a channel type runs more than one instance; the same receiver on two instances is two different targets. Omit for a single-instance channel."
            },
            "timezone": {
                "type": "string",
                "description": "Optional IANA timezone (e.g. Asia/Shanghai) used for cron wall-clock times and naive ISO timestamps"
            },
            "receiver": {
                "type": "string",
                "description": "Trusted target receiver returned by list_recipients. It cannot be an arbitrary user ID."
            },
        },
        "required": ["action"]
    }
    
    def __init__(self, config: dict = None):
        super().__init__()
        self.config = config or {}
        
        # Will be set by agent bridge
        self.task_store = None
        self.recipient_store = None
        self.current_context = None
    
    def execute(self, params: dict) -> ToolResult:
        """
        Execute scheduler operations
        
        Args:
            params: Dictionary containing:
                - action: Operation type (create/list/get/delete/enable/disable)
                - Other parameters depending on action
            
        Returns:
            ToolResult object
        """
        # Extract parameters
        action = params.get("action")
        kwargs = params
        
        if not self.task_store:
            return ToolResult.fail("错误: 定时任务系统未初始化")
        
        try:
            if action == "create":
                result = self._create_task(**kwargs)
            elif action == "list":
                result = self._list_tasks(**kwargs)
            elif action == "list_recipients":
                result = self._list_recipients(**kwargs)
            elif action == "get":
                result = self._get_task(**kwargs)
            elif action == "update":
                result = self._update_task(**kwargs)
            elif action == "delete":
                result = self._delete_task(**kwargs)
            elif action == "enable":
                result = self._enable_task(**kwargs)
            elif action == "disable":
                result = self._disable_task(**kwargs)
            else:
                return ToolResult.fail(f"未知操作: {action}")
            if isinstance(result, _SchedulerError):
                return ToolResult.fail(str(result))
            return ToolResult.success(str(result), display=getattr(result, "display", None))
        except Exception as e:
            logger.error(f"[SchedulerTool] Error: {e}")
            return ToolResult.fail(f"操作失败: {str(e)}")
    
    def _create_task(self, **kwargs) -> str:
        """Create a new scheduled task"""
        name = kwargs.get("name")
        message = kwargs.get("message")
        ai_task = kwargs.get("ai_task")
        schedule_type = kwargs.get("schedule_type")
        schedule_value = kwargs.get("schedule_value")
        timezone_name = kwargs.get("timezone")
        
        # Validate required fields
        if not name:
            return _SchedulerError("错误: 缺少任务名称 (name)")
        
        # Check that exactly one of message/ai_task is provided
        if not message and not ai_task:
            return _SchedulerError("错误: 必须提供 message（固定消息）或 ai_task（AI任务）之一")
        if message and ai_task:
            return _SchedulerError("错误: message 和 ai_task 只能提供其中一个")
        
        if not schedule_type:
            return _SchedulerError("错误: 缺少调度类型 (schedule_type)")
        if not schedule_value:
            return _SchedulerError("错误: 缺少调度值 (schedule_value)")
        
        # Validate schedule
        schedule = self._parse_schedule(schedule_type, schedule_value, timezone_name)
        if not schedule:
            return _SchedulerError(f"错误: 无效的调度配置 - type: {schedule_type}, value: {schedule_value}")
        
        # Get context info for receiver
        if not self.current_context:
            return _SchedulerError("错误: 无法获取当前对话上下文")
        
        context = self.current_context

        target_channel = kwargs.get("channel_type")
        target_receiver = kwargs.get("receiver")
        # A channel type can run several instances; delivery must go back through
        # the exact one that saw the contact. When the caller does not name an
        # instance (legacy single-instance channel), it equals the channel type.
        target_instance = kwargs.get("instance_id") or target_channel
        target = None
        if target_channel or target_receiver:
            if context.get("channel_type") != "web":
                return _SchedulerError("Error: cross-channel recipients can only be selected from the Web console")
            if not target_channel or not target_receiver:
                return _SchedulerError("Error: channel_type and receiver must be provided together")
            if not self.recipient_store:
                return _SchedulerError("Error: trusted recipient directory is unavailable")
            target = self.recipient_store.get(target_instance, target_receiver)
            if not target:
                return _SchedulerError("Error: target is not in the trusted recipient directory; use list_recipients")
        
        # Create task
        task_id = str(uuid.uuid4())[:8]
        
        # Capture the real chat session_id at task creation time so that scheduler
        # can later inject the delivered output into the user's actual conversation
        # (in group chats, session_id != receiver, e.g. "user_id:group_id" on feishu).
        notify_session_id = target["session_id"] if target else context.get("session_id")
        receiver = target["receiver"] if target else context.get("receiver")
        receiver_name = target["name"] if target else self._get_receiver_name(context)
        is_group = target["is_group"] if target else context.get("isgroup", False)
        channel_type = target["channel_type"] if target else self.config.get("channel_type", "unknown")
        # The instance to deliver back through: the target's own for a
        # cross-channel task, else this conversation's. Defaults to the channel
        # type so a legacy single-instance channel keeps resolving as before.
        instance_id = (
            target.get("instance_id") if target else context.get("instance_id")
        ) or channel_type

        # Build action based on message or ai_task
        if message:
            action = {
                "type": "send_message",
                "content": message,
                "receiver": receiver,
                "receiver_name": receiver_name,
                "is_group": is_group,
                "channel_type": channel_type,
                "instance_id": instance_id,
                "notify_session_id": notify_session_id,
            }
        else:  # ai_task
            action = {
                "type": "agent_task",
                "task_description": ai_task,
                "receiver": receiver,
                "receiver_name": receiver_name,
                "is_group": is_group,
                "channel_type": channel_type,
                "instance_id": instance_id,
                "notify_session_id": notify_session_id,
                # Each run gets its own session with no permission override, so
                # record the conversation the task came from and the mode it had:
                # a run must never be allowed more than that conversation.
                "origin_session_id": context.get("dm_base_session") or context.get("session_id") or "",
                "origin_agent_id": context.get("agent_id") or "",
                "permission_mode": self._creator_permission_mode(context),
                "by_admin": is_admin_turn(context),
            }
            # silent only applies to ai_task; fixed messages always deliver
            if kwargs.get("silent", False):
                action["silent"] = True
        
        # 针对钉钉单聊，额外存储 sender_staff_id
        msg = context.kwargs.get("msg")
        if msg and hasattr(msg, 'sender_staff_id') and not context.get("isgroup", False):
            action["dingtalk_sender_staff_id"] = msg.sender_staff_id
        origin = origin_from_context(context)
        for key in ("sender_id", "sender_instance"):
            if origin.get(key):
                action[key] = origin[key]
        
        # The Agent this task runs as. Stored on the task (not implied by which
        # file it lives in) so the global scheduler can scope execution to it and
        # so re-binding a channel instance to a different Agent never moves data.
        owner_agent_id = self._resolve_owner_agent_id(context, target)

        task_data = {
            "id": task_id,
            "name": name,
            "agent_id": owner_agent_id,
            "enabled": True,
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "schedule": schedule,
            "action": action
        }
        
        # Calculate initial next_run_at
        next_run = self._calculate_next_run(task_data)
        if next_run:
            # A one-time task whose run time has already passed would be
            # stored all the same, then marked as missed on the service's
            # first tick once the catch-up window has passed
            # (SchedulerService._is_task_due): the reminder never fires
            # and only a server-side log says why. Refuse it here, where
            # the caller can still pick another time - the service's own
            # _calculate_next_run answers a past run_at with no next run.
            # Compared in the task's own mode (aware UTC for a declared
            # zone, naive local otherwise) so a zoned task cannot raise
            # a naive/aware TypeError.
            if schedule.get("type") == "once" and next_run <= scheduled_reference_time(
                task_data, datetime.now()
            ):
                return _SchedulerError(
                    f"错误: 定时时间已过去 - {schedule.get('run_at')}。"
                    "一次性任务只能安排在将来的时间，请改用一个将来的时间"
                    "或 +10m 这类相对时间。"
                )
            task_data["next_run_at"] = next_run.isoformat()
        
        # Save task
        self.task_store.add_task(task_data)
        
        # Format response
        schedule_desc = self._format_schedule_description(schedule)
        receiver_desc = task_data["action"]["receiver_name"] or task_data["action"]["receiver"]
        
        if message:
            content_desc = f"💬 固定消息: {message}"
        else:
            content_desc = f"🤖 AI任务: {ai_task}"

        # Warn the user at creation time so a mistaken silent flag is easy to spot
        silent_desc = "\n🔇 静默模式: 执行后不会推送结果" if action.get("silent") else ""
        next_run_str = (
            display_local(task_data["next_run_at"], task_timezone(task_data)).strftime('%Y-%m-%d %H:%M:%S')
            if task_data.get("next_run_at")
            else "未知"
        )

        return _with_display(
            f"✅ 定时任务创建成功\n\n"
            f"📋 任务ID: {task_id}\n"
            f"📝 名称: {name}\n"
            f"⏰ 调度: {schedule_desc}\n"
            f"👤 接收者: {receiver_desc}\n"
            f"{content_desc}{silent_desc}\n"
            f"🕐 下次执行: {next_run_str}",
            task_id,
            name,
        )
    
    def _caller_agent_id(self) -> str:
        """The Agent this turn runs as, or "" when it cannot be determined.

        Resolved in the same order as a new task's owner, so an Agent can
        always list and delete what it created. A bare tool (CLI, unit tests)
        knows no identity and stays unscoped.
        """
        agent_id = ((self.current_context or {}).get("agent_id") or "").strip()
        if not agent_id:
            try:
                from common.runtime_identity import current_identity

                agent_id = (current_identity().agent_id or "").strip()
            except Exception:
                agent_id = ""
        return agent_id or ((self.config or {}).get("agent_id") or "").strip()

    def _owned_task(self, task_id: str):
        """Fetch a task the calling Agent owns, or the error to report.

        Another Agent's task is indistinguishable from a missing one: the
        caller learns nothing about a roster it is not part of, and cannot
        read, disable or delete what it does not own.
        """
        from agent.tools.scheduler.integration import effective_task_agent_id

        from agent.task.overview import schedule_visible

        task = self.task_store.get_task(task_id)
        if not task or not schedule_visible(task, self.current_context):
            return None, _SchedulerError(f"错误: 任务 '{task_id}' 不存在")
        owner = self._caller_agent_id()
        if owner and effective_task_agent_id(task) != owner:
            return None, _SchedulerError(f"错误: 任务 '{task_id}' 不存在")
        return task, None

    @staticmethod
    def _no_next_run(task: dict) -> str:
        """What to show for a task without a next run: a one-time task missed its time."""
        schedule = task.get("schedule")
        missed = isinstance(schedule, dict) and schedule.get("type") == "once"
        return "已错过，未执行" if missed and not task.get("last_run_at") else "未知"

    def _list_tasks(self, **kwargs) -> str:
        """List the calling Agent's tasks"""
        from agent.task.overview import schedule_visible

        tasks = self.task_store.list_tasks(agent_id=self._caller_agent_id() or None)
        tasks = [task for task in tasks if schedule_visible(task, self.current_context)]
        
        if not tasks:
            return "📋 暂无定时任务"
        
        lines = [f"📋 定时任务列表 (共 {len(tasks)} 个)\n"]
        
        for task in tasks:
            status = "✅" if task.get("enabled", True) else "❌"
            schedule_desc = self._format_schedule_description(task.get("schedule", {}))
            next_run = task.get("next_run_at")
            next_run_str = (
                display_local(next_run, task_timezone(task)).strftime('%m-%d %H:%M')
                if next_run
                else self._no_next_run(task)
            )
            
            lines.append(
                f"{status} [{task['id']}] {task['name']}\n"
                f"   ⏰ {schedule_desc} | 下次: {next_run_str}"
            )
        
        return "\n".join(lines)

    def _list_recipients(self, **kwargs) -> str:
        """List trusted targets available to the Web scheduler."""
        if not self.current_context or self.current_context.get("channel_type") != "web":
            return _SchedulerError("Error: trusted recipients can only be listed from the Web console")
        if not self.recipient_store:
            return _SchedulerError("Error: trusted recipient directory is unavailable")
        recipients = self.recipient_store.list()
        if not recipients:
            return "No trusted recipients yet. A recipient must contact CowAgent first."
        lines = ["Trusted scheduler recipients:"]
        for item in recipients:
            kind = "group" if item["is_group"] else "user"
            instance_id = item.get("instance_id") or item["channel_type"]
            lines.append(
                f"- {item['name']} ({kind}): channel_type={item['channel_type']}, "
                f"instance_id={instance_id}, receiver={item['receiver']}"
            )
        return "\n".join(lines)
    
    def _get_task(self, **kwargs) -> str:
        """Get task details"""
        task_id = kwargs.get("task_id")
        if not task_id:
            return _SchedulerError("错误: 缺少任务ID (task_id)")

        task, error = self._owned_task(task_id)
        if error:
            return error

        status = "启用" if task.get("enabled", True) else "禁用"
        schedule_desc = self._format_schedule_description(task.get("schedule", {}))
        action = task.get("action", {})
        next_run = task.get("next_run_at")
        zone = task_timezone(task)
        next_run_str = (
            display_local(next_run, zone).strftime('%Y-%m-%d %H:%M:%S')
            if next_run
            else self._no_next_run(task)
        )
        last_run = task.get("last_run_at")
        last_run_str = display_local(last_run, zone).strftime('%Y-%m-%d %H:%M:%S') if last_run else "从未执行"
        # Unlike the two above, a naive created_at is always the server's wall clock.
        created = display_local(task['created_at'])
        if zone is not None:
            created = created.astimezone(zone)
        if action.get("type") == "agent_task":
            content_line = f"AI任务: {action.get('task_description')}"
        else:
            content_line = f"消息: {action.get('content')}"
        
        return (
            f"📋 任务详情\n\n"
            f"ID: {task['id']}\n"
            f"名称: {task['name']}\n"
            f"状态: {status}\n"
            f"调度: {schedule_desc}\n"
            f"接收者: {action.get('receiver_name', action.get('receiver'))}\n"
            f"{content_line}\n"
            f"下次执行: {next_run_str}\n"
            f"上次执行: {last_run_str}\n"
            f"创建时间: {created.strftime('%Y-%m-%d %H:%M:%S')}"
        )

    def _update_task(self, **kwargs) -> str:
        """Change what a task does or when it runs; where it delivers stays."""
        task_id = kwargs.get("task_id")
        if not task_id:
            return _SchedulerError("错误: 缺少任务ID (task_id)")

        task, error = self._owned_task(task_id)
        if error:
            return error
        if kwargs.get("channel_type") or kwargs.get("receiver") or kwargs.get("instance_id"):
            return _SchedulerError("错误: update 不能修改接收者，请删除后重新创建任务")

        action = dict(task.get("action") or {})
        updates = {}
        name = (kwargs.get("name") or "").strip()
        if name:
            updates["name"] = name

        message = kwargs.get("message")
        ai_task = kwargs.get("ai_task")
        if message and ai_task:
            return _SchedulerError("错误: message 和 ai_task 只能提供其中一个")
        if ai_task:
            if action.get("type") != "agent_task":
                return _SchedulerError("错误: 该任务发送固定消息，请用 message 修改内容")
            action["task_description"] = ai_task
            if self.current_context is not None:
                # New instructions may not run with more than the conversation giving them.
                from agent.permission import MODES, normalize_mode

                mode = self._creator_permission_mode(self.current_context)
                recorded = action.get("permission_mode")
                if recorded:
                    mode = min(normalize_mode(recorded, mode), mode, key=MODES.index)
                action["permission_mode"] = mode
                action["by_admin"] = created_by_admin(action) and is_admin_turn(self.current_context)
        elif message:
            if action.get("type") != "send_message":
                return _SchedulerError("错误: 该任务是 AI 任务，请用 ai_task 修改内容")
            action["content"] = message
        if kwargs.get("silent") is not None and action.get("type") == "agent_task":
            if kwargs.get("silent"):
                action["silent"] = True
            else:
                action.pop("silent", None)
        if action != (task.get("action") or {}):
            updates["action"] = action

        schedule_type = kwargs.get("schedule_type")
        schedule_value = kwargs.get("schedule_value")
        if schedule_type or schedule_value:
            if not (schedule_type and schedule_value):
                return _SchedulerError("错误: schedule_type 和 schedule_value 需要一起提供")
            old_schedule = task.get("schedule") if isinstance(task.get("schedule"), dict) else {}
            timezone_name = kwargs.get("timezone") or old_schedule.get("timezone")
            schedule = self._parse_schedule(schedule_type, schedule_value, timezone_name)
            if not schedule:
                return _SchedulerError(f"错误: 无效的调度配置 - type: {schedule_type}, value: {schedule_value}")
            merged = dict(task, schedule=schedule)
            next_run = self._calculate_next_run(merged)
            if not next_run or (
                schedule.get("type") == "once"
                and next_run <= scheduled_reference_time(merged, datetime.now())
            ):
                return _SchedulerError("错误: 新的调度时间无效或已过去，请换一个将来的时间")
            updates["schedule"] = schedule
            updates["next_run_at"] = next_run.isoformat()

        if not updates:
            return _SchedulerError("错误: 没有要修改的内容")
        self.task_store.update_task(task_id, updates)

        changed = []
        if "name" in updates:
            changed.append(f"📝 名称: {name}")
        if "schedule" in updates:
            changed.append(f"⏰ 调度: {self._format_schedule_description(updates['schedule'])}")
        if ai_task:
            changed.append(f"🤖 AI任务: {ai_task}")
        elif message:
            changed.append(f"💬 固定消息: {message}")
        if "action" in updates and kwargs.get("silent") is not None and action.get("type") == "agent_task":
            changed.append("🔇 静默模式: 开" if action.get("silent") else "🔔 静默模式: 关")
        task_name = updates.get("name") or task["name"]
        return _with_display(
            f"✅ 任务 '{task_name}' ({task_id}) 已修改\n\n" + "\n".join(changed),
            task_id,
            task_name,
            updated=True,
        )
    
    def _delete_task(self, **kwargs) -> str:
        """Delete a task"""
        task_id = kwargs.get("task_id")
        if not task_id:
            return _SchedulerError("错误: 缺少任务ID (task_id)")

        task, error = self._owned_task(task_id)
        if error:
            return error

        self.task_store.delete_task(task_id)
        return f"✅ 任务 '{task['name']}' ({task_id}) 已删除"
    
    def _enable_task(self, **kwargs) -> str:
        """Enable a task"""
        task_id = kwargs.get("task_id")
        if not task_id:
            return _SchedulerError("错误: 缺少任务ID (task_id)")

        task, error = self._owned_task(task_id)
        if error:
            return error

        self.task_store.enable_task(task_id, True)
        return f"✅ 任务 '{task['name']}' ({task_id}) 已启用"
    
    def _disable_task(self, **kwargs) -> str:
        """Disable a task"""
        task_id = kwargs.get("task_id")
        if not task_id:
            return _SchedulerError("错误: 缺少任务ID (task_id)")

        task, error = self._owned_task(task_id)
        if error:
            return error

        self.task_store.enable_task(task_id, False)
        return f"✅ 任务 '{task['name']}' ({task_id}) 已禁用"
    
    def _parse_schedule(
        self, schedule_type: str, schedule_value: str, timezone_name: str = None
    ) -> Optional[dict]:
        """Parse and validate schedule configuration."""
        try:
            if timezone_name:
                zone = resolve_timezone(timezone_name)
                effective_tz_name = timezone_name.strip()
            else:
                zone = configured_timezone()
                effective_tz_name = get_configured_timezone_name() if zone is not None else None

            if schedule_type == "cron":
                # Validate the cron expression and preserve the effective IANA
                # zone. Without a zone, keep the legacy naive mode.
                croniter(schedule_value)
                schedule = {"type": "cron", "expression": schedule_value}
                if effective_tz_name:
                    schedule["timezone"] = effective_tz_name
                return schedule

            if schedule_type == "interval":
                seconds = int(schedule_value)
                if seconds <= 0:
                    return None
                return {"type": "interval", "seconds": seconds}

            if schedule_type == "once":
                # Support relative times such as "+5s", "+10m", "+1h", "+1d".
                if schedule_value.startswith("+"):
                    import re
                    # fullmatch, not match: a prefix match silently truncated
                    # "+1h30m" to "+1h" (firing an hour early) and "+30minutes"
                    # to "+30m"; malformed input must fail loudly instead.
                    match = re.fullmatch(r'\+(\d+)([smhd])', schedule_value)
                    if not match:
                        logger.error(
                            f"[SchedulerTool] Invalid relative time format: {schedule_value}"
                        )
                        return None

                    amount = int(match.group(1))
                    unit = match.group(2)
                    now = utc_now() if zone is not None else datetime.now()
                    seconds_per_unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}
                    if unit not in seconds_per_unit:
                        return None
                    target_time = now + timedelta(
                        seconds=seconds_per_unit[unit] * amount
                    )

                    schedule = {
                        "type": "once",
                        "run_at": format_scheduled_time(target_time),
                    }
                    if effective_tz_name:
                        schedule["timezone"] = effective_tz_name
                    return schedule

                parsed = parse_scheduled_time(schedule_value, zone)
                if zone is not None:
                    run_at = format_scheduled_time(parsed)
                else:
                    # Preserve the scheduler's legacy local wall clock when no
                    # IANA zone was declared. An input with an offset is still
                    # normalized to a concrete local wall time.
                    if parsed.tzinfo is not None:
                        parsed = parsed.astimezone().replace(tzinfo=None)
                    run_at = parsed.isoformat()

                schedule = {"type": "once", "run_at": run_at}
                if effective_tz_name:
                    schedule["timezone"] = effective_tz_name
                return schedule

            return None
        except Exception as e:
            logger.error(f"[SchedulerTool] Invalid schedule: {e}")
            return None

    def _calculate_next_run(self, task: dict) -> Optional[datetime]:
        """Calculate next run time for a task."""
        schedule = task.get("schedule", {})
        schedule_type = schedule.get("type")
        now = scheduled_reference_time(task, datetime.now())

        if schedule_type == "cron":
            expression = schedule.get("expression")
            return next_cron_occurrence(expression, now, task_timezone(task))

        if schedule_type == "interval":
            seconds = schedule.get("seconds", 0)
            return now + timedelta(seconds=seconds)

        if schedule_type == "once":
            run_at_str = schedule.get("run_at")
            return parse_scheduled_time(run_at_str, task_timezone(task))

        return None

    def _format_schedule_description(self, schedule) -> str:
        """Format schedule as human-readable description"""
        if not isinstance(schedule, dict):
            # A stored schedule that is not a mapping declares no schedule. Every
            # read path has to survive it: one hand-edited task must not take the
            # whole list/get down, or the user cannot even find it to delete it.
            return "未知"
        schedule_type = schedule.get("type")
        
        if schedule_type == "cron":
            expr = schedule.get("expression", "")
            zone_name = schedule.get("timezone")
            # Try to provide friendly description
            if expr == "0 9 * * *":
                description = "每天 9:00"
            elif expr == "0 */1 * * *":
                description = "每小时"
            elif expr == "*/30 * * * *":
                description = "每30分钟"
            else:
                description = f"Cron: {expr}"
            return f"{description} ({zone_name})" if zone_name else description
        
        elif schedule_type == "interval":
            seconds = schedule.get("seconds", 0)
            # Name every unit, not just the largest: flooring to it reported a
            # 90-minute task as "every 1 hour" (the web console shows 1h 30m).
            parts = []
            remaining = seconds
            for size, unit in ((86400, "天"), (3600, "小时"), (60, "分钟"), (1, "秒")):
                amount, remaining = divmod(remaining, size)
                if amount:
                    parts.append(f"{amount} {unit}")
            return f"每 {' '.join(parts) or f'{seconds} 秒'}"
        
        elif schedule_type == "once":
            run_at = schedule.get("run_at", "")
            try:
                zone = resolve_timezone(schedule["timezone"]) if schedule.get("timezone") else configured_timezone()
                dt = display_local(run_at, zone)
                return f"一次性 ({dt.strftime('%Y-%m-%d %H:%M')})"
            except Exception:
                return "一次性"
        
        return "未知"
    
    def _get_receiver_name(self, context: Context) -> str:
        """Get receiver name from context"""
        try:
            msg = context.get("msg")
            if msg:
                if context.get("isgroup"):
                    return msg.other_user_nickname or i18n.t("群聊", "Group chat")
                else:
                    return msg.from_user_nickname or i18n.t("用户", "User")
        except Exception:
            pass
        return i18n.t("未知", "Unknown")

    def _resolve_owner_agent_id(self, context: Context, target: Optional[dict]) -> str:
        """Which Agent the new task runs as.

        For a cross-channel task the owner is the Agent the target's channel
        instance is bound to (delivery and identity should match how an inbound
        message from that instance would route). For a normal conversation task
        it is simply the Agent handling this conversation. Falls back to the
        ambient runtime identity, then the default Agent.
        """
        # Cross-channel: derive from the target instance's binding.
        if target:
            iid = (target.get("instance_id") or "").strip()
            if iid:
                try:
                    from channel.channel_instances import get_instance
                    from config import conf as _conf

                    inst = get_instance(_conf(), iid)
                    if inst and getattr(inst, "agent_id", ""):
                        return inst.agent_id
                except Exception:
                    pass
        # Conversation task: the Agent on the context, else ambient identity.
        agent_id = (context.get("agent_id") if context else "") or ""
        if not agent_id:
            try:
                from common.runtime_identity import current_identity

                agent_id = current_identity().agent_id or ""
            except Exception:
                agent_id = ""
        if agent_id:
            return agent_id
        try:
            from agent.registry import get_agent_registry

            return get_agent_registry().default_agent_id
        except Exception:
            return ""

    @staticmethod
    def _creator_permission_mode(context: Context) -> str:
        """The permission mode in force in the conversation creating the task.

        Mirrors how the bridge resolves a turn's mode: a delegated turn carries
        the delegating conversation's mode, otherwise the session's own
        override, otherwise the instance-wide default.
        """
        from agent.permission import global_mode, normalize_mode
        from agent.workspace import session_prefs

        fallback = global_mode()
        mode = context.get("delegated_permission_mode")
        if not mode:
            prefs = session_prefs.get_prefs(context.get("session_id"), context.get("agent_id"))
            mode = prefs.get("permission")
        return normalize_mode(mode, fallback) if mode else fallback
