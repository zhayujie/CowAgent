"""Approvals in a task: what happens once the user decides.

An approval is a point where the task stopped to ask (``request_approval``).
Nothing is held while it waits, so deciding one only carries the task on
with the decision and the user's note. No thread waits on it either, so a
decision survives a restart.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, Optional

from common import i18n
from common.log import logger

from agent.members import Member
from agent.task import store as st
from agent.task.refs import number_of


def _task_id_of(context, session_id: str) -> Optional[int]:
    if context is not None:
        try:
            if context.get("is_task") and context.get("task_id"):
                return int(context.get("task_id"))
        except (TypeError, ValueError):
            pass
    return st.task_id_from_session(session_id)


def checkpoint_message(approval: dict) -> str:
    """What the model is told about a decided approval."""
    aid, title = number_of(approval), approval.get("label") or ""
    note = approval.get("decision_note") or ""
    choice = approval.get("choice") or ""
    if approval.get("status") == st.APPROVED and choice:
        return i18n.t(
            f"[审批结果] 用户在 #{aid}「{title}」中选择了「{choice}」" + (f"，意见：{note}" if note else "")
            + "。按这个选择继续，不要再就此请求确认。",
            f"[Approval result] On #{aid} \"{title}\" the user chose \"{choice}\"" + (f" with the note: {note}" if note else "")
            + ". Go on with that choice; do not ask about this again.",
        )
    if approval.get("status") == st.APPROVED:
        return i18n.t(
            f"[审批结果] 用户已通过 #{aid}「{title}」" + (f"，意见：{note}" if note else "")
            + "。请按计划继续，不要再就此请求确认。",
            f"[Approval result] The user approved #{aid} \"{title}\"" + (f" with the note: {note}" if note else "")
            + ". Go on as planned; do not ask about this again.",
        )
    return i18n.t(
        f"[审批结果] 用户要求修改 #{aid}「{title}」，意见：{note or '（未填写）'}。"
        "不要按原计划执行，按用户意见调整；调整后的方案仍需确认时可以再次请求。",
        f"[Approval result] The user requested changes to #{aid} \"{title}\". Note: {note or '(none given)'}. "
        "Do not go ahead as planned; adjust to the note, and ask again if the new plan needs approval.",
    )


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------

class DecisionError(Exception):
    pass


def refusal(member: Optional[Member], approval: dict, is_group: bool) -> str:
    """Why this person may not settle an approval, or "". The console, the
    Feishu card and text replies all ask here.

    Without members everyone who reaches it may, as there is nobody to tell
    apart. With them only the task's approvers may, except in the private chat
    of someone without an account who started the task themselves.
    """
    from agent import members

    if not members.has_members():
        return ""
    task = st.get_task_store().get_task(approval["task_id"]) if approval.get("task_id") else None
    if task is None and not is_group:
        return ""
    if members.may_approve(member, task):
        return ""
    origin = (task or {}).get("origin") or {}
    if (not is_group and (member is None or not member.id)
            and not origin.get("member_id") and not members.named_approvers(origin)):
        return ""
    who = approver_names(origin)
    return i18n.t(f"你不是这项任务的审批人，请由 {who} 审批",
                  f"You are not an approver of this task; {who} can settle it")


def approver_names(origin: Optional[dict]) -> str:
    """The approvers as people read them; "" while there is a single user."""
    from agent import members

    if not members.has_members():
        return ""
    found = (members.get(i) for i in members.approvers_of(origin))
    return i18n.t("、", ", ").join(p.name for p in found if p is not None)


def decide(
    approval_id: int,
    decision: str,
    note: str = "",
    via: str = "web",
    background: bool = True,
    choice: Optional[int] = None,
    member: Optional[Member] = None,
) -> Dict[str, Any]:
    """Settle one approval and set its task moving again.

    On an approval that offers options, approving picks one: ``choice`` is
    its index, and none picks the first, the recommended one.

    ``member`` is the person deciding, where the instance knows its people;
    their name stays on the approval.

    Record the decision and queue its input together. Waking the runner or
    carrying out an asset choice can then happen in the background.
    """
    store = st.get_task_store()
    approval = store.get_approval(approval_id)
    if approval is None:
        raise DecisionError("approval not found")
    if approval["status"] != st.PENDING:
        raise DecisionError("approval already settled")
    approve = decision == "approve"
    status = st.APPROVED if approve else st.REJECTED
    picked = ""
    options = approval.get("options") or []
    if approve and options:
        index = 0 if choice is None else choice
        if not 0 <= index < len(options):
            raise DecisionError("no such option")
        picked = options[index]
    task_input = None
    if approval.get("task_id") and approval.get("kind") != "asset_conflict":
        decided = dict(approval, status=status, decision_note=note, choice=picked)
        task_input = checkpoint_message(decided), _decision_display(decided, approve, note)
    if not store.decide_approval(approval_id, status, note=note, via=via, choice=picked,
                                 task_input=task_input, by=member.name if member else ""):
        raise DecisionError("approval already settled")
    approval = store.get_approval(approval_id)
    task = store.get_task(approval["task_id"]) if task_input else None
    queued = bool(task and task["status"] == st.QUEUED)
    logger.info(f"[Task] Approval #{approval_id} {status} via {via}" + (f" by {member.id}" if member else ""))
    if background:
        threading.Thread(target=_carry_out, args=(approval, approve, queued),
                         daemon=True, name=f"approval-{approval_id}").start()
    else:
        _carry_out(approval, approve, queued)
    return {"approval": approval}


def _carry_out(approval: dict, approve: bool, queued: bool) -> None:
    if approval.get("kind") == "asset_conflict":
        try:
            from agent.assets.conflicts import carry_out

            carry_out(approval, approve)
        except Exception as e:
            logger.error(f"[Task] Settling asset conflict #{approval['id']} failed: {e}")
        return
    try:
        if queued:
            _resume(approval["task_id"])
    except Exception as e:
        logger.error(f"[Task] Resuming after approval #{approval['id']} failed: {e}")


def _decision_display(approval: dict, approve: bool, note: str) -> str:
    """How a decision reads in the task's transcript. The console recognises
    these lines by their opening words and number, so keep that shape."""
    aid, label = number_of(approval), approval.get("label") or ""
    choice = approval.get("choice") or ""
    if approve and choice:
        text = i18n.t(f"已通过 #{aid}：{label} · 选择「{choice}」", f"Approved #{aid}: {label} · chose \"{choice}\"")
    elif approve:
        text = i18n.t(f"已通过 #{aid}：{label}", f"Approved #{aid}: {label}")
    else:
        text = i18n.t(f"已驳回 #{aid}：{label}", f"Rejected #{aid}: {label}")
    if note:
        text += i18n.t(f"（{note}）", f" ({note})")
    return text


def _resume(task_id: int) -> None:
    """A delayed worker must never change the state of a later round."""
    task = st.get_task_store().get_task(task_id)
    if task and task["status"] == st.QUEUED:
        from agent.task.runner import wake_runner

        wake_runner()
