"""Retrieve a missed background reply in its original personal Weixin chat."""

import re

from agent.task import store as st
from channel.weixin.weixin_message import ITEM_TEXT
from common.i18n import t

# Leave room for a heading and a copyable next command in one text bubble.
_PAGE_SIZE = 3500
_REQUEST = re.compile(r"/result\s+#?([1-9][0-9]{0,18})(?:\s+([1-9][0-9]{0,8})@([0-9]{1,20}))?", re.I)


def is_request(msg):
    """Ignore quotes, transcripts and mixed media even if they contain /result."""
    items = (getattr(msg, "_rawmsg", None) or {}).get("item_list", [])
    return (len(items) == 1 and items[0].get("type") == ITEM_TEXT and not items[0].get("ref_msg")
            and bool(re.match(r"^/result(?:\s|$)", msg.content.strip(), re.I)))


def _in_this_chat(task, context):
    if not task or task["source"] != st.SOURCE_CHAT or task["notify_level"] != "all":
        return False
    origin = task["origin"]
    # apply_target replaces delivery fields and sets target_name, even for
    # unnamed targets. A new notify address is not the creating conversation.
    if not isinstance(origin, dict) or "target_name" in origin or origin.get("is_group") is not False:
        return False
    return (
        origin.get("channel_type") == "weixin"
        and origin.get("by_admin") is True
        and not origin.get("silent")
        and origin.get("instance_id") == (context.get("instance_id") or "")
        and origin.get("receiver") == context["receiver"]
        and origin.get("session_id") == context["session_id"]
        and origin.get("agent_id") == task["agent_id"] == context["agent_id"]
    )


def result_text(context, command):
    """Return only a completed reply, never the prompt, steps or raw failure."""
    match = _REQUEST.fullmatch(command.strip())
    if not match or int(match[1]) >= 2**63:
        return t("用法：/result 任务编号，例如 /result 12", "Usage: /result <task number>, e.g. /result 12")
    task_id = int(match[1])
    task = st.get_task_store().get_task(task_id)
    if not _in_this_chat(task, context):
        return t("本对话中没有可查的对应任务。", "No matching task in this chat.")

    # A failed follow-up can leave a previous round's result on the row.
    if task["status"] != st.DONE:
        if task["status"] == st.FAILED:
            return t(f"任务 #{task_id} 失败，请在任务看板查看详情。",
                     f"Task #{task_id} failed. Check the task board for details.")
        from agent.task.overview import status_line
        return f"#{task_id} · {status_line(task)}"

    result = task["result"]
    if not result:
        return t(f"任务 #{task_id} 已完成，没有文本结果。", f"Task #{task_id} finished without a text result.")

    # Bind page requests to the completion, including retries that reset run_count.
    revision = str(int(task["finished_at"] * 1000000))
    page = int(match[2] or 1)
    total = (len(result) + _PAGE_SIZE - 1) // _PAGE_SIZE
    if page > total or (match[3] and match[3] != revision):
        return t(f"此页已失效，请重新发送 /result {task_id}", f"Page unavailable. Start again with /result {task_id}")
    header = t(f"任务 #{task_id} 结果", f"Task #{task_id} result")
    if total > 1:
        header += f" · {page}/{total}"
    if page < total:
        header += t("\n下一页：", "\nNext: ") + f"/result {task_id} {page + 1}@{revision}"
    start = (page - 1) * _PAGE_SIZE
    return header + "\n\n" + result[start:start + _PAGE_SIZE]
