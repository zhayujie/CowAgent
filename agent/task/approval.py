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

from agent.task import store as st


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
    aid, title = approval["id"], approval.get("label") or ""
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
        f"[审批结果] 用户驳回了 #{aid}「{title}」，意见：{note or '（未填写）'}。"
        "不要按原计划执行，按用户意见调整；调整后的方案仍需确认时可以再次请求。",
        f"[Approval result] The user rejected #{aid} \"{title}\". Note: {note or '(none given)'}. "
        "Do not go ahead as planned; adjust to the note, and ask again if the new plan needs approval.",
    )


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------

class DecisionError(Exception):
    pass


def decide(
    approval_id: int,
    decision: str,
    note: str = "",
    via: str = "web",
    background: bool = True,
    choice: Optional[int] = None,
) -> Dict[str, Any]:
    """Settle one approval and set its task moving again.

    On an approval that offers options, approving picks one: ``choice`` is
    its index, and none picks the first, the recommended one.

    The decision is recorded before this returns; requeueing the task happens
    after, on a thread of its own unless ``background`` is False, so a chat
    card's callback answers at once.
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
    if not store.decide_approval(approval_id, status, note=note, via=via, choice=picked):
        raise DecisionError("approval already settled")
    approval = store.get_approval(approval_id)
    logger.info(f"[Task] Approval #{approval_id} {status} via {via}")
    if background:
        threading.Thread(target=_carry_out, args=(approval, approve, note),
                         daemon=True, name=f"approval-{approval_id}").start()
    else:
        _carry_out(approval, approve, note)
    return {"approval": approval}


def _carry_out(approval: dict, approve: bool, note: str) -> None:
    if approval.get("kind") == "asset_conflict":
        try:
            from agent.assets.conflicts import carry_out

            carry_out(approval, approve)
        except Exception as e:
            logger.error(f"[Task] Settling asset conflict #{approval['id']} failed: {e}")
        return
    try:
        _resume(approval, checkpoint_message(approval), _decision_display(approval, approve, note))
    except Exception as e:
        logger.error(f"[Task] Resuming after approval #{approval['id']} failed: {e}")


def _decision_display(approval: dict, approve: bool, note: str) -> str:
    """How a decision reads in the task's transcript. The console recognises
    these lines by their opening words and number, so keep that shape."""
    aid, label = approval["id"], approval.get("label") or ""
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


def _resume(approval: dict, message: str, display: str) -> None:
    """Hand the outcome to the task. A task still running picks it up when
    its turn ends; a waiting one goes back in the queue once nothing else is
    pending."""
    store = st.get_task_store()
    task_id = approval.get("task_id")
    if not task_id:
        return
    store.append_pending_input(task_id, message, display)
    task: Optional[Dict[str, Any]] = store.get_task(task_id)
    if task is None or task["status"] != st.WAITING or store.pending_for_task(task_id):
        return
    if store.update_task(task_id, expect_status=[st.WAITING], status=st.QUEUED):
        from agent.task.runner import wake_runner

        wake_runner()
