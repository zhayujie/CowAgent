"""request_approval: let a background task stop and check with the user."""

from typing import Any, Dict

from agent.tools.base_tool import BaseTool, ToolResult
from common import i18n
from common.log import logger

TITLE_LIMIT = 80
DETAILS_LIMIT = 4000


class RequestApprovalTool(BaseTool):
    """Only offered inside a background task's own run."""

    name: str = "request_approval"
    description: str = (
        "Pause this background task and ask the user to approve before you go on. Use it "
        "where the task or its checkpoints say to check with the user (\"ask me before "
        "merging\", \"show me the summary first\"), and before anything consequential the "
        "user may not want. Put everything they need to decide in `details`; they may read "
        "it on a phone, away from this work. After calling it, end your turn with one line "
        "saying what you are waiting for: the task resumes with their decision and note. "
        "Never ask for approval any other way (messages, email, chat CLIs or bots)."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "title": {
                "type": "string",
                "description": "The decision, as a short question, e.g. \"Merge these 3 PRs?\" (under 40 characters).",
            },
            "details": {
                "type": "string",
                "description": (
                    "Markdown the user reads to decide: what you found or plan to do, "
                    "the options, and your recommendation. Self-contained and brief."
                ),
            },
        },
        "required": ["title", "details"],
    }

    def __init__(self, config: dict = None):
        self.config = config or {}

    def is_available(self) -> bool:
        from agent.task.settings import is_enabled

        return is_enabled()

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        from agent.task import store as st
        from agent.task.approval import _task_id_of, checkpoint_message

        agent = self.context
        session_id = str(getattr(agent, "_current_session_id", "") or "")
        task_id = _task_id_of(getattr(agent, "_current_context", None), session_id)
        if not task_id:
            return ToolResult.fail("Error: request_approval only works inside a background task")
        store = st.get_task_store()
        task = store.get_task(task_id)
        if task is None:
            return ToolResult.fail("Error: task not found")
        title = " ".join(str(args.get("title") or "").split())[:TITLE_LIMIT]
        details = str(args.get("details") or "").strip()[:DETAILS_LIMIT]
        if not title or not details:
            return ToolResult.fail("Error: title and details are required")

        tool_args = {"title": title, "details": details}
        earlier = store.recent_decision(session_id, self.name, tool_args)
        if earlier is not None:
            return ToolResult.success(checkpoint_message(earlier))
        approval = store.create_approval(
            kind=st.KIND_CHECKPOINT,
            task_id=task_id,
            agent_id=str(getattr(agent, "_current_agent_id", "") or "") or task.get("agent_id", ""),
            session_id=session_id,
            origin=task.get("origin") or {},
            tool_name=self.name,
            tool_args=tool_args,
            rule_id="checkpoint",
            label=title,
            summary=details,
        )
        if approval.pop("is_new", False):
            from agent.task.notify import notify_approval_pending

            try:
                notify_approval_pending(approval, task)
            except Exception as e:
                logger.warning(f"[Task] Approval notice failed: {e}")
            logger.info(f"[Task] #{task_id} asked for approval #{approval['id']}: {title}")
        return ToolResult.success(
            i18n.t(
                f"已请用户确认（审批 #{approval['id']}）。现在结束本轮，用一句话说明在等什么；"
                "用户决定后任务会带着结果接着执行。",
                f"The user has been asked (approval #{approval['id']}). End this turn now with one "
                "line on what you are waiting for; the task resumes with their decision.",
            ),
            display=i18n.t(f"等待确认 #{approval['id']}：{title}", f"Waiting for approval #{approval['id']}: {title}"),
        )
