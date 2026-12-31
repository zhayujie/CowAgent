"""Feishu approval cards: an approval with buttons, and its button callbacks.

The card carries what the task asks, an optional note box and its buttons:
approve, or one per option when the approval offers some, and request changes. A click is honoured only from the chat or person the
approval was sent to; once settled, the card is replaced by a read-only one
showing the outcome. The buttons need the app's card callback; the card says
how to answer by text in case it is not set up.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Set, Tuple

from common import i18n

from agent.task.refs import number_of, ref_of

_TAG = "approval"
# Button names carry the action as well, for callbacks that drop the value.
_NAME_RE = re.compile(r"^cow_approval_(approve|reject)_(\d+)(?:_(\d+))?$")
_DETAILS_LIMIT = 2500


def _text(content: str, size: str = "") -> Dict[str, Any]:
    element = {"tag": "div", "text": {"tag": "plain_text", "content": content}}
    if size:
        element["text"]["text_size"] = size
    return element


def _button(label: str, kind: str, action: str, approval_id: int, receiver: str,
            choice: Optional[int] = None, brief: bool = False, card_id: str = "") -> Dict[str, Any]:
    value = {"cowagent": _TAG, "action": action, "approval_id": approval_id, "receiver": receiver}
    name = f"cow_approval_{action}_{approval_id}"
    if brief:
        value["brief"] = True
    if card_id:
        value["card_id"] = card_id
    if choice is not None:
        value["choice"] = choice
        name += f"_{choice}"
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": label},
        "type": kind,
        "name": name,
        "form_action_type": "submit",
        "behaviors": [{"type": "callback", "value": value}],
    }


def _clip(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def at_tags(mentions: list, attr: str = "id") -> list:
    """Each approver as a Feishu mention, or by name without an id of this app's."""
    out = []
    for person in mentions:
        name = re.sub(r"[<>]", "", str(person.get("name") or ""))
        uid = str(person.get("id") or "")
        if re.fullmatch(r"ou_[\w-]+", uid):
            out.append(f"<at {attr}={uid}></at>" if attr == "id" else f'<at {attr}="{uid}">{name}</at>')
        else:
            out.append(name)
    return out


def _facts(approval: dict, task: Optional[dict], mentions: Optional[list] = None) -> list:
    elements = []
    if task:
        elements.append(_text(i18n.t(f"任务 #{task['id']}  {task.get('title') or ''}",
                                     f"Task #{task['id']}  {task.get('title') or ''}"), size="notation"))
    if mentions:
        who = i18n.t("、", ", ").join(at_tags(mentions))
        elements.append({"tag": "markdown", "content": i18n.t(f"审批人：{who}", f"Approver: {who}")})
    elif task:
        from agent.task.approval import approver_names

        who = approver_names(task.get("origin"))
        if who:
            elements.append(_text(i18n.t(f"审批人：{who}", f"Approver: {who}"), size="notation"))
    if approval.get("summary"):
        from agent.task.notify import chat_details

        elements.append({"tag": "markdown", "content": _clip(chat_details(approval["summary"]), _DETAILS_LIMIT)})
    return elements


def _reply_hint(aid: str) -> Dict[str, Any]:
    return _text(i18n.t(f"按钮没反应时，直接回复「通过 {aid}」或「继续修改 {aid} 原因」",
                        f"If the buttons do nothing, reply \"approve {aid}\" or \"request changes {aid} <reason>\""),
                 size="notation")


def _header(approval: dict, number: str, state: str, state_en: str) -> str:
    label = approval.get("label") or ""
    if approval.get("task_id"):
        return i18n.t(f"任务 #{number} {state} · {label}", f"Task #{number} {state_en} · {label}")
    return i18n.t(f"{state} #{number} · {label}", f"{state_en.capitalize()} #{number} · {label}")


def _brief_title(task: dict, state: str, state_en: str) -> str:
    """The task's number and title, the only number a reminder shows."""
    number, title = task["id"], _clip(task.get("title") or "", 40)
    return i18n.t(f"任务 #{number} {state} · {title}", f"Task #{number} {state_en} · {title}")


def element_id(approval_id: int) -> str:
    """Names one approval's buttons inside a reply's card."""
    return f"approval_{approval_id}"


