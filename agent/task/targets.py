"""Where a task's notices and result go.

A target is a bot (an IM channel instance running now) and one of the chats
it has already talked in (the scheduler's recipient directory), so it is
always one the channel can reach and the user has used before. Chats of bots
no longer configured, and of channels that are not chats (the API, Agent to
Agent), are not offered. A task keeps its target in its origin: picking one
swaps the origin's delivery fields and leaves the rest (the Agent, the
permission mode, the conversation excerpt) alone. No target means the
console only.

A target may also be a member of the instance. It then reaches them in the
chat they last used with a bot, looked up again before each run, and always in
their inbox in the console.
"""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from common import i18n
from common.log import logger

from channel.channel_instances import _CHANNEL_TYPE_LABELS as _CHANNEL_TYPE_ZH

# Delivery fields of an origin; everything else in it describes the task.
_DELIVERY_FIELDS = ("channel_type", "receiver", "is_group", "session_id", "instance_id",
                    "dingtalk_sender_staff_id", "target_name")
# Names the directory records when the channel gives none.
_GENERIC_NAMES = frozenset({"", "群聊", "用户", "未知", "group", "user", "unknown"})
_CHANNEL_LABELS_EN = {
    "feishu": "Feishu", "dingtalk": "DingTalk", "wecom_bot": "WeCom bot", "weixin": "WeChat",
}

_names: Dict[str, str] = {}
_bot_names: Dict[str, str] = {}
_names_lock = threading.Lock()


def _directory():
    from agent.tools.scheduler.integration import get_recipient_store

    return get_recipient_store()


def channel_label(channel_type: str) -> str:
    from channel.channel_instances import _CHANNEL_TYPE_LABELS

    if channel_type == "web":
        return i18n.t("控制台", "Console")
    zh = _CHANNEL_TYPE_LABELS.get(channel_type, channel_type)
    return i18n.t(zh, _CHANNEL_LABELS_EN.get(channel_type, zh))


def _instances() -> list:
    try:
        from channel.channel_instances import cached_channel_instances
        from config import conf

        return list(cached_channel_instances(conf()))
    except Exception as e:
        logger.debug(f"[Task] Channel instances unavailable: {e}")
        return []


def _live_channel(instance_id: str):
    """The running channel of an instance; ``False`` when nothing runs channels."""
    try:
        from common.channel_registry import get_channel_manager

        manager = get_channel_manager()
    except Exception:
        manager = None
    return manager.get_channel(instance_id) if manager is not None else False


def _bot_name(inst, live) -> str:
    """What people call this bot: its own name in the app when the channel can
    tell, else the name it was given here. Asked once per process."""
    with _names_lock:
        if inst.instance_id in _bot_names:
            return _bot_names[inst.instance_id]
    name = ""
    lookup = getattr(live, "bot_display_name", None) if live else None
    if lookup is not None:
        try:
            name = str(lookup() or "").strip()
        except Exception as e:
            logger.debug(f"[Task] Bot name lookup for {inst.instance_id} failed: {e}")
    if not name:
        given = str(inst.name or (inst.credentials or {}).get("feishu_bot_name") or "").strip()
        if given and given != channel_label(inst.channel_type) and given not in _CHANNEL_TYPE_ZH.values():
            name = given
    with _names_lock:
        _bot_names[inst.instance_id] = name
    return name


def _bots() -> List[Dict[str, Any]]:
    """The IM bots running now, as ``{instance_id, channel_type, channel_label, name}``."""
    from channel.channel_instances import MULTI_INSTANCE_READY

    bots = []
    for inst in _instances():
        if inst.channel_type not in MULTI_INSTANCE_READY:
            continue
        live = _live_channel(inst.instance_id)
        if live is None:
            continue
        bots.append({
            "instance_id": inst.instance_id,
            "channel_type": inst.channel_type,
            "channel_label": channel_label(inst.channel_type),
            "name": _bot_name(inst, live),
        })
    return bots


def _bot_label(bot: Dict[str, Any], same_type: int) -> str:
    if bot["name"]:
        return f"{bot['channel_label']} · {bot['name']}"
    if same_type > 1:
        return f"{bot['channel_label']} · {bot['instance_id'][-6:]}"
    return bot["channel_label"]


def bot_names() -> Dict[str, str]:
    """What the running bots are called, by instance id."""
    return {b["instance_id"]: b["name"] for b in _bots() if b["name"]}


def has_real_name(name: Any) -> bool:
    return str(name or "").strip().lower() not in _GENERIC_NAMES


