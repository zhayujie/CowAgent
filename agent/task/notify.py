"""Notices about tasks and approvals: fixed text templates and their delivery.

Notices are built from fixed templates around what the task wrote. Each one
goes to the task's origin channel (filtered by the task's notify level) and,
when one is configured, to a webhook. A channel that can show buttons gets an
approval as an interactive card instead of the reply-command text. The Web
console reads pending approvals straight from the store, so it needs nothing
from this module.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Dict, Optional

from common import i18n
from common.log import logger

from agent.task import store as st
from agent.task.refs import number_of, ref_of

EVENT_APPROVAL_PENDING = "approval_pending"
EVENT_TASK_DONE = "task_done"
EVENT_TASK_FAILED = "task_failed"

_ACTION_EVENTS = (EVENT_APPROVAL_PENDING, EVENT_TASK_FAILED)

SUMMARY_LIMIT = 200
DETAILS_LIMIT = 2500

TASK_LINK_PREFIX = "#task-"
# Channels that hand the text of a quoted message to the agent along with the
# reply, so quoting a notice can address its task.
QUOTE_REPLY_CHANNELS = ("weixin", "feishu")


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def action_summary(tool_name: str, tool_args: Any) -> str:
    """One line saying what a tool call does."""
    args = tool_args if isinstance(tool_args, dict) else {}
    if tool_name == "bash" and args.get("command"):
        body = str(args["command"])
    elif tool_name in ("write", "edit") and args.get("path"):
        body = str(args["path"])
    else:
        try:
            body = json.dumps(args, ensure_ascii=False)
        except Exception:
            body = str(args)
    return _clip(f"{tool_name}  {body}", SUMMARY_LIMIT)


def _task_ref(task: Optional[dict]) -> str:
    if not task:
        return ""
    title = task.get("title") or ""
    return i18n.t(f"任务 #{task['id']}「{title}」", f"Task #{task['id']} \"{title}\"")


_LOCAL_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\((?!https?://)[^)\s]+\)")


def chat_details(details: str) -> str:
    """Approval details for a chat: images on this machine only show in the
    console, so they become a pointer to it."""
    return _LOCAL_IMAGE_RE.sub(
        lambda m: i18n.t(f"（截图「{m.group(1)}」见控制台）" if m.group(1) else "（截图见控制台）",
                         f"(screenshot \"{m.group(1)}\" in the console)" if m.group(1) else "(screenshot in the console)"),
        details or "",
    )


def approval_card(approval: dict, task: Optional[dict] = None) -> str:
    aid = ref_of(approval)
    label = approval.get("label") or ""
    title = (task or {}).get("title") or ""
    options = approval.get("options") or []
    if options:
        listed = "\n".join(f"{i}. {o}" for i, o in enumerate(options, 1))
        reply = listed + "\n\n" + i18n.t(
            f"回复「通过 {aid} 选 N」选第 N 项（只回「通过 {aid}」即选第 1 项），或「继续修改 {aid} 原因」",
            f"Reply \"approve {aid} option N\" to pick one (\"approve {aid}\" picks the first), "
            f"or \"request changes {aid} <reason>\"")
    else:
        reply = i18n.t(f"回复「通过 {aid}」或「继续修改 {aid} 原因」",
                       f"Reply \"approve {aid}\" or \"request changes {aid} <reason>\"")
    if task:
        head = i18n.t(f"【任务 #{aid} 待审批】「{title}」请你确认：{label}",
                      f"[Task #{aid} approval] \"{title}\" asks you: {label}")
    else:
        head = i18n.t(f"【待审批 #{aid}】请你确认：{label}", f"[Approval #{aid}] asks you: {label}")
    details = chat_details(str(approval.get("summary") or "")).strip()
    if len(details) > DETAILS_LIMIT:
        details = details[:DETAILS_LIMIT].rstrip() + "…"
    from agent.task.approval import approver_names

    who = approver_names((task or {}).get("origin")) if task else ""
    if who:
        reply = i18n.t(f"审批人：{who}", f"Approver: {who}") + "\n" + reply
    return "\n\n".join(p for p in (head, details, reply) if p)


def task_link(task: dict) -> str:
    """A Markdown link the Web console opens as the task's detail view."""
    title = (task.get("title") or "").replace("[", "(").replace("]", ")")
    return f"[#{task['id']} {title}]({TASK_LINK_PREFIX}{task['id']})"


