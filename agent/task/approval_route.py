"""Where an approval is sent once an instance has members.

Its approvers decide who may settle it, never where it goes:

- asked in a group: back to that group, mentioning the approvers;
- asked in a private chat: there when the approver is who asked, else to each
  approver's own private chat;
- asked in the console: to each approver's private chat, besides the inbox;
- a notify target the task set for itself, a schedule's included, wins.

Approvers known not to be in the group get it in private instead, and when that
leaves none in the group, the group only hears whom the task is waiting for.

The result is stored as the approval's origin: the first place, with the other
ones under ``copies``, the group's waiting line under ``waiting`` and what
earlier routes already sent under ``notified``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from common.log import logger

from agent.task import targets

# Channel types that are not a chat a notice can be pushed to.
_NOT_CHATS = ("", "web", "task", "openai_api", "agent")
_ROUTE_KEYS = ("copies", "waiting", "mentions", "notified")


def _is_chat(origin: dict) -> bool:
    return (origin.get("channel_type") or "") not in _NOT_CHATS and bool(origin.get("receiver"))


def _key(place: dict) -> str:
    return f"{place.get('instance_id') or place.get('channel_type') or ''}\n{place.get('receiver') or ''}"


def all_places(origin: Optional[dict]) -> List[dict]:
    """The origin and every copy, the console's own included."""
    origin = origin or {}
    return [origin] + list(origin.get("copies") or [])


def places(origin: Optional[dict]) -> List[dict]:
    """The chats an approval with this origin is pushed to."""
    return [p for p in all_places(origin) if _is_chat(p)]


def _delivery(origin: dict) -> dict:
    """Only what it takes to reach a place, for the copies."""
    return {k: origin[k] for k in targets._DELIVERY_FIELDS + ("agent_id",) if k in origin}


def _private_chat(base: dict, member_id: str) -> Optional[dict]:
    chat = targets.member_chat(member_id)
    if chat is None:
        return None
    found = targets.apply_target(base, chat)
    return found if _is_chat(found) else None


def _accounts(base: dict, member_id: str) -> List[str]:
    """A member's ids as this bot knows them. Some channels give a person a
    different id in every app, so another bot's will not do."""
    from agent import members
    from agent.guest import store

    channel_type = base.get("channel_type") or ""
    instance_id = base.get("instance_id") or channel_type
    linked = members.identities(member_id)
    found = [i["external_id"] for i in linked
             if i["source"] == channel_type and i["instance_id"] == instance_id]
    if member_id == base.get("member_id") and base.get("sender_instance") == instance_id:
        found.append(base.get("sender_id") or "")
    people = {i["person_id"] for i in linked if i["source"] == channel_type and i["person_id"]}
    if people:
        try:
            found += [r["external_id"] for r in store.list_contacts(instance_id)
                      if r["kind"] == "user" and r.get("person_id") in people]
        except Exception as e:
            logger.warning(f"[Task] Contacts unavailable: {e}")
    return list(dict.fromkeys(i for i in found if i))


def _absent(base: dict, accounts: List[str]) -> bool:
    """Whether it is certain that none of these accounts is in the group. No
    account, a channel that cannot tell and a failed lookup all mean no."""
    if not accounts:
        return False
    try:
        from agent.tools.scheduler.integration import _resolve_delivery_channel

        channel = _resolve_delivery_channel(
            base.get("channel_type"), base.get("instance_id") or "", base.get("receiver") or "")
        lookup = getattr(channel, "chat_has_member", None)
        if lookup is None:
            return False
        return all(lookup(base["receiver"], account) is False for account in accounts)
    except Exception as e:
        logger.warning(f"[Task] Could not tell who is in the group: {e}")
        return False