def _looked_up_name(entry: dict) -> str:
    """The chat's real name from its channel, when the directory has none.
    Asked once per process; a channel that cannot tell is not asked again."""
    key = f"{entry['instance_id']}\x00{entry['receiver']}"
    with _names_lock:
        if key in _names:
            return _names[key]
    name = ""
    try:
        from agent.tools.scheduler.integration import _resolve_delivery_channel

        channel = _resolve_delivery_channel(entry["channel_type"], entry["instance_id"], entry["receiver"])
        lookup = getattr(channel, "chat_display_name", None)
        if lookup is not None:
            name = str(lookup(entry["receiver"], bool(entry.get("is_group"))) or "").strip()
    except Exception as e:
        logger.debug(f"[Task] Name lookup for {entry.get('receiver')} failed: {e}")
    with _names_lock:
        _names[key] = name
    return name


def _display_name(entry: dict) -> str:
    name = str(entry.get("name") or "").strip()
    if has_real_name(name) and name != entry.get("receiver"):
        return name
    return _looked_up_name(entry)


def _seen_at(entry: dict) -> float:
    try:
        return datetime.fromisoformat(entry.get("last_seen_at") or "").timestamp()
    except (TypeError, ValueError):
        return 0.0


def _view(entry: dict, bot: Dict[str, Any]) -> Dict[str, Any]:
    receiver = entry["receiver"]
    return {
        "channel_type": entry["channel_type"],
        "channel_label": channel_label(entry["channel_type"]),
        "instance_id": entry["instance_id"],
        "bot_name": bot.get("name") or "",
        "receiver": receiver,
        "name": _display_name(entry),
        "is_group": bool(entry.get("is_group")),
        "session_id": entry.get("session_id") or receiver,
        "last_seen_at": _seen_at(entry),
    }


def _entries() -> List[dict]:
    try:
        return [e for e in _directory().list() if e.get("channel_type") and e.get("receiver")]
    except Exception as e:
        logger.warning(f"[Task] Recipient directory unavailable: {e}")
        return []


def list_targets() -> List[Dict[str, Any]]:
    """Every chat a task can report to, most recently active first."""
    bots = {b["instance_id"]: b for b in _bots()}
    views = [_view(e, bots[e["instance_id"]]) for e in _entries() if e["instance_id"] in bots]
    views.sort(key=lambda v: v["last_seen_at"], reverse=True)
    return views


def list_bots() -> List[Dict[str, Any]]:
    """The running bots, each with the chats it can report to (most recent
    first), for a two-step "which bot, then which chat" choice."""
    bots = _bots()
    by_type: Dict[str, int] = {}
    for bot in bots:
        by_type[bot["channel_type"]] = by_type.get(bot["channel_type"], 0) + 1
    chats: Dict[str, List[Dict[str, Any]]] = {b["instance_id"]: [] for b in bots}
    for view in list_targets():
        chats[view["instance_id"]].append(view)
    return [
        {**bot, "label": _bot_label(bot, by_type[bot["channel_type"]]), "chats": chats[bot["instance_id"]]}
        for bot in bots
    ]


def chat_avatars() -> Dict[str, str]:
    """Avatars the contact directory has for the chats tasks can report to,
    keyed ``"<instance_id>\\n<receiver>"``; the owner's own pick wins."""
    from agent.guest import store

    out: Dict[str, str] = {}
    for row in store.list_contacts(reachable=True):
        avatar = row.get("alias_avatar") or row.get("avatar") or ""
        key = f"{row['instance_id']}\n{row['receiver']}"
        if avatar and key not in out:
            out[key] = avatar
    return out


def get_target(instance_id: str, receiver: str) -> Optional[Dict[str, Any]]:
    try:
        entry = _directory().get(instance_id, receiver)
    except Exception:
        return None
    if not entry:
        return None
    bot = next((b for b in _bots() if b["instance_id"] == entry["instance_id"]), None)
    return _view(entry, bot or {})


def member_chat(member_id: str) -> Optional[Dict[str, Any]]:
    """The private chat that reaches a member: of the accounts they linked, the
    one last heard from on a bot that is running. None when there is none."""
    from agent import members
    from agent.guest import store

    linked = members.identities(member_id)
    if not linked:
        return None
    accounts = {(i["source"], i["instance_id"], i["external_id"]) for i in linked}
    people = {(i["source"], i["person_id"]) for i in linked if i["person_id"]}
    bots = {b["instance_id"]: b for b in _bots()}
    try:
        rows = store.list_contacts(reachable=True)
    except Exception as e:
        logger.warning(f"[Task] Contacts unavailable: {e}")
        return None
    for row in rows:
        if row["kind"] != "user" or row["instance_id"] not in bots:
            continue
        if ((row["source"], row["instance_id"], row["external_id"]) in accounts
                or (row["source"], row.get("person_id") or None) in people):
            entry = _directory().get(row["instance_id"], row["receiver"])
            if entry:
                return _view(entry, bots[row["instance_id"]])
    return None


def list_people() -> List[Dict[str, Any]]:
    """The members a task can be for, once the instance has any."""
    from agent import members

    if not members.has_members():
        return []
    people = []
    for person in members.list_members():
        if person.disabled:
            continue
        chat = member_chat(person.id)
        people.append({"id": person.id, "name": person.name, "channel_label": chat["channel_label"] if chat else ""})
    return people


