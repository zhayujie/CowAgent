"""Chat replies the program settles itself, without the conversation's model.

``try_handle``: approve or reject ("通过 5" / "驳回 5 原因"; "通过 5 选 2"
picks an approval's second option), typed out or sent quoting the approval's
card. It runs before the message is queued.

``try_forward``: a reply quoting a task's result or failure notice goes to
that task. It runs where the model would have been called, once the sender's
access has been settled.

Everything else goes to the agent, which acts on tasks with the ``task`` tool.
Both act only on what belongs to the conversation the reply came from, so one
chat cannot act on another's.
"""

from __future__ import annotations

import re
from typing import Callable, List, Optional, Tuple

from common import i18n
from common.log import logger

from agent.task import store as st

_APPROVE_RE = re.compile(
    r"^(通过|批准|同意|approve)\s*#?(\d+)?(?:\s*(?:选项?|option)\s*(\d+))?\s*$", re.IGNORECASE)
_REJECT_RE = re.compile(r"^(驳回|拒绝|reject)(?:\s*#?(\d+))?(?:[\s,，:：]+(.*))?$", re.IGNORECASE | re.DOTALL)
# Everyday words that count as a decision only with a number or a quoted card.
_NEEDS_REF = frozenset({"同意", "拒绝"})

# The heading an approval card starts with (see notify). Only the start of
# the quote is searched, so a card quoted by a channel that puts a title
# before it is still found.
_APPROVAL_NOTICE_RE = re.compile(r"(?:[【\[]|· )(?:待审批|Approval) #(\d+)")
_NOTICE_HEAD = 80
# The heading of a task notice (notify's *_heading and failed_text).
# Matched at the very start of the quote only.
_TASK_NOTICE_RE = re.compile(
    r"\**(?:【任务 #(\d+) (?:已完成|执行失败|已创建|已收到补充)】|\[Task #(\d+) (?:done|failed|created|noted)\])")
# Weixin may put the quote's own title before the quoted text.
_WEIXIN_TITLE_RE = re.compile(r"[^\n|【\[]{1,40} \| ")
# What the channels leave in a message for an image or file sent along with it.
_ATTACHMENT_RE = re.compile(r"\[(?:图片|视频|文件夹?)(?:下载失败)?: |\[富文本消息\]")
# How channels put a quote in front of the reply (weixin, feishu).
_QUOTE_WRAPPERS = ("[引用: {}]\n", "[Quoted message]\n{}\n[/Quoted message]\n\n")


def parse(text: str, quoted: bool = False) -> Optional[Tuple[str, Optional[int], str, Optional[int]]]:
    """``(decision, approval_id or None, note, option index or None)`` when the
    text is a decision. ``quoted`` says the reply quotes an approval card."""
    text = (text or "").strip()
    if not text or len(text) > 500:
        return None
    choice = None
    m = _APPROVE_RE.match(text)
    if m:
        decision, number, note = "approve", m.group(2), ""
        if m.group(3):
            if int(m.group(3)) < 1:
                return None
            choice = int(m.group(3)) - 1
    else:
        m = _REJECT_RE.match(text)
        if not m:
            return None
        decision, number, note = "reject", m.group(2), (m.group(3) or "").strip()
    if not number and not quoted and m.group(1) in _NEEDS_REF:
        return None
    return decision, int(number) if number else None, note, choice


def quoted_approval(quoted: str) -> Optional[int]:
    """The approval a quoted message is the card of, if it is one."""
    m = _APPROVAL_NOTICE_RE.search((quoted or "").strip()[:_NOTICE_HEAD])
    return int(m.group(1)) if m else None


def own_text(text: str, quoted: str) -> str:
    """The reply without the quote the channel put in front of it."""
    text = text or ""
    if quoted:
        for wrapper in _QUOTE_WRAPPERS:
            block = wrapper.format(quoted)
            at = text.find(block)
            if at >= 0:
                return (text[:at] + text[at + len(block):]).strip()
    return text.strip()


def quoted_task(quoted: str, channel_type: str = "") -> Optional[int]:
    """The task a quoted message is the result or failure notice of."""
    quoted = (quoted or "").strip()
    if channel_type == "weixin":
        title = _WEIXIN_TITLE_RE.match(quoted)
        if title:
            quoted = quoted[title.end():]
    m = _TASK_NOTICE_RE.match(quoted)
    return int(m.group(1) or m.group(2)) if m else None


def try_forward(text: str, conversation: dict, quoted: str = "", member=None) -> Optional[str]:
    """Hand a reply quoting a task's notice to that task; return the receipt
    to send, or None to let the agent have the message. The caller has already
    established that the sender may use the agent."""
    quoted = (quoted or "").strip()
    task_id = quoted_task(quoted, conversation.get("channel_type", ""))
    if task_id is None:
        return None
    message = own_text(text, quoted)
    # Unchanged text means the quote could not be told apart from the reply.
    if (not message or message == (text or "").strip() or message.startswith(("/", "#"))
            or _ATTACHMENT_RE.search(message)):
        return None

    from agent import plugin
    from agent.task.overview import belongs_to
    from agent.task.runner import reply_to_task
    from agent.tools.task.task import follow_text

    task = st.get_task_store().get_task(task_id)
    if not task or task.get("source") == st.SOURCE_SCHEDULE or not belongs_to(task, conversation):
        return None
    # A plugin that refuses the task tool refuses this way in as well.
    if plugin.before_tool("task", {"action": "follow", "task_id": task_id, "message": message}):
        return None
    receipt = follow_text(reply_to_task(task_id, message, member, conversation), task_id)
    if receipt:
        logger.info(f"[Task] Quoted reply passed to #{task_id}")
    return receipt


