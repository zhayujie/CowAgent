"""Who is talking on a channel, and who answers them.

Every inbound IM message records its sender (and its group) in the contact
directory in ``guest.db``. A channel instance may then mark some contacts as
its admins and decide what happens to everyone else:

- ``""`` (the default): the bound Agent answers everyone, exactly as before
- ``"guest"``: they get a limited assistant in its own sandbox, with the
  tools and daily allowance the channel sets
- ``"blocked"``: nobody answers them

Admins are bound from the console with a one-time claim code sent to the bot
in a private chat, or picked from the contacts. A plugin may rewrite the
outcome through the ``identity.resolve`` hook.

The directory also serves scheduled deliveries (see ``ContactRecipients``),
replacing the JSON recipient file, which is still read for older entries.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from agent import members
from agent.guest import store
from common import i18n
from common.log import logger

ADMIN = "admin"
MEMBER = "member"
GUEST = "guest"
BLOCKED = "blocked"
ROLES = (ADMIN, MEMBER, GUEST, BLOCKED)

OTHERS_MODES = ("", GUEST, BLOCKED)

# Prefixes the guest data of a channel. Page ids cannot start with it, so the
# two never share conversations or quotas.
CHANNEL_SLUG_PREFIX = "@"

CLAIM_TTL = 600
CLAIM_ATTEMPTS = 5
_CLAIM_RE = re.compile(r"^/claim\s+(\d{6})$", re.IGNORECASE)

# Channels that are the owner's own front ends, not people reaching the bot.
_OWNER_CHANNELS = frozenset({"web", "terminal", "openai_api"})
# Bots on a personal account that only the account's owner can message. Their
# senders are recorded (scheduled tasks reach them there) and are always admins.
PERSONAL_CHANNELS = frozenset({"weixin"})


def is_personal(channel_type: str) -> bool:
    return channel_type in PERSONAL_CHANNELS


# Bots strangers can message: a Telegram bot anyone finds by its username, a
# Discord bot anyone in a server it is in. Unless an admin picks otherwise,
# everyone else gets the guest assistant, not the bound Agent; a Telegram bot
# connected from the console answers only its admins at first.
OPEN_CHANNELS = frozenset({"telegram", "discord"})
_NEW_CHANNEL_OTHERS = {"telegram": BLOCKED}


def default_others(channel_type: str) -> str:
    return GUEST if channel_type in OPEN_CHANNELS else ""


@dataclass(frozen=True)
class Access:
    """What one inbound message is treated as."""

    role: str = MEMBER
    channel_type: str = ""
    instance_id: str = ""
    sender_id: str = ""
    is_group: bool = False
    group_id: str = ""
    user_id: str = ""
    guest_profile: str = ""
    reply: Optional[str] = None
    # The member of this instance the sender is linked to (see agent.members).
    member_id: str = ""


_current: contextvars.ContextVar[Optional[Access]] = contextvars.ContextVar("cow_channel_access", default=None)


def current_access() -> Optional[Access]:
    return _current.get()


@contextmanager
def use_access(access: Optional[Access]) -> Iterator[Optional[Access]]:
    token = _current.set(access)
    try:
        yield access
    finally:
        _current.reset(token)


def _real_name(name: Any) -> str:
    """``name``, or "" for the placeholder a channel gives a person it won't name."""
    from agent.task.targets import has_real_name

    name = str(name or "").strip()
    return name if has_real_name(name) else ""


# --- senders -----------------------------------------------------------------

def sender_of(msg: Any, is_group: bool) -> tuple:
    """The sender's id and display name as the channel gave them."""
    if is_group:
        sender = getattr(msg, "actual_user_id", None) or getattr(msg, "from_user_id", None)
        name = getattr(msg, "actual_user_nickname", None)
    else:
        sender = getattr(msg, "from_user_id", None) or getattr(msg, "actual_user_id", None)
        name = getattr(msg, "from_user_nickname", None)
    # A channel may name the sender here without touching the fields above,
    # which existing filters and plugins already read.
    name = name or getattr(msg, "sender_nickname", None)
    sender = str(sender or "").strip()
    name = str(name or "").strip()
    return sender, ("" if name == sender else name)


def _record(context, channel, channel_type: str, instance_id: str, sender: str, name: str,
            is_group: bool, person_id: str = "") -> None:
    receiver = str(context.get("receiver") or "").strip()
    session_id = str(context.get("session_id") or "").strip()
    msg = context.get("msg")
    avatar = str(getattr(msg, "actual_user_avatar" if is_group else "from_user_avatar", "") or "").strip()
    try:
        if sender or not is_group:
            row = store.touch_contact(
                channel_type, instance_id, external_id=sender, name=_real_name(name), avatar=avatar,
                receiver="" if is_group else receiver, session_id="" if is_group else session_id,
                count=True, user_id="" if is_group else _user_id(channel, msg), person_id=person_id,
            )
            _complete_profile(channel, row)
            if row and not _real_name(name) and not _real_name(row.get("name")):
                chat_id = receiver if is_group else str(getattr(msg, "chat_id", "") or "").strip()
                _complete_chat_names(channel, channel_type, instance_id, chat_id)
        if is_group and receiver:
            group_name = str(getattr(msg, "other_user_nickname", "") or "").strip()
            row = store.touch_contact(
                channel_type, instance_id, external_id=receiver, kind="group",
                name="" if group_name == receiver else group_name, receiver=receiver, session_id=session_id,
            )
            _complete_profile(channel, row)
    except Exception as e:
        logger.warning(f"[Contacts] Could not record a contact: {e}")


