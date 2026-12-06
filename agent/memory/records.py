"""
Conversation records: a stored conversation as turns with their trace.

A turn is one question and everything the Agent did to answer it. Each turn
lists its spans in order: a model call (``llm``) or a tool call (``tool``).
Spans carry ``start`` (epoch ms) and ``ms`` when the run that produced them
recorded timing; conversations stored before that only have the steps.

Two sources share the shape: the conversation store's raw message rows and
the transcript records of guest conversations.
"""

import json
from typing import Any, Dict, Iterable, List, Optional

from agent.memory.conversation_store import (
    _clean_display_text,
    _extract_display_text,
    _extract_tool_results,
    _is_visible_user_message,
    _steering_display,
)

# Tool results and model text are cut to this many characters in a span; the
# full answer of a turn is kept.
SPAN_TEXT_CHARS = 8000

_USAGE_KEYS = ("prompt_tokens", "completion_tokens", "total_tokens", "prompt_cache_hit_tokens")


def _loads(raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _dict(value: Any) -> Dict[str, Any]:
    value = _loads(value) if value else {}
    return value if isinstance(value, dict) else {}


def _cut(text: Any) -> str:
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    return text if len(text) <= SPAN_TEXT_CHARS else text[:SPAN_TEXT_CHARS] + "…"


def _timing(source: Dict[str, Any]) -> Dict[str, Any]:
    timing = {}
    for key in ("start", "ms", "ttft_ms"):
        value = source.get(key)
        if isinstance(value, (int, float)) and value >= 0:
            timing[key] = int(value)
    return timing


def _new_turn(seq: Optional[int], created_at: Any, query: str = "") -> Dict[str, Any]:
    return {"seq": seq, "created_at": created_at, "query": query, "answer": "", "run_id": "", "spans": []}


def _finish(turn: Dict[str, Any]) -> Dict[str, Any]:
    """Work out a turn's duration and token totals from its spans."""
    timed = [s for s in turn["spans"] if "start" in s and "ms" in s]
    if timed:
        start = min(s["start"] for s in timed)
        turn["start"] = start
        turn["ms"] = max(s["start"] + s["ms"] for s in timed) - start
    llm_usage = [s["usage"] for s in turn["spans"] if s["type"] == "llm" and s.get("usage")]
    if llm_usage and not turn.get("usage"):
        turn["usage"] = {key: sum(int(u.get(key) or 0) for u in llm_usage) for key in _USAGE_KEYS}
    turn["llm_ms"] = sum(s.get("ms", 0) for s in turn["spans"] if s["type"] == "llm")
    turn["tool_ms"] = sum(s.get("ms", 0) for s in turn["spans"] if s["type"] == "tool")
    turn["tool_calls"] = sum(1 for s in turn["spans"] if s["type"] == "tool")
    turn["tool_errors"] = sum(1 for s in turn["spans"] if s["type"] == "tool" and s.get("is_error"))
    return turn


def session_turns(rows: Iterable[tuple], runs: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Turns of a stored conversation, oldest first.

    ``rows`` are ``(seq, role, content, created_at, extras, run_id)`` as
    :meth:`ConversationStore.session_rows` returns them. ``runs`` maps a run
    id to its row, for the status and duration of turns without timing.
    """
    turns: List[Dict[str, Any]] = []
    turn: Optional[Dict[str, Any]] = None
    open_tools: Dict[str, Dict[str, Any]] = {}
    for seq, role, raw_content, created_at, raw_extras, run_id in rows:
        content = _loads(raw_content)
        extras = _dict(raw_extras)
        if role == "user" and _is_visible_user_message(content):
            text = _extract_display_text(content)
            turn = _new_turn(seq, created_at, text)
            display = extras.get("display") or _steering_display(text)
            if isinstance(display, str) and display:
                turn["display"] = display
            turn["run_id"] = run_id or ""
            turns.append(turn)
            continue
        if turn is None:
            turn = _new_turn(None, created_at)
            turns.append(turn)
        if run_id and not turn["run_id"]:
            turn["run_id"] = run_id
        if role == "assistant":
            _add_model_call(turn, content, extras, open_tools)
        elif role == "user":
            tool_timing = _dict(extras.get("tools"))
            for tool_id, result in _extract_tool_results(content).items():
                span = open_tools.pop(tool_id, None)
                if span is None:
                    continue
                span["result"] = _cut(result.get("result", ""))
                span["is_error"] = bool(result.get("is_error"))
                span.update(_timing(_dict(tool_timing.get(tool_id))))
    for turn in turns:
        run = (runs or {}).get(turn["run_id"]) if turn["run_id"] else None
        _finish(turn)
        if run:
            turn["status"] = run.get("status") or ""
            if run.get("error"):
                turn["error"] = _cut(run["error"])
            if "ms" not in turn and run.get("started_at") and run.get("ended_at"):
                turn["ms"] = max(0, int(run["ended_at"]) - int(run["started_at"])) * 1000
    return turns


def _add_model_call(turn: Dict[str, Any], content: Any, extras: Dict[str, Any],
                    open_tools: Dict[str, Dict[str, Any]]) -> None:
    llm = _dict(extras.get("llm"))
    span: Dict[str, Any] = {"type": "llm", **_timing(llm)}
    if isinstance(llm.get("model"), str) and llm["model"]:
        span["model"] = llm["model"]
    usage = _dict(llm.get("usage"))
    if usage:
        span["usage"] = {key: int(usage[key]) for key in _USAGE_KEYS if usage.get(key)}
    texts, thinking, tools = [], [], []
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text" and (block.get("text") or "").strip():
                texts.append(block["text"].strip())
            elif kind == "thinking" and (block.get("thinking") or "").strip():
                thinking.append(block["thinking"].strip())
            elif kind == "tool_use":
                tools.append({
                    "type": "tool", "id": block.get("id", ""), "name": block.get("name", ""),
                    "args": block.get("input") or {}, "result": "", "is_error": False,
                })
    elif isinstance(content, str) and content.strip():
        texts.append(content.strip())
    text = _clean_display_text("\n\n".join(texts))
    if text:
        span["text"] = _cut(text)
    if thinking:
        span["thinking"] = _cut("\n\n".join(thinking))
    turn["spans"].append(span)
    for tool in tools:
        turn["spans"].append(tool)
        if tool["id"]:
            open_tools[tool["id"]] = tool
    if text and not tools:
        turn["answer"] = text
    run_usage = _dict(extras.get("usage"))
    if run_usage and not tools:
        turn["usage"] = {key: int(run_usage[key]) for key in _USAGE_KEYS if run_usage.get(key)}


def guest_turns(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Turns of a guest conversation's transcript records, oldest first.

    A visitor clearing or deleting the conversation is kept as a turn with
    ``event`` set, in its place in the timeline.
    """
    turns: List[Dict[str, Any]] = []
    turn: Optional[Dict[str, Any]] = None
    for index, record in enumerate(records):
        role = record.get("role")
        ts = record.get("ts") or 0
        if role == "event":
            turns.append({"event": record.get("event") or "", "created_at": ts, "spans": []})
            turn = None
        elif role == "user":
            turn = _new_turn(index, ts, str(record.get("content") or ""))
            if record.get("attachments"):
                turn["attachments"] = list(record["attachments"])
            turns.append(turn)
        elif role == "assistant":
            if turn is None:
                turn = _new_turn(None, ts)
                turns.append(turn)
            turn["answer"] = str(record.get("content") or "")
            turn["status"] = record.get("status") or ""
            if record.get("error"):
                turn["error"] = _cut(record["error"])
            if record.get("tokens"):
                turn["usage"] = {"total_tokens": int(record["tokens"])}
            turn["spans"] = _guest_spans(record)
            _finish(turn)
            turn = None
    return turns


def _guest_spans(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    spans: List[Dict[str, Any]] = []
    calls = [c for c in (record.get("llm") or []) if isinstance(c, dict)]
    for call in calls:
        span: Dict[str, Any] = {"type": "llm", **_timing(call)}
        if isinstance(call.get("model"), str) and call["model"]:
            span["model"] = call["model"]
        usage = _dict(call.get("usage"))
        if usage:
            span["usage"] = {key: int(usage[key]) for key in _USAGE_KEYS if usage.get(key)}
        spans.append(span)
    for step in record.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if step.get("type") == "tool":
            span = {
                "type": "tool", "name": step.get("name", ""), "args": step.get("arguments") or {},
                "result": _cut(step.get("result", "")), "is_error": bool(step.get("is_error")),
                "ms": int(float(step.get("execution_time") or 0) * 1000),
            }
            if isinstance(step.get("start"), (int, float)):
                span["start"] = int(step["start"])
            spans.append(span)
        elif step.get("type") == "content" and not calls and step.get("content"):
            spans.append({"type": "llm", "text": _cut(step["content"])})
    if calls:
        spans.sort(key=lambda s: s.get("start", 0))
    return spans
