"""The number people know an approval by: its task's.

``97`` is the approval task 97 is waiting on and ``97.2`` its second one, for
when the plain number is not enough. ``A5`` is an approval without a task.
"""

from __future__ import annotations

from typing import Optional

from agent.task import store as st


def legacy_approval(number: int) -> Optional[dict]:
    """The approval with this id, if its notice asked for a reply by approval
    id, as notices did before they used task numbers."""
    approval = st.get_task_store().get_approval(number)
    if approval is None or approval["payload"].get(st.BY_TASK_NUMBER):
        return None
    return approval


def number_of(approval: dict) -> str:
    """What to show for an approval."""
    return str(approval.get("task_id") or f"A{approval['id']}")


def full_ref(approval: dict) -> str:
    """A reply number naming this approval and no other."""
    task_id = approval.get("task_id")
    if not task_id:
        return number_of(approval)
    filed = st.get_task_store().list_approvals(task_id=task_id, limit=500)
    return f"{task_id}.{sum(a['id'] <= approval['id'] for a in filed)}"


def ref_of(approval: dict) -> str:
    """The number to reply with: the task's, unless that could mean another."""
    task_id = approval.get("task_id")
    if not task_id:
        return number_of(approval)
    old = legacy_approval(task_id)
    if len(st.get_task_store().pending_for_task(task_id)) > 1 or (old and old["id"] != approval["id"]):
        return full_ref(approval)
    return str(task_id)