def person_id_of(channel, msg) -> str:
    """The id a channel keeps for one person across all of its bots, from its
    optional ``contact_person_id(msg)``; "" where ids differ per bot only."""
    lookup = getattr(channel, "contact_person_id", None)
    if not callable(lookup):
        return ""
    try:
        return str(lookup(msg) or "").strip()
    except Exception as e:
        logger.debug(f"[Contacts] Person id lookup failed: {e}")
        return ""


def _user_id(channel, msg) -> str:
    """A channel that addresses proactive private messages by the sender's ID
    within the organization returns it from ``contact_user_id(msg)``."""
    lookup = getattr(channel, "contact_user_id", None)
    if not callable(lookup):
        return ""
    return str(lookup(msg) or "").strip()


# A channel may look up what its messages leave out: ``contact_profile(id,
# kind)`` returns {"name", "avatar"} or None. Asked at most once a day per
# contact, off the message path, so renames on the channel come through too.
# An answer missing either, which a channel lacking the permission gives, is
# asked again soon: the permission may have just been granted.
PROFILE_RETRY = 24 * 3600
PROFILE_RETRY_INCOMPLETE = 10 * 60
_profile_tried: Dict[tuple, float] = {}
_profile_lock = threading.Lock()
_profile_pool = None


def _complete_profile(channel, row: Optional[Dict[str, Any]]) -> None:
    lookup = getattr(channel, "contact_profile", None)
    if row is None or not callable(lookup):
        return
    key = (row["instance_id"], row["kind"], row["external_id"])
    now = time.time()
    with _profile_lock:
        if now - _profile_tried.get(key, 0) < PROFILE_RETRY:
            return
        _profile_tried[key] = now
    _submit(_fetch_profile, lookup, dict(row), key)


def _submit(fn, *args) -> None:
    """Run a look-up off the message path."""
    global _profile_pool
    with _profile_lock:
        if _profile_pool is None:
            from concurrent.futures import ThreadPoolExecutor
            _profile_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="contact-profile")
        pool = _profile_pool
    pool.submit(fn, *args)


def _fetch_profile(lookup, row: Dict[str, Any], key: tuple) -> None:
    name = avatar = ""
    try:
        profile = lookup(row["external_id"], row["kind"]) or {}
        name = str(profile.get("name") or "").strip()
        if row["kind"] == "user":
            name = _real_name(name)
        avatar = str(profile.get("avatar") or "").strip()
        if name or avatar:
            store.update_contact_profile(row["id"], name=name, avatar=avatar)
    except Exception as e:
        logger.debug(f"[Contacts] Profile lookup failed for {row['external_id']}: {e}")
    if not (name and avatar):
        with _profile_lock:
            _profile_tried[key] = time.time() - PROFILE_RETRY + PROFILE_RETRY_INCOMPLETE


def _complete_chat_names(channel, channel_type: str, instance_id: str, chat_id: str) -> None:
    """Name the unnamed members of a chat from its member list, which also names
    people of another organization. ``chat_member_names(chat_id)`` returns
    {external_id: name}; the channel caches it, an empty answer included."""
    lookup = getattr(channel, "chat_member_names", None)
    if chat_id and callable(lookup):
        _submit(_fill_chat_names, lookup, channel_type, instance_id, chat_id)


def _fill_chat_names(lookup, channel_type: str, instance_id: str, chat_id: str) -> None:
    try:
        names = lookup(chat_id)
        filled = store.fill_contact_names(channel_type, instance_id, names) if names else 0
        if filled:
            logger.info(f"[Contacts] Named {filled} unnamed member(s) of {channel_type} chat {chat_id}")
    except Exception as e:
        logger.debug(f"[Contacts] Chat member names failed for {chat_id}: {e}")


# --- claim codes -------------------------------------------------------------

_claims: Dict[str, Dict[str, Any]] = {}
_claims_lock = threading.Lock()


def new_claim(instance_id: str) -> Dict[str, Any]:
    """A fresh one-time code that makes whoever sends it privately an admin."""
    with _claims_lock:
        code = f"{secrets.randbelow(10 ** 6):06d}"
        _claims[instance_id] = {"code": code, "expires": time.time() + CLAIM_TTL, "attempts": 0,
                                "claimed_by": None}
        return {"code": code, "expires_in": CLAIM_TTL}


def claim_status(instance_id: str) -> Dict[str, Any]:
    with _claims_lock:
        claim = _claims.get(instance_id)
        if not claim:
            return {"pending": False, "claimed_by": None}
        if claim["claimed_by"]:
            return {"pending": False, "claimed_by": claim["claimed_by"]}
        return {"pending": time.time() < claim["expires"], "claimed_by": None}