def _form(approval: dict, receiver: str, brief: bool = False, card_id: str = "",
          note_name: str = "note") -> Dict[str, Any]:
    aid = int(approval["id"])
    options = approval.get("options") or []
    if options:
        buttons = [(o, "primary" if i == 0 else "default", "approve", i) for i, o in enumerate(options)]
    else:
        buttons = [(i18n.t("通过", "Approve"), "primary", "approve", None)]
    buttons.append((i18n.t("继续修改", "Request changes"), "danger", "reject", None))
    hint = approval.get("note_hint") or i18n.t("意见（可选，继续修改时告诉它怎么改）",
                                               "Note (optional; when requesting changes, say what to do instead)")
    return {
        "tag": "form",
        "name": f"cow_approval_form_{aid}",
        "elements": [
            {
                "tag": "input",
                "name": note_name,
                "max_length": 200,
                "placeholder": {"tag": "plain_text", "content": hint},
            },
            {
                "tag": "column_set",
                "flex_mode": "flow",
                "horizontal_spacing": "small",
                "columns": [
                    {"tag": "column", "width": "auto",
                     "elements": [_button(text, kind, action, aid, receiver, choice, brief, card_id)]}
                    for text, kind, action, choice in buttons
                ],
            },
        ],
    }


def build_attached_form(approval: dict, task: dict, receiver: str, card_id: str) -> Dict[str, Any]:
    """The buttons to append to a reply's card."""
    aid = int(approval["id"])
    # Input names must be unique across the card.
    form = _form(approval, receiver, True, card_id, note_name=f"note_{aid}")
    form["element_id"] = element_id(aid)
    form["elements"].insert(0, _text(_brief_title(task, "待审批", "approval"), size="notation"))
    return form


def build_attached_result(approval: dict, task: dict) -> Dict[str, Any]:
    """What takes the buttons' place in a reply's card once settled."""
    state = {"approved": ("已通过", "approved"), "rejected": ("已要求修改", "changes requested")}.get(
        approval.get("status"), ("已失效", "closed"))
    lines = [_brief_title(task, *state)]
    if approval.get("choice"):
        lines.append(i18n.t(f"选择：{approval['choice']}", f"Chose: {approval['choice']}"))
    if approval.get("decision_note"):
        lines.append(i18n.t(f"意见：{approval['decision_note']}", f"Note: {approval['decision_note']}"))
    return dict(_text("\n".join(lines)), element_id=element_id(int(approval["id"])))


def build_pending_card(approval: dict, task: Optional[dict], receiver: str,
                       mentions: Optional[list] = None, brief: bool = False) -> Dict[str, Any]:
    """``brief`` leaves out what the task asks: the buttons alone, to go under
    a reply about an approval already sent."""
    ref = ref_of(approval)
    form = _form(approval, receiver, brief)
    return {
        "schema": "2.0",
        "config": {"update_multi": True, "enable_forward_interaction": False},
        "header": {
            "template": "orange",
            "title": {"tag": "plain_text", "content": _brief_title(task, "待审批", "approval") if brief else
                      _header(approval, ref, "待审批", "approval")},
        },
        "body": {"elements": [form] if brief else _facts(approval, task, mentions) + [form, _reply_hint(ref)]},
    }


def build_settled_card(approval: dict, task: Optional[dict], brief: bool = False) -> Dict[str, Any]:
    status = approval.get("status")
    if status == "approved":
        template, state, state_en = "green", "已通过", "approved"
    elif status == "rejected":
        template, state, state_en = "red", "已要求修改", "changes requested"
    else:
        template, state, state_en = "grey", "已失效", "closed"
    if brief and task:
        head = _brief_title(task, state, state_en)
        elements = [_text(head)]
    else:
        head = _header(approval, number_of(approval), state, state_en)
        elements = _facts(approval, task)
    if approval.get("choice"):
        elements.append(_text(i18n.t(f"选择：{approval['choice']}", f"Chose: {approval['choice']}")))
    if approval.get("decision_note"):
        elements.append(_text(i18n.t(f"意见：{approval['decision_note']}", f"Note: {approval['decision_note']}")))
    return {
        "schema": "2.0",
        "config": {"update_multi": True, "enable_forward_interaction": False},
        "header": {"template": template, "title": {"tag": "plain_text", "content": head}},
        "body": {"elements": elements},
    }


