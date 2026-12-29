"""Chat replies settled before a message reaches the agent: approve or reject
("通过 5" / "驳回 5 原因"; "通过 5 选 2" picks an approval's second option),
typed out or sent quoting the approval's card.
Any other reply, including one quoting a task's notice, goes to the agent,
which acts on the task with the ``task`` tool.

A decision counts only for approvals whose
notices were sent to the same conversation, so one chat cannot act on
another's.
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
_APPROVAL_NOTICE_RE = re.compile(r"[【\[](?:待审批|Approval) #(\d+)")
_NOTICE_HEAD = 80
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


def _pending_for(conversation) -> List[dict]:
    from agent.task.overview import belongs_to

    return [
        a for a in st.get_task_store().list_approvals(status=st.PENDING, limit=500)
        if belongs_to(a, conversation)
    ]


def is_decision(text: str, quoted: str = "") -> bool:
    """Whether the reply reads as an approval decision."""
    quoted = (quoted or "").strip()
    return parse(own_text(text, quoted), quoted=quoted_approval(quoted) is not None) is not None


def try_handle(text: str, channel_type: str, receiver: str, quoted: str = "",
               may_decide: Optional[Callable[[dict], bool]] = None, *, context=None) -> Optional[str]:
    """Handle a decision reply; return the confirmation to send, or None to let
    the message through to the agent as usual. ``quoted`` is the text of the
    message the reply quotes, if any: quoting a card stands in for its number.
    ``may_decide`` narrows which approvals this sender may settle."""
    quoted = (quoted or "").strip()
    quoted_id = quoted_approval(quoted)
    parsed = parse(own_text(text, quoted), quoted=quoted_id is not None)
    if parsed is None:
        return None
    decision, approval_id, note, choice = parsed
    if approval_id is None:
        approval_id = quoted_id
    from agent.task.overview import conversation_of

    conversation = {"channel_type": channel_type or "", "receiver": receiver or ""}
    if context is not None and context.get("dm_base_session"):
        conversation = conversation_of(context)
    answer = _decide(decision, approval_id, note, conversation, choice, may_decide)
    if answer is None and approval_id is not None and context is not None and context.get("dm_base_session"):
        return i18n.t("当前会话找不到该审批。", "No matching approval in this session.")
    return answer


def _decide(decision: str, approval_id: Optional[int], note: str,
            conversation: dict, choice: Optional[int] = None,
            may_decide: Optional[Callable[[dict], bool]] = None) -> Optional[str]:
    channel_type = conversation["channel_type"]
    try:
        mine = _pending_for(conversation)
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
            return None
        if may_decide is not None and not may_decide(target):
            return refused

    from agent.task.approval import DecisionError, decide

    try:
        outcome = decide(target["id"], decision, note=note, via=channel_type or "im", choice=choice)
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