def _belongs_to(item: dict, channel_type: str, receiver: str) -> bool:
    from agent.task.approval_route import all_places
    from agent.task.overview import belongs_to

    conversation = {"channel_type": channel_type or "", "receiver": receiver or ""}
    return any(belongs_to({"origin": p}, conversation) for p in all_places(item.get("origin")))


def _pending_for(channel_type: str, receiver: str) -> List[dict]:
    return [
        a for a in st.get_task_store().list_approvals(status=st.PENDING, limit=500)
        if _belongs_to(a, channel_type, receiver)
    ]


def _already_settled(approval_id: int, channel_type: str, receiver: str) -> Optional[str]:
    """What to answer someone late to an approval that went to several places."""
    approval = st.get_task_store().get_approval(approval_id)
    if (not approval or approval["status"] == st.PENDING or not (approval.get("origin") or {}).get("copies")
            or not _belongs_to(approval, channel_type, receiver)):
        return None
    return i18n.t(f"审批 #{approval_id} 已经处理过了。", f"Approval #{approval_id} was already settled.")


def is_decision(text: str, quoted: str = "") -> bool:
    """Whether the reply reads as an approval decision."""
    quoted = (quoted or "").strip()
    return parse(own_text(text, quoted), quoted=quoted_approval(quoted) is not None) is not None


def try_handle(text: str, channel_type: str, receiver: str, quoted: str = "", member=None,
               is_group: bool = False,
               may_decide: Optional[Callable[[dict], bool]] = None) -> Optional[str]:
    """Handle a decision reply; return the confirmation to send, or None to let
    the message through to the agent as usual. ``quoted`` is the text of the
    message the reply quotes, if any: quoting a card stands in for its number.
    ``member`` is who sent it, when known; ``may_decide`` narrows which
    approvals this sender may settle."""
    quoted = (quoted or "").strip()
    quoted_id = quoted_approval(quoted)
    parsed = parse(own_text(text, quoted), quoted=quoted_id is not None)
    if parsed is None:
        return None
    decision, approval_id, note, choice = parsed
    if approval_id is None:
        approval_id = quoted_id
    return _decide(decision, approval_id, note, channel_type, receiver, choice, member, is_group,
                   may_decide)


def _decide(decision: str, approval_id: Optional[int], note: str,
            channel_type: str, receiver: str, choice: Optional[int] = None,
            member=None, is_group: bool = False,
            may_decide: Optional[Callable[[dict], bool]] = None) -> Optional[str]:
    try:
        mine = _pending_for(channel_type, receiver)
    except Exception as e:
        logger.warning(f"[Task] Could not read approvals: {e}")
        return None
    refused = i18n.t("只有管理员或任务发起人可以处理这条审批。",
                     "Only an admin or whoever started the task can settle this approval.")
    if approval_id is None:
        if may_decide is not None and mine:
            mine = [a for a in mine if may_decide(a)]
            if not mine:
                return refused
        if len(mine) != 1:
            if not mine:
                return None
            ids = "、".join(f"#{a['id']}" for a in mine[:10])
            return i18n.t(f"有多项待审批（{ids}），请带上编号，例如「通过 {mine[0]['id']}」。",
                          f"Several approvals are pending ({ids}); include the number, e.g. "
                          f"\"approve {mine[0]['id']}\".")
        target = mine[0]
    else:
        target = next((a for a in mine if a["id"] == approval_id), None)
        if target is None:
            return _already_settled(approval_id, channel_type, receiver)
        if may_decide is not None and not may_decide(target):
            return refused

    from agent.task.approval import DecisionError, decide, refusal

    refused = refusal(member, target, is_group)
    if refused:
        return refused
    try:
        outcome = decide(target["id"], decision, note=note, via=channel_type or "im", choice=choice, member=member)
    except DecisionError as e:
        return i18n.t(f"审批 #{target['id']} 无法处理：{e}", f"Approval #{target['id']} could not be settled: {e}")
    except Exception as e:
        logger.error(f"[Task] Decision on #{target['id']} failed: {e}")
        return i18n.t(f"审批 #{target['id']} 处理失败：{e}", f"Approval #{target['id']} failed: {e}")

    settled = outcome.get("approval") if isinstance(outcome, dict) else None
    picked = (settled or {}).get("choice") or ""
    if decision == "approve" and picked:
        return i18n.t(f"已通过 #{target['id']}，选择「{picked}」，继续执行。",
                      f"Approved #{target['id']} with \"{picked}\"; carrying on.")
    if decision == "approve":
        return i18n.t(f"已通过 #{target['id']}，继续执行。", f"Approved #{target['id']}; carrying on.")
    return i18n.t(f"已驳回 #{target['id']}，会按你的意见调整。",
                  f"Rejected #{target['id']}; adjusting per your note.")