def parse_action(action: Dict[str, Any]) -> Optional[Tuple[str, int, str, Optional[int]]]:
    """``(action, approval_id, note, option index or None)`` for a click on an
    approval card."""
    value = action.get("value") or {}
    if value.get("cowagent") == _TAG:
        name, aid, choice = str(value.get("action") or ""), value.get("approval_id"), value.get("choice")
    else:
        m = _NAME_RE.match(str(action.get("name") or ""))
        if not m:
            return None
        name, aid, choice = m.group(1), m.group(2), m.group(3)
    try:
        aid = int(aid)
        choice = None if choice is None else int(choice)
    except (TypeError, ValueError):
        return None
    if name not in ("approve", "reject"):
        return None
    form = action.get("form_value") or {}
    note = str(form.get("note") or form.get(f"note_{aid}") or "").strip()
    return name, aid, note, choice


def handle_action(parsed: Tuple, callers: Set[str], instance_id: str,
                  operator_id: str = "", member=None, brief: bool = False,
                  attached: bool = False) -> Dict[str, Any]:
    """Settle the approval a click names and answer with the card's new look.
    ``attached`` buttons sit in a reply's card, which the answer must not
    replace: it carries the new ``element`` for the buttons instead."""
    from agent import members
    from agent.guest import contacts
    from agent.task import approval_route
    from agent.task import store as st
    from agent.task.approval import DecisionError, decide, refusal

    action, aid, note = parsed[:3]
    choice = parsed[3] if len(parsed) > 3 else None
    store = st.get_task_store()
    approval = store.get_approval(aid)
    # Whichever of the places it was sent to the click comes from.
    origin = next((
        p for p in approval_route.places((approval or {}).get("origin"))
        if p.get("channel_type") == "feishu" and p.get("receiver") in callers
        and not (p.get("instance_id") and instance_id and p["instance_id"] != instance_id)), None)
    if origin is None:
        return _toast("error", i18n.t("这条审批不属于当前会话", "This approval does not belong to this chat"))
    task = store.get_task(approval["task_id"]) if approval.get("task_id") else None
    access = contacts.access_of("feishu", instance_id, operator_id, bool(origin.get("is_group")))
    scope = contacts.control_scope(access)
    # A task's approver settles it wherever it was sent to them.
    approver = task is not None and member is not None and members.may_approve(member, task)
    if not approver and (scope == contacts.CONTROL_NONE or (
            scope == contacts.CONTROL_OWN and not contacts.started_by(approval.get("origin"), access))):
        return _toast("error", i18n.t("只有管理员或任务发起人可以处理这条审批",
                                      "Only an admin or whoever started the task can settle this approval"))
    def settled_as(found: dict, kind: str, message: str) -> Dict[str, Any]:
        if attached and task:
            return dict(_toast(kind, message), element=build_attached_result(found, task))
        return _respond(kind, message, build_settled_card(found, task, brief))

    if approval["status"] != st.PENDING:
        return settled_as(approval, "info", i18n.t("这条审批已经处理过了", "This approval was already settled"))
    refused = refusal(member, approval, bool(origin.get("is_group")))
    if refused:
        return _toast("error", refused)
    try:
        outcome = decide(aid, action, note=note, via="feishu", choice=choice, member=member)
    except DecisionError as e:
        fresh = store.get_approval(aid) or approval
        return settled_as(fresh, "info", str(e))
    settled = outcome["approval"]
    if action == "reject":
        message = i18n.t("已要求修改，任务会按你的意见调整", "Changes requested; the task will adjust")
    else:
        message = i18n.t("已通过，任务继续执行", "Approved; the task carries on")
    return settled_as(settled, "success", message)


def _respond(kind: str, content: str, card: Dict[str, Any]) -> Dict[str, Any]:
    response = _toast(kind, content)
    response["card"] = {"type": "raw", "data": card}
    return response


def _toast(kind: str, content: str) -> Dict[str, Any]:
    return {"toast": {"type": kind, "content": content}}