def _try_claim(text: str, channel_type: str, instance_id: str, sender: str, name: str) -> Optional[str]:
    match = _CLAIM_RE.match((text or "").strip())
    if not match:
        return None
    with _claims_lock:
        claim = _claims.get(instance_id)
        if not claim or claim["claimed_by"] or time.time() >= claim["expires"]:
            # No claim is open: the text is an ordinary message.
            return None
        if not sender or not secrets.compare_digest(match.group(1), claim["code"]):
            claim["attempts"] += 1
            if claim["attempts"] >= CLAIM_ATTEMPTS:
                claim["expires"] = 0
            return i18n.t("认领码无效或已过期。", "This code is invalid or has expired.")
        claim["claimed_by"] = {"id": sender, "name": name}
    store.set_contact_role(channel_type, instance_id, sender, ADMIN, name=name)
    logger.info(f"[Contacts] {sender} bound as an admin of {instance_id}")
    return i18n.t("已绑定为管理员。", "You are now an admin of this bot.")


# --- access ------------------------------------------------------------------

# How long, in total, a message may wait on a busy guest.db before it is
# answered without being recorded (or, on a restricted channel, not answered).
MESSAGE_DB_WAIT = 1.0


def member_behind(context, channel=None):
    """The member who sent a message, before its access has been resolved."""
    if not members.has_members():
        return None
    known = members.member_of(context)
    msg = context.get("msg")
    if known is not None or msg is None:
        return known
    channel_type = str(context.get("channel_type") or "")
    sender, _ = sender_of(msg, bool(context.get("isgroup", False)))
    return person_behind(channel_type, str(context.get("instance_id") or channel_type), sender,
                         person_id_of(channel, msg))


def person_behind(channel_type: str, instance_id: str, sender: str, person_id: str = ""):
    """The member an IM account is linked to. An admin of the channel who
    linked none still counts as one, under the name the channel knows."""
    if not members.has_members():
        return None
    member = members.find_by_identity(channel_type, instance_id, sender, person_id)
    if member is not None or not sender:
        return member
    contact = store.get_contact(instance_id, sender) or {}
    if contact.get("role") != ADMIN:
        return None
    return members.Member(id="", name=contact.get("alias") or contact.get("name") or "", username="",
                          role=members.ADMIN)


def is_admin_turn(context) -> bool:
    """Whether a turn comes from the owner: the console, terminal or chat API, a personal channel,
    an admin of an IM channel, or a task one of them set up."""
    if context is None:
        return False
    if context.get("is_task") or context.get("is_scheduled_task"):
        return bool(context.get("by_admin"))
    access = context.get("access")
    if access is not None:
        return access.role == ADMIN
    if context.get("member_id"):
        from agent import members

        person = members.active(context.get("member_id"))
        return person is not None and person.is_admin
    channel_type = str(context.get("channel_type") or "")
    return channel_type in _OWNER_CHANNELS or is_personal(channel_type)


def created_by_admin(record: Optional[dict]) -> bool:
    """Whether a task or schedule was set up by the owner, as recorded when it was created. One
    stored before that was recorded counts as the owner's when it came from the console, the
    terminal or a personal channel, or from an admin's private chat."""
    record = record or {}
    if "by_admin" in record:
        return bool(record["by_admin"])
    channel_type = str(record.get("channel_type") or "")
    if not channel_type or channel_type in _OWNER_CHANNELS or is_personal(channel_type):
        return True
    receiver = str(record.get("receiver") or "")
    if record.get("is_group") or not receiver:
        return False
    try:
        contact = store.contact_by_receiver(str(record.get("instance_id") or channel_type), receiver)
    except Exception as e:
        logger.warning(f"[Contacts] Could not read who set up a task: {e}")
        return False
    return bool(contact and contact.get("role") == ADMIN)


def resolve(context, channel=None) -> Optional[Access]:
    """Record the sender and decide who answers them. None for messages that
    are not from someone reaching an IM channel. Never raises."""
    try:
        with store.short_wait(MESSAGE_DB_WAIT):
            return _resolve(context, channel)
    except Exception as e:
        logger.warning(f"[Contacts] Access check failed: {e}")
        return _closed_on_failure(context)


# Each instance's "everyone else" setting, mirrored in memory: a channel known
# to be restricted stays closed when the database can't be read.
_policies: Optional[Dict[str, Dict[str, Any]]] = None
_policies_lock = threading.Lock()


def normalize_guest(raw: Any) -> Dict[str, Any]:
    """The GUEST settings of a channel, from stored JSON or a console payload.
    Missing values take a guest page's defaults; ``daily_messages`` of None
    or 0 means no daily limit."""
    from agent.guest.profile import DEFAULT_TOOLS, LIMIT_SPECS, TOOL_CATALOG

    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    tools = raw.get("tools")
    wanted = {t for t in tools if isinstance(t, str)} if isinstance(tools, list) else set(DEFAULT_TOOLS)
    low, high, default = LIMIT_SPECS["daily_messages"]
    daily = raw.get("daily_messages", default)
    if daily is None:
        daily = 0
    elif isinstance(daily, bool) or not isinstance(daily, (int, float)):
        daily = default
    return {
        "tools": [t for t in TOOL_CATALOG if t in wanted],
        "daily_messages": int(min(max(int(daily), low), high)),
    }


def _load_policies() -> Dict[str, Dict[str, Any]]:
    return {iid: {"others": row["others"], "guest": normalize_guest(row["guest"])}
            for iid, row in store.all_channel_access().items()}


def _policy(instance_id: str, channel_type: str = "") -> Dict[str, Any]:
    global _policies
    with _policies_lock:
        if _policies is None:
            _policies = _load_policies()
        found = _policies.get(instance_id)
    if found is None:
        return {"others": default_others(channel_type), "guest": normalize_guest({})}
    return {"others": found["others"], "guest": dict(found["guest"])}


