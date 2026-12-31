"""Chat replies the program settles itself, without the conversation's model.

``try_handle``: approve or reject by task number ("通过 5" / "继续修改 5 原因";
"通过 5 选 2" picks an approval's second option), typed out or sent quoting
the approval's card. It runs before the message is queued.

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
from agent.task.refs import full_ref, legacy_approval, number_of, ref_of

# A task number, "5.2" for one of its approvals, or "A5" (see refs).
_REF = r"(\d+(?:\.\d+)?|A\d+)"
_APPROVE_RE = re.compile(
    rf"^(通过|批准|同意|approve)\s*#?{_REF}?(?:\s*(?:选项?|option)\s*(\d+))?\s*$", re.IGNORECASE)
_REJECT_RE = re.compile(
    rf"^(驳回|拒绝|继续修改|繼續修改|reject|request\s+changes)(?:\s*#?{_REF})?(?:[\s,，:：]+(.*))?$", re.IGNORECASE | re.DOTALL)
# Everyday words that count as a decision only with a number or a quoted card.
_NEEDS_REF = frozenset({"同意", "拒绝", "继续修改", "繼續修改", "request changes"})

# The heading an approval card starts with (see notify). Only the start of
# the quote is searched, so a card quoted by a channel that puts a title
# before it is still found.
_APPROVAL_NOTICE_RE = re.compile(
    r"(?:^|[【\[]|\| |· )(?:任务 #([\d.]+) 待审批|Task #([\d.]+) approval|(?:待审批|Approval) #(A?\d+))")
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


def parse(text: str, quoted: bool = False) -> Optional[Tuple[str, Optional[str], str, Optional[int]]]:
    """``(decision, number or None, note, option index or None)`` when the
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
    if not number and not quoted and " ".join(m.group(1).lower().split()) in _NEEDS_REF:
        return None
    return decision, number.upper() if number else None, note, choice


def quoted_approval(quoted: str) -> Optional[Tuple[str, bool]]:
    """``(number, legacy)`` when a quoted message is an approval's card.
    ``legacy`` marks a number that is an approval id rather than a task's."""
    m = _APPROVAL_NOTICE_RE.search((quoted or "").strip()[:_NOTICE_HEAD])
    if not m:
        return None
    by_task = m.group(1) or m.group(2)
    if by_task:
        return by_task, False
    return m.group(3), not m.group(3).startswith("A")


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


def _already_settled(approvals: List[dict], number: str, channel_type: str,
                     receiver: str) -> Optional[str]:
    """What to answer someone late to an approval that went to several places."""
    if not any(a["status"] != st.PENDING and (a.get("origin") or {}).get("copies")
               and _belongs_to(a, channel_type, receiver) for a in approvals):
        return None
    return i18n.t(f"#{number} 的审批已经处理过了。", f"The approval of #{number} was already settled.")


def _choose(items: List[dict], lead: str, lead_en: str, ref=ref_of) -> str:
    listed = "\n".join(f"- {ref(a)}「{a.get('label') or ''}」" for a in items[:10])
    example = ref(items[0])
    return i18n.t(f"{lead}请带上编号回复，例如「通过 {example}」：\n{listed}",
                  f"{lead_en} Reply with the number, e.g. \"approve {example}\":\n{listed}")


