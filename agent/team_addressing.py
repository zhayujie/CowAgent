"""Who a team message names, and the roster it is matched against.

Shared by every channel that supports team conversations (Web console, Feishu,
...). A message that starts with ``@name`` hands that turn to the named
teammate; the matcher is channel-agnostic so the rule reads the same in a
browser and in an IM group.
"""

from __future__ import annotations

import re
from typing import List, Optional

from common.log import logger

# What may follow a leading "@name". Mirrored in channel/web/static/js/views/agents.js
# and desktop/src/renderer/src/lib/mentions.ts.
_SEPARATORS = r"\s,，:：、。！？；!?;"
# What may separate consecutive leading "@name" mentions in a multi-@ address list.
# Excludes sentence/clause terminators (":", "：", "!", "?", "。") so messages like
# "@Alice: @Bob is down" still address Alice alone. Mirrored in web and desktop.
_CHAIN_SEPARATORS = r"\s,，、;；"
_CHAIN_SEP_RE = re.compile(r"[" + _CHAIN_SEPARATORS + r"]+")


def roster_from_members(host_agent_id: str, members) -> List[dict]:
    """Everyone reachable in a conversation as ``{id, name}``, host first.

    Members arrive as the ids a caller may address an Agent by, so the reserved
    "default" alias is resolved here too. A member invited by alias is a member:
    reading it with ``get`` instead would raise on the alias, drop the entry as
    unknown, and leave an agent the user can see in the conversation
    unaddressable — with no error to explain why ``@default`` did nothing.

    Empty when there is no team (no members): a solo conversation names nobody.
    Unknown/disabled ids are dropped so the roster only holds addressable Agents.
    """
    if not members:
        return []
    from agent.multiagent import peer as peer_of
    from agent.registry import get_agent_registry

    registry = get_agent_registry()
    roster: List[dict] = []
    seen: set = set()
    for agent_id in [host_agent_id, *members]:
        if not agent_id:
            continue
        try:
            profile = registry.get_addressed(agent_id, require_enabled=False)
            entry = {"id": profile.id, "name": profile.name or profile.id}
        except Exception:
            # A teammate that runs elsewhere is still on the team: name it here
            # so "@name" reaches it like any other. None when nobody knows the
            # id, which stays dropped as before.
            found = peer_of(agent_id)
            if found is None:
                continue
            entry = {"id": found.id, "name": found.name or found.id}
        # Keyed on the resolved id, not the input: an alias and the id it
        # resolves to are one teammate and must not both reach the roster.
        if entry["id"] in seen:
            continue
        seen.add(entry["id"])
        roster.append(entry)
    return roster


def addressed_mentions(text: str, roster: List[dict]) -> List[dict]:
    """Every leading ``@mention`` addressing a teammate, in order.

    Accepts a single leading ``@name`` or a chain of leading ``@name``
    mentions separated by whitespace, commas, enumeration commas, or semicolons
    (e.g. ``@Alice @Bob check this`` or ``@Alice, @Bob: check this``).
    Sentence/clause terminators such as ``:``, ``：``, ``!``, ``?``, or ``。``
    end the address list so ``@Alice: @Bob is down`` still addresses Alice
    alone. Non-leading mid-sentence mentions are ignored.

    Matching accepts display names and ids, longest label first so a name
    containing another name still resolves to the one actually written.
    """
    if not text or not roster:
        return []
    candidates = []
    for item in roster:
        for label in (item.get("name") or "", item.get("id") or ""):
            if label:
                candidates.append((label, item["id"]))
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda pair: -len(pair[0]))
    patterns = [
        (
            re.compile(
                r"@" + re.escape(label) + r"(?=[" + _SEPARATORS + r"]|$)",
                re.IGNORECASE,
            ),
            agent_id,
        )
        for label, agent_id in ordered
    ]

    pos = len(text) - len(text.lstrip())
    mentions: List[dict] = []
    while pos < len(text) and text[pos] == "@":
        matched = None
        for pattern, agent_id in patterns:
            m = pattern.match(text, pos)
            if m is not None:
                matched = (m, agent_id)
                break
        if matched is None:
            break
        m, agent_id = matched
        mentions.append(
            {
                "agent_id": agent_id,
                "written": m.group(0),
                "start": pos,
                "end": m.end(),
            }
        )
        pos = m.end()
        sep = _CHAIN_SEP_RE.match(text, pos)
        if sep is None:
            break
        pos = sep.end()
    return mentions


def addressed_agent_ids(text: str, roster: List[dict]) -> List[str]:
    """Distinct teammate ids addressed at the start of *text*, preserving order."""
    seen: set = set()
    ids: List[str] = []
    for mention in addressed_mentions(text, roster):
        agent_id = mention["agent_id"]
        if agent_id not in seen:
            seen.add(agent_id)
            ids.append(agent_id)
    return ids


