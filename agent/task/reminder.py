"""Buttons for a pending approval, under a chat reply that is about its task.

The program decides this from what the turn referred to; the model is told
nothing. Only approvals already pushed to the conversation are shown, so a
click is checked exactly as on the original card.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Tuple

from common import i18n

from agent.task import approval_route
from agent.task import store as st
from agent.task.refs import ref_of

# Explicit forms only: a bare "#12" may be a pull request or a list item.
# Approvals are shown to people under their task's number.
_TASK_REF = re.compile(
    r"(?:(?:任务|审批)\s*\[?#|\b(?:task|approval)\s*\[?#|/task/|#task-)(\d+)", re.IGNORECASE)
# A reply that names many tasks must not bury itself under cards.
LIMIT = 3


def pending_for_reply(texts: Iterable[str], task_ids: Iterable[int], channel_type: str,
                      receiver: str, instance_id: str = "") -> List[Tuple[dict, dict, dict]]:
    """``(approval, task, place)`` for the pending approvals of this chat that
    ``texts`` or ``task_ids`` refer to."""
    text = "\n".join(str(t or "") for t in texts)
    tasks = {int(n) for n in _TASK_REF.findall(text)} | set(task_ids)
    if not tasks or not receiver:
        return []
    store = st.get_task_store()
    found = []
    for approval in store.list_approvals(status=st.PENDING, limit=500):
        if approval.get("task_id") not in tasks:
            continue
        task = store.get_task(approval["task_id"])
        if (task or {}).get("notify_level") == "silent":
            continue
        origin = approval.get("origin") or (task or {}).get("origin")
        place = next((
            p for p in approval_route.places(origin)
            if p.get("channel_type") == channel_type and p.get("receiver") == receiver
            and not (p.get("instance_id") and instance_id and p["instance_id"] != instance_id)), None)
        if place is not None:
            found.append((approval, task, place))
    return found[:LIMIT]


def reply_line(approval: dict, task: dict) -> str:
    """The stand-in for buttons on a channel without them."""
    number, title = ref_of(approval), task.get("title") or ""
    options = approval.get("options") or []
    if options:
        listed = " / ".join(f"{i} {o}" for i, o in enumerate(options, 1))
        return i18n.t(
            f"待审批 #{number} {title}：回复「通过 {number} 选 N」（{listed}）或「继续修改 {number} 原因」",
            f"Approval #{number} {title}: reply \"approve {number} option N\" ({listed}) "
            f"or \"request changes {number} <reason>\"")
    return i18n.t(f"待审批 #{number} {title}：回复「通过 {number}」或「继续修改 {number} 原因」",
                  f"Approval #{number} {title}: reply \"approve {number}\" or \"request changes {number} <reason>\"")