def task_url(task: dict) -> str:
    """The task's page in the Web console. Empty for the console's own tasks,
    which show as cards, and while no ``web_public_url`` is configured."""
    from config import conf

    if (task.get("origin") or {}).get("channel_type") in (None, "", "web"):
        return ""
    base = str(conf().get("web_public_url") or "").strip().rstrip("/")
    return f"{base}/task/{task['id']}" if base.startswith(("http://", "https://")) else ""


def task_url_note(task: dict) -> str:
    url = task_url(task)
    return i18n.t(f"任务页面：{url}", f"Task page: {url}") if url else ""


def done_heading(task_id: int, title: str, link: bool = False) -> str:
    """The first line of a finished task's result. A reply quoting it names the
    task by these words (see the ``task`` tool), so they must stay as they are."""
    ref = i18n.t(f"任务 #{task_id}", f"Task #{task_id}")
    if link:
        ref = f"[{ref}]({TASK_LINK_PREFIX}{task_id})"
    return i18n.t(f"【{ref} 已完成】{title or ''}", f"[{ref} done] {title or ''}")


def done_text(task: dict, result: str, quote_hint: bool = False) -> str:
    text = done_heading(task["id"], task.get("title") or "")
    if result:
        text = f"{text}\n\n{result}"
    if quote_hint:
        text += "\n\n" + i18n.t("（引用这条消息回复，可以让任务接着改）",
                                "(Quote this message in a reply to have the task carry on)")
    return text


def failed_text(task: dict, error: str, quote_hint: bool = False) -> str:
    lines = [
        i18n.t(f"【任务 #{task['id']} 执行失败】{task.get('title') or ''}",
               f"[Task #{task['id']} failed] {task.get('title') or ''}"),
        i18n.t(f"原因：{_clip(error, SUMMARY_LIMIT)}", f"Reason: {_clip(error, SUMMARY_LIMIT)}"),
    ]
    if quote_hint:
        lines.append(i18n.t("（引用这条消息回复补充信息，任务会接着处理）",
                            "(Quote this message in a reply with more to go on, and the task carries on)"))
    return "\n".join(lines)


def created_heading(task_id: int, title: str) -> str:
    return i18n.t(f"【任务 #{task_id} 已创建】{title or ''}", f"[Task #{task_id} created] {title or ''}")


def noted_heading(task_id: int, title: str) -> str:
    return i18n.t(f"【任务 #{task_id} 已收到补充】{title or ''}", f"[Task #{task_id} noted] {title or ''}")


# The most one message may hold, in UTF-8 bytes, on the channels that split a
# long text themselves and would leave the later parts without the number.
_MESSAGE_BYTES = {
    "weixin": 4000, "wechatcom_app": 2000, "wechat_kf": 2000, "wechatmp": 2000,
    "wechatmp_service": 2000, "discord": 1900, "telegram": 4000,
}


def split_notice(text: str, channel_type: str) -> list:
    """``text`` as the messages to send: each part of a long notice starts with
    its heading, so it shows the number and can be quoted."""
    limit = _MESSAGE_BYTES.get(channel_type or "")
    if not limit or len(text.encode("utf-8")) <= limit:
        return [text]
    from common.utils import split_string_by_utf8_length

    heading, _, body = text.partition("\n")
    room = limit - len(heading.encode("utf-8")) - 16
    parts = split_string_by_utf8_length(body.strip(), room)
    return [f"{heading} ({i}/{len(parts)})\n{part}" for i, part in enumerate(parts, 1)]


def can_quote_reply(task: Optional[dict]) -> bool:
    """Whether quoting this task's notice in its conversation reaches the task:
    the channel hands the quoted text to the agent, which passes the reply on,
    and the task delivers its next result there (a scheduled run's follow-up
    stays on the board)."""
    task = task or {}
    return (task.get("source") != st.SOURCE_SCHEDULE
            and (task.get("origin") or {}).get("channel_type") in QUOTE_REPLY_CHANNELS)


def _allowed(event: str, task: Optional[dict]) -> bool:
    level = (task or {}).get("notify_level") or "all"
    if level == "silent":
        return False
    if level == "action_only":
        return event in _ACTION_EVENTS
    return True


def _post_webhook(payload: Dict[str, Any]) -> None:
    from agent.task.settings import task_settings

    url = task_settings().get("notify_webhook")
    if not url:
        return

    def _send():
        try:
            import requests

            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code >= 400:
                logger.warning(f"[Task] Webhook answered {resp.status_code} for {payload.get('event')}")
        except Exception as e:
            logger.warning(f"[Task] Webhook delivery failed: {e}")

    threading.Thread(target=_send, daemon=True, name="task-webhook").start()


