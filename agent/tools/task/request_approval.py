"""request_approval: let a background task stop and check with the user."""

from typing import Any, Dict

from agent.tools.base_tool import BaseTool, ToolResult
from common import i18n
from common.log import logger

TITLE_LIMIT = 80
DETAILS_LIMIT = 4000
MAX_OPTIONS = 4
OPTION_LIMIT = 30
NOTE_HINT_LIMIT = 80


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
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional. When there is more than one way to go on, 2-4 of them as short "
                    "button labels (under 15 characters), recommended first, e.g. "
                    "[\"Merge now\", \"Fix it, then merge\", \"Ask the author\"]. They replace the "
                    "plain Approve button; the user can still request changes with a note. Omit for a yes/no."
                ),
            },
            "note_hint": {
                "type": "string",
                "description": (
                    "Optional placeholder for the note box, saying what input would help, e.g. "
                    "\"Anything to change in the comment?\""
                ),
            },
        },
        "required": ["title", "details"],
    }

    def __init__(self, config: dict = None):
        self.config = config or {}

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        from agent.task import store as st
        from agent.task.approval import _task_id_of, checkpoint_message
        from agent.task.approval_route import approval_origin
        from agent.task.refs import number_of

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
        options = _options(args.get("options"))
        if len(options) == 1:
            return ToolResult.fail("Error: give 2-4 options, or none for a plain approve/reject")
        note_hint = " ".join(str(args.get("note_hint") or "").split())[:NOTE_HINT_LIMIT]

        earlier = store.recent_decision(session_id, title)
        if earlier is not None:
            return ToolResult.success(checkpoint_message(earlier))
        approval = store.create_approval(
            task_id=task_id,
            label=title,
            summary=details,
            agent_id=str(getattr(agent, "_current_agent_id", "") or "") or task.get("agent_id", ""),
            session_id=session_id,
            origin=approval_origin(task.get("origin")),
            options=options,
            note_hint=note_hint,
        )
        if approval.pop("is_new", False):
            from agent.task.notify import notify_approval_pending

            self._send_files_first(agent, task, approval)
            try:
                notify_approval_pending(approval, task)
            except Exception as e:
                logger.warning(f"[Task] Approval notice failed: {e}")
            logger.info(f"[Task] #{task_id} asked for approval #{approval['id']}: {title}")
        number = number_of(approval)
        return ToolResult.success(
            i18n.t(
                "已请用户确认。现在结束本轮，用一句话说明在等什么；"
                "用户决定后任务会带着结果接着执行。",
                "The user has been asked. End this turn now with one "
                "line on what you are waiting for; the task resumes with their decision.",
            ),
            display=i18n.t(f"等待确认 #{number}：{title}", f"Waiting for approval #{number}: {title}"),
        )

    @staticmethod
    def _send_files_first(agent, task: dict, approval: dict) -> None:
        """What the round has made so far is what the approver is asked about,
        so it goes out ahead of the request."""
        files = getattr(getattr(agent, "stream_executor", None), "files_to_send", None)
        if not files:
            return
        try:
            from agent.task import runner

            bridge = runner._get_bridge()
            replies = [bridge._create_file_reply(f, "") for f in files]
            from agent.task.approval_route import all_places

            sent = [runner.send_round_files(p, task, replies) for p in all_places(approval.get("origin"))]
            if sent[0]:
                files.clear()  # sent: not again with the round's reply
        except Exception as e:
            logger.warning(f"[Task] Sending files before approval #{approval.get('id')} failed: {e}")


def _options(raw) -> list:
    """The distinct, non-empty labels, at most ``MAX_OPTIONS``."""
    if not isinstance(raw, list):
        return []
    seen = []
    for item in raw:
        label = " ".join(str(item or "").split())[:OPTION_LIMIT]
        if label and label not in seen:
            seen.append(label)
    return seen[:MAX_OPTIONS]