def _has_policy(instance_id: str) -> bool:
    global _policies
    with _policies_lock:
        if _policies is None:
            _policies = _load_policies()
        return instance_id in _policies


def _set_policy(instance_id: str, others: str, guest: Dict[str, Any]) -> None:
    global _policies
    store.set_channel_access(instance_id, others, json.dumps(guest, ensure_ascii=False))
    with _policies_lock:
        if _policies is None:
            _policies = _load_policies()
        _policies[instance_id] = {"others": others, "guest": dict(guest)}


def _closed_on_failure(context) -> Optional[Access]:
    try:
        channel_type = str(context.get("channel_type") or "")
        instance_id = str(context.get("instance_id") or channel_type)
        if not channel_type or channel_type in _OWNER_CHANNELS or is_personal(channel_type) \
                or context.get("is_scheduled_task"):
            return None
        with _policies_lock:
            known = (_policies or {}).get(instance_id)
        if not (known["others"] if known else default_others(channel_type)):
            return None
        return Access(role=BLOCKED, channel_type=channel_type, instance_id=instance_id)
    except Exception:
        return None


def _resolve(context, channel=None) -> Optional[Access]:
    if context is None or context.get("is_scheduled_task"):
        return None
    channel_type = str(context.get("channel_type") or "")
    msg = context.get("msg")
    if not channel_type or channel_type in _OWNER_CHANNELS or msg is None:
        return None
    instance_id = str(context.get("instance_id") or channel_type)
    is_group = bool(context.get("isgroup", False))
    sender, name = sender_of(msg, is_group)
    person_id = person_id_of(channel, msg)
    _record(context, channel, channel_type, instance_id, sender, name, is_group, person_id)

    base = Access(channel_type=channel_type, instance_id=instance_id, sender_id=sender, is_group=is_group,
                  group_id=str(context.get("receiver") or "") if is_group else "")
    if not is_group and isinstance(context.content, str):
        answer = members.try_link(context.content, channel_type, instance_id, sender, person_id, name)
        if answer is not None:
            return replace(base, reply=answer)
    member = members.find_by_identity(channel_type, instance_id, sender, person_id)
    if member is not None:
        members.note_person(channel_type, instance_id, sender, person_id)
    if is_personal(channel_type):
        role = MEMBER if member is not None and not member.is_admin else ADMIN
        return _plugin_rewrite(replace(base, role=role, member_id=member.id if member else ""), name, msg)
    if not is_group and isinstance(context.content, str):
        answer = _try_claim(context.content, channel_type, instance_id, sender, name)
        if answer is not None:
            return replace(base, role=ADMIN, reply=answer)

    policy = _policy(instance_id, channel_type)
    contact = store.get_contact(instance_id, sender) if sender else None
    if member is not None:
        # Someone on the team is never a stranger, whatever others get here.
        contact_admin = bool(contact) and contact.get("role") == ADMIN
        access = replace(base, member_id=member.id, role=ADMIN if member.is_admin or contact_admin else MEMBER)
    elif contact and contact.get("role") == ADMIN:
        access = replace(base, role=ADMIN)
    elif policy["others"] == GUEST:
        access = replace(base, role=GUEST)
    elif policy["others"] == BLOCKED:
        access = replace(base, role=BLOCKED)
    else:
        access = base
    if access.role != ADMIN and not is_group:
        # The owner messaging an unclaimed bot gets a fresh code in the terminal.
        warn_if_unclaimed(channel_type, instance_id)
    return _plugin_rewrite(access, name, msg)


def is_unclaimed(channel_type: str, instance_id: str) -> bool:
    """An open channel nobody has been made the admin of yet."""
    return channel_type in OPEN_CHANNELS and not store.contacts_with_role(instance_id or channel_type, ADMIN)


def warn_if_unclaimed(channel_type: str, instance_id: str) -> None:
    """Warn about an unclaimed open channel and print a claim code to the
    terminal, unless one is still open. Printed, not logged, like any secret."""
    instance_id = instance_id or channel_type
    if not is_unclaimed(channel_type, instance_id):
        return
    with _claims_lock:
        claim = _claims.get(instance_id)
        if claim and not claim["claimed_by"] and time.time() < claim["expires"]:
            return
    code = new_claim(instance_id)["code"]
    others = _policy(instance_id, channel_type)["others"]
    zh_mode, en_mode = {
        GUEST: ("所有成员均以访客权限使用", "everyone uses it as a guest"),
        BLOCKED: ("机器人暂不回复任何消息", "the bot answers no one for now"),
    }.get(others, ("所有人都可以使用完整的 Agent", "everyone gets the full Agent"))
    logger.warning(i18n.t(
        f"[Contacts] {instance_id} 未绑定管理员，{zh_mode}。在私聊中把终端打印的认领码发给机器人即可成为管理员"
        f"（{CLAIM_TTL // 60} 分钟内有效，过期后私聊机器人会重新打印），也可以在控制台通道的访问权限中绑定。",
        f"[Contacts] {instance_id} has no admin yet, so {en_mode}. Send the bot the claim code printed in the "
        f"terminal in a private chat to become its admin (valid for {CLAIM_TTL // 60} minutes; messaging the bot "
        f"afterwards prints a new one), or bind one on the channel's Access tab in the console."))
    try:
        print(i18n.t(f"[Contacts] {instance_id} 认领码：/claim {code}",
                     f"[Contacts] Claim code for {instance_id}: /claim {code}"), flush=True)
    except Exception:
        pass


