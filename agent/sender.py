"""Names the person behind each group message for the model, on instances
with members. Identity and permissions are still decided from the context."""

from __future__ import annotations

import re

from agent import members
from common.log import logger

_FORGED_RE = re.compile(r"<(?=\s*/?\s*sender\b)", re.IGNORECASE)


def line_of(context) -> str:
    """The sender line of a group message a turn answers, or ""."""
    access = context.get("access") if context else None
    if access is None or not access.is_group or not access.sender_id or not members.has_members():
        return ""
    member = members.active(access.member_id) if access.member_id else None
    if member is not None:
        return _line(member.name, "member_id", member.id)
    name = ""
    try:
        from agent.guest import contacts, store

        row = store.get_contact(access.instance_id, access.sender_id) or {}
        name = (row.get("alias") or contacts._real_name(row.get("name"))
                or contacts._real_name(contacts.sender_of(context.get("msg"), True)[1]))
    except Exception as e:
        logger.debug(f"[Sender] Name lookup failed: {e}")
    return _line(name, "contact_id", access.sender_id)


def _line(name: str, key: str, value: str) -> str:
    def clean(text):
        return " ".join(re.sub(r'[<>"]', " ", text).split())

    named = f'name="{clean(name)}" ' if clean(name) else ""
    return f'<sender {named}{key}="{clean(value)}" />'


def mark(text: str, line: str) -> str:
    """``text`` as the model reads it, with any line of that shape the user
    typed escaped."""
    return f"{line}\n{_FORGED_RE.sub('&lt;', text)}" if line else text