def member_target(member_id: str) -> Optional[Dict[str, Any]]:
    from agent import members

    person = members.active(member_id) if member_id and members.has_members() else None
    return {"member_id": person.id} if person is not None else None


def reroute(origin: Optional[dict]) -> Dict[str, Any]:
    """The origin with the chat that reaches its member now; as it is when it
    is not for a member."""
    origin = origin or {}
    if not origin.get("notify_member"):
        return origin
    return apply_target(origin, {"member_id": origin["notify_member"]})


def approval_origin(origin: Optional[dict]) -> Dict[str, Any]:
    """Where an approval goes: to the approver when the task names exactly one,
    else where the task reports."""
    from agent.members import named_approvers

    origin = origin or {}
    named = named_approvers(origin)
    approver = member_target(named[0]) if len(named) == 1 else None
    if approver is None or approver["member_id"] == origin.get("notify_member"):
        return origin
    return apply_target(origin, approver)


def find_target(text: str) -> Optional[Dict[str, Any]]:
    """The target a person means by ``text`` ("飞书", "产品群", "张三"), or None
    when nothing or more than one thing fits. A member's name wins over a chat's."""
    words = [w for w in str(text or "").lower().replace("·", " ").split() if w]
    if not words:
        return None
    from agent import members

    if members.has_members():
        named = [m for m in members.list_members() if not m.disabled and m.name.lower() == " ".join(words)]
        if len(named) == 1:
            return {"member_id": named[0].id}
    hits = []
    for target in list_targets():
        hay = " ".join((target["name"], target["channel_label"], target["channel_type"],
                        target["bot_name"], target["receiver"],
                        i18n.t("群聊" if target["is_group"] else "私聊",
                               "group" if target["is_group"] else "direct"))).lower()
        if all(w in hay for w in words):
            hits.append(target)
    if len(hits) == 1:
        return hits[0]
    # Several chats fit: the most recent one wins only when it is a single
    # channel's only private chat, the common "send it to my Feishu" case.
    direct = [t for t in hits if not t["is_group"]]
    if len(direct) == 1 and len({t["channel_type"] for t in hits}) == 1:
        return direct[0]
    return None


def apply_target(origin: Optional[dict], target: Optional[dict]) -> Dict[str, Any]:
    """``origin`` reporting to ``target`` instead; None means the console.

    A task that came from a console chat keeps reporting there when switched
    to the console: that chat is the console. ``{"member_id": ...}`` is a
    member, reached in their own chat when they have one.
    """
    origin = dict(origin or {})
    origin.pop("notify_member", None)
    if target is not None and target.get("member_id"):
        for key in _DELIVERY_FIELDS:
            origin.pop(key, None)
        origin["notify_member"] = target["member_id"]
        target = member_chat(target["member_id"])
        if target is None:
            return origin
    if target is None:
        if origin.get("channel_type") == "web":
            return origin
        for key in _DELIVERY_FIELDS:
            origin.pop(key, None)
        return origin
    for key in _DELIVERY_FIELDS:
        origin.pop(key, None)
    origin.update({
        "channel_type": target["channel_type"],
        "receiver": target["receiver"],
        "is_group": bool(target.get("is_group")),
        "session_id": target.get("session_id") or target["receiver"],
        "instance_id": target.get("instance_id") or "",
        "target_name": target.get("name") or "",
    })
    return origin


def describe(origin: Optional[dict]) -> Dict[str, Any]:
    """What the console shows for where a task reports."""
    origin = origin or {}
    channel_type = origin.get("channel_type") or ""
    if origin.get("notify_member"):
        from agent import members

        person = members.active(origin["notify_member"])
        if person is not None:
            return {"console": not origin.get("receiver"), "label": person.name, "name": person.name,
                    "member_id": person.id,
                    "channel_label": channel_label(channel_type) if origin.get("receiver") else ""}
    if not channel_type or channel_type == "web" or not origin.get("receiver"):
        return {"console": True, "label": i18n.t("仅控制台", "Console only")}
    is_group = bool(origin.get("is_group"))
    name = origin.get("target_name") or ""
    if not name:
        entry = None
        try:
            entry = _directory().get(origin.get("instance_id") or channel_type, origin["receiver"])
        except Exception:
            pass
        name = _display_name(entry) if entry else ""
    kind = i18n.t("群聊" if is_group else "私聊", "group" if is_group else "direct")
    bot = _bot_names.get(origin.get("instance_id") or "") or ""
    where = channel_label(channel_type) + (f" · {bot}" if bot else "")
    label = f"{where} · {name or kind}"
    return {
        "console": False, "label": label, "channel_type": channel_type,
        "instance_id": origin.get("instance_id") or "", "receiver": origin["receiver"],
        "is_group": is_group, "name": name,
    }