def setup_open_channel(channel_type: str, instance_id: str) -> bool:
    """Settle the access of an open channel just connected from the console,
    unless it was already set. Whether it still needs an admin."""
    instance_id = instance_id or channel_type
    if channel_type not in OPEN_CHANNELS:
        return False
    if not _has_policy(instance_id):
        _set_policy(instance_id, _NEW_CHANNEL_OTHERS.get(channel_type, default_others(channel_type)),
                    normalize_guest({}))
    return is_unclaimed(channel_type, instance_id)


def _plugin_rewrite(access: Access, sender_name: str, msg: Any) -> Access:
    from agent import plugin

    out = plugin.resolve_identity(
        channel_type=access.channel_type, instance_id=access.instance_id, sender_id=access.sender_id,
        sender_name=sender_name, is_group=access.is_group, group_id=access.group_id, role=access.role,
        guest_profile=access.guest_profile, user_id=access.user_id, msg=msg,
    )
    if out is None:
        return access
    role = out.get("role") if out.get("role") in ROLES else access.role
    if role == ADMIN and access.role != ADMIN:
        logger.info(f"[Contacts] A plugin made {access.sender_id or 'an unknown sender'} "
                    f"an admin on {access.instance_id}")
    return replace(access, role=role, guest_profile=str(out.get("guest_profile") or ""),
                   user_id=str(out.get("user_id") or ""))


# --- running tasks and approvals ---------------------------------------------

# What a sender may do with /cancel, /steer and approval replies.
CONTROL_ANY = "any"    # act on whatever the conversation is running
CONTROL_OWN = "own"    # only on what they started themselves
CONTROL_NONE = "none"  # not a command: handled like any other message


def control_scope(access: Optional[Access]) -> str:
    """``access`` is None for the owner's own front ends. Members of a group on
    a channel that has admins control only what they started; without admins,
    and in private chats, they control the conversation as a whole."""
    if access is None or access.role == ADMIN:
        return CONTROL_ANY
    if access.role in (GUEST, BLOCKED):
        return CONTROL_NONE
    if not access.is_group:
        return CONTROL_ANY
    try:
        return CONTROL_OWN if store.contacts_with_role(access.instance_id, ADMIN) else CONTROL_ANY
    except Exception as e:
        logger.warning(f"[Contacts] Could not read the admins of {access.instance_id}: {e}")
        return CONTROL_OWN


def access_of(channel_type: str, instance_id: str, sender: str, is_group: bool) -> Access:
    """A sender's access for a callback that carries no message, such as a
    button click. Records nothing."""
    instance_id = instance_id or channel_type
    access = Access(channel_type=channel_type, instance_id=instance_id, sender_id=sender, is_group=is_group)
    if is_personal(channel_type):
        return replace(access, role=ADMIN)
    try:
        contact = store.get_contact(instance_id, sender) if sender else None
        if contact and contact.get("role") == ADMIN:
            return replace(access, role=ADMIN)
        others = _policy(instance_id, channel_type)["others"]
    except Exception as e:
        logger.warning(f"[Contacts] Access check failed: {e}")
        return replace(access, role=BLOCKED)
    return replace(access, role=others) if others else access


def started_by(origin: Optional[dict], access: Access) -> bool:
    """Whether the task or approval with this origin was set up by this sender."""
    origin = origin or {}
    return bool(access.sender_id) and origin.get("sender_id") == access.sender_id \
        and origin.get("sender_instance") == access.instance_id


# --- guest replies -----------------------------------------------------------

def _guest_id(*parts: str) -> str:
    return "im-" + hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:40]


_REFUSALS = {
    "rate_limited": ("消息太频繁了，请稍后再试。", "Too many messages, please wait a moment."),
    "daily_quota": ("今天的使用额度已用完，请明天再来。", "Today's usage limit has been reached. Please come back tomorrow."),
    "visitor_quota": ("你今天的提问次数已用完，请明天再来。", "You have reached today's question limit. Please come back tomorrow."),
    "busy": ("上一条还在回复中，请稍候。", "Still answering your last message, please wait."),
}


def profile_usable(state) -> bool:
    """Whether a profile can answer on a channel. The web link's password
    does not apply there: the channel's admin picked the profile."""
    from agent.guest.share import STATUS_ACTIVE, STATUS_NEEDS_PASSWORD

    return state is not None and state.effective is not None \
        and state.status in (STATUS_ACTIVE, STATUS_NEEDS_PASSWORD)


def guest_pages() -> List[Dict[str, str]]:
    """The guest pages by id and name, to tell their visitors apart."""
    from agent.guest.profile import list_slugs
    from agent.guest.share import resolve as resolve_share

    out = []
    for slug in list_slugs():
        state = resolve_share(slug)
        if state is not None:
            cfg = state.effective or state.file_config
            out.append({"slug": slug, "name": cfg.get("name") or slug})
    return out


_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}$")


def channel_slug(instance_id: str) -> str:
    """Where a channel's guest conversations and quotas are kept."""
    key = instance_id if _SAFE_ID_RE.match(instance_id or "") else \
        hashlib.sha256(str(instance_id).encode("utf-8")).hexdigest()[:16]
    return CHANNEL_SLUG_PREFIX + key