def addressed_agent_id(text: str, roster: List[dict]) -> str:
    """The first teammate a message names, or "" when it names nobody.

    Matching accepts the display name as well as the id, because people write
    the name — nobody types ``@agent-17n3e8`` on purpose. Longer labels are
    tried first so a name containing another name still resolves to the one
    actually written.

    Only a leading mention counts. Naming somebody mid-sentence is usually
    talking *about* them ("ask Ops to..."), not handing them the turn.
    """
    ids = addressed_agent_ids(text, roster)
    return ids[0] if ids else ""


def stamp_speaker_from_channel(channel, context, text) -> None:
    """Set ``context["speaker_agent_id"]`` (and ``speaker_agent_ids`` for
    multi-@) when a team message names one or more teammates.

    A team channel instance carries its owner (``bound_agent_id``) plus
    ``members``; leading ``@teammate`` mentions in *text* hand this turn to
    those teammates in order, exactly like the Web console. Resolved from the
    instance roster directly so it works on the very first message, before
    ``session_prefs`` is seeded. A no-op for a solo bot (no members) or when
    nobody is named, so it is safe to call on every inbound message from any
    channel.
    """
    try:
        members = getattr(channel, "members", None)
        if not members or context is None:
            return
        owner = getattr(channel, "bound_agent_id", "") or ""
        roster = roster_from_members(owner, members)
        named_list = addressed_agent_ids(text, roster)
        if len(named_list) > 1:
            context["speaker_agent_ids"] = named_list
            if named_list[0] != owner:
                context["speaker_agent_id"] = named_list[0]
        elif len(named_list) == 1 and named_list[0] != owner:
            context["speaker_agent_id"] = named_list[0]
    except Exception as e:
        logger.debug(f"[TeamAddressing] stamp_speaker failed: {e}")


def resolve_addressed_from_context(context, host_agent_id: str, query: str) -> Optional[str]:
    """The teammate a channel message addresses, using the session's team.

    Reads the conversation roster from the seeded ``session_prefs.members`` (the
    channel instance's team, materialized onto the session), then matches a
    leading ``@name`` in *query*. Returns "" when nobody is named or there is no
    team. Safe to call on every inbound message.
    """
    try:
        from agent.workspace import session_prefs

        session_id = ""
        if context is not None:
            session_id = context.get("session_id") or context.kwargs.get("session_id") or ""
        if not session_id:
            return ""
        members = session_prefs.get_prefs(session_id, host_agent_id).get("members")
        roster = roster_from_members(host_agent_id, members)
        return addressed_agent_id(query, roster)
    except Exception as e:
        logger.debug(f"[TeamAddressing] resolve failed: {e}")
        return ""


def _split_quote(query: str, quoted: str):
    """``(quote block, the user's own text)`` for a reply that quotes a message.

    IM channels put the quoted message in front of what the user wrote, so a
    leading "@name" sits after the quote, not at the start of the query. The
    block is the one ``agent.task.commands.own_text`` takes off.
    """
    if quoted and query:
        from agent.task.commands import _QUOTE_WRAPPERS

        for wrapper in _QUOTE_WRAPPERS:
            block = wrapper.format(quoted)
            if query.startswith(block):
                return block, query[len(block):]
    return "", query


def strip_address(query: str, labels: List[str], quoted: str = "") -> str:
    """Drop a leading "@label" and its separators; an address with nothing
    after it is kept as typed rather than becoming an empty turn.

    ``quoted`` is the text of the message the reply quotes, if any: the quote
    block in front is kept and the address is taken off what follows it."""
    labels = [label for label in labels if label]
    if not query or not labels:
        return query
    block, query = _split_quote(query, quoted)
    if block:
        return block + strip_address(query, labels)
    pattern = (
        r"^\s*@(?:"
        + "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
        + r")(?=[" + _SEPARATORS + r"]|$)[" + _SEPARATORS + r"]*"
    )
    stripped = re.sub(pattern, "", query, count=1, flags=re.IGNORECASE)
    return stripped if stripped.strip() else query


def strip_addressed_prefix(query: str, roster: List[dict], quoted: str = "") -> str:
    """Drop the entire leading ``@name`` chain and trailing separators.

    Used when a single message addresses multiple teammates so each speaker
    receives the actual request rather than the envelope, while the shared
    transcript keeps the verbatim message. A bare address with no body is kept
    as typed rather than becoming an empty turn.
    """
    if not query or not roster:
        return query
    block, own = _split_quote(query, quoted)
    if block:
        return block + strip_addressed_prefix(own, roster)
    mentions = addressed_mentions(query, roster)
    if not mentions:
        return query
    tail = query[mentions[-1]["end"]:]
    stripped = re.sub(r"^[" + _SEPARATORS + r"]*", "", tail)
    return stripped if stripped.strip() else query