def _to_group(base: dict, approvers: list) -> Tuple[List[dict], Optional[dict]]:
    mentions, private, inside = [], [], 0
    for person in approvers:
        accounts = _accounts(base, person.id)
        chat = _private_chat(base, person.id) if _absent(base, accounts) else None
        if chat is None:
            inside += 1
        else:
            private.append(chat)
        # Someone absent who cannot be reached in private stays a name.
        mentions.append({"id": accounts[0] if accounts and chat is None else "", "name": person.name})
    if inside:
        return [dict(base, mentions=mentions)] + private, None
    return private, _delivery(base)


def approval_origin(origin: Optional[dict]) -> Dict[str, Any]:
    """The origin to store on an approval of a task with this origin."""
    from agent import members

    origin = {k: v for k, v in (origin or {}).items() if k not in _ROUTE_KEYS}
    if not members.has_members():
        return origin
    base = targets.reroute(origin)
    approvers = [p for p in (members.active(i) for i in members.approvers_of(base)) if p is not None]
    # A notify target of the task's own: picked for it, or a schedule's.
    chosen = bool(base.get("notify_member") or base.get("console_only")
                  or "target_name" in base or "trigger" in base)
    waiting = None
    if _is_chat(base) and base.get("is_group"):
        found, waiting = _to_group(base, approvers)
    elif chosen and (_is_chat(base) or base.get("notify_member") or base.get("console_only")):
        return base
    elif _is_chat(base):
        # Someone without an account may settle what they asked for in private.
        if not base.get("member_id") and not members.named_approvers(base):
            return base
        asker = base.get("member_id") or _sender(base)
        found = [base if p.id == asker else _private_chat(base, p.id) for p in approvers]
    else:
        # The console keeps the approval as its own; chats get copies.
        found = [base] + [_private_chat(base, p.id) for p in approvers]

    unique: Dict[str, dict] = {}
    for place in found:
        if place is not None:
            unique.setdefault(_key(place), place)
    found = list(unique.values())
    if not found:
        # Nobody has a chat to be reached in: the inbox only.
        found = [{k: v for k, v in base.items() if k not in targets._DELIVERY_FIELDS}]
    primary = dict(found[0])
    if found[1:]:
        primary["copies"] = [dict(_delivery(p), **({"mentions": p["mentions"]} if "mentions" in p else {}))
                             for p in found[1:]]
    if waiting:
        primary["waiting"] = waiting
    return primary


def _sender(base: dict) -> str:
    """The member who sent the request, if their account was linked since."""
    from agent import members

    person = members.find_by_identity(
        base.get("channel_type") or "", base.get("sender_instance") or "", base.get("sender_id") or "")
    return person.id if person is not None else ""


def _names(place: dict) -> List[str]:
    return [m["name"] for m in place.get("mentions") or []]


def notified(origin: Optional[dict]) -> Dict[str, List[str]]:
    """Every chat that has heard of this approval, with who was named there."""
    origin = origin or {}
    seen = {k: list(v) for k, v in (origin.get("notified") or {}).items()}
    waiting = [origin["waiting"]] if origin.get("waiting") else []
    for place in places(origin) + waiting:
        names = seen.setdefault(_key(place), [])
        names.extend(n for n in _names(place) if n not in names)
    return seen


def moved(before: Optional[dict], after: dict) -> dict:
    """``after``, remembering what ``before`` and its predecessors sent."""
    return dict(after, notified=notified(before)) if before else after


def pending_sends(origin: dict) -> Tuple[List[dict], List[Tuple[dict, List[dict]]], Optional[dict]]:
    """What a route still has to send: places for the approval itself, places
    that have it but name approvers new to them, and the group to tell whom it
    waits for."""
    seen = origin.get("notified") or {}
    fresh, reminders = [], []
    for place in places(origin):
        if _key(place) not in seen:
            fresh.append(place)
            continue
        added = [m for m in place.get("mentions") or [] if m["name"] not in seen[_key(place)]]
        if added:
            reminders.append((place, added))
    waiting = origin.get("waiting")
    return fresh, reminders, waiting if waiting and _key(waiting) not in seen else None