def _channel_name(instance_id: str) -> str:
    try:
        from agent import team
        from channel.channel_instances import resolve_channel_instances
        from config import conf

        for inst in resolve_channel_instances(team.resolve(conf())):
            if inst.instance_id == instance_id:
                return inst.name or ""
    except Exception as e:
        logger.debug(f"[Contacts] Channel name lookup failed for {instance_id}: {e}")
    return ""


def channel_guest_state(instance_id: str):
    """A guest profile built from the channel's own GUEST settings. It lives
    only in memory, so it never shows up among the guest pages."""
    from agent.guest import policy as guest_policy
    from agent.guest.profile import NETWORK_TOOLS, GuestProfile, defaults
    from agent.guest.share import STATUS_ACTIVE, ShareState

    slug = channel_slug(instance_id)
    guest = _policy(instance_id)["guest"]
    cfg = defaults(slug)
    cfg["name"] = _channel_name(instance_id) or instance_id
    cfg["tools"] = list(guest["tools"])
    cfg["network"]["enabled"] = bool(NETWORK_TOOLS & set(cfg["tools"]))
    cfg["limits"]["daily_messages"] = guest["daily_messages"]
    # A chat's allowance is counted per person; there is no shared token pool.
    cfg["limits"]["daily_tokens"] = 0
    cfg, _ = guest_policy.enforce_hard_rules(cfg)
    # Never created: the profile has no skills or files of its own.
    path = os.path.join(store.data_dir(), "channels", slug)
    profile = GuestProfile(slug=slug, path=path, config=cfg, guest_md="")
    return ShareState(slug=slug, profile=profile, entry=None, file_config=cfg, effective=cfg,
                      status=STATUS_ACTIVE)


def answer_as_guest(context, access: Access):
    """Answer a message as a guest: a Reply, or None to stay silent (a page
    a plugin picked is unavailable)."""
    from agent.guest.runtime import GuestError, get_service
    from agent.guest.share import resolve as resolve_share
    from bridge.reply import Reply, ReplyType

    if access.role != GUEST:
        return None
    if access.guest_profile:
        state = resolve_share(access.guest_profile)
        if not profile_usable(state):
            logger.warning(f"[Contacts] Guest profile '{access.guest_profile}' for {access.instance_id} "
                           f"is not available; message left unanswered")
            return None
    else:
        state = channel_guest_state(access.instance_id)
    visitor_id = _guest_id(access.instance_id, access.sender_id)
    session_id = _guest_id(access.instance_id, access.group_id, access.sender_id)
    service = get_service()
    # The channel's typing card, if it streams, follows the guest run too.
    on_agent_event = context.get("on_event")
    try:
        try:
            result = service.run_turn(state, visitor_id, session_id, context.content,
                                      on_agent_event=on_agent_event)
        except GuestError as e:
            if e.reason != "max_turns":
                raise
            # A chat has no "new conversation" button: start the context afresh.
            service.clear_context(state, visitor_id, session_id)
            result = service.run_turn(state, visitor_id, session_id, context.content,
                                      on_agent_event=on_agent_event)
    except GuestError as e:
        zh, en = _REFUSALS.get(e.reason, ("暂时无法回复，请稍后再试。", "Unable to answer right now, please try again later."))
        return Reply(ReplyType.TEXT, i18n.t(zh, en))

    files = []
    for item in result.files:
        local = service.local_file(state, session_id, item.get("path") or "")
        if not local:
            continue
        if item.get("file_type") == "image":
            files.append(Reply(ReplyType.IMAGE_URL, f"file://{local}"))
        else:
            file_reply = Reply(ReplyType.FILE, f"file://{local}")
            file_reply.file_name = item.get("file_name") or ""
            files.append(file_reply)
    text = (result.content or "").strip()
    if not text and not files:
        return None
    reply = Reply(ReplyType.TEXT, text) if text else files.pop(0)
    reply.extra_replies = files
    return reply


# --- directory views ---------------------------------------------------------

def _seen_iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts or 0), timezone.utc).isoformat()


