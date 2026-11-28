"""Approvals in a task: the gate on the kinds of action it asks about, and
what happens once the user decides.

A task names the kinds of action it wants confirmed (see ``confirm``). When a
call in that task is one of them, it does not run: it is parked as a pending
approval and the model is told the action has not happened. Approving runs
the saved call directly, never through the model, and the task then carries
on with the outcome; rejecting carries it on with the user's note.

A checkpoint is an approval the task asked for itself (``request_approval``):
nothing is held, so deciding one only carries the task on with the decision.
Neither path keeps a thread waiting, so a decision survives a restart.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from typing import Any, Dict, Optional

from common import i18n
from common.log import logger

from agent.task import confirm as cf
from agent.task import store as st
from agent.task.settings import is_enabled

EXEC_RESULT_LIMIT = 4000


@dataclass
class GateDecision:
    action: str = "auto"  # auto | ask | replay
    approval: Optional[Dict[str, Any]] = None
    message: str = ""


AUTO = GateDecision()


def check(agent, tool_name: str, arguments: Any, shell: Optional[str] = None) -> GateDecision:
    """Decide what to do with one tool call. Only a task's own calls are
    gated, and only for the kinds of action the task asks about."""
    if not is_enabled():
        return AUTO
    session_id = str(getattr(agent, "_current_session_id", "") or "")
    task_id = _task_id_of(getattr(agent, "_current_context", None), session_id)
    if not task_id:
        return AUTO
    store = st.get_task_store()
    task = store.get_task(task_id)
    if task is None or not task.get("confirm"):
        return AUTO
    kind = cf.match(task["confirm"], tool_name, arguments, agent=agent, shell=shell)
    if kind is None:
        return AUTO

    earlier = store.recent_decision(session_id, tool_name, arguments)
    if earlier is not None:
        return GateDecision(action="replay", approval=earlier, message=_replay_message(earlier))

    from agent.task.notify import action_summary, notify_approval_pending

    label = cf.label(kind)
    approval = store.create_approval(
        kind=st.KIND_ACTION,
        task_id=task_id,
        agent_id=str(getattr(agent, "_current_agent_id", "") or "") or task.get("agent_id", ""),
        session_id=session_id,
        origin=task.get("origin") or {},
        tool_name=tool_name,
        tool_args=arguments if isinstance(arguments, dict) else {"value": arguments},
        rule_id=kind,
        label=label,
        summary=action_summary(tool_name, arguments),
    )
    if approval.pop("is_new", False):
        try:
            notify_approval_pending(approval, task)
        except Exception as e:
            logger.warning(f"[Task] Approval notice failed: {e}")
    logger.info(f"[Task] #{task_id} {tool_name} parked for approval #{approval['id']} ({kind})")
    return GateDecision(
        action="ask", approval=approval,
        message=i18n.t(
            f"此操作需要用户审批（#{approval['id']}：{label}），尚未执行。"
            "请先完成不依赖它的步骤，然后结束本轮，并简要说明在等待哪一项审批。",
            f"This action needs the user's approval (#{approval['id']}: {label}) and has NOT run. "
            "Finish whatever does not depend on it, then end this turn and briefly say "
            "which approval you are waiting for.",
        ),
    )


def _task_id_of(context, session_id: str) -> Optional[int]:
    if context is not None:
        try:
            if context.get("is_task") and context.get("task_id"):
                return int(context.get("task_id"))
        except (TypeError, ValueError):
            pass
    return st.task_id_from_session(session_id)


def checkpoint_message(approval: dict) -> str:
    """What the model is told about a decided checkpoint."""
    aid, title = approval["id"], approval.get("label") or ""
    note = approval.get("decision_note") or ""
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


def _replay_message(approval: dict) -> str:
    aid = approval["id"]
    if approval.get("status") == st.APPROVED:
        return i18n.t(
            f"该操作已在审批 #{aid} 通过后执行过，不要重复执行。执行结果：\n{approval.get('exec_result') or ''}",
            f"This action already ran after approval #{aid}; do not run it again. "
            f"Result:\n{approval.get('exec_result') or ''}",
        )
    note = approval.get("decision_note") or i18n.t("无", "none")
    return i18n.t(
        f"该操作已在审批 #{aid} 中被用户驳回（意见：{note}），不要再执行，请换一种方式。",
        f"The user rejected this action in approval #{aid} (note: {note}). "
        "Do not run it; take another approach.",
    )


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------

class DecisionError(Exception):
    pass


def _get_bridge():
    from agent.task.runner import _get_bridge as runner_bridge

    return runner_bridge()


def _execute_saved_call(approval: dict, tool_args: dict) -> str:
    """Run the approved call on the session's own Agent and return its output.

    Goes through the session's permission mode like any other call: approval
    adds consent for this action, it does not lift the session's boundary.
    """
    from common.runtime_identity import identity_scope

    tool_name = approval.get("tool_name") or ""
    agent_bridge = _get_bridge()
    agent_id = approval.get("agent_id") or None
    session_id = approval.get("session_id") or None
    with identity_scope(agent_id=agent_id):
        agent = agent_bridge.get_agent(session_id=session_id, agent_id=agent_id)
        if agent is None:
            raise DecisionError("agent unavailable")
        tool = next((t for t in agent.tools if t.name == tool_name), None)
        if tool is None:
            raise DecisionError(f"tool not found: {tool_name}")
        try:
            from agent.permission import FULL_ACCESS, check_tool_call

            mode = agent.effective_permission_mode()
            if mode != FULL_ACCESS:
                verdict = check_tool_call(
                    mode, tool_name, tool_args, cwd=agent.effective_cwd(),
                    write_roots=agent.write_roots(), protected_paths=agent.protected_paths(),
                )
                if not verdict.allowed:
                    return f"Error: {verdict.reason}"
        except Exception as e:
            logger.debug(f"[Task] Permission check skipped for approved call: {e}")
        tool.model = agent.model
        tool.context = agent
        result = tool.execute_tool(tool_args)
    body = result.result
    if isinstance(body, (dict, list)):
        body = json.dumps(body, ensure_ascii=False)
    text = str(body or "")
    if result.status != "success":
        text = f"Error: {text}"
    if len(text) > EXEC_RESULT_LIMIT:
        text = text[:EXEC_RESULT_LIMIT] + "…"
    return text


def decide(
    approval_id: int,
    decision: str,
    note: str = "",
    always_auto: bool = False,
    via: str = "web",
    background: bool = True,
) -> Dict[str, Any]:
    """Settle one approval and set its task moving again.

    The decision is recorded before this returns; running the approved call
    and requeueing the task happen after, on a thread of their own unless
    ``background`` is False, so a chat card's callback answers at once.
    ``always_auto`` stops the task asking about this kind of action.
    """
    store = st.get_task_store()
    approval = store.get_approval(approval_id)
    if approval is None:
        raise DecisionError("approval not found")
    if approval["status"] != st.PENDING:
        raise DecisionError("approval already settled")
    if approval.get("kind") not in st.APPROVAL_KINDS:
        raise DecisionError("this approval can no longer be decided; stop the task instead")
    approve = decision == "approve"
    status = st.APPROVED if approve else st.REJECTED
    if not store.decide_approval(approval_id, status, note=note, via=via):
        raise DecisionError("approval already settled")
    approval = store.get_approval(approval_id)
    logger.info(f"[Task] Approval #{approval_id} {status} via {via}")
    if approve and always_auto and approval.get("kind") == st.KIND_ACTION:
        _stop_asking(approval)
    if background:
        threading.Thread(target=_carry_out, args=(approval, approve, note),
                         daemon=True, name=f"approval-{approval_id}").start()
    else:
        _carry_out(approval, approve, note)
    return {"approval": approval}


def _carry_out(approval: dict, approve: bool, note: str) -> None:
    approval_id = approval["id"]
    if approval.get("kind") == st.KIND_CHECKPOINT:
        try:
            _resume(approval, checkpoint_message(approval), _decision_display(approval, approve, note))
        except Exception as e:
            logger.error(f"[Task] Resuming after approval #{approval_id} failed: {e}")
        return
    if approve:
        try:
            output = _execute_saved_call(approval, approval.get("tool_args") or {})
        except Exception as e:
            output = f"Error: {e}"
        st.get_task_store().set_exec_result(approval_id, output)
        message = i18n.t(
            f"[审批结果] 审批 #{approval_id} 已通过，工具 {approval['tool_name']} 已由系统执行，"
            f"结果：\n{output}\n\n请继续完成任务，不要重复执行该操作。",
            f"[Approval result] Approval #{approval_id} was granted and {approval['tool_name']} "
            f"has been run by the system. Result:\n{output}\n\nContinue the task; do not run that action again.",
        )
        display = _decision_display(approval, True, note)
    else:
        reason = note or i18n.t("（未填写）", "(none given)")
        message = i18n.t(
            f"[审批结果] 审批 #{approval_id} 被驳回，该操作未执行。用户意见：{reason}\n"
            "请据此调整方案，不要再执行原操作。",
            f"[Approval result] Approval #{approval_id} was rejected and the action did not run. "
            f"User's note: {reason}\nAdjust your plan accordingly and do not attempt that action again.",
        )
        display = _decision_display(approval, False, note)
    try:
        _resume(approval, message, display)
    except Exception as e:
        logger.error(f"[Task] Resuming after approval #{approval_id} failed: {e}")


def _decision_display(approval: dict, approve: bool, note: str) -> str:
    """How a decision reads in the task's transcript. The console recognises
    these lines by their opening words and number, so keep that shape."""
    aid, label = approval["id"], approval.get("label") or ""
    if approve:
        text = i18n.t(f"已通过 #{aid}：{label}", f"Approved #{aid}: {label}")
    else:
        text = i18n.t(f"已驳回 #{aid}：{label}", f"Rejected #{aid}: {label}")
    if note:
        text += i18n.t(f"（{note}）", f" ({note})")
    return text


def _stop_asking(approval: dict) -> None:
    """Drop this approval's kind from its task's list ("don't ask again")."""
    kind = approval.get("rule_id") or ""
    task_id = approval.get("task_id")
    store = st.get_task_store()
    task = store.get_task(task_id) if task_id else None
    if task is None or kind not in task.get("confirm", []):
        return
    store.update_task(task_id, confirm=[k for k in task["confirm"] if k != kind])
    logger.info(f"[Task] #{task_id} no longer asks about {kind}")


def _resume(approval: dict, message: str, display: str) -> None:
    """Hand the outcome to the task. A task still running picks it up when
    its turn ends; a waiting one goes back in the queue once nothing else is
    pending."""
    store = st.get_task_store()
    task_id = approval.get("task_id")
    if not task_id:
        return
    store.append_pending_input(task_id, message, display)
    task = store.get_task(task_id)
    if task is None or task["status"] != st.WAITING or store.pending_for_task(task_id):
        return
    if store.update_task(task_id, expect_status=[st.WAITING], status=st.QUEUED, wait_type=""):
        from agent.task.runner import wake_runner

        wake_runner()