def _find(number: str, mine: List[dict], channel_type: str, receiver: str,
          quoted: Optional[str] = None) -> Tuple[Optional[dict], Optional[str]]:
    """The pending approval ``number`` means in this chat, or what to answer
    instead. ``quoted`` is the card the number was read from, if it was."""
    store = st.get_task_store()
    if number.startswith("A"):
        aid = int(number[1:])
        found = next((a for a in mine if a["id"] == aid and not a.get("task_id")), None)
        if found:
            return found, None
        old = store.get_approval(aid)
        return None, _already_settled([old] if old else [], number, channel_type, receiver)

    task_id, _, nth = number.partition(".")
    task_id = int(task_id)
    filed = sorted(store.list_approvals(task_id=task_id, limit=500), key=lambda a: a["id"]) if task_id else []
    pending = [a for a in mine if a.get("task_id") == task_id]
    if nth:
        chosen = filed[int(nth) - 1:int(nth)] if int(nth) else []
        found = next((a for a in pending if chosen and a["id"] == chosen[0]["id"]), None)
        return (found, None) if found else (None, _already_settled(chosen, number, channel_type, receiver))

    if quoted is not None:
        # A task asks more than once: the card must be the one still waiting.
        same = [a for a in pending if (a.get("label") or "") in quoted]
        if len(same) == 1:
            return same[0], None
        if pending:
            return None, _choose(pending, "无法确定引用的是哪一项审批。", "Unclear which approval is quoted.", full_ref)
    else:
        # A card from before task numbers may have asked for this very reply.
        old = legacy_approval(task_id)
        if old and [a["id"] for a in pending] != [old["id"]]:
            old_pending = next((a for a in mine if a["id"] == old["id"]), None)
            if old_pending and not filed:
                return old_pending, None
            either = pending + ([old_pending] if old_pending else [])
            if either:
                return None, _choose(either, f"编号 {number} 可能指不同的审批。",
                                     f"{number} could mean more than one approval.", full_ref)
            return None, _already_settled(filed + [old], number, channel_type, receiver)
    if len(pending) == 1:
        return pending[0], None
    if pending:
        return None, _choose(pending, f"任务 #{task_id} 有多项待审批。",
                             f"Task #{task_id} has several pending approvals.", full_ref)
    return None, _already_settled(filed, number, channel_type, receiver)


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
    card = quoted_approval(quoted)
    parsed = parse(own_text(text, quoted), quoted=card is not None)
    if parsed is None:
        return None
    decision, number, note, choice = parsed
    # A card from before task numbers names its approval by id, and so does a
    # reply to it that repeats the number.
    approval_id = None
    if card and card[1] and number in (None, card[0]):
        approval_id = int(card[0])
    from_card = None
    if approval_id is None and number is None and card:
        number, from_card = card[0], quoted
    return _decide(decision, number, note, channel_type, receiver, choice, member, is_group,
                   may_decide, approval_id=approval_id, quoted=from_card)


def _decide(decision: str, number: Optional[str], note: str,
            channel_type: str, receiver: str, choice: Optional[int] = None,
            member=None, is_group: bool = False,
            may_decide: Optional[Callable[[dict], bool]] = None,
            approval_id: Optional[int] = None, quoted: Optional[str] = None) -> Optional[str]:
    try:
        mine = _pending_for(channel_type, receiver)
    except Exception as e:
        logger.warning(f"[Task] Could not read approvals: {e}")
        return None
    refused = i18n.t("只有管理员或任务发起人可以处理这条审批。",
                     "Only an admin or whoever started the task can settle this approval.")
    if approval_id is not None:
        target = next((a for a in mine if a["id"] == approval_id), None)
        if target is None:
            old = st.get_task_store().get_approval(approval_id)
            return _already_settled([old], number_of(old), channel_type, receiver) if old else None
    elif number is not None:
        target, answer = _find(number, mine, channel_type, receiver, quoted)
        if target is None:
            return answer
    else:
        if may_decide is not None and mine:
            mine = [a for a in mine if may_decide(a)]
            if not mine:
                return refused
        if len(mine) != 1:
            return _choose(mine, "有多项待审批，", "Several approvals are pending.") if mine else None
        target = mine[0]
    if may_decide is not None and not may_decide(target):
        return refused

    from agent.task.approval import DecisionError, decide, refusal

    shown = number_of(target)
    named = f"#{shown}「{target.get('label') or ''}」"
    refused = refusal(member, target, is_group)
    if refused:
        return refused
    try:
        outcome = decide(target["id"], decision, note=note, via=channel_type or "im", choice=choice, member=member)
    except DecisionError as e:
        return i18n.t(f"{named}无法处理：{e}", f"{named} could not be settled: {e}")
    except Exception as e:
        logger.error(f"[Task] Decision on approval #{target['id']} failed: {e}")
        return i18n.t(f"{named}处理失败：{e}", f"{named} failed: {e}")

    settled = outcome.get("approval") if isinstance(outcome, dict) else None
    picked = (settled or {}).get("choice") or ""
    if decision == "approve" and picked:
        return i18n.t(f"已通过 {named}，选择「{picked}」，继续执行。",
                      f"Approved {named} with \"{picked}\"; carrying on.")
    if decision == "approve":
        return i18n.t(f"已通过 {named}，继续执行。", f"Approved {named}; carrying on.")
    return i18n.t(f"已要求修改 {named}，会按你的意见调整。",
                  f"Requested changes on {named}; adjusting per your note.")