def _member_view(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The member a contact is linked to, if any."""
    if row["kind"] != "user" or row["source"] == "web":
        return None
    linked = members.find_identity(row["source"], row["instance_id"], row["external_id"], row.get("person_id") or "")
    member = members.get(linked["member_id"]) if linked else None
    return {"id": member.id, "name": member.name, "identity_id": linked["id"]} if member else None


def contact_view(row: Dict[str, Any]) -> Dict[str, Any]:
    personal = is_personal(row["source"]) and row["kind"] == "user"
    reported = _real_name(row["name"]) if row["kind"] == "user" else row["name"]
    member = _member_view(row)
    return {
        "id": row["external_id"],
        "kind": row["kind"],
        "channel_type": row["source"],
        "instance_id": row["instance_id"],
        # What the owner set wins over what the channel reported; a member the
        # channel does not name goes by their name here.
        "name": row.get("alias") or reported or (member["name"] if member else ""),
        "avatar": row.get("alias_avatar") or row["avatar"],
        "alias": row.get("alias") or "",
        "alias_avatar": row.get("alias_avatar") or "",
        "channel_name": reported,
        "channel_avatar": row["avatar"],
        "role": ADMIN if personal else row["role"],
        "personal": personal,
        "messages": row["messages"],
        "last_seen": row["last_seen"],
        "member": member,
    }


def channel_view(instance_id: str, channel=None, channel_type: str = "") -> Dict[str, Any]:
    """Everything the console shows for one channel's access settings."""
    policy = _policy(instance_id, channel_type)
    people = [contact_view(r) for r in store.list_contacts(instance_id, limit=200) if r["kind"] == "user"]
    admins = [contact_view(r) for r in store.contacts_with_role(instance_id, ADMIN)]
    return {
        "others": policy["others"],
        "guest": policy["guest"],
        "admins": admins,
        "contacts": [p for p in people if p["role"] != ADMIN],
        "suggested": None if admins else suggested_admin(instance_id, channel),
        "unclaimed": channel_type in OPEN_CHANNELS and not admins,
    }


def access_summary(channel_type: str, instance_id: str) -> Dict[str, Any]:
    """What a channel card shows: what everyone else gets, and whether an
    open channel still has nobody as its admin."""
    instance_id = instance_id or channel_type
    return {"access_others": _policy(instance_id, channel_type)["others"],
            "access_unclaimed": is_unclaimed(channel_type, instance_id)}


def _same_contact(row: Dict[str, Any]) -> tuple:
    """What tells that two bots met the same one. A chat has one id for every
    bot in it. A person often has one per bot, so only the id the channel keeps
    for them across its bots counts: an equal id or name alone could be
    someone else's."""
    if row["source"] != "web":
        if row["kind"] == "group":
            return row["source"], "group", row["external_id"]
        if row.get("person_id"):
            return row["source"], "person", row["person_id"]
    return row["source"], row["instance_id"], row["kind"], row["external_id"]


def _merged_view(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One contact from its rows, most recently seen first. It carries the id
    of the latest; ``accounts`` lists them all."""
    from agent.task.targets import has_real_name

    first = rows[0]
    named = next((r for r in rows if has_real_name(r["name"])), first)
    pick = {**first, "name": named["name"]}
    for key in ("avatar", "alias", "alias_avatar", "person_id"):
        pick[key] = next((r[key] for r in rows if r.get(key)), "")
    pick["role"] = ADMIN if any(r["role"] == ADMIN for r in rows) else first["role"]
    pick["messages"] = sum(r["messages"] for r in rows)
    view = contact_view(pick)
    view["member"] = next((m for m in map(_member_view, rows) if m), None)
    if view["member"] and not view["name"]:
        view["name"] = view["member"]["name"]
    view["accounts"] = [{"instance_id": r["instance_id"], "id": r["external_id"], "messages": r["messages"],
                         "last_seen": r["last_seen"]} for r in rows]
    return view


def merge_contacts(rows: List[Dict[str, Any]], query: str = "") -> List[Dict[str, Any]]:
    """Views of these rows, one per person or group however many bots met
    them; ``query`` keeps those with a matching name or id."""
    query = (query or "").strip().lower()
    met: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in rows:
        met.setdefault(_same_contact(row), []).append(row)
    found = []
    for same in met.values():
        view = _merged_view(same)
        if not query or query in view["name"].lower() or any(
                query in str(r.get(k) or "").lower() for r in same for k in ("alias", "name", "external_id")):
            found.append(view)
    return found


def across_bots(row: Dict[str, Any]) -> Dict[str, Any]:
    """The view of this contact's person, from every bot that has met them."""
    same = [r for r in store.list_contacts(source=row["source"]) if _same_contact(r) == _same_contact(row)]
    same.sort(key=lambda r: r["last_seen"], reverse=True)
    return _merged_view(same or [row])


def directory(source: str = "", query: str = "", limit: int = 500) -> List[Dict[str, Any]]:
    """Everyone the instance has met, across channels and guest pages."""
    return merge_contacts(store.list_contacts(source=source, limit=limit), query)


ALIAS_MAX = 40
ALIAS_AVATAR_MAX = 64 * 1024
_AVATAR_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/]+=*$")


def clean_avatar(avatar: Any) -> str:
    """``avatar`` as a small image data URL, or "" for none."""
    avatar = str(avatar or "").strip()
    if avatar and (len(avatar) > ALIAS_AVATAR_MAX or not _AVATAR_RE.match(avatar)):
        raise ValueError(i18n.t("头像需要是 64 KB 以内的 PNG、JPEG 或 WebP 图片",
                                "Avatar must be a PNG, JPEG or WebP image under 64 KB"))
    return avatar


def set_alias(instance_id: str, external_id: str, kind: str, name: str, avatar: str) -> Dict[str, Any]:
    """Name a contact and give it an avatar (a small image data URL) in the
    console; empty values go back to what the channel reported."""
    if kind not in ("user", "group"):
        raise ValueError(f"unknown contact kind: {kind}")
    name = str(name or "").strip()[:ALIAS_MAX]
    avatar = clean_avatar(avatar)
    row = store.get_contact(str(instance_id or ""), str(external_id or ""), kind)
    if row is None:
        raise ValueError(i18n.t("找不到这个用户", "Contact not found"))
    # The same one as other bots know them.
    same = [row] + [r for r in store.list_contacts(source=row["source"])
                    if r["id"] != row["id"] and _same_contact(r) == _same_contact(row)]
    same.sort(key=lambda r: r["last_seen"], reverse=True)
    store.set_contact_alias([r["id"] for r in same], alias=name, alias_avatar=avatar)
    return _merged_view([{**r, "alias": name, "alias_avatar": avatar} for r in same])


# --- admins a channel can vouch for ------------------------------------------

# A setup flow may learn who set the bot up (a QR registration returns the
# scanner) before the channel instance exists; that person becomes its admin
# once the same app is connected.
SETUP_OWNER_TTL = 3600
_setup_owners: Dict[tuple, tuple] = {}
SUGGESTION_TTL = 600
_suggestions: Dict[str, tuple] = {}


def remember_setup_owner(channel_type: str, app_key: str, external_id: str, name: str = "") -> None:
    if app_key and external_id:
        with _claims_lock:
            _setup_owners[(channel_type, app_key)] = (external_id, name, time.time() + SETUP_OWNER_TTL)


def bind_setup_owner(channel_type: str, instance_id: str, app_key: str) -> bool:
    """Make the remembered setup owner of ``app_key`` an admin of the instance."""
    with _claims_lock:
        entry = _setup_owners.pop((channel_type, app_key), None)
    if not entry or time.time() > entry[2]:
        return False
    store.set_contact_role(channel_type, instance_id, entry[0], ADMIN, name=entry[1])
    logger.info(f"[Contacts] The person who set up {instance_id} is now its admin")
    return True


def suggested_admin(instance_id: str, channel) -> Optional[Dict[str, str]]:
    """Someone the channel itself names as a likely admin (e.g. the app's
    owner), via its optional ``suggest_admin()``. Cached briefly."""
    lookup = getattr(channel, "suggest_admin", None)
    if not callable(lookup):
        return None
    cached = _suggestions.get(instance_id)
    if cached and time.time() < cached[1]:
        found = cached[0]
    else:
        try:
            found = lookup() or None
        except Exception as e:
            logger.debug(f"[Contacts] Admin suggestion failed for {instance_id}: {e}")
            found = None
        _suggestions[instance_id] = (found, time.time() + SUGGESTION_TTL)
    if not found or not found.get("id"):
        return None
    row = store.get_contact(instance_id, found["id"])
    return {"id": found["id"], "name": (row or {}).get("name") or found.get("name") or ""}


def set_admin(channel_type: str, instance_id: str, external_id: str, admin: bool, name: str = "") -> None:
    external_id = str(external_id or "").strip()
    if not external_id:
        raise ValueError(i18n.t("缺少用户 ID", "Contact id is required"))
    store.set_contact_role(channel_type, instance_id, external_id, ADMIN if admin else "", name=str(name or "").strip())


def set_others(instance_id: str, others: str, guest: Optional[Dict[str, Any]] = None,
               channel_type: str = "") -> None:
    """Set what everyone else gets. ``guest`` replaces the GUEST settings;
    None keeps the current ones, which survive switching to another mode."""
    others = str(others or "")
    if others not in OTHERS_MODES:
        raise ValueError(f"unknown mode: {others}")
    current = _policy(instance_id, channel_type)
    # Restricting an open channel with no admin would lock the owner out too.
    if others and not current["others"] and not store.contacts_with_role(instance_id, ADMIN):
        raise ValueError(i18n.t("请先添加管理员", "Add an admin first"))
    settings = normalize_guest(guest) if guest is not None else current["guest"]
    _set_policy(instance_id, others, settings)


class ContactRecipients:
    """The scheduler's recipient directory, kept in the contact table.

    Same interface as ``RecipientStore``. Entries learned before the switch
    stay in the JSON file and are still read; new ones only go to the table.
    """

    def __init__(self, legacy_path: str):
        from agent.tools.scheduler.recipient_store import RecipientStore

        self._legacy = RecipientStore(legacy_path)

    @staticmethod
    def _entry(row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "channel_type": row["source"],
            "instance_id": row["instance_id"],
            "receiver": row["receiver"],
            "name": row.get("alias") or row["name"] or row["receiver"],
            "is_group": row["kind"] == "group",
            "session_id": row["session_id"] or row["receiver"],
            "last_seen_at": _seen_iso(row["last_seen"]),
        }

    def remember(self, channel_type: str, receiver: str, *, name: str = "", is_group: bool = False,
                 session_id: str = "", instance_id: str = "") -> Optional[dict]:
        channel_type = str(channel_type or "").strip()
        receiver = str(receiver or "").strip()
        instance_id = str(instance_id or "").strip() or channel_type
        if not channel_type or not receiver or channel_type in {"unknown", "web"}:
            return None
        name = str(name or "").strip()
        row = store.touch_contact(
            channel_type, instance_id, kind="group" if is_group else "user",
            name="" if name == receiver else name, receiver=receiver,
            session_id=str(session_id or receiver),
        )
        return self._entry(row) if row else None

    def get(self, instance_id: str, receiver: str) -> Optional[dict]:
        instance_id = str(instance_id or "").strip()
        row = store.contact_by_receiver(instance_id, str(receiver or "").strip())
        if row:
            return self._entry(row)
        return self._legacy.get(instance_id, receiver)

    def list(self) -> List[dict]:
        entries = [self._entry(r) for r in store.list_contacts(reachable=True)]
        seen = {(e["instance_id"], e["receiver"]) for e in entries}
        entries += [e for e in self._legacy.list() if (e["instance_id"], e["receiver"]) not in seen]
        return sorted(entries, key=lambda e: (e["channel_type"], e["name"], e["receiver"]))
