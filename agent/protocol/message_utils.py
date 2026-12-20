"""
Message sanitizer — fix broken tool_use / tool_result pairs.

Provides two public helpers that can be reused across agent_stream.py
and any bot that converts messages to OpenAI format:

1. sanitize_claude_messages(messages)
   Operates on the internal Claude-format message list (in-place).

2. drop_orphaned_tool_results_openai(messages)
   Operates on an already-converted OpenAI-format message list,
   returning a cleaned copy.
"""

from __future__ import annotations

from typing import Dict, List, Set

from common.log import logger

_SYNTH_TOOL_ERR = (
    "Error: Missing tool_result adjacent to tool_use (session repair). "
    "The conversation history was inconsistent; continue from here."
)


def _repair_tool_use_adjacency(messages: List[Dict]) -> int:
    """
    Anthropic requires: after assistant content with tool_use, the next message
    must be user content listing tool_result for every tool_use id (same user msg).

    Valid histories satisfy this at every such assistant; the loop only mutates
    when that condition fails (broken persistence, bad trims, etc.).
    """

    def _synth_block(tid: str) -> Dict:
        return {
            "type": "tool_result",
            "tool_use_id": tid,
            "content": _SYNTH_TOOL_ERR,
            "is_error": True,
        }

    repairs = 0
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") != "assistant":
            i += 1
            continue

        content = msg.get("content", [])
        if not isinstance(content, list):
            i += 1
            continue

        required = [
            b.get("id")
            for b in content
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")
        ]
        if not required:
            i += 1
            continue

        req_set = set(required)
        if i + 1 >= len(messages):
            messages.append({
                "role": "user",
                "content": [_synth_block(tid) for tid in required],
            })
            logger.warning(
                "⚠️ Appended synthetic tool_result after trailing assistant tool_use"
            )
            repairs += 1
            break

        nxt = messages[i + 1]
        if nxt.get("role") != "user":
            messages.insert(
                i + 1,
                {"role": "user", "content": [_synth_block(tid) for tid in required]},
            )
            logger.warning(
                "⚠️ Inserted synthetic tool_result user after tool_use "
                f"(next role={nxt.get('role')!r})"
            )
            repairs += 1
            i += 2
            continue

        nc = nxt.get("content", [])
        if not isinstance(nc, list):
            messages.insert(
                i + 1,
                {"role": "user", "content": [_synth_block(tid) for tid in required]},
            )
            repairs += 1
            i += 2
            continue

        present = {
            b.get("tool_use_id")
            for b in nc
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id")
        }
        if req_set <= present:
            i += 1
            continue

        missing = [tid for tid in required if tid not in present]
        nxt["content"] = [_synth_block(tid) for tid in missing] + nc
        logger.warning(
            "⚠️ Prepended synthetic tool_result for Anthropic adjacency "
            f"(missing_ids={missing})"
        )
        repairs += len(missing)
        i += 1

    return repairs


# ------------------------------------------------------------------ #
# Claude-format sanitizer (used by agent_stream)
# ------------------------------------------------------------------ #