def _emit(event: str, text: str, task: Optional[dict] = None,
          approval: Optional[dict] = None, origin: Optional[dict] = None,
          push_origin: bool = True) -> None:
    from agent.task.origin import send_text_to_origin

    if not _allowed(event, task):
        return
    target = origin if origin is not None else (task or {}).get("origin") or {}
    # The Web console surfaces approvals in its own inbox; pushing the card
    # into the chat as well would put a reply-command into a page with buttons.
    if push_origin and target.get("channel_type") not in ("", "web", "task"):
        for part in split_notice(text, target.get("channel_type")):
            send_text_to_origin(target, part)
    payload = {
        "event": event,
        "task_id": (task or {}).get("id"),
        "approval_id": (approval or {}).get("id"),
        "title": (task or {}).get("title") or (approval or {}).get("label") or "",
        "text": text,
    }
    _post_webhook(payload)


def _send_approval_card(origin: dict, approval: dict, task: Optional[dict]) -> bool:
    """Show the approval with buttons, on a channel that can. Never raises."""
    from agent.task.origin import is_deliverable

    if not is_deliverable(origin) or origin.get("channel_type") in ("web", "task"):
        return False
    try:
        from agent.tools.scheduler.integration import _resolve_delivery_channel

        channel = _resolve_delivery_channel(
            origin.get("channel_type"), origin.get("instance_id") or "", origin.get("receiver") or ""
        )
        sender = getattr(channel, "send_approval_card", None)
        return bool(sender and sender(approval, task, origin))
    except Exception as e:
        logger.warning(f"[Task] Approval card for #{approval.get('id')} failed, sending text: {e}")
        return False


# Channels where this text, inside a message, mentions someone.
_TEXT_MENTIONS = ("slack", "discord")


def _mention_tags(place: dict, mentions: list) -> str:
    if not place.get("is_group") or place.get("channel_type") not in _TEXT_MENTIONS:
        return ""
    return " ".join(f"<@{m['id']}>" for m in mentions if m.get("id"))


def _send_reminder(place: dict, approval: dict, task: Optional[dict], mentions: list) -> None:
    """One line for approvers added where the approval already is."""
    from agent.task.origin import send_text_to_origin

    aid = approval["id"]
    ref = _task_ref(task) or f"#{number_of(approval)}"
    line = i18n.t(f"{ref}有审批等你处理", f"{ref}: an approval is waiting for you")
    try:
        from agent.tools.scheduler.integration import _resolve_delivery_channel

        channel = _resolve_delivery_channel(
            place.get("channel_type"), place.get("instance_id") or "", place.get("receiver") or "")
        sender = getattr(channel, "send_mention", None)
        if sender and sender(place, line, mentions):
            return
    except Exception as e:
        logger.warning(f"[Task] Reminder for approval #{aid} failed, sending text: {e}")
    who = _mention_tags(place, mentions) or i18n.t("、", ", ").join(m["name"] for m in mentions)
    send_text_to_origin(place, f"{who} {line}")


def notify_approval_pending(approval: dict, task: Optional[dict] = None) -> None:
    """Send an approval to every place its route names and has not reached."""
    from agent.task import approval_route
    from agent.task.origin import send_text_to_origin

    if not _allowed(EVENT_APPROVAL_PENDING, task):
        return
    origin = approval.get("origin") or (task or {}).get("origin") or {}
    text = approval_card(approval, task)
    fresh, reminders, waiting = approval_route.pending_sends(origin)
    for place in fresh:
        if _send_approval_card(place, approval, task):
            continue
        parts = split_notice(text, place.get("channel_type"))
        tags = _mention_tags(place, place.get("mentions") or [])
        if tags:
            parts[-1] += "\n" + tags
        for part in parts:
            send_text_to_origin(place, part)
    for place, mentions in reminders:
        _send_reminder(place, approval, task, mentions)
    if waiting:
        from agent.task.approval import approver_names

        who = approver_names((task or {}).get("origin"))
        ref = i18n.t(f"任务 #{task['id']}：", f"Task #{task['id']}: ") if task else ""
        send_text_to_origin(waiting, ref + i18n.t(f"等 {who} 审批", f"waiting for {who} to approve"))
    _emit(EVENT_APPROVAL_PENDING, text, task, approval, origin, push_origin=False)


def notify_task_failed(task: dict, error: str) -> None:
    _emit(EVENT_TASK_FAILED, failed_text(task, error, quote_hint=can_quote_reply(task)), task)


def notify_task_done(task: dict, result: str) -> None:
    """Webhook only: the result itself is delivered by the runner."""
    _emit(EVENT_TASK_DONE, done_text(task, result), task, push_origin=False)