def sanitize_claude_messages(messages: List[Dict]) -> int:
    """
    Validate and fix a Claude-format message list **in-place**.

    Fixes handled:
    - Anthropic adjacency: assistant tool_use must be immediately followed by
      user message(s) containing matching tool_result blocks
    - Leading orphaned tool_result user messages
    - Mid-list tool_result blocks whose tool_use_id has no matching
      tool_use in any preceding assistant message

    Returns: number of removals plus adjacency repair operations (inserts/prepends).
    """
    if not messages:
        return 0

    removed = 0

    # 1. Adjacency repair (Anthropic: tool_result must be in the next user message)
    adj_repairs = _repair_tool_use_adjacency(messages)

    # 2. Remove leading orphaned tool_result blocks, retaining user content.
    while messages:
        first = messages[0]
        if first.get("role") != "user":
            break
        content = first.get("content", [])
        if not isinstance(content, list) or not _has_block_type(content, "tool_result"):
            break
        remaining = [b for b in content if not (isinstance(b, dict) and b.get("type") == "tool_result")]
        logger.warning("⚠️ Removing leading orphaned tool_result block(s)")
        if remaining:
            first["content"] = remaining
            removed += len(content) - len(remaining)
            break
        messages.pop(0)
        removed += 1

    # 3. Iteratively remove unmatched tool_use / tool_result until stable.
    #    Removing one broken message can orphan others (e.g. an assistant msg
    #    with both matched and unmatched tool_use — deleting it orphans the
    #    previously-matched tool_result).  Loop until clean.
    for _ in range(5):
        use_ids: Set[str] = set()
        result_ids: Set[str] = set()
        for msg in messages:
            for block in (msg.get("content") or []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("id"):
                    use_ids.add(block["id"])
                elif block.get("type") == "tool_result" and block.get("tool_use_id"):
                    result_ids.add(block["tool_use_id"])

        bad_use = use_ids - result_ids
        bad_result = result_ids - use_ids
        if not bad_use and not bad_result:
            break

        pass_removed = 0
        i = 0
        while i < len(messages):
            msg = messages[i]
            role = msg.get("role")
            content = msg.get("content", [])
            if not isinstance(content, list):
                i += 1
                continue

            if role == "assistant" and bad_use and any(
                isinstance(b, dict) and b.get("type") == "tool_use"
                and b.get("id") in bad_use for b in content
            ):
                logger.warning("⚠️ Removing assistant msg with unmatched tool_use")
                messages.pop(i)
                pass_removed += 1
                continue

            if role == "user" and bad_result and _has_block_type(content, "tool_result"):
                has_bad = any(
                    isinstance(b, dict) and b.get("type") == "tool_result"
                    and b.get("tool_use_id") in bad_result for b in content
                )
                if has_bad:
                    before = len(content)
                    msg["content"] = [
                        b for b in content
                        if not (isinstance(b, dict) and b.get("type") == "tool_result"
                                and b.get("tool_use_id") in bad_result)
                    ]
                    pass_removed += before - len(msg["content"])
                    if not msg["content"]:
                        logger.warning("⚠️ Removing empty user msg after unmatched tool_result")
                        messages.pop(i)
                        continue

            i += 1

        removed += pass_removed
        if pass_removed == 0:
            break

    # 4. Removals above can break adjacency; re-run repair only if something was removed.
    if removed:
        adj_repairs += _repair_tool_use_adjacency(messages)

    if removed:
        logger.info(f"🔧 Message validation: removed {removed} broken message(s)")
    if adj_repairs:
        logger.info(f"🔧 Message validation: adjacency repairs={adj_repairs}")
    return removed + adj_repairs


# ------------------------------------------------------------------ #
# OpenAI-format sanitizer (used by minimax_bot, openai_compatible_bot)
# ------------------------------------------------------------------ #

def drop_orphaned_tool_results_openai(messages: List[Dict]) -> List[Dict]:
    """
    Return a copy of *messages* (OpenAI format) with any ``role=tool``
    messages removed if their ``tool_call_id`` does not match a
    ``tool_calls[].id`` in a preceding assistant message.
    """
    known_ids: Set[str] = set()
    cleaned: List[Dict] = []
    for msg in messages:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                tc_id = tc.get("id", "")
                if tc_id:
                    known_ids.add(tc_id)

        if msg.get("role") == "tool":
            ref_id = msg.get("tool_call_id", "")
            if not ref_id or ref_id not in known_ids:
                logger.warning(
                    f"[MessageSanitizer] Dropping orphaned tool result "
                    f"(tool_call_id={ref_id} not in known ids)"
                )
                continue
        cleaned.append(msg)
    return cleaned


# ------------------------------------------------------------------ #
# Internal helpers
# ------------------------------------------------------------------ #

def _has_block_type(content: list, block_type: str) -> bool:
    return any(
        isinstance(b, dict) and b.get("type") == block_type
        for b in content
    )


def _extract_text_from_content(content) -> str:
    """Extract plain text from a message content field (str or list of blocks)."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(p for p in parts if p).strip()
    return ""


def compress_turn_to_text_only(turn: Dict) -> Dict:
    """
    Compress a full turn (with tool_use/tool_result chains) into a lightweight
    text-only turn that keeps the user query, steering updates and the last assistant text.

    This preserves the conversational context (what the user asked and what the
    agent concluded) while stripping out the bulky intermediate tool interactions.

    The names of the tools called are kept as a one-line note on the assistant
    message: with no trace of its own tool use, a model tends to answer later
    turns with invented "already done" claims instead of calling a tool.

    Returns a new turn dict with a ``messages`` list; the original is not mutated.
    """
    user_texts: List[str] = []
    last_assistant_text = ""
    called_tools: List[str] = []

    for msg in turn["messages"]:
        role = msg.get("role")
        content = msg.get("content", [])

        if role == "user":
            # Steering can share a message with tool results. Extract only
            # top-level text blocks so tool output never becomes user input.
            text = _extract_text_from_content(content)
            if text:
                user_texts.append(text)

        elif role == "assistant":
            text = _extract_text_from_content(content)
            if text:
                last_assistant_text = text
            if isinstance(content, list):
                for block in content:
                    if (isinstance(block, dict)
                            and block.get("type") == "tool_use"
                            and block.get("name")):
                        name = block["name"]
                        if name not in called_tools:
                            called_tools.append(name)

    compressed_messages = []
    if user_texts:
        compressed_messages.append({
            "role": "user",
            "content": [{"type": "text", "text": "\n".join(user_texts)}]
        })
    if last_assistant_text:
        assistant_content = [{"type": "text", "text": last_assistant_text}]
        if called_tools:
            assistant_content.append({
                "type": "text",
                "text": "[Context compressed: tools already called this turn: "
                        + ", ".join(called_tools) + "]"
            })
        compressed_messages.append({
            "role": "assistant",
            "content": assistant_content
        })

    return {"messages": compressed_messages}


def identify_complete_turns(messages: List[Dict]) -> List[Dict]:
    """Split a message list into complete conversation turns.

    A turn starts at a real user query (text block, no tool_result) and
    includes all following assistant/tool messages. Grouping by whole turns
    keeps tool_use / tool_result pairs intact when trimming or compacting.

    Returns a list of turns, each a dict with a ``messages`` list.
    """
    turns: List[Dict] = []
    current = {"messages": []}
    for msg in messages:
        role = msg.get("role")
        content = msg.get("content", [])
        is_user_query = False
        if role == "user":
            if isinstance(content, list):
                has_text = any(
                    isinstance(b, dict) and b.get("type") == "text" for b in content
                )
                has_tool_result = any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in content
                )
                # A message with tool_result is internal, never a real query.
                is_user_query = has_text and not has_tool_result
            elif isinstance(content, str):
                is_user_query = True

        if is_user_query:
            if current["messages"]:
                turns.append(current)
            current = {"messages": [msg]}
        else:
            current["messages"].append(msg)

    if current["messages"]:
        turns.append(current)
    return turns


def build_compaction_summary_text(summary: str, turn_count: int, original_text: str = "") -> str:
    """Build the standard in-context summary header for compacted turns.

    Shared by both automatic trimming and the manual /compact command so the
    injected note reads identically regardless of how it was triggered.
    """
    return (
        f"[System: Previous conversation summary — "
        f"{turn_count} turns were compacted]\n\n"
        f"{summary.strip()}\n\n"
        f"The recent conversation continues below.\n\n---\n\n"
        f"{original_text}"
    )


def find_first_user_text_block(turns: List[Dict]):
    """Return the first user text block dict across *turns*, or None.

    This is the injection target for a compaction summary — prepending into
    an existing user message avoids creating two adjacent user messages
    (which breaks strict user/assistant alternation on some providers).
    """
    for turn in turns:
        for msg in turn.get("messages", []):
            if msg.get("role") != "user":
                continue
            content = msg.get("content", [])
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        return block
    return None


def merge_run_history(base: List[Dict], current: List[Dict], run_messages: List[Dict]) -> List[Dict]:
    """Return the history an Agent keeps when a run ends.

    *base* is ``agent.messages`` as the run copied it, *current* is
    ``agent.messages`` now, and *run_messages* is the executor's history
    (possibly trimmed, plus this run's messages).

    The run works on a copy, so other writers can change ``agent.messages``
    while it is in flight. ``AgentBridge.remember_scheduled_output`` appends a
    scheduled task's output and then prunes older scheduler pairs. Replacing
    the history with *run_messages* alone would drop the new output.

    Messages are compared by identity:

    - a message in *current* but not in *base* arrived during the run and is
      kept after the run's own messages;
    - a message in *base* but no longer in *current* was removed during the
      run and is dropped from the run's messages too;
    - a new message placed ahead of every surviving one (the note a manual
      compaction prepends when it has no user text to fold the summary into)
      stays in front.

    When *current* shares no message with a non-empty *base*, the history was
    rewritten as a whole (cleared, or reloaded from the store as new dicts),
    so the run's history is kept, as before.
    """
    base_ids = {id(m) for m in base}
    current_ids = {id(m) for m in current}
    if base and not base_ids & current_ids:
        return list(run_messages)
    removed = base_ids - current_ids
    first_kept = next((i for i, m in enumerate(current) if id(m) in base_ids), 0)
    arrived = [m for m in current[first_kept:] if id(m) not in base_ids]
    kept = [m for m in run_messages if id(m) not in removed]
    return current[:first_kept] + kept + arrived
