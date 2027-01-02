"""
Agent Stream Execution Module - Multi-turn reasoning based on tool-call

Provides streaming output, event system, and complete tool-call loop
"""
import contextvars
import copy
import hashlib
import json
import os
import queue
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import List, Dict, Any, Optional, Callable, Tuple

from agent.protocol.caller_tools import can_hand_over
from agent.protocol.cancel import AgentCancelledError
from agent.protocol.models import LLMRequest, LLMModel
from agent.protocol.run_media import RunMedia, media_paths, tool_media_results
from agent.protocol.message_utils import (
    sanitize_claude_messages,
    compress_turn_to_text_only,
    identify_complete_turns,
    build_compaction_summary_text,
    find_first_user_text_block,
)
from agent.tools.base_tool import BaseTool, ToolResult, is_tool_available, renders_own_cards
from agent.tools.utils.credentials import redact_secrets
from common.const import SILENT_REPLY_MARKER
from common.log import logger
from common.stream_cancel import cancellable_chunks
from common.i18n import t as _t
from common.utils import expand_path

# Optional: repair malformed JSON args from non-strict providers (e.g. unescaped quotes in long content).
try:
    from json_repair import repair_json as _repair_json
    _HAS_JSON_REPAIR = True
except ImportError:
    _HAS_JSON_REPAIR = False


# Maximum number of characters of model "reasoning / thinking" content to persist
# in conversation history. The full reasoning is still streamed to the UI in real
# time (subject to its own SSE / rendering limits); this bound only controls what
# is stored in DB and replayed in history. Long reasoning is not useful for later
# context (the LLM never sees thinking blocks anyway) and bloats DB.
# Keep aligned with the frontend REASONING_RENDER_CAP and the SSE
# MAX_REASONING_STREAM_CHARS so that storage / stream / display all match.
MAX_STORED_REASONING_CHARS = 4 * 1024  # 4 KB

# Marker inserted between head and tail when reasoning is truncated.
_REASONING_TRUNCATE_MARKER = "\n\n... [reasoning truncated, {omitted} chars omitted] ...\n\n"

# How often the parallel-tool prefetch wakes up to notice a cancel.
PARALLEL_POLL_SECONDS = 0.5

# ids of the model objects driving a run_stream that is still in progress in
# this context. A sub agent shares its parent's model object and inherits this
# through copy_context, which is how it knows the fallback it sees belongs to a
# live outer run. An ambient run id cannot tell the two apart: the bridge opens
# a run (and sets its id) before every top-level turn as well.
_ACTIVE_RUN_MODELS: contextvars.ContextVar = contextvars.ContextVar(
    "agent_active_run_models", default=frozenset()
)

# --------------------------------------------------------------------------
# Fatal-error classification.
#
# Both branches below drop the whole in-memory context, so a false positive
# costs the user their working conversation. Every marker must therefore be
# specific enough that it cannot appear in an unrelated failure: generic words
# ("without", "each", "must have", "not found") matched far too much, and a
# bare "400" substring also matched token counts such as 4000.
# --------------------------------------------------------------------------

# Word-bounded so "4000" / "40096" are not read as HTTP 400.
_RE_HTTP_400 = re.compile(r"\b400\b")
# Same treatment for the rate-limit status: "1429" / "4294967295" are counts,
# not HTTP 429.
_RE_HTTP_429 = re.compile(r"\b429\b")
_RE_SERVER_ERROR = re.compile(r"\b50[0-4]\b")

_CONTEXT_OVERFLOW_MARKERS = (
    "context length exceeded", "maximum context length", "prompt is too long",
    "context overflow", "context window", "exceeds model context",
    "request_too_large", "request exceeds the maximum size",
    "too many tokens", "input is too long", "tokens exceed",
)

# Structural tool_use/tool_result pairing complaints only.
_MESSAGE_FORMAT_MARKERS = (
    "tool_use", "tool_result", "tool_call_id", "tool_calls",
    "tool result", "tool id",
    "must be a response to a preceeding message",
)


# Transient failures (timeouts, overload, 429 / 5xx) worth retrying unchanged.
# Status codes are matched word-bounded so token or byte counts such as 15000
# don't read as a 500.
_RETRYABLE_TEXT_MARKERS = (
    'timeout', 'timed out', 'connection', 'network',
    'rate limit', 'overloaded', 'unavailable', 'busy', 'retry',
)
_RETRYABLE_STATUS_RES = tuple(
    re.compile(rf"\b{code}\b") for code in ('429', '500', '502', '503', '504', '512')
)


def _is_retryable_error(error_str_lower: str) -> bool:
    """True if the error text marks a transient failure worth retrying."""
    return (
        any(keyword in error_str_lower for keyword in _RETRYABLE_TEXT_MARKERS)
        or any(rx.search(error_str_lower) for rx in _RETRYABLE_STATUS_RES)
    )


# The request never reached the provider: the name didn't resolve or no address
# answered. requests/urllib3 phrase it like this whichever provider made the call;
# a read timeout ("read timed out") means the provider was reached and isn't one.
_UNREACHABLE_TEXT_MARKERS = (
    'newconnectionerror', 'nameresolutionerror', 'connecttimeouterror', 'connect timeout=',
    'failed to establish a new connection', 'failed to resolve',
    'name or service not known', 'nodename nor servname', 'temporary failure in name resolution',
    'connection refused', 'network is unreachable', 'no route to host',
)
_UNREACHABLE_HOST_RE = re.compile(r"host='([^']+)'")


def _is_unreachable_error(error_str_lower: str) -> bool:
    """True if the provider couldn't be reached at all, which retrying the same address won't change."""
    return any(marker in error_str_lower for marker in _UNREACHABLE_TEXT_MARKERS)


def _unreachable_message(error_str: str) -> str:
    match = _UNREACHABLE_HOST_RE.search(error_str)
    host = f" ({match.group(1)})" if match else ""
    return _t(
        f"无法连接到模型服务{host}，请检查网络，或确认当前网络能访问这个地址。"
        "部分服务在某些网络下无法直连，可以在模型设置里检查接口地址或换用其他服务商。",
        f"Can't connect to the model service{host}. Check the network, or whether this address "
        "is reachable from it. Some services can't be reached directly from every network; "
        "check the API address in the model settings or switch to another provider.",
    )


class ModelCallError(Exception):
    """A model call that failed for good: a readable message, the provider's reply kept as detail."""

    def __init__(self, message: str, detail: str = ""):
        super().__init__(message)
        self.detail = detail


class _ProviderReplyError(Exception):
    """An error the provider sent back in its reply, keeping the message field it carried."""

    def __init__(self, text: str, provider_message: str = ""):
        super().__init__(text)
        self.provider_message = provider_message


_MODEL_ERROR_SHOWN_CHARS = 300
_MODEL_ERROR_DETAIL_CHARS = 2000
_SECRET_RES = (
    (re.compile(r"([?&](?:key|api_key|apikey|access_token|token)=)[^&\s'\"]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"(bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE), r"\1***"),
    (re.compile(r"\b(sk-|AIza)[A-Za-z0-9_-]{8,}"), r"\1***"),
)


def _redact_secrets(text: str) -> str:
    for rx, repl in _SECRET_RES:
        text = rx.sub(repl, text)
    return text


def _model_call_error(error_str: str, reason: Optional[str] = None) -> ModelCallError:
    """The failure as shown to the user; the raw reply goes to detail unless it is already the message."""
    prefix = _t("模型调用失败：", "Model call failed: ")
    raw = _redact_secrets(error_str).strip()
    if reason:
        return ModelCallError(prefix + reason, raw[:_MODEL_ERROR_DETAIL_CHARS])
    if len(raw) <= _MODEL_ERROR_SHOWN_CHARS:
        return ModelCallError(prefix + raw)
    return ModelCallError(prefix + raw[:_MODEL_ERROR_SHOWN_CHARS] + "…", raw[:_MODEL_ERROR_DETAIL_CHARS])


def model_error_text(message: str, detail: str = "") -> str:
    """Plain-text form for channels that can't fold the detail away: the message, then the raw reply cut short."""
    if not detail:
        return message
    cut = detail[:_MODEL_ERROR_SHOWN_CHARS] + ("…" if len(detail) > _MODEL_ERROR_SHOWN_CHARS else "")
    return f"{message}\n\n{_t('原始错误：', 'Raw error: ')}{cut}"


# A wrong key, address or model, or an empty balance: the user has to fix the
# setup, and the raw provider reply rarely says which part is wrong. Read from
# the HTTP status first; the text checks cover replies that carry none.
_RE_HTTP_STATUS = re.compile(r"(?:status(?: code)?|error code|http)[:\s]+(\d{3})\b", re.IGNORECASE)
_RE_BAD_API_KEY = re.compile(r"api[ _-]?key\b.{0,40}\b(?:invalid|not valid|incorrect)|(?:invalid|incorrect)[ _]api[ _-]?key", re.IGNORECASE)
_AUTH_ERROR_MARKERS = ('authentication_error', 'unauthorized')
_BALANCE_ERROR_MARKERS = (
    'insufficient balance', 'insufficient_balance', 'insufficient_quota', 'credit balance is too low',
)
_NOT_FOUND_ERROR_MARKERS = ('model_not_found', 'model not found')
_PROVIDER_NOTE_CHARS = 200


def _provider_note(provider_message: str) -> str:
    """The provider's message field when it can be shown as is: short, one line, not a JSON or HTML body."""
    text = _redact_secrets(provider_message or "").strip()
    if (not text or len(text) > _PROVIDER_NOTE_CHARS or "\n" in text
            or "{" in text or text[0] in "[<" or "traceback" in text.lower()):
        return ""
    return text


def _setup_error_reason(error_str: str, provider_message: str = "") -> Optional[str]:
    lower = error_str.lower()
    match = _RE_HTTP_STATUS.search(error_str)
    status = match.group(1) if match else ""
    code = f" (HTTP {status})" if status else ""
    code_zh = f"（HTTP {status}）" if status else ""
    if (status in ('401', '403') or _RE_BAD_API_KEY.search(error_str)
            or any(m in lower for m in _AUTH_ERROR_MARKERS)):
        return _t(
            f"API Key 无效或没有权限{code_zh}，请在模型设置里检查。",
            f"the API key is invalid or lacks access{code}. Check it in the model settings.",
        )
    if status == '402' or any(m in lower for m in _BALANCE_ERROR_MARKERS):
        reason = _t(
            f"账户余额或额度不足{code_zh}，请到服务商控制台充值，或换用其他模型。",
            f"the account is out of balance or quota{code}. Top it up in the provider's console, "
            "or switch to another model.",
        )
        note = _provider_note(provider_message)
        return f"{reason}\n{_t('服务商提示：', 'Provider says: ')}{note}" if note else reason
    if status == '404' or any(m in lower for m in _NOT_FOUND_ERROR_MARKERS):
        return _t(
            f"找不到请求的接口或模型{code_zh}，请在模型设置里检查 API 地址和模型名称。",
            f"the requested endpoint or model wasn't found{code}. "
            "Check the API address and model name in the model settings.",
        )
    return None


def _is_account_error(error_str: str) -> bool:
    """True if the key, balance or model name is what failed, not the request.

    403 is left out: some providers use it to reject the content.
    """
    match = _RE_HTTP_STATUS.search(error_str)
    return not (match and match.group(1) == '403') and bool(_setup_error_reason(error_str))


def format_tool_calls_for_log(tool_calls, tools) -> str:
    """One log line for a turn's tool calls: long values cut short, credentials left out."""
    rendered = []
    for tc in tool_calls:
        args = tc.get('arguments') or {}
        if not isinstance(args, dict):
            rendered.append(tc['name'])
            continue
        secret = getattr((tools or {}).get(tc['name']), "secret_params", ())
        parts = []
        for k, v in args.items():
            v_str = "***" if k in secret else str(v)
            if len(v_str) > 200:
                v_str = v_str[:200] + f"...({len(v_str)} chars)"
            parts.append(f"{k}={v_str}")
        rendered.append(f"{tc['name']}({', '.join(parts)})" if parts else tc['name'])
    return ', '.join(rendered)


# Image references the channels append to the user query, e.g. "[图片: tmp/a.png]".
_IMAGE_MARKER_RE = re.compile(r"\[(?:图片|Image):\s*([^\]]+)\]", re.IGNORECASE)
_IMAGE_ATTACHED = (
    "If the task requires image analysis, use the images attached to this request directly. "
    "Use the vision tool only if you need an image that is not attached. "
    "They come with this request only: later steps of this task get their paths, "
    "and the vision tool shows one again. "
    "The attached image paths, in order, are: "
)
_IMAGE_SENT_EARLIER = (
    "The images referenced above were attached to an earlier request of this task and are not "
    "attached to this one. To look at one again, call the vision tool with its path rather than "
    "relying on memory. Their paths, in order, are: "
)
_IMAGE_NOT_ATTACHED = "(The images referenced above are not attached to this request; use the vision tool if you need to view them.)"
_TOOL_IMAGE_ATTACHED = "The image from the tool result above is attached: "
_TOOL_IMAGE_AGAIN = "This image is attached again below; look at it yourself."


def _ui_language() -> str:
    try:
        from common import i18n
        return i18n.get_language()
    except Exception:
        return "zh"


def _user_text(content) -> str:
    """Text of a user message, skipping tool results."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        b.get("text", "") for b in content
        if isinstance(b, dict) and b.get("type") == "text"
    )


def _is_silent_reply(msg) -> bool:
    """An assistant message with no visible text and no tool call (at most thinking)."""
    if not isinstance(msg, dict) or msg.get("role") != "assistant":
        return False
    content = msg.get("content")
    if isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_use" for b in content
    ):
        return False
    return not _user_text(content).strip()


def _is_context_overflow(error_str_lower: str) -> bool:
    if "[context_overflow]" in error_str_lower:
        return True
    return any(m in error_str_lower for m in _CONTEXT_OVERFLOW_MARKERS)


def _is_thinking_signature_error(error_str_lower: str) -> bool:
    """Signed thinking was rejected, e.g. because what precedes it has changed since."""
    return "signature" in error_str_lower and "thinking" in error_str_lower


def _unsigned(blocks: list) -> list:
    """``blocks`` with their thinking unsigned (shown, but not sent back to the model)."""
    result = []
    for block in blocks:
        kind = block.get("type") if isinstance(block, dict) else None
        if kind == "redacted_thinking":
            continue
        if kind == "thinking" and "signature" in block:
            block = {k: v for k, v in block.items() if k != "signature"}
        result.append(block)
    return result


def _is_message_format_error(error_str_lower: str) -> bool:
    """Detect broken tool_use/tool_result pairing rejected by the provider.

    Requires both a structural marker and a 400-class signal, so an unrelated
    400 (bad model name, missing parameter, oversized upload) never qualifies.
    """
    if not any(m in error_str_lower for m in _MESSAGE_FORMAT_MARKERS):
        return False
    return bool(
        _RE_HTTP_400.search(error_str_lower)
        or "invalid_request" in error_str_lower
        or "invalidparameter" in error_str_lower
    )


def output_limit_notice() -> str:
    """Localized suffix for chat channels that render plain text."""
    return "\n\n" + _t(
        "[回复达到模型输出上限，内容不完整。]",
        "[The reply reached the model's output limit and is incomplete.]",
    )


def _truncate_reasoning_for_storage(text: str) -> str:
    """Trim long reasoning to head + tail with an omission marker.

    Keeps the first and last halves of MAX_STORED_REASONING_CHARS so both the
    initial chain-of-thought and the final conclusions are preserved for UI
    replay, without storing the entire (often very large) middle.
    """
    if not text:
        return text
    if len(text) <= MAX_STORED_REASONING_CHARS:
        return text
    half = MAX_STORED_REASONING_CHARS // 2
    head = text[:half]
    tail = text[-half:]
    omitted = len(text) - len(head) - len(tail)
    return head + _REASONING_TRUNCATE_MARKER.format(omitted=omitted) + tail


def _layout_native_blocks(layout: list, text: str, tool_use_blocks: list) -> list:
    """Assistant content in the order Claude produced it.

    Signed thinking must go back unmodified and in place, or the next request
    of the tool loop runs without the model's earlier reasoning. The agent's
    own text and tool calls take the slots of the provider's text and tool_use
    blocks; several text blocks collapse into the first slot.
    """
    content = []
    text_placed = tools_placed = False
    for block in layout:
        btype = block.get("type")
        if btype in ("thinking", "redacted_thinking"):
            content.append(dict(block))
        elif btype == "text" and not text_placed:
            if text:
                content.append({"type": "text", "text": text})
            text_placed = True
        elif btype == "tool_use" and not tools_placed:
            content.extend(tool_use_blocks)
            tools_placed = True
    if text and not text_placed:
        first_tool = next((i for i, b in enumerate(content) if b.get("type") == "tool_use"), len(content))
        content.insert(first_tool, {"type": "text", "text": text})
    if not tools_placed:
        content.extend(tool_use_blocks)
    return content


def _cache_hit_tokens(usage: Dict[str, Any]) -> int:
    """Prompt tokens served from the provider's prefix cache.

    DeepSeek reports ``prompt_cache_hit_tokens``, OpenAI-style endpoints
    ``prompt_tokens_details.cached_tokens`` and Claude-style ones
    ``cache_read_input_tokens``.
    """
    details = usage.get("prompt_tokens_details")
    cached = details.get("cached_tokens") if isinstance(details, dict) else None
    try:
        return int(
            usage.get("prompt_cache_hit_tokens")
            or cached
            or usage.get("cache_read_input_tokens")
            or 0
        )
    except (TypeError, ValueError):
        return 0


def _nonnegative_int(value: Any) -> int:
    """Coerce a provider-supplied count to a non-negative integer."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


# Cap for the 429 incremental backoff. The base curve is 30 + retry_count*15,
# which without a cap crosses the web channel's 600s SSE idle timeout by the
# 8th retry; capping each wait at 60s keeps the cumulative sleep in bounds.
RATE_LIMIT_MAX_WAIT = 60  # seconds


# Once a trim is due, history is cut to this share of the token budget and of
# the turn cap. Trimming to the exact limit would drop the oldest turn on every
# new message, changing the start of the history each request so the
# provider's prefix cache never hits for a long session.
TRIM_TARGET_RATIO = 0.8


# Appended only for the file-writing tools, where "send less" needs to say how.
_SPLIT_WRITE_ADVICE = (
    "To change an existing file, use edit rather than rewriting the whole file. "
    "To create a large file, write the first part, then append each remaining part "
    "with edit using an empty oldText (calling write again would overwrite what you "
    "just wrote)."
)


def _cut_off_message(cause: str, tool_name: Optional[str]) -> str:
    message = (
        f"Your tool call was cut off by {cause}, so it did not run and nothing was written. "
        "Repeating the same call will be cut off again - send less in one call instead."
    )
    if tool_name in ("write", "edit"):
        message += " " + _SPLIT_WRITE_ADVICE
    return message


def build_tools_schema(tools: list, agent=None) -> list:
    """Build the tool definitions handed to the LLM.

    Prefer get_json_schema() when it yields real properties (lets tools augment
    schema at runtime), otherwise fall back to the static `tool.params` (MCP
    tools rely on this). With ``agent``, each tool is bound to it first, so a
    tool that describes itself per run sees the run before it is ever called.
    """
    tools_schema = []
    for tool in tools or []:
        if agent is not None:
            tool.context = agent
        if tool.name == "bash" and callable(getattr(tool, "refresh_runtime_config", None)):
            tool.refresh_runtime_config()
        input_schema = tool.params
        try:
            dynamic = (tool.get_json_schema() or {}).get("parameters") or {}
            if dynamic.get("properties"):
                input_schema = dynamic
        except Exception:
            pass
        tools_schema.append({
            "name": tool.name,
            "description": tool.description,
            "input_schema": input_schema,
        })
    return tools_schema


def _parse_tool_args(args_str: str, finish_reason: Optional[str],
                     tool_name: Optional[str] = None) -> Tuple[dict, Optional[str]]:
    """Parse tool args JSON. Returns (args, error_msg); error_msg is None on success.

    On JSONDecodeError: detect truncation first (skip repair, surface max_tokens hint);
    otherwise try json-repair for escape issues; finally fall back to the raw decoder error.

    Invalid JSON with no finish reason at all is also treated as cut off: the
    stream ended before the provider's final chunk, so the arguments may stop
    at any point, including right after a ``}`` inside a string value, which
    json-repair would close into a complete-looking but truncated call.
    """
    truncated_by_limit = finish_reason in ("length", "max_tokens")
    if not args_str:
        # No arguments at all is valid for tools that take none, so only the
        # finish reason can convict here. _execute_tool catches the rest by
        # checking the call against the tool's required parameters.
        if truncated_by_limit:
            return {}, _cut_off_message("the output token limit", tool_name)
        return {}, None
    try:
        arguments = json.loads(args_str)
        if not isinstance(arguments, dict):
            return {}, (
                "Tool arguments must be a JSON object. The call did not run. "
                "Retry with an object, or {} for a tool that takes no arguments."
            )
        return arguments, None
    except json.JSONDecodeError as e:
        if truncated_by_limit or not finish_reason or not args_str.rstrip().endswith("}"):
            if truncated_by_limit:
                cause = "the output token limit"
            elif not finish_reason:
                cause = "the reply ending before the model finished"
            else:
                cause = "arguments ending mid-JSON"
            return {}, _cut_off_message(cause, tool_name)
        if _HAS_JSON_REPAIR:
            try:
                repaired = _repair_json(args_str, return_objects=True)
                if isinstance(repaired, dict):
                    logger.warning(f"Tool args JSON repaired ({len(args_str)} chars)")
                    return repaired, None
            except Exception:
                pass
        return {}, (
            f"Invalid JSON in tool arguments ({e.msg}), so the call did not run and nothing was "
            "changed. Call the tool again with valid JSON arguments."
        )


def _tool_call_slot(buffer: dict, tc_delta: dict) -> int:
    """Buffer slot a streamed tool-call delta belongs to.

    Some providers send complete calls without `index`. Defaulting every one
    to slot 0 would glue parallel calls into a single unparseable argument
    string, so an unindexed delta that names a new call gets a new slot.
    Others repeat one `index` for parallel calls, so a named delta with a new
    id gets a new slot too.
    """
    index = tc_delta.get("index")
    if index is not None:
        slots = [slot for slot, call in buffer.items() if call.get("index") == index]
        if not slots:
            return max(buffer) + 1 if index in buffer else index
        call_id = tc_delta.get("id")
        if call_id:
            for slot in slots:
                if buffer[slot]["id"] == call_id:
                    return slot
            if buffer[slots[-1]]["id"] and (tc_delta.get("function") or {}).get("name"):
                return max(buffer) + 1
        return slots[-1]
    if not buffer:
        return 0
    last = max(buffer)
    current = buffer[last]
    call_id = tc_delta.get("id")
    if call_id:
        for slot, call in buffer.items():
            if call["id"] == call_id:
                return slot
        return last + 1 if current["id"] or current["name"] else last
    if (tc_delta.get("function") or {}).get("name") and current["name"]:
        return last + 1
    return last


def _streamed_tool_name(parts: List[str], tools: dict) -> str:
    """Join name fragments unless the provider repeated or expanded a known name."""
    # Wait for all the deltas. Two consecutive "l"s can start "llm_search".
    joined = "".join(parts)
    if len(parts) < 2 or not tools or joined in tools:
        return joined
    if parts[-1] in tools and all(right.startswith(left) for left, right in zip(parts, parts[1:])):
        return parts[-1]
    return joined


# Yielded by _iter_with_cancel when a cancel arrived while no chunk was coming.
_STREAM_CANCELLED = object()
_CANCEL_POLL_SECONDS = 0.5
_STREAM_CLOSE_WAIT_SECONDS = 10


def _iter_with_cancel(stream, cancel_event, poll=_CANCEL_POLL_SECONDS):
    """Iterate a blocking chunk stream, but notice a cancel while it is silent.

    A model call can sit for a minute or more before its first chunk (large
    context, a slow or retrying upstream). Polling the cancel flag only when a
    chunk arrives would leave a stopped run alive that whole time. The stream
    is read on a helper thread and the flag checked every ``poll`` seconds;
    on cancel ``_STREAM_CANCELLED`` is yielded and the helper is abandoned. It
    closes the stream itself once its pending read returns.
    """
    if cancel_event is None:
        yield from stream
        return

    chunks = queue.Queue()
    abandoned = threading.Event()

    def pump():
        try:
            for chunk in stream:
                chunks.put(("chunk", chunk))
                if abandoned.is_set():
                    break
            chunks.put(("end", None))
        except BaseException as e:  # handed to the consumer, which re-raises
            chunks.put(("error", e))
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

    worker = threading.Thread(
        target=contextvars.copy_context().run, args=(pump,),
        name="llm-stream-reader", daemon=True,
    )
    worker.start()
    stalled = False
    try:
        while True:
            try:
                kind, value = chunks.get(timeout=poll)
            except queue.Empty:
                if cancel_event.is_set():
                    stalled = True
                    yield _STREAM_CANCELLED
                    return
                continue
            if kind == "chunk":
                yield value
            elif kind == "end":
                return
            else:
                raise value
    finally:
        abandoned.set()
        if not stalled:
            # The stream is still delivering, so its pending read returns soon.
            # Close it before returning: callers release the session only after
            # the model call has really ended.
            worker.join(_STREAM_CLOSE_WAIT_SECONDS)


class AgentStreamExecutor:
    """
    Agent Stream Executor
    
    Handles multi-turn reasoning loop based on tool-call:
    1. LLM generates response (may include tool calls)
    2. Execute tools
    3. Return results to LLM
    4. Repeat until no more tool calls
    """

    # Set per run in __init__; the default covers executors built without it.
    cancel_event = None

    # Audio and video the main model takes itself, one per run (see RunMedia).
    _run_media: Optional[RunMedia] = None
    # Summaries that became ready during a run are written into the history once
    # it is over; see _build_context_summary_callback. Writing one is instant,
    # so all runs share the lock.
    _summary_lock = threading.Lock()
    _running = False
    # Models that reject signed thinking once what precedes it has changed; any
    # other that does so is added when it happens.
    _thinking_bound_models = {"claude-sonnet-5-6"}

    def __init__(
            self,
            agent,  # Agent instance
            model: LLMModel,
            system_prompt: str,
            tools: List[BaseTool],
            max_turns: int = 50,
            on_event: Optional[Callable] = None,
            messages: Optional[List[Dict]] = None,
            max_context_turns: int = 30,
            cancel_event=None,
            steer_inbox=None,
            allow_empty_response: bool = False,
            show_output_limit_notice: bool = False,
    ):
        """
        Initialize stream executor
        
        Args:
            agent: Agent instance (for accessing context)
            model: LLM model
            system_prompt: System prompt
            tools: List of available tools
            max_turns: Maximum number of turns
            on_event: Event callback function
            messages: Optional existing message history (for persistent conversations)
            max_context_turns: Maximum number of conversation turns to keep in context
            cancel_event: Optional threading.Event used to signal user cancel.
                Checked at every safe point (turn boundary, before tool execution,
                during LLM streaming). When set, raises AgentCancelledError which
                run_stream catches to gracefully wind down.
            steer_inbox: Optional SteerInbox for explicit instructions sent to
                this active run. Drained only at message-safe checkpoints.
            allow_empty_response: When True, an empty final answer is a valid
                outcome and is returned as-is instead of being replaced with
                fallback text. Set for runs with no human waiting on a reply
                (scheduled tasks), where silence can be the intended result.
            show_output_limit_notice: Add a notice to displayed chat replies
                that were cut short by the model's output limit.
        """
        self.agent = agent
        self.model = model
        self.system_prompt = system_prompt
        # Convert tools list to dict
        self.tools = {tool.name: tool for tool in tools} if isinstance(tools, list) else tools
        self.max_turns = max_turns
        self.on_event = on_event
        # Calls a stop left running on purpose; whatever they do later is dropped.
        self._abandoned_calls = set()
        self.max_context_turns = max_context_turns
        self.cancel_event = cancel_event
        self.steer_inbox = steer_inbox
        self.allow_empty_response = allow_empty_response
        self.show_output_limit_notice = show_output_limit_notice

        # Message history - use provided messages or create new list
        self.messages = messages if messages is not None else []
        # This run's user query, the anchor callers use to find the messages
        # the run added (see run_start_index).
        self.run_user_message = None
        # Images attached to the query, sent with it only while this run lasts
        # (see _run_image_blocks); never written into self.messages.
        self._run_images: Optional[Dict[str, Dict[str, Any]]] = None
        self._run_images_disabled = False
        self._images_in_request = False
        # Models that have answered a request carrying the user's images; they
        # are not sent those again. Per model, so a fallback still gets them.
        self._run_images_seen: set = set()
        self._run_images_in_request = False
        # Whether requests carried something on the query that history does not.
        self._run_query_amended = False
        # Images tool results carried, as (tool_use_id, path), and their blocks once
        # built: each is sent after its result, until the model replies.
        self._tool_images: List[tuple] = []
        self._tool_image_blocks: Dict[str, Dict[str, Any]] = {}
        # Every image a tool produced in this run, which vision then shows again.
        self._tool_image_paths: set = set()
        # Set when the run fails for a reason other than what was sent (outage,
        # overload, empty balance, bad key): the run stays in the history so a
        # follow-up can carry it on.
        self.keep_failed_run = False
        
        # Tool failure tracking for retry protection
        self.tool_failure_history = []  # List of (tool_name, args_hash, success, result_hash) tuples
        
        # Track files to send (populated by read tool)
        self.files_to_send = []  # List of file metadata dicts

        # Absolute paths already reported as artifacts, so a write-then-edit
        # sequence on the same file only surfaces one card in the UI.
        self._emitted_artifacts = set()

        # Outbound calls the previous turn held for the user's answer; each may
        # run once in this turn (see agent.security.outbound).
        self._outbound_grants = set()

        # Provider usage summed over every model call of this run; StepWriter
        # stamps it on the stored answer.
        self.run_usage: Optional[Dict[str, int]] = None

        # The loop-breaker hint rides in the message list so the next model
        # call sees it, then it is removed again: the user never wrote it, so
        # it must not be stored as a user turn or summarised into memory.
        self._pending_loop_hint: Optional[Dict[str, Any]] = None
        self._late_summaries: List[Callable[[], None]] = []

    @staticmethod
    def _normalize_stream_usage(stream_usage: Dict[str, Any]) -> Dict[str, int]:
        """Normalize one provider usage payload to the console's field names."""
        if not isinstance(stream_usage, dict):
            return {}
        prompt = _nonnegative_int(stream_usage.get("prompt_tokens"))
        completion = _nonnegative_int(stream_usage.get("completion_tokens"))
        total = _nonnegative_int(stream_usage.get("total_tokens")) or prompt + completion
        cache_hit = min(prompt, max(0, _cache_hit_tokens(stream_usage)))
        if not any((prompt, completion, total, cache_hit)):
            return {}
        return {
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "total_tokens": total,
            "prompt_cache_hit_tokens": cache_hit,
            "prompt_cache_miss_tokens": max(0, prompt - cache_hit),
            "calls": 1,
        }

    @staticmethod
    def _merge_usage(
        first: Optional[Dict[str, Any]],
        second: Optional[Dict[str, Any]],
    ) -> Dict[str, int]:
        """Add two normalized usage snapshots field by field."""
        if not first:
            return dict(second or {})
        if not second:
            return dict(first)
        keys = (
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "calls",
        )
        return {
            key: _nonnegative_int(first.get(key)) + _nonnegative_int(second.get(key))
            for key in keys
        }

    def _record_stream_usage(self, snapshot: Optional[Dict[str, Any]]) -> None:
        if snapshot:
            self.run_usage = self._merge_usage(self.run_usage, snapshot)

    def _check_cancelled(self) -> None:
        """Raise AgentCancelledError if the user requested cancellation.

        Called at safe points (turn start, between tool calls, between LLM
        chunks). Cheap to call: just an Event.is_set() probe.
        """
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise AgentCancelledError("agent cancelled by user")

    def _drain_steering(self) -> List[str]:
        if self.steer_inbox is None:
            return []
        return self.steer_inbox.drain()

    def _explicit_response_prompt(self) -> str:
        """Prompt that asks a silent model for its final answer.

        When silence is a valid outcome the model has to be told so, or it
        writes filler text just to satisfy the request. It is given a fixed
        marker to answer with, since free-form "nothing to report" text can't be
        told apart from a short real message.
        """
        if self.allow_empty_response:
            return (
                "请说明刚才工具执行的结果。如果本次无需向用户发送任何内容"
                "（例如任务只要求在满足特定条件时才通知，而当前条件不满足），"
                f"只输出 {SILENT_REPLY_MARKER}，不要输出其他任何文字。"
            )
        return "请向用户说明刚才工具执行的结果或回答用户的问题。"

    def _empty_response_fallback(self) -> str:
        """Text to return when the model produced no answer at all.

        Stays empty for runs that allow silence, so a scheduled task whose
        notify condition wasn't met delivers nothing instead of an apology
        addressed to a user who never asked anything.
        """
        if self.allow_empty_response:
            logger.info("[Agent] Empty response kept as-is (silence allowed for this run)")
            return ""
        logger.info("Generated fallback response for empty LLM output")
        return _t(
            "抱歉，我暂时无法生成回复。请尝试换一种方式描述你的需求，或稍后再试。",
            "Sorry, I can't generate a reply right now. Please try rephrasing your request, or try again later.",
        )

    @staticmethod
    def _steering_text(updates: List[str]) -> str:
        if len(updates) == 1:
            body = updates[0]
        else:
            body = "\n".join(f"{idx}. {text}" for idx, text in enumerate(updates, 1))
        return (
            "[Steering update for the active task]\n"
            "Use this new instruction for the current task before continuing.\n\n"
            f"{body}"
        )

    @staticmethod
    def _unrun_tool_result(tool_call: Dict, halted_by: str) -> Dict:
        """Close a tool_use that never ran because a steer or cancel stopped the turn."""
        if halted_by == "steer":
            content = "Skipped because the user redirected the active task."
        else:
            content = "Error: Tool execution was interrupted"
        return {
            "type": "tool_result",
            "tool_use_id": tool_call["id"],
            "content": content,
            "is_error": True,
        }

    def _append_steering(
        self,
        updates: List[str],
        pending_tool_calls: Optional[List[Dict]] = None,
        content_blocks: Optional[List[Dict]] = None,
    ) -> None:
        """Append guidance, closing any tool_use blocks that will be skipped."""
        if not updates:
            return
        blocks = content_blocks if content_blocks is not None else []
        for tool_call in pending_tool_calls or []:
            blocks.append(self._unrun_tool_result(tool_call, "steer"))
        blocks.append({"type": "text", "text": self._steering_text(updates)})
        if content_blocks is None:
            self.messages.append({"role": "user", "content": blocks})
        self._emit_event("agent_steered", {"count": len(updates)})
        logger.info(f"[Agent] Applied {len(updates)} steering update(s)")

    def _close_or_apply_final_steering(self) -> bool:
        """Return True only when the run can finish without losing a steer."""
        updates = self._drain_steering()
        if updates:
            self._append_steering(updates)
            return False
        if self.steer_inbox is None:
            return True
        if self.steer_inbox.close_if_empty():
            return True
        updates = self._drain_steering()
        if updates:
            self._append_steering(updates)
        return False

    def _drain_and_close_steering(self) -> None:
        """Preserve any final guidance before the max-step summary call."""
        if self.steer_inbox is None:
            return
        while True:
            updates = self._drain_steering()
            if updates:
                self._append_steering(updates)
            if self.steer_inbox.close_if_empty():
                return

    def _handle_cancelled(self, partial_response: str) -> None:
        """Wind down ``self.messages`` after a user-initiated cancel.

        The messages list may be in any of these states when we get here:
          (a) Last message is an assistant message containing tool_use
              blocks but the matching tool_result has not been appended yet.
          (b) Last message is an assistant text-only reply (cancel happened
              right before the next turn started).
          (c) Last message is a user tool_result message and we cancelled
              between turns.

        For (a) we MUST synthesise tool_result blocks, otherwise the next
        request will fail Claude/OpenAI's strict pairing validation. For
        (b)/(c) the state is already valid and we just append a small
        cancellation note so the user/LLM both see the boundary clearly.
        """
        try:
            # Step 1: close any orphaned tool_use in the trailing assistant
            # message by injecting matching tool_result blocks.
            if self.messages and isinstance(self.messages[-1], dict) \
                    and self.messages[-1].get("role") == "assistant":
                last = self.messages[-1]
                content = last.get("content")
                if isinstance(content, list):
                    pending_tool_use_ids = [
                        block.get("id")
                        for block in content
                        if isinstance(block, dict) and block.get("type") == "tool_use"
                    ]
                    pending_tool_use_ids = [tid for tid in pending_tool_use_ids if tid]
                    if pending_tool_use_ids:
                        tool_result_blocks = [
                            {
                                "type": "tool_result",
                                "tool_use_id": tid,
                                "content": "Cancelled by user before this tool finished.",
                                "is_error": True,
                            }
                            for tid in pending_tool_use_ids
                        ]
                        self.messages.append({
                            "role": "user",
                            "content": tool_result_blocks,
                        })
                        logger.info(
                            f"[Agent] Injected {len(tool_result_blocks)} cancellation "
                            f"tool_result blocks to keep message history valid"
                        )

            # Step 2: append a stable "interrupted" marker so the LLM sees a
            # clear stop boundary on the next turn.
            self.messages.append({
                "role": "assistant",
                "content": [{"type": "text", "text": self._cancellation_marker()}],
            })
        except Exception as e:
            logger.warning(f"[Agent] _handle_cancelled cleanup failed: {e}")

    @staticmethod
    def _cancellation_marker() -> str:
        """Stop-boundary note, listing background jobs a cancel does not kill."""
        marker = "_(Cancelled by user)_"
        try:
            from agent.tools.bash import background
            running = [job for job in background.list_jobs() if job["running"]]
        except Exception:
            return marker
        if not running:
            return marker
        lines = "\n".join(
            f"- {job['id']}: {job['command']} ({job['elapsed']}s elapsed)"
            for job in running
        )
        return (
            f"{marker}\nBackground commands are still running - cancelling does not "
            f"stop them. Use bash(bash_id=..., kill=true) to stop one.\n{lines}"
        )

    def _emit_event(self, event_type: str, data: dict = None):
        """Emit event"""
        if self.on_event:
            if data and data.get("tool_call_id") in self._abandoned_calls:
                return
            try:
                self.on_event({
                    "type": event_type,
                    "timestamp": time.time(),
                    "data": data or {}
                })
            except Exception as e:
                logger.error(f"Event callback error: {e}")

    # Tools whose successful execution may have produced a user-facing file.
    _ARTIFACT_TOOLS = ("write", "edit", "bash")

    @staticmethod
    def _artifact_paths(tool_call: dict, result: dict) -> list:
        data = result.get("result")
        if tool_call.get("name") == "bash":
            files = data.get("files_written") if isinstance(data, dict) else None
            return [p for p in files or [] if isinstance(p, str) and p]
        path = data.get("path") if isinstance(data, dict) else None
        if not path:
            path = (tool_call.get("arguments") or {}).get("path")
        return [path] if path else []

    def _artifact_root(self):
        """The session's working dir: the project dir in project mode, else
        None so the default state_root applies."""
        try:
            eff = getattr(self.agent, "effective_cwd", None)
            return eff() if callable(eff) else None
        except Exception:
            return None

    def _sent_file_event(self, data: dict) -> dict:
        """file_to_send event data, plus what clients need to show the file as
        a card: its kind, size and path relative to the working dir."""
        from agent.protocol.artifact import build_sent_artifact

        try:
            info = build_sent_artifact(str(data.get("path") or ""), self._artifact_root())
        except Exception:
            info = None
        if not info:
            return data
        return dict(data, rel_path=info["rel_path"], kind=info["kind"],
                    previewable=info["previewable"], size=info["size"])

    def _maybe_emit_artifact(self, tool_call: dict, result: dict) -> None:
        """Report files a tool wrote or changed so clients can preview them."""
        if not self.on_event:
            return
        if tool_call.get("name") not in self._ARTIFACT_TOOLS:
            return
        if result.get("status") != "success":
            return
        paths = self._artifact_paths(tool_call, result)
        if not paths:
            return

        from agent.protocol.artifact import safe_build_artifact

        art_root = self._artifact_root()
        for path in paths:
            artifact = safe_build_artifact(path, art_root)
            if not artifact or artifact["path"] in self._emitted_artifacts:
                continue
            self._emitted_artifacts.add(artifact["path"])
            logger.info(f"🗂  Artifact: {artifact['rel_path']} ({artifact['kind']})")
            self._emit_event("artifact", artifact)

    def _is_thinking_enabled(self) -> bool:
        """Whether deep-thinking mode is on at the model layer.

        Mirrors the global toggle used by ``bridge.agent_bridge`` when deciding
        whether to send ``thinking={"type": "enabled"}`` to the model. Used for
        logging and reasoning-update event emission across all channels.
        """
        from config import conf
        return bool(conf().get("enable_thinking", False))

    def _catalog_max_output_tokens(self):
        """max_tokens for the request, from the model's catalog entry.

        Returns None when the model has no catalogued max_output_tokens, in
        which case the provider default is used (some gateways reject an
        explicit max_tokens, so it is only sent when configured)."""
        if self.model is not None and hasattr(self.model, "catalog_model_meta"):
            try:
                value = (self.model.catalog_model_meta() or {}).get("max_output_tokens")
                return int(value) if value else None
            except Exception:
                return None
        return None

    def _should_render_thinking_inline(self) -> bool:
        """Whether ``<think>...</think>`` blocks embedded directly in ``content``
        (MiniMax, some third-party proxies) should be surfaced to the channel.

        Only the Web console can render them in a collapsible panel. IM channels
        (WeChat/WeCom/DingTalk/Feishu) must strip them, otherwise users see raw
        XML tags in their chat.
        """
        from config import conf
        channel_type = getattr(self.model, 'channel_type', '') or ''
        return conf().get("enable_thinking", False) and channel_type == 'web'

    def _filter_think_tags(self, text: str) -> str:
        """
        Handle <think>...</think> blocks in content returned by some LLM providers
        (e.g., MiniMax).

        - When inline thinking rendering is allowed (Web + thinking enabled):
          remove only the tags, keep the content inside.
        - Otherwise (IM channels, or thinking disabled globally): remove paired
          blocks entirely. A tag without a partner is literal text, so it is kept
          in full-width form (``＜think＞``) instead of swallowing the reply.
        """
        if not text:
            return text
        import re
        if self._should_render_thinking_inline():
            text = re.sub(r'<think>', '', text)
            text = re.sub(r'</think>', '', text)
        else:
            text = re.sub(r'<think>[\s\S]*?</think>', '', text)
            text = text.replace('</think>', '＜/think＞')
            if '<think>' in text:
                logger.warning("[Agent] unclosed literal <think> tag in final text; kept as full-width")
                text = text.replace('<think>', '＜think＞')
        return text

    # Streaming needs state: a per-delta regex leaks tags split across chunks,
    # and channels that use the accumulated deltas as the final text (wecom_bot,
    # terminal) never get a final-text pass to clean them up.
    _THINK_OPEN = "<think>"
    _THINK_CLOSE = "</think>"

    @staticmethod
    def _partial_tag_suffix_len(text: str, tag: str) -> int:
        """Length of the suffix of ``text`` that is a proper prefix of ``tag``."""
        for k in range(min(len(text), len(tag) - 1), 0, -1):
            if text.endswith(tag[:k]):
                return k
        return 0

    def _reset_think_stream(self) -> None:
        """Reset before each LLM stream; one turn may run several."""
        self._think_stream_state = "normal"
        self._think_stream_tail = ""
        self._think_buf = ""  # reasoning so far, handed back if never closed
        # Inline mode keeps the reasoning text, so it never swallows a block.
        self._think_inline = self._should_render_thinking_inline()

    def _filter_think_stream(self, delta: str) -> str:
        """Return the part of this delta that is safe to emit.

        A trailing fragment that could start a tag (``<``, ``</th``...) is held
        back until the next delta, so a split tag never reaches the user in half.
        """
        buf = getattr(self, "_think_stream_tail", "") + (delta or "")
        state = getattr(self, "_think_stream_state", "normal")
        swallow = not getattr(self, "_think_inline", False)
        out = []
        i, n = 0, len(buf)
        while i < n:
            if state == "in_think":
                j = buf.find(self._THINK_CLOSE, i)
                if j == -1:
                    hold = self._partial_tag_suffix_len(buf[i:], self._THINK_CLOSE)
                    seg_end = n - hold
                    if seg_end > i:
                        self._think_buf += buf[i:seg_end]
                    self._think_stream_tail = buf[seg_end:]
                    self._think_stream_state = "in_think"
                    return "".join(out)
                self._think_buf = ""
                i = j + len(self._THINK_CLOSE)
                state = "normal"
                continue
            j_open = buf.find(self._THINK_OPEN, i)
            j_close = buf.find(self._THINK_CLOSE, i)
            hits = [x for x in (j_open, j_close) if x != -1]
            if not hits:
                hold = max(
                    self._partial_tag_suffix_len(buf[i:], self._THINK_OPEN),
                    self._partial_tag_suffix_len(buf[i:], self._THINK_CLOSE),
                )
                seg_end = n - hold
                if seg_end > i:
                    out.append(buf[i:seg_end])
                self._think_stream_tail = buf[seg_end:]
                self._think_stream_state = "normal"
                return "".join(out)
            j = min(hits)
            if j > i:
                out.append(buf[i:j])
            if j == j_open:
                i = j + len(self._THINK_OPEN)
                state = "in_think" if swallow else "normal"
            else:
                # An orphan closing tag is literal text, as in the final-text pass.
                if swallow:
                    out.append('＜/think＞')
                i = j + len(self._THINK_CLOSE)
        self._think_stream_tail = ""
        self._think_stream_state = state
        return "".join(out)

    def _flush_think_stream(self) -> str:
        """End of stream: emit whatever is still buffered.

        A block still open here was never closed, so it was a literal tag and its
        text is handed back rather than lost.
        """
        state = getattr(self, "_think_stream_state", "normal")
        think_buf = getattr(self, "_think_buf", "")
        tail = getattr(self, "_think_stream_tail", "")
        self._reset_think_stream()
        if state == "in_think":
            return self._filter_think_tags(self._THINK_OPEN + think_buf + tail)
        if not tail:
            return ""
        return self._filter_think_tags(tail)

    @staticmethod
    def _split_content_blocks(content) -> Tuple[str, str]:
        """Split a content-blocks list into (visible_text, reasoning_text).

        Some providers (Anthropic-shaped adapters, MiMo sync wrappers) stream
        ``content`` as a list of blocks instead of a string. Thinking/reasoning
        blocks must never be treated as the visible reply — that is what leaked
        CoT into IM channels as an "Agent Reply". A plain string passes through
        unchanged as visible text.
        """
        if isinstance(content, str):
            return content, ""
        if not isinstance(content, list):
            return "", ""
        text_parts = []
        reasoning_parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype in ("thinking", "reasoning"):
                thinking_text = (
                    block.get("thinking")
                    or block.get("reasoning")
                    or block.get("text")
                    or ""
                )
                if thinking_text:
                    reasoning_parts.append(thinking_text)
                continue
            if btype in ("text", "text_delta", None):
                text_parts.append(block.get("text") or "")
        return "".join(text_parts), "".join(reasoning_parts)

    def _hash_args(self, args: dict) -> str:
        """Generate a simple hash for tool arguments"""
        import hashlib
        # Sort keys for consistent hashing
        args_str = json.dumps(args, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(args_str.encode()).hexdigest()[:8]
    
    def _check_consecutive_failures(self, tool_name: str, args: dict) -> Tuple[bool, str, bool]:
        """
        Check if tool has failed too many times consecutively or called repeatedly with same args
        
        Returns:
            (should_stop, reason, is_critical, repetition_block)
            - should_stop: Whether to stop tool execution
            - reason: Reason for stopping
            - is_critical: Whether to abort entire conversation (True for 8+ failures)
            - repetition_block: True when the block fired on the identical-call
              repetition rule — the tool itself was working (results already
              returned), so the caller must not record the blocked attempt as
              a tool failure. Failure-based blocks keep recording.
        """
        args_hash = self._hash_args(args)
        
        # Count consecutive calls (both success and failure) for same tool + args
        # This catches infinite loops where tool succeeds but LLM keeps calling it
        same_args_calls = 0
        latest = None
        for name, ahash, success, rhash in reversed(self.tool_failure_history):
            if name != tool_name or ahash != args_hash:
                break  # Different tool or args, stop counting
            # Reading a screen or page again is progress while what it returns changes.
            if same_args_calls and rhash != latest:
                break
            latest = rhash
            same_args_calls += 1
        
        # Stop at 5 consecutive calls with same args (whether success or failure)
        if same_args_calls >= 5:
            return True, f"工具 '{tool_name}' 使用相同参数已被调用 {same_args_calls} 次，停止执行以防止无限循环。如果需要查看配置，结果已在之前的调用中返回。", False, True
        
        # Count consecutive failures for same tool + args
        same_args_failures = 0
        for name, ahash, success, _ in reversed(self.tool_failure_history):
            if name == tool_name and ahash == args_hash:
                if not success:
                    same_args_failures += 1
                else:
                    break  # Stop at first success
            else:
                break  # Different tool or args, stop counting
        
        if same_args_failures >= 3:
            return True, f"工具 '{tool_name}' 使用相同参数连续失败 {same_args_failures} 次，停止执行以防止无限循环", False, False
        
        # Count consecutive failures for same tool (any args)
        same_tool_failures = 0
        for name, ahash, success, _ in reversed(self.tool_failure_history):
            if name == tool_name:
                if not success:
                    same_tool_failures += 1
                else:
                    break  # Stop at first success
            else:
                break  # Different tool, stop counting
        
        # Hard stop at 8 failures - abort with critical message
        if same_tool_failures >= 8:
            return True, _t(
                "抱歉，我没能完成这个任务。可能是我理解有误或者当前方法不太合适。\n\n建议你：\n• 换个方式描述需求试试\n• 把任务拆分成更小的步骤\n• 或者换个思路来解决",
                "Sorry, I couldn't complete this task. I may have misunderstood, or my current approach isn't quite right.\n\nYou could try:\n• Rephrasing your request\n• Breaking the task into smaller steps\n• Taking a different approach",
            ), True, False
        
        # Warning at 6 failures
        if same_tool_failures >= 6:
            return True, f"工具 '{tool_name}' 连续失败 {same_tool_failures} 次（使用不同参数），停止执行以防止无限循环", False, False
        
        return False, "", False, False
    
    def _record_tool_result(self, tool_name: str, args: dict, success: bool, result: Any = None):
        """Record tool execution result for failure tracking"""
        args_hash = self._hash_args(args)
        result_str = json.dumps(result, sort_keys=True, ensure_ascii=False, default=str)
        result_hash = hashlib.md5(result_str.encode()).hexdigest()[:8]
        self.tool_failure_history.append((tool_name, args_hash, success, result_hash))
        # Keep only last 50 records to avoid memory bloat
        if len(self.tool_failure_history) > 50:
            self.tool_failure_history = self.tool_failure_history[-50:]

    def _identical_calls(self, tool_name: str, args_hash: str, successes_only: bool = False) -> int:
        """Recent calls with these args that returned what the latest such call did.

        The same args alone are no loop: a screen or page read again answers
        differently once it has changed.
        """
        count, latest = 0, None
        for name, ahash, success, rhash in reversed(self.tool_failure_history[-10:]):
            if name != tool_name or ahash != args_hash or (successes_only and not success):
                continue
            if not count:
                latest = rhash
            if rhash == latest:
                count += 1
        return count

    def _inject_loop_hint(self) -> None:
        """Tell the model to answer with what it already has, for one call.

        The hint is appended to the message list so the very next model call
        sees it, then removed by :meth:`_drop_pending_loop_hint`. A message
        the user never wrote must not outlive that call: stored as a user
        turn it would show up in the chat history and be summarised into the
        daily memory as if it were the user's request.
        """
        hint = {
            "role": "user",
            "content": [{
                "type": "text",
                "text": _t(
                    "工具已成功执行并返回结果。请基于这些信息向用户做出回复，不要重复调用相同的工具。",
                    "The tool already ran successfully and returned its result. Reply to the "
                    "user from that result; do not call the same tool with the same arguments again.",
                ),
            }],
        }
        self.messages.append(hint)
        self._pending_loop_hint = hint

    def _drop_pending_loop_hint(self) -> None:
        """Remove the loop hint the previous model call consumed, if any.

        Removed by identity rather than index: steering, retries and context
        compaction can insert or rebuild messages between injection and
        removal. A hint compaction already discarded is simply forgotten.
        """
        hint, self._pending_loop_hint = self._pending_loop_hint, None
        if hint is None:
            return
        self.messages[:] = [msg for msg in self.messages if msg is not hint]

    def _drop_superseded_reply(self, reply) -> None:
        """Remove an empty reply that another assistant message now directly follows.

        Claude merges adjacent assistant messages, and rejects the merge once
        it becomes the latest one when the empty reply held signed thinking:
        that thinking no longer matches the response it came from. The empty
        reply showed the user nothing, so nothing is lost.
        """
        if reply is None:
            return
        for idx, msg in enumerate(self.messages):
            if msg is reply:
                following = self.messages[idx + 1] if idx + 1 < len(self.messages) else None
                if isinstance(following, dict) and following.get("role") == "assistant":
                    del self.messages[idx]
                return

    def run_stream(self, user_message: str, tool_results: Optional[List[Dict]] = None) -> str:
        """
        Execute streaming reasoning loop
        
        Args:
            user_message: User message
            tool_results: tool_result blocks answering the calls the history ends
                with. The run carries on from them instead of a user message.
            
        Returns:
            Final response text
        """
        with self._summary_lock:
            self._running = True

        # Add user message (Claude format - use content blocks for consistency)
        self.run_user_message = {
            "role": "user",
            "content": list(tool_results) if tool_results else [
                {
                    "type": "text",
                    "text": user_message
                }
            ]
        }
        self.messages.append(self.run_user_message)
        self._run_images = None
        self._run_images_disabled = False
        self._run_images_seen = set()
        self._run_query_amended = False
        self._tool_images = []
        self._tool_image_blocks = {}
        self._tool_image_paths = set()
        self._run_media = RunMedia(self)
        try:
            from agent.security import outbound
            self._outbound_grants = outbound.take_refused(self.agent)
        except Exception as e:
            logger.warning(f"[Outbound] Could not read held calls: {e}")

        # Reset the run-scoped MCP tool-retrieval accumulator. On-demand tool
        # retrieval only grows this set within a run, so a tool that already
        # produced a tool_use never disappears from the schema mid-run (which
        # would make Claude/MiniMax raise a message-format error).
        self._retrieved_mcp_names = set()

        # Trim context ONCE before the agent loop starts, not during tool steps.
        # This ensures tool_use/tool_result chains created during the current run
        # are never stripped mid-execution (which would cause LLM loops).
        self._trim_messages()

        # Validate after trimming: trimming may leave orphaned tool_use at the
        # boundary (e.g. the last kept turn ends with an assistant tool_use whose
        # tool_result was in a discarded turn).
        self._validate_and_fix_messages()

        self._emit_event("agent_start")

        final_response = ""
        turn = 0
        self.run_usage = None

        # Respect a run id an outer scope already set (a subagent spawn or a
        # delegated task passes one down); only mint a fresh one when this turn
        # is the top of its own run. Writing through set_agent_run_id keeps the
        # outbound header-tagging path and RuntimeIdentity on the same id.
        import uuid as _uuid
        from common.utils import set_agent_run_id, clear_agent_run_id, current_agent_run_id
        # An id already in scope came from the bridge (which opens a run for
        # every turn), a sub agent spawn or a delegation; this run adopts it.
        _nested_run = bool(current_agent_run_id())
        _run_token = None
        if not _nested_run:
            _run_token = set_agent_run_id(_uuid.uuid4().hex)

        # Reset any fallback routing left over from a *previous* run: a new user
        # message always starts fresh on the primary model. Within this run the
        # fallback is deliberately sticky — once the primary has failed a turn
        # for good we stay on the backup for the remaining steps instead of
        # re-hitting a provider we already know is down every step (a sustained
        # outage — dead key, IP block, regional downtime — would otherwise burn
        # one wasted primary call per step). The primary gets a fresh chance on
        # the next user message.
        #
        # A run is nested for fallback purposes only when an outer run in this
        # context is still driving the *same* model object — a sub agent built
        # with model=parent.model. That run keeps the parent's fallback engaged:
        # it is running inside the same outage and should inherit the backup
        # rather than start over on the provider that just failed.
        _active_models = _ACTIVE_RUN_MODELS.get()
        _model_key = id(self.model)
        _shares_outer_model = _model_key in _active_models
        _active_token = _ACTIVE_RUN_MODELS.set(_active_models | {_model_key})
        self._reset_model_fallback(nested_run=_shares_outer_model)

        # Log user message with model info, after the reset so it names the
        # model this run starts on. Truncate very long messages (e.g. injected
        # transcripts / large prompts) so logs stay readable.
        thinking_enabled = self._is_thinking_enabled()
        thinking_label = " | 💭 thinking" if thinking_enabled else ""
        # When deep thinking is on, also surface the resolved reasoning effort
        # (per-model aware) so the operator can confirm the effective intensity.
        effort_label = ""
        if thinking_enabled:
            try:
                effort = self.model._normalized_reasoning_effort()
                if effort:
                    effort_label = f" | effort={effort}"
            except Exception:
                effort_label = ""
        _log_msg = user_message if len(user_message) <= 500 else (
            user_message[:500] + f" …(+{len(user_message) - 500} chars)"
        )
        logger.info(f"🤖 {self.model.model}{thinking_label}{effort_label} | 👤 {_log_msg}")

        cancelled = False
        # An answer on the last allowed turn also leaves turn == max_turns.
        finished_with_answer = False
        self.output_truncated = False
        try:
            while turn < self.max_turns:
                # Check at the very top of every turn so a cancel arriving
                # between turns short-circuits cleanly.
                self._check_cancelled()

                steering_updates = self._drain_steering()
                if steering_updates:
                    self._append_steering(steering_updates)

                turn += 1
                logger.info(f"[Agent] Turn {turn}")
                self._emit_event("turn_start", {"turn": turn})

                # Call LLM (enable retry_on_empty for better reliability). Any
                # loop hint injected by the previous tool turn was meant for
                # this call only, so drop it as the call returns - success or
                # error alike.
                try:
                    assistant_msg, tool_calls, stop_reason = self._call_llm_stream(retry_on_empty=True)
                finally:
                    self._drop_pending_loop_hint()
                final_response = assistant_msg

                # A steer that arrived while the model was streaming takes
                # precedence over its proposed continuation. Tool calls have
                # already been written to history, so close every one with a
                # synthetic result before asking the model to reconsider.
                steering_updates = self._drain_steering()
                if steering_updates:
                    self._append_steering(
                        steering_updates,
                        pending_tool_calls=tool_calls,
                    )
                    self._emit_event("turn_end", {
                        "turn": turn,
                        "has_tool_calls": bool(tool_calls),
                        "tool_count": len(tool_calls),
                        "stop_reason": stop_reason,
                        "steered": True,
                    })
                    continue

                # No tool calls, end loop
                if not tool_calls:
                    # 检查是否返回了空响应
                    if not assistant_msg:
                        logger.warning("[Agent] LLM returned empty response after retry (no content and no tool calls)")
                        logger.info("[Agent] This usually happens when LLM thinks the task is complete after tool execution")
                        
                        # 如果之前有工具调用，强制要求 LLM 生成文本回复
                        if turn > 1:
                            logger.info("[Agent] Requesting explicit response from LLM...")
                            
                            # 添加一条消息，明确要求回复用户
                            prompt_msg = {
                                "role": "user",
                                "content": [{
                                    "type": "text",
                                    "text": self._explicit_response_prompt()
                                }]
                            }
                            silent_reply = self.messages[-1] if self.messages and _is_silent_reply(self.messages[-1]) else None
                            self.messages.append(prompt_msg)

                            # The prompt must never reach persisted history, even
                            # when the call raises. Removed by identity: retries and
                            # compaction can rebuild messages around it.
                            try:
                                assistant_msg, tool_calls, stop_reason = self._call_llm_stream(retry_on_empty=False)
                            finally:
                                self.messages[:] = [m for m in self.messages if m is not prompt_msg]
                                logger.debug("[Agent] Removed injected explicit-response prompt from message history")
                                self._drop_superseded_reply(silent_reply)
                            final_response = assistant_msg
                            
                            # If LLM responded with tool_calls instead of text, fall through
                            # to the tool execution path below (don't break the loop).
                            if tool_calls:
                                logger.info(
                                    "[Agent] LLM returned tool_calls in explicit-response retry, "
                                    "continuing to execute tools instead of breaking"
                                )
                            elif not assistant_msg:
                                # Still empty (no text and no tool_calls): use fallback
                                logger.warning("[Agent] Still empty after explicit request")
                                final_response = self._empty_response_fallback()
                        else:
                            # First-turn empty reply, fall back directly
                            final_response = self._empty_response_fallback()
                    else:
                        logger.info(f"💭 {assistant_msg[:150]}{'...' if len(assistant_msg) > 150 else ''}")
                    
                    # If the explicit-response retry produced tool_calls, skip the break
                    # and continue down to the tool execution branch in this same iteration.
                    if not tool_calls:
                        steering_updates = self._drain_steering()
                        if steering_updates:
                            self._append_steering(steering_updates)
                            self._emit_event("turn_end", {
                                "turn": turn,
                                "has_tool_calls": False,
                                "stop_reason": stop_reason,
                                "steered": True,
                            })
                            continue
                        if not self._close_or_apply_final_steering():
                            self._emit_event("turn_end", {
                                "turn": turn,
                                "has_tool_calls": False,
                                "stop_reason": stop_reason,
                                "steered": True,
                            })
                            continue
                        logger.debug(f"✅ Done (no tool calls, stop_reason={stop_reason or 'none'})")
                        self.output_truncated = stop_reason in ("length", "max_tokens") and bool(
                            assistant_msg and assistant_msg.strip()
                        )
                        self._emit_event("turn_end", {
                            "turn": turn,
                            "has_tool_calls": False,
                            "stop_reason": stop_reason
                        })
                        finished_with_answer = True
                        break

                logger.info(f"🔧 {format_tool_calls_for_log(tool_calls, self.tools)}")

                if can_hand_over(tool_calls, self.tools):
                    self._drain_and_close_steering()
                    self._emit_event("caller_tool_calls", {"tool_calls": tool_calls})
                    self._emit_event("turn_end", {
                        "turn": turn,
                        "has_tool_calls": True,
                        "tool_count": len(tool_calls),
                        "stop_reason": stop_reason
                    })
                    finished_with_answer = True
                    break

                # Execute tools
                tool_results = []
                tool_result_blocks = []
                loop_suspected = False

                try:
                    already_run = self._run_parallel_calls(tool_calls)
                    # A steer or cancel only stops calls that have not run yet.
                    # Calls that already ran in parallel have done their work,
                    # so they keep their real result even after the stop.
                    halted_by = None
                    steering_updates = []
                    for call_index, tool_call in enumerate(tool_calls):
                        if tool_call["id"] not in already_run:
                            if halted_by is None:
                                try:
                                    self._check_cancelled()
                                except AgentCancelledError:
                                    halted_by = "cancel"
                                else:
                                    steering_updates = self._drain_steering()
                                    if steering_updates:
                                        halted_by = "steer"
                            if halted_by is not None:
                                tool_result_blocks.append(
                                    self._unrun_tool_result(tool_call, halted_by))
                                continue
                            # Ordinary calls are ordering barriers. Only start
                            # the next parallel batch after preceding calls and
                            # the cancel/steer checkpoint have completed.
                            if call_index:
                                already_run.update(self._run_parallel_calls(tool_calls[call_index:]))
                        if tool_call["id"] in already_run:
                            result = already_run[tool_call["id"]]
                        elif self._abandon_on_cancel(tool_call):
                            result = self._run_abandonable(tool_call)
                        else:
                            result = self._execute_tool(tool_call)
                        tool_results.append(result)
                        
                        # Debug: Check if tool is being called repeatedly with same args
                        if turn > 2:
                            # Check last N tool calls for repeats
                            repeat_count = self._identical_calls(
                                tool_call["name"], self._hash_args(tool_call["arguments"])
                            )
                            if repeat_count >= 3:
                                logger.warning(
                                    f"⚠️  Tool '{tool_call['name']}' has been called {repeat_count} times "
                                    f"with same arguments. This may indicate a loop."
                                )
                        
                        # Check if this is a file to send
                        if result.get("status") == "success" and isinstance(result.get("result"), dict):
                            result_data = result.get("result")
                            if result_data.get("type") == "file_to_send":
                                self.files_to_send.append(result_data)
                                logger.info(f"📎 File queued for sending: {result_data.get('file_name', result_data.get('path'))}")
                                self._emit_event("file_to_send", self._sent_file_event(result_data))

                        # Surface user-facing files written by the agent
                        self._maybe_emit_artifact(tool_call, result)
                        
                        # Check for critical error - abort entire conversation
                        if result.get("status") == "critical_error":
                            logger.error("💥 Fatal error detected, aborting conversation")
                            final_response = result.get('result') or _t("任务执行失败", "Task execution failed")
                            tool_result_blocks.append({
                                "type": "tool_result",
                                "tool_use_id": tool_call["id"],
                                "content": redact_secrets(f"Error: {final_response}"),
                                "is_error": True,
                            })
                            return final_response
                        
                        # Log tool result in compact format
                        status_emoji = "✅" if result.get("status") == "success" else "❌"
                        result_data = result.get('result', '')
                        # Format result string with proper Chinese character support
                        if isinstance(result_data, (dict, list)):
                            result_str = json.dumps(result_data, ensure_ascii=False)
                        else:
                            result_str = str(result_data)
                        result_str = redact_secrets(result_str[:1000])
                        logger.info(f"  {status_emoji} {tool_call['name']} ({result.get('execution_time', 0):.2f}s): {result_str[:200]}{'...' if len(result_str) > 200 else ''}")

                        # Build tool result block (Claude format)
                        # Format content in a way that's easy for LLM to understand
                        is_error = result.get("status") == "error"

                        if is_error:
                            # For errors, provide clear error message
                            result_content = f"Error: {result.get('result', 'Unknown error')}"
                        elif isinstance(result.get('result'), dict):
                            # For dict results, use JSON format
                            result_content = json.dumps(result.get('result'), ensure_ascii=False)
                        elif isinstance(result.get('result'), str):
                            # For string results, use directly
                            result_content = result.get('result')
                        else:
                            # Fallback to full JSON
                            result_content = json.dumps(result, ensure_ascii=False)

                        result_content = redact_secrets(result_content)

                        # Truncate excessively large tool results for the current turn
                        # Historical turns will be further truncated in _trim_messages()
                        MAX_CURRENT_TURN_RESULT_CHARS = 50000
                        if len(result_content) > MAX_CURRENT_TURN_RESULT_CHARS:
                            truncated_len = len(result_content)
                            result_content = result_content[:MAX_CURRENT_TURN_RESULT_CHARS] + \
                                f"\n\n[Output truncated: {truncated_len} chars total, showing first {MAX_CURRENT_TURN_RESULT_CHARS} chars]"
                            logger.info(f"📎 Truncated tool result for '{tool_call['name']}': {truncated_len} -> {MAX_CURRENT_TURN_RESULT_CHARS} chars")

                        result_content = self._mark_external_content(tool_call["name"], result_content)

                        tool_result_block = {
                            "type": "tool_result",
                            "tool_use_id": tool_call["id"],
                            "content": result_content
                        }
                        
                        # Add is_error field for Claude API (helps model understand failures)
                        if is_error:
                            tool_result_block["is_error"] = True
                        
                        tool_result_blocks.append(tool_result_block)

                    if halted_by == "steer":
                        self._append_steering(steering_updates, content_blocks=tool_result_blocks)
                    elif halted_by == "cancel":
                        raise AgentCancelledError("agent cancelled by user")
                
                finally:
                    # CRITICAL: Always pair every tool_use in this turn with a
                    # tool_result to maintain message history integrity, even
                    # when execution aborts partway through a multi-tool turn.
                    answered_ids = {
                        block.get("tool_use_id")
                        for block in tool_result_blocks
                        if isinstance(block, dict) and block.get("type") == "tool_result"
                    }
                    missing_calls = [tc for tc in tool_calls if tc["id"] not in answered_ids]
                    if missing_calls:
                        logger.warning(
                            "⚠️ Tool execution interrupted, adding error results for %d unanswered tool call(s) to maintain message history",
                            len(missing_calls),
                        )
                        seen_missing = set()
                        for tc in missing_calls:
                            tc_id = tc["id"]
                            if tc_id in seen_missing:
                                continue
                            seen_missing.add(tc_id)
                            tool_result_blocks.append({
                                "type": "tool_result",
                                "tool_use_id": tc_id,
                                "content": "Error: Tool execution was interrupted",
                                "is_error": True,
                            })
                    if tool_result_blocks:
                        # Add tool results to message history as user message (Claude format)
                        self.messages.append({
                            "role": "user",
                            "content": tool_result_blocks
                        })
                        
                        # Detect potential infinite loop: same tool called multiple times with success
                        # If detected, add a hint to LLM to stop calling tools and provide response
                        if not missing_calls and turn >= 3 and len(tool_calls) > 0:
                            tool_name = tool_calls[0]["name"]
                            args_hash = self._hash_args(tool_calls[0]["arguments"])
                            
                            # Count recent successful calls with same tool+args
                            recent_success_count = self._identical_calls(tool_name, args_hash, successes_only=True)
                            
                            # If tool was called successfully 3+ times with same args, add hint to stop loop
                            if recent_success_count >= 3:
                                logger.warning(
                                    f"⚠️  Detected potential loop: '{tool_name}' called {recent_success_count} times "
                                    f"with same args. Adding hint to LLM to provide final response."
                                )
                                loop_suspected = True

                self._emit_event("turn_end", {
                    "turn": turn,
                    "has_tool_calls": True,
                    "tool_count": len(tool_calls),
                    "stop_reason": stop_reason
                })
                if loop_suspected:
                    # Only after turn_end: the step stored there must not include
                    # the hint, which the next model call reads and then drops.
                    self._inject_loop_hint()

            if turn >= self.max_turns and not finished_with_answer:
                self._check_cancelled()
                logger.warning(f"⚠️  Reached max decision step limit: {self.max_turns}")
                self._drain_and_close_steering()
                
                # Force model to summarize without tool calls
                logger.info("[Agent] Requesting summary from LLM after reaching max steps...")
                
                # Add a temporary prompt to force summary. Keep a direct
                # reference so finally removes it by identity even if
                # _call_llm_stream compacts or rewrites self.messages.
                summary_prompt_msg = {
                    "role": "user",
                    "content": [{
                        "type": "text",
                        "text": f"你已经执行了{turn}个决策步骤，达到了单次运行的最大步数限制。请总结一下你目前的执行过程和结果，告诉用户当前的进展情况。不要再调用工具，直接用文字回复。"
                    }]
                }
                self.messages.append(summary_prompt_msg)
                
                # Call LLM one more time to get summary (without retry to avoid loops)
                try:
                    summary_response, summary_tools, summary_stop_reason = self._call_llm_stream(
                        retry_on_empty=False
                    )
                    if summary_response:
                        final_response = summary_response
                        self.output_truncated = (
                            not summary_tools and bool(summary_response.strip())
                            and summary_stop_reason in ("length", "max_tokens")
                        )
                        logger.info(f"💭 Summary: {summary_response[:150]}{'...' if len(summary_response) > 150 else ''}")
                    else:
                        # Fallback if model still doesn't respond
                        final_response = _t(
                            f"我已经执行了{turn}个决策步骤，达到了单次运行的步数上限。任务可能还未完全完成，建议你将任务拆分成更小的步骤，或者换一种方式描述需求。",
                            f"I've taken {turn} decision steps and reached the per-run limit. The task may not be fully complete — try breaking it into smaller steps, or describe your request differently.",
                        )
                except AgentCancelledError:
                    raise
                except Exception as e:
                    logger.warning(f"Failed to get summary from LLM: {e}")
                    final_response = _t(
                        f"我已经执行了{turn}个决策步骤，达到了单次运行的步数上限。任务可能还未完全完成，建议你将任务拆分成更小的步骤，或者换一种方式描述需求。",
                        f"I've taken {turn} decision steps and reached the per-run limit. The task may not be fully complete — try breaking it into smaller steps, or describe your request differently.",
                    )
                finally:
                    # Remove the injected user prompt from history to avoid polluting
                    # persisted conversation records. The assistant summary (if any)
                    # was already appended by _call_llm_stream and is kept.
                    self.messages[:] = [m for m in self.messages if m is not summary_prompt_msg]
                    logger.debug("[Agent] Removed injected max-steps prompt from message history")
                    # A hint injected by the last tool turn was consumed by this
                    # summary call; drop it before the run winds down.
                    self._drop_pending_loop_hint()

                # Tells whoever started the run that it stopped short, not finished.
                # Recorded after the summary path finishes so a cancelled run is not
                # misclassified as step-limited.
                run_context = getattr(self.agent, "_current_context", None)
                if run_context is not None:
                    try:
                        run_context["step_limit_reached"] = self.max_turns
                    except Exception:
                        pass

            if self.show_output_limit_notice and self.output_truncated:
                notice = output_limit_notice()
                final_response = final_response.rstrip() + notice
                self._emit_event("message_update", {"delta": notice})

        except AgentCancelledError:
            # User-initiated stop: wind down message history cleanly so the
            # next turn is unaffected; channels emit a "cancelled" UI event.
            cancelled = True
            logger.info(f"[Agent] 🛑 Cancelled by user (turn {turn})")
            self._handle_cancelled(final_response)
            if not final_response or not final_response.strip():
                final_response = "_(Cancelled)_"

        except Exception as e:
            logger.error(f"❌ Agent execution error: {e}")
            self._emit_event("error", {"error": str(e), "detail": getattr(e, "detail", "")})
            raise

        finally:
            _ACTIVE_RUN_MODELS.reset(_active_token)
            if _run_token is not None:
                clear_agent_run_id(_run_token)
            if self.steer_inbox is not None:
                self.steer_inbox.close()
            # Safety net for exits that never reached the next model call:
            # cancel, an exception, or a run that ended on a tool turn. The
            # hint is not part of the conversation, so no exit may keep it.
            self._drop_pending_loop_hint()
            self._unsign_amended_run()
            self._write_late_summaries()
            if self._run_media is not None:
                self._run_media.close()
            final_response = final_response.strip() if final_response else final_response
            if cancelled:
                # Emit before agent_end so channels can mark UI as cancelled
                self._emit_event("agent_cancelled", {"final_response": final_response})
            logger.info(f"[Agent] 🏁 Done ({turn} turns)" + (" [cancelled]" if cancelled else ""))
            self._emit_event("agent_end", {
                "final_response": final_response,
                "cancelled": cancelled,
                "output_truncated": self.output_truncated,
            })
            for tool in (self.tools or {}).values():
                run_end = getattr(tool, "run_end", None)
                if run_end is None:
                    continue
                try:
                    run_end(final_response or "", cancelled)
                except Exception as e:
                    logger.warning(f"[Agent] {getattr(tool, 'name', tool)} run_end failed: {e}")
            from agent import plugin
            plugin.turn_end(agent=self.agent, final_response=final_response, cancelled=cancelled)

        return final_response

    def _select_tools_for_injection(self) -> list:
        """Decide which tools to inject into the current LLM turn.

        A tool behind a setting is left out while that setting is off, and
        picked up again on the turn after it is switched back on.

        Built-in tools are ALWAYS injected in full (skills and core flows hard
        depend on them). MCP tools are also injected in full UNLESS on-demand
        retrieval is enabled AND the MCP tool count exceeds the configured
        threshold. Rank only the MCP tools available to this executor and
        keep earlier selections from the same run while they remain available.

        Degrades safely: disabled feature, no embedding provider, embedding
        failure, no usable candidate vectors, count below threshold, or any
        retrieval error → inject all currently available tools.
        """
        all_tools = [tool for tool in self.tools.values() if is_tool_available(tool)]
        try:
            from config import conf
            if not conf().get("mcp_tool_retrieval_enabled", False):
                return all_tools

            from agent.tools.mcp.mcp_tool import McpTool
            mcp_tools = [t for t in all_tools if isinstance(t, McpTool)]
            builtin_tools = [t for t in all_tools if not isinstance(t, McpTool)]

            threshold = int(conf().get("mcp_tool_retrieval_threshold", 20) or 20)
            if len(mcp_tools) <= threshold:
                return all_tools

            top_k = int(conf().get("mcp_tool_retrieval_top_k", 10) or 10)

            from agent.tools import ToolManager
            from agent.tools.mcp.tool_retrieval import (
                build_retrieval_query,
                select_mcp_tools_with_metadata,
            )

            tm = ToolManager()
            available_mcp_names = {tool.name for tool in mcp_tools}
            tool_vectors = {
                name: vector
                for name, vector in tm.get_mcp_tool_vectors().items()
                if name in available_mcp_names
            }
            previous_mcp_names = getattr(self, "_retrieved_mcp_names", set())
            query = build_retrieval_query(self.messages)
            query_vector = tm.embed_query(query)

            decision = select_mcp_tools_with_metadata(
                query_vector,
                tool_vectors,
                top_k,
                previous_mcp_names & available_mcp_names,
            )
            if decision is None or decision.fallback_reason is not None:
                # No provider / empty index / error → full injection.
                self._emit_tool_retrieval_event(
                    mcp_tools,
                    builtin_tools,
                    top_k,
                    decision=decision,
                    mode="fallback",
                )
                return all_tools

            # Remember selections even if a tool temporarily becomes unavailable.
            self._retrieved_mcp_names = previous_mcp_names | decision.selected

            selected_mcp = [t for t in mcp_tools if t.name in decision.selected]
            self._emit_tool_retrieval_event(
                mcp_tools,
                builtin_tools,
                top_k,
                decision=decision,
                mode="retrieved",
            )
            logger.info(
                f"[ToolRetrieval] Injecting {len(builtin_tools)} built-in + "
                f"{len(selected_mcp)}/{len(mcp_tools)} MCP tool(s) (top_k={top_k})"
            )
            return builtin_tools + selected_mcp
        except Exception as e:
            logger.debug(f"[ToolRetrieval] full injection (retrieval skipped): {e}")
            self._emit_tool_retrieval_event(
                mcp_tools if "mcp_tools" in locals() else [],
                builtin_tools if "builtin_tools" in locals() else [],
                top_k if "top_k" in locals() else 0,
                mode="fallback",
                fallback_reason="retrieval_error",
            )
            return all_tools

    def _emit_tool_retrieval_event(
        self,
        mcp_tools: List[BaseTool],
        builtin_tools: List[BaseTool],
        top_k: int,
        decision=None,
        mode: str = "fallback",
        fallback_reason: Optional[str] = None,
    ) -> None:
        """Expose sanitized MCP retrieval metadata to streaming consumers.

        Fallback (full-injection) is a diagnostic-only condition: it carries no
        user-actionable information, so it is logged for troubleshooting and
        NOT surfaced to clients. Only successful ``retrieved`` decisions, which
        explain why the injected tool set shrank, are emitted to the frontend.
        """
        if mode == "fallback":
            reason = fallback_reason or (
                decision.fallback_reason
                if decision is not None
                else "selection_unavailable"
            )
            logger.info(
                f"[ToolRetrieval] Full injection of {len(mcp_tools)} MCP tool(s) "
                f"(reason={reason})"
            )
            return

        if not callable(getattr(self, "_emit_event", None)):
            return

        try:
            fallback_reason = fallback_reason or (
                decision.fallback_reason
                if decision is not None
                else "selection_unavailable"
            )
            selected = decision.selected if decision is not None else set()
            ranked = decision.ranked if decision is not None else []
            candidate_count = decision.candidate_count if decision is not None else 0
            rank_limit = max(top_k, 0)
            injected_names = (
                sorted(tool.name for tool in mcp_tools)
                if mode == "fallback" else sorted(selected)
            )
            self._emit_event("tool_retrieval", {
                "enabled": True,
                "mode": mode,
                "total_mcp_tools": len(mcp_tools),
                "selected_mcp_tools": (
                    len([tool for tool in mcp_tools if tool.name in selected])
                    if mode == "retrieved" else len(mcp_tools)
                ),
                "builtin_tools": len(builtin_tools),
                "top_k": top_k,
                "candidate_count": candidate_count,
                "selected_tools": injected_names,
                "ranked_tools": [
                    {"name": name, "score": round(float(score), 6)}
                    for name, score in ranked[:rank_limit]
                ],
                "fallback_reason": fallback_reason,
            })
        except Exception as e:
            # Observability must never turn a safe retrieval fallback into an
            # agent failure, even when a custom event consumer is malformed.
            logger.debug(f"[ToolRetrieval] event emission skipped: {e}")

    def _reset_model_fallback(self, nested_run: bool = False) -> None:
        """Drop any fallback routing so the next call uses the primary model.

        ``nested_run`` marks a run whose model object is still driving a live
        outer run — a sub agent is built with the parent's *same* model object.
        Those must leave the parent's routing alone: resetting here would clear
        the fallback the parent is mid-way through relying on and send both of
        them back to the provider that just failed.

        Fallback is opt-in and this is a no-op on models that don't support it,
        so it is safe to call unconditionally at the top of a run.
        """
        if nested_run:
            return

        model = getattr(self, "model", None)
        reset = getattr(model, "reset_fallback", None)
        if not callable(reset):
            return
        try:
            reset()
        except Exception as e:
            logger.debug(f"[Agent] fallback reset skipped: {e}")

    def _switch_to_fallback(self, fallback_reason: str = "") -> bool:
        """Advance this turn to the next link in the configured fallback chain.

        Returns True only when the switch actually happened, so the caller can
        retry the turn on the new model. Every guard lives in
        ``AgentLLMModel.use_fallback``; this wrapper only covers the cases
        where there is no such model to ask (tests pass doubles, and the
        fallback is opt-in so a plain LLMModel simply has no support for it).

        Calling it again after a link has failed advances one more step along
        the chain, which is what turns a single backup into an ordered list of
        them; it returns False once the chain is spent.

        Context-overflow and message-format errors are deliberately NOT
        candidates: they are caused by the conversation, not the provider, and
        the recovery paths above already rewrite the history for them.
        """
        model = getattr(self, "model", None)
        run_context = getattr(getattr(self, "agent", None), "_current_context", None)
        drop_pin = getattr(model, "drop_session_pin", None)
        if run_context is not None and run_context.get("is_task") and callable(drop_pin):
            # A task that picked a model falls back to its Agent's own first.
            try:
                if drop_pin():
                    return True
            except Exception as e:
                logger.warning(f"[Agent] could not leave the task's model: {e}")
        use_fallback = getattr(model, "use_fallback", None)
        if not callable(use_fallback):
            return False
        try:
            return bool(use_fallback())
        except Exception as e:
            logger.warning(f"[Agent] chat fallback unavailable: {e}")
            return False

    def _call_llm_stream(self, retry_on_empty=True, retry_count=0, max_retries=None,
                         _overflow_stage: int = 0,
                         _on_fallback: bool = False,
                         _exhausted: Optional[List[str]] = None) -> Tuple[str, List[Dict], Optional[str]]:
        """
        Call LLM with streaming and automatic retry on errors

        Args:
            retry_on_empty: Whether to retry once if empty response is received
            retry_count: Current retry attempt (internal use)
            max_retries: Maximum number of retries for API errors. None reads
                ``chat_max_retries`` from config.
            _overflow_stage: Context-overflow recovery escalation level (internal):
                0 = first hit, 1 = after aggressive trim, 2 = after hard compaction.
            _on_fallback: Whether this attempt is already running on a fallback
                link from the chain. A link gets one attempt, not the primary's
                full retry budget: walking a long chain with full backoff each
                would outlast the web channel's SSE idle timeout before the
                last link is even reached.
            _exhausted: Errors already collected from models this turn has
                given up on. Reported together when the whole chain is spent,
                so the failure reads as "every backup is down" rather than
                blaming whichever link happened to be last.

        Returns:
            (response_text, tool_calls, stop_reason), where stop_reason is the
            provider's finish_reason for this generation, or None when it
            reported none. A turn that returns text and no tool calls looks
            finished either way, so stop_reason is the only thing separating a
            model that chose to stop from one cut off at the output token limit
            ("length" / "max_tokens").
        """
        if max_retries is None:
            from config import conf
            max_retries = conf().get("chat_max_retries", 3)
            if type(max_retries) is not int or max_retries < 0:
                logger.warning(f"[Agent] Invalid chat_max_retries {max_retries!r}, using 3")
                max_retries = 3

        # Validate and fix message history (e.g. orphaned tool_result blocks).
        # Context trimming is done once in run_stream() before the loop starts,
        # NOT here — trimming mid-execution would strip the current run's
        # tool_use/tool_result chains and cause LLM loops.
        self._validate_and_fix_messages()

        # Prepare messages
        messages = self._prepare_messages()
        sent_images = getattr(self, "_images_in_request", False)
        sent_run_images = getattr(self, "_run_images_in_request", False)
        image_model = self._model_name()
        run_media = self._run_media
        sent_media = run_media is not None and run_media.in_request
        turns = self._identify_complete_turns()
        logger.info(f"Sending {len(messages)} messages ({len(turns)} turns) to LLM")

        # Pull in any MCP tools that finished loading since this turn started.
        # Cheap dict reconciliation (microseconds) — lets the agent pick up
        # newly available MCP tools mid-conversation without a session restart.
        # A hand edit to mcp.json is applied first, so a server disabled there
        # is gone from this call rather than the next message.
        try:
            from agent.tools import ToolManager
            tm = ToolManager()
        except Exception as e:
            logger.debug(f"[Agent] MCP sync skipped: {e}")
            tm = None
        if tm is not None:
            try:
                tm.refresh_mcp_if_changed()
            except Exception as e:
                logger.debug(f"[Agent] MCP refresh skipped: {e}")
            try:
                tm.sync_mcp_into_agent(self)
            except Exception as e:
                logger.debug(f"[Agent] MCP sync skipped: {e}")
        from agent import plugin
        plugin.sync_tools_into_agent(self)

        # Prepare tool definitions. Kept as None (rather than []) when the agent
        # has no tools at all, which is what LLMRequest expects.
        tools_schema = None
        if self.tools:
            tools_schema = build_tools_schema(self._select_tools_for_injection(), agent=self.agent)

        # Debug: dump the full system prompt and messages sent to the LLM.
        # Gated behind `debug` config to avoid flooding normal logs.
        # try:
        #     from config import conf
        #     if conf().get("debug", False):
        #         logger.debug(
        #             "[Agent][debug] system_prompt sent to LLM "
        #             f"({len(self.system_prompt or '')} chars):\n"
        #             "================ SYSTEM PROMPT BEGIN ================\n"
        #             f"{self.system_prompt}\n"
        #             "================ SYSTEM PROMPT END =================="
        #         )
        #         logger.info(f"[Agent][debug] messages sent to LLM: {messages}")
        # except Exception:
        #     pass

        # Refresh a request-local host notice as well as the tool schema: earlier
        # successful commands in retained history may use the previous shell.
        request_system = self.system_prompt
        bash_tool = (self.tools or {}).get("bash")
        notice_fn = getattr(bash_tool, "runtime_shell_notice", None)
        if callable(notice_fn):
            notice = notice_fn()
            if notice:
                request_system = f"{request_system or ''}\n\n{notice}"

        # Create request
        request = LLMRequest(
            messages=messages,
            temperature=0,
            stream=True,
            tools=tools_schema,
            max_tokens=self._catalog_max_output_tokens(),
            system=request_system  # Pass system prompt separately for Claude API
        )

        self._emit_event("message_start", {"role": "assistant"})

        # Streaming response
        full_content = ""
        self._reset_think_stream()
        full_reasoning = ""
        tool_calls_buffer = {}  # {slot: {index, id, name, arguments}}
        gemini_raw_parts = None  # Preserve Gemini thoughtSignature for round-trip
        claude_blocks = None  # Claude's block layout with signed thinking, for round-trip
        stop_reason = None  # Track why the stream stopped
        stream_usage = None  # Real token usage from the provider, if reported

        try:
            stream = self.model.call_stream(request)

            # Probe steering periodically; cancellation also interrupts the
            # blocking provider read through the bound cancel event.
            _cancel_probe_counter = 0
            _CANCEL_PROBE_EVERY = 8

            for chunk in _iter_with_cancel(
                cancellable_chunks(stream, self.cancel_event), self.cancel_event
            ):
                _cancel_probe_counter += 1
                cancelled = self.cancel_event is not None and self.cancel_event.is_set()
                if chunk is _STREAM_CANCELLED or cancelled or _cancel_probe_counter >= _CANCEL_PROBE_EVERY:
                    _cancel_probe_counter = 0
                    if cancelled:
                        # Persist partial text only; tool_use args may be
                        # truncated mid-stream and would fail validation.
                        logger.info("[Agent] cancel detected mid-stream, aborting LLM call")
                        if full_content:
                            partial_msg = {
                                "role": "assistant",
                                "content": [{"type": "text", "text": full_content}],
                            }
                            self.messages.append(partial_msg)
                        self._emit_event("message_end", {
                            "content": full_content,
                            "tool_calls": [],
                            "cancelled": True,
                        })
                        raise AgentCancelledError("cancelled during LLM streaming")
                    steer_inbox = getattr(self, "steer_inbox", None)
                    if steer_inbox is not None and steer_inbox.has_pending():
                        logger.info("[Agent] steer detected mid-stream, aborting LLM call")
                        if full_content:
                            self.messages.append({
                                "role": "assistant",
                                "content": [{"type": "text", "text": full_content}],
                            })
                            if sent_run_images:
                                self._run_images_seen.add(image_model)
                        self._emit_event("message_end", {
                            "content": full_content,
                            "tool_calls": [],
                            "steered": True,
                        })
                        return full_content, [], "steered"

                # Check for errors
                if isinstance(chunk, dict) and chunk.get("error"):
                    # Extract error message from nested structure
                    error_data = chunk.get("error", {})
                    if isinstance(error_data, dict):
                        error_msg = error_data.get("message", chunk.get("message", "Unknown error"))
                        error_code = error_data.get("code", "")
                        error_type = error_data.get("type", "")
                    else:
                        error_msg = chunk.get("message", str(error_data))
                        error_code = ""
                        error_type = ""
                    
                    status_code = chunk.get("status_code", "N/A")
                    
                    # Log error with all available information
                    logger.error("🔴 Stream API Error:")
                    logger.error(f"   Message: {error_msg}")
                    logger.error(f"   Status Code: {status_code}")
                    logger.error(f"   Error Code: {error_code}")
                    logger.error(f"   Error Type: {error_type}")
                    logger.error(f"   Full chunk: {chunk}")
                    
                    # Check if this is a context overflow error. Use the single
                    # shared classifier (_is_context_overflow) so the markers stay
                    # in one place and never drift. Deliberately NOT a bare
                    # "too large": an oversized upload (413 "file too large" /
                    # "image too large") must NOT be treated as context overflow,
                    # or we would compact/clear a healthy conversation to "recover"
                    # from a problem that has nothing to do with context length.
                    # Don't rely on specific status codes — providers differ.
                    error_msg_lower = error_msg.lower()
                    is_overflow = _is_context_overflow(error_msg_lower)

                    if is_overflow:
                        # Mark as context overflow for special handling
                        raise Exception(f"[CONTEXT_OVERFLOW] {error_msg} (Status: {status_code})")
                    else:
                        # Raise exception with full error message for retry logic
                        provider_message = (error_data.get("message") if isinstance(error_data, dict) else None) or chunk.get("message")
                        raise _ProviderReplyError(
                            f"{error_msg} (Status: {status_code}, Code: {error_code}, Type: {error_type})",
                            provider_message if isinstance(provider_message, str) else "",
                        )

                # Capture the provider-reported token usage when present. With
                # stream_options.include_usage the OpenAI-compatible path emits a
                # final chunk carrying `usage` (often with an empty `choices`),
                # but some providers attach it to a normal chunk — so read it
                # whenever it appears, independent of the choices branch below.
                if isinstance(chunk, dict) and isinstance(chunk.get("usage"), dict):
                    stream_usage = chunk["usage"]

                # Parse chunk
                if isinstance(chunk, dict) and chunk.get("choices"):
                    choice = chunk["choices"][0]
                    delta = choice.get("delta", {})
                    
                    # Capture finish_reason if present
                    finish_reason = choice.get("finish_reason")
                    if finish_reason:
                        stop_reason = finish_reason

                    # Providers name the reasoning field differently.
                    reasoning_delta = (
                        delta.get("reasoning_content")
                        or delta.get("reasoning")
                        or delta.get("thinking")
                        or ""
                    )
                    if isinstance(reasoning_delta, list):
                        _, reasoning_delta = self._split_content_blocks(reasoning_delta)
                    if not isinstance(reasoning_delta, str):
                        reasoning_delta = ""
                    if reasoning_delta:
                        full_reasoning += reasoning_delta
                        if self._is_thinking_enabled():
                            self._emit_event("reasoning_update", {"delta": reasoning_delta})

                    # Handle text content. Some providers (Anthropic-shaped
                    # adapters, MiMo sync wrappers) stream a list of content
                    # blocks instead of a string. Thinking/reasoning blocks
                    # must never be treated as the visible reply — that is
                    # what leaked CoT into WeChat as "Agent Reply".
                    content_delta = delta.get("content") or ""
                    if isinstance(content_delta, list):
                        content_delta, thinking_text = self._split_content_blocks(content_delta)
                        if thinking_text:
                            full_reasoning += thinking_text
                            if self._is_thinking_enabled():
                                self._emit_event("reasoning_update", {"delta": thinking_text})
                    if content_delta:
                        # Filter out <think> tags from content
                        filtered_delta = self._filter_think_stream(content_delta)
                        full_content += filtered_delta
                        if filtered_delta:  # Only emit if there's content after filtering
                            self._emit_event("message_update", {"delta": filtered_delta})

                    # Handle tool calls
                    if "tool_calls" in delta and delta["tool_calls"]:
                        for tc_delta in delta["tool_calls"]:
                            index = _tool_call_slot(tool_calls_buffer, tc_delta)

                            if index not in tool_calls_buffer:
                                tool_calls_buffer[index] = {
                                    "index": tc_delta.get("index"),
                                    "id": "",
                                    "name": [],
                                    "arguments": ""
                                }

                            if tc_delta.get("id"):
                                tool_calls_buffer[index]["id"] = tc_delta["id"]

                            func = tc_delta.get("function")
                            if isinstance(func, dict):
                                if func.get("name"):
                                    tool_calls_buffer[index]["name"].append(func["name"])
                                if func.get("arguments"):
                                    tool_calls_buffer[index]["arguments"] += func["arguments"]

                    # Preserve _gemini_raw_parts for Gemini thoughtSignature round-trip
                    # (direct Gemini: list of parts; LinkAI proxy: base64 string of JSON parts)
                    if "_gemini_raw_parts" in delta:
                        gemini_raw_parts = delta["_gemini_raw_parts"]
                    elif isinstance(choice, dict) and choice.get("_gemini_raw_parts"):
                        gemini_raw_parts = choice["_gemini_raw_parts"]
                    if delta.get("_claude_content_blocks"):
                        claude_blocks = delta["_claude_content_blocks"]

            _think_tail_out = self._flush_think_stream()
            if _think_tail_out:
                full_content += _think_tail_out
                self._emit_event("message_update", {"delta": _think_tail_out})

        except AgentCancelledError:
            # Must propagate untouched; never treat as a retryable error.
            raise

        except Exception as e:
            # A run the user stopped winds down as cancelled rather than
            # retrying, falling back or failing on whatever error came last.
            self._check_cancelled()
            error_str = str(e)
            error_str_lower = error_str.lower()

            # Thinking signed for a history that has changed since, e.g. by an image
            # that is no longer sent. The model can go on without it.
            if _is_thinking_signature_error(error_str_lower) and self._unsign_thinking():
                self._thinking_bound_models.add(image_model)
                logger.warning(f"[Agent] Signed thinking was rejected, retrying without it: {e}")
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty,
                    retry_count=retry_count,
                    max_retries=max_retries,
                    _overflow_stage=_overflow_stage,
                    _on_fallback=_on_fallback,
                    _exhausted=_exhausted,
                )

            # Same for audio and video, dropped before the images: far fewer
            # models take them, and they are the larger part of the request.
            # A 400 is a refusal even when worded like an outage ("audio_input_unavailable").
            # A relay may answer them with a server error, so one that repeats counts too.
            if sent_media and (not _is_retryable_error(error_str_lower)
                               or _RE_HTTP_400.search(error_str_lower)
                               or (retry_count and _RE_SERVER_ERROR.search(error_str_lower))):
                run_media.disabled = True
                logger.warning(f"[Agent] Request with audio/video failed, retrying without it: {e}")
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty,
                    retry_count=retry_count,
                    max_retries=max_retries,
                    _overflow_stage=_overflow_stage,
                    _on_fallback=_on_fallback,
                    _exhausted=_exhausted,
                )

            # The model may not accept images after all. Retry without them before
            # the classification below, which could read the rejection as a broken
            # history and reset the context; the vision tool still covers the images.
            if sent_images and not _is_retryable_error(error_str_lower):
                self._run_images_disabled = True
                logger.warning(f"[Agent] Request with attached images failed, retrying without them: {e}")
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty,
                    retry_count=retry_count,
                    max_retries=max_retries,
                    _overflow_stage=_overflow_stage,
                    _on_fallback=_on_fallback,
                    _exhausted=_exhausted,
                )
            
            # Context overflow is non-retryable and needs the working context reset.
            is_context_overflow = _is_context_overflow(error_str_lower)

            # Incomplete tool_use/tool_result pairs rejected by the provider.
            # MiniMax's "tool result's tool id(...) not found" (code 2013) is
            # covered by the "tool result" / "tool id" markers.
            is_message_format_error = _is_message_format_error(error_str_lower)
            
            if is_context_overflow or is_message_format_error:
                error_type = "context overflow" if is_context_overflow else "message format error"
                logger.error(f"💥 {error_type} detected: {e}")

                # Flush memory before trimming to preserve context that will be lost
                if is_context_overflow and self.agent.memory_manager:
                    user_id = getattr(self.agent, '_current_user_id', None)
                    self.agent.memory_manager.flush_memory(
                        messages=self.messages, user_id=user_id,
                        reason="overflow", max_messages=0
                    )

                # What the model made of the user's images may be compacted away.
                self._run_images_seen.clear()

                # Smart-compaction recovery — reuse the same strategy as the
                # proactive _trim_messages (discard the older half + inject an
                # LLM summary, or compress to text-only when turns are few),
                # but drive it by the real limit the provider reported so we
                # shrink toward the exact ceiling instead of hammering the same
                # oversized request (the loop the user saw on the LinkAI backend).
                # Message-format errors have no token budget to hit, so they skip
                # straight to the context reset below.
                if is_context_overflow and _overflow_stage == 0:
                    if self._smart_compact_to_budget(error_str, tools_schema or []):
                        logger.warning("🔄 Smart-compacted context to fit the reported limit, retrying...")
                        return self._call_llm_stream(
                            retry_on_empty=retry_on_empty,
                            retry_count=retry_count,
                            max_retries=max_retries,
                            _overflow_stage=1,
                            _on_fallback=_on_fallback,
                            _exhausted=_exhausted,
                        )

                # Trimming exhausted, or this is a message format error.
                # Reset the working context only: the persisted history is
                # irreplaceable, and it can never reintroduce broken tool pairs
                # because every load path strips tool_use/tool_result blocks.
                logger.warning("🔄 Resetting in-memory context to recover (stored history kept)")
                self.messages.clear()
                if is_context_overflow:
                    raise Exception(_t(
                        "抱歉，对话历史过长导致上下文溢出。我已重置当前上下文（历史记录仍然保留），请重新描述你的需求。",
                        "Sorry, the conversation history got too long and overflowed the context. I've reset the current context (your history is kept) — please describe your request again.",
                    ))
                else:
                    raise Exception(_t(
                        "抱歉，之前的对话出现了问题。我已重置当前上下文（历史记录仍然保留），请重新发送你的消息。",
                        "Sorry, something went wrong with the earlier conversation. I've reset the current context (your history is kept) — please send your message again.",
                    ))
            
            # Check if error is rate limit (429). Word-bounded for the same
            # reason as _RE_HTTP_400 above: a bare '429' substring also
            # matches token/byte counts such as 1429 or 4294967295, which
            # would misroute a retryable timeout into fallback switching and
            # the long rate-limit backoff.
            is_rate_limit = bool(_RE_HTTP_429.search(error_str_lower)) or 'rate limit' in error_str_lower
            
            # Check if error is retryable (timeout, connection, server busy, etc.)
            is_retryable = _is_retryable_error(error_str_lower)
            # Each attempt at an unreachable address already spent the whole
            # connect budget; retrying it only multiplies the user's wait.
            is_unreachable = _is_unreachable_error(error_str_lower)
            
            # A fallback link gets a single attempt. Giving every link the
            # primary's full retry budget would multiply the wait by the chain
            # length — three rate-limited links alone would sleep past the web
            # channel's SSE idle timeout (see RATE_LIMIT_MAX_WAIT above) and
            # the user would see a dropped connection instead of a reply.
            # Links are tried in order precisely because the whole point is to
            # move on to a different provider, not to wait out this one.
            link_retries = 0 if (_on_fallback or is_unreachable) else max_retries

            # A rate limit is the one error where waiting is the wrong move
            # *when a backup exists*: the backup is a different provider with
            # its own quota, so switching can answer now instead of after a
            # 30-60s sleep. With no chain configured there is nothing to switch
            # to, so keep the old behaviour and wait it out rather than
            # failing the turn outright.
            switch_now = False
            if is_rate_limit and not _on_fallback:
                available = getattr(self.model, "fallback_available", None)
                if callable(available):
                    try:
                        switch_now = bool(available())
                    except Exception:
                        switch_now = False
                if switch_now:
                    logger.warning(
                        "⚠️ Rate limited (429) and a fallback is configured: "
                        "switching now instead of waiting it out"
                    )

            # Retrying is only worth it when we are going to wait: either a
            # plain retryable error, or a rate limit with no backup to move to.
            # (A rate limit WITH a backup skips straight to the chain below.)
            should_retry = (is_retryable and not switch_now
                            and retry_count < link_retries)

            if should_retry:
                # Rate limit needs longer wait time, but capped so the cumulative
                # backoff stays within the web stream's idle timeout (see the
                # RATE_LIMIT_MAX_WAIT note above).
                if is_rate_limit:
                    wait_time = min(30 + (retry_count * 15), RATE_LIMIT_MAX_WAIT)  # 30s..60s
                else:
                    wait_time = (retry_count + 1) * 2  # 2s, 4s, 6s for other errors
                
                logger.warning(f"⚠️ LLM API error (attempt {retry_count + 1}/{link_retries}): {e}")
                logger.info(f"Retrying in {wait_time}s...")
                if self.cancel_event is not None:
                    self.cancel_event.wait(wait_time)
                else:
                    time.sleep(wait_time)
                self._check_cancelled()
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty, 
                    retry_count=retry_count + 1,
                    max_retries=max_retries,
                    _overflow_stage=_overflow_stage,
                    _on_fallback=_on_fallback,
                    _exhausted=_exhausted,
                )

            # Retries are exhausted (or the error was never retryable). Before
            # surfacing the failure, advance to the next link in the configured
            # fallback chain — a provider-wide outage is exactly what retrying
            # the same endpoint can never fix, and a backup that is also down
            # earns the link after it.
            model_label = getattr(self.model, "model", "") or "primary"
            spent = list(_exhausted or [])
            spent.append(f"{model_label}: {error_str}")
            if self._switch_to_fallback(fallback_reason=error_str):
                self._emit_event("model_fallback", {
                    "reason": error_str,
                    "model": getattr(self.model, "model", ""),
                })
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty,
                    retry_count=0,          # fresh attempt on the new model
                    max_retries=max_retries,
                    _on_fallback=True,      # one attempt, then the next link
                    _exhausted=spent,
                )

            self.keep_failed_run = (is_retryable or is_unreachable or is_rate_limit
                                    or _is_account_error(error_str))

            # Every link is spent (or none was configured). Report the whole
            # chain rather than the last error: naming only the final link
            # reads as "that one model is broken" when in fact each one was
            # tried and each one failed.
            if spent and len(spent) > 1:
                detail = " | ".join(spent)
                logger.error(
                    f"❌ LLM call failed across {len(spent)} models "
                    f"(primary + fallback chain): {detail}"
                )
                names = "、".join(item.split(": ", 1)[0] for item in spent)
                names_en = ", ".join(item.split(": ", 1)[0] for item in spent)
                raise _model_call_error(detail, _t(
                    f"主模型与全部兜底模型均失败（{names}），请检查模型配置或服务商状态。",
                    f"the main model and every fallback model failed ({names_en}). "
                    "Check your model configuration or provider status.",
                ))

            if retry_count >= max_retries:
                logger.error(f"❌ LLM API error after {max_retries} retries: {e}", exc_info=True)
            else:
                logger.error(f"❌ LLM call error (non-retryable): {e}", exc_info=True)
            reason = (_unreachable_message(error_str) if is_unreachable
                      else _setup_error_reason(error_str, getattr(e, "provider_message", "")))
            raise _model_call_error(error_str, reason) from e

        # Persist the provider-reported usage (if any) so the context-usage
        # indicator can show a real prompt_tokens count instead of the estimate.
        # prompt_tokens is the whole input the model saw this turn — system +
        # tools + history — which is exactly the "used" the chart wants.
        if stream_usage is not None:
            try:
                usage_snapshot = self._normalize_stream_usage(stream_usage)
                self._record_stream_usage(usage_snapshot)
                # Fingerprint the history this usage describes. get_context_usage
                # compares it against the live history estimate: if trimming /
                # compaction (or new turns) has since changed the history, the
                # real prompt_tokens is stale and it falls back to the estimate.
                est_history = sum(
                    self.agent._estimate_message_tokens(m) for m in self.messages
                )
                self.agent.last_usage = {
                    **usage_snapshot,
                    # History estimate at capture time (freshness fingerprint).
                    "_est_history": est_history,
                }
            except (TypeError, ValueError):
                pass

        # Log real provider token usage vs our char-based estimate, so the
        # accuracy of the context-usage indicator can be judged from the logs.
        try:
            if self.agent.last_usage:
                real_in = self.agent.last_usage.get("prompt_tokens", 0)
                real_out = self.agent.last_usage.get("completion_tokens", 0)
                cache_hit = self.agent.last_usage.get("prompt_cache_hit_tokens", 0)
                # Rough estimate of what we sent this turn (system + tools +
                # history), the same numbers the usage chart shows.
                est_sys = self.agent._estimate_text_tokens(self.system_prompt or "")
                est_hist = sum(
                    self.agent._estimate_message_tokens(m) for m in self.messages
                )
                est_in = est_sys + est_hist
                ratio = (est_in / real_in) if real_in else 0
                hit_ratio = (cache_hit / real_in) if real_in else 0
                logger.info(
                    f"[Usage] real input={real_in} output={real_out} | "
                    f"cache_hit={cache_hit} ({hit_ratio:.0%}) | "
                    f"estimate input~={est_in} (sys~={est_sys} hist~={est_hist}) | "
                    f"est/real={ratio:.2f}"
                )
            else:
                model_name = getattr(self.agent.model, "model", "?") if getattr(self.agent, "model", None) else "?"
                logger.info(
                    f"[Usage] model={model_name} did NOT return token usage this "
                    "turn — its streaming path needs stream_options.include_usage "
                    "or a trailing usage chunk; context indicator falls back to "
                    "the char estimate"
                )
        except Exception as e:
            logger.debug(f"[Usage] usage log skipped: {e}")

        # Parse tool calls
        tool_calls = []
        seen_tool_ids = set()
        for idx in sorted(tool_calls_buffer.keys()):
            tc = tool_calls_buffer[idx]
            name = _streamed_tool_name(tc["name"], self.tools)

            # Parallel results are keyed by ID. Only disambiguate completed
            # calls, since fragments of one call may repeat the same ID.
            tool_id = tc.get("id")
            if not isinstance(tool_id, str) or not tool_id or tool_id in seen_tool_ids:
                import uuid
                tool_id = f"call_{uuid.uuid4().hex[:24]}"
            seen_tool_ids.add(tool_id)

            args_str = tc.get("arguments") or ""
            arguments, parse_err = _parse_tool_args(args_str, stop_reason, name)
            if parse_err:
                logger.error(
                    f"Tool args parse failed for {name} ({len(args_str)} chars): {parse_err}"
                )
                tool_calls.append({
                    "id": tool_id,
                    "name": name,
                    "arguments": {},
                    "_parse_error": parse_err,
                })
                continue

            tool_calls.append({
                "id": tool_id,
                "name": name,
                "arguments": arguments
            })

        # Check for empty response and retry once if enabled
        if retry_on_empty and not full_content and not tool_calls:
            steer_inbox = getattr(self, "steer_inbox", None)
            if steer_inbox is not None and steer_inbox.has_pending():
                logger.info("[Agent] steer pending after stream, skipping empty retry")
                return full_content, [], "steered"
            logger.warning(f"⚠️  LLM returned empty response (stop_reason: {stop_reason}), retrying once...")
            self._emit_event("message_end", {
                "content": "",
                "tool_calls": [],
                "empty_retry": True,
                "stop_reason": stop_reason
            })
            # Retry without retry flag to avoid infinite loop
            return self._call_llm_stream(
                retry_on_empty=False, 
                retry_count=retry_count,
                max_retries=max_retries,
                _overflow_stage=_overflow_stage,
                _on_fallback=_on_fallback,
                _exhausted=_exhausted,
            )

        # Still empty with no finish reason: the stream broke off rather than
        # the model choosing to stop, so the next link in the chain gets a try.
        if not full_content and not tool_calls and stop_reason is None:
            steer_inbox = getattr(self, "steer_inbox", None)
            if not (steer_inbox is not None and steer_inbox.has_pending()):
                reason = "empty response"
                model_label = getattr(self.model, "model", "") or "primary"
                if self._switch_to_fallback(fallback_reason=reason):
                    logger.warning(f"⚠️ {model_label} returned an empty response, trying the fallback model")
                    self._emit_event("model_fallback", {
                        "reason": reason,
                        "model": getattr(self.model, "model", ""),
                    })
                    return self._call_llm_stream(
                        retry_on_empty=False,
                        retry_count=0,
                        max_retries=max_retries,
                        _on_fallback=True,
                        _exhausted=[*(_exhausted or []), f"{model_label}: {reason}"],
                    )

        # Filter full_content one more time (in case tags were split across chunks)
        full_content = self._filter_think_tags(full_content)
        
        # Only an actual answer counts: an empty response is asked again with the images.
        if sent_run_images and (full_content or tool_calls):
            self._run_images_seen.add(image_model)

        # Add assistant message to history (Claude format uses content blocks)
        assistant_msg = {"role": "assistant", "content": []}
        tool_use_blocks = [
            {
                "type": "tool_use",
                "id": tc.get("id", ""),
                "name": tc.get("name", ""),
                "input": tc.get("arguments", {})
            }
            for tc in tool_calls or []
        ]

        if claude_blocks:
            assistant_msg["content"] = _layout_native_blocks(claude_blocks, full_content, tool_use_blocks)
        else:
            if full_reasoning:
                stored_reasoning = _truncate_reasoning_for_storage(full_reasoning)
                if len(stored_reasoning) < len(full_reasoning):
                    logger.info(
                        f"[reasoning] truncated for storage: "
                        f"{len(full_reasoning)} -> {len(stored_reasoning)} chars"
                    )
                assistant_msg["content"].append({
                    "type": "thinking",
                    "thinking": stored_reasoning
                })

            if full_content:
                assistant_msg["content"].append({
                    "type": "text",
                    "text": full_content
                })

            assistant_msg["content"].extend(tool_use_blocks)
        
        # Images leave the history again after this reply, so thinking signed
        # with them in place would be rejected from the next request on.
        if sent_images and image_model in self._thinking_bound_models:
            assistant_msg["content"] = _unsigned(assistant_msg["content"])

        if gemini_raw_parts:
            assistant_msg["_gemini_raw_parts"] = gemini_raw_parts
            if can_hand_over(tool_calls, self.tools):
                # The caller replays this turn in a new session. Gemini puts
                # the signature on just the first of several parallel calls.
                parts = (p for p in gemini_raw_parts if isinstance(p, dict) and "functionCall" in p)
                for call, part in zip(tool_calls, parts):
                    signature = part.get("thoughtSignature")
                    if isinstance(signature, str) and signature:
                        call["thought_signature"] = signature

        # Only append if content is not empty
        if assistant_msg["content"]:
            self.messages.append(assistant_msg)
            # This reply consumed the previous tool images. A new round can
            # reuse the same call ID or save a new screenshot at the same path.
            self._tool_images = []
            self._tool_image_blocks = {}

        self._emit_event("message_end", {
            "content": full_content,
            "tool_calls": tool_calls,
            "stop_reason": stop_reason
        })

        return full_content, tool_calls, stop_reason

    def _required_params(self, tool_name: str) -> list:
        """Parameter names a tool's schema declares as required."""
        tool = self.tools.get(tool_name)
        params = getattr(tool, "params", None)
        required = params.get("required") if isinstance(params, dict) else None
        return list(required) if isinstance(required, list) else []

    def _run_parallel_calls(self, tool_calls: List[Dict]) -> Dict[str, Dict[str, Any]]:
        """Start the leading parallel-safe batch, keyed by call id.

        Tools otherwise run strictly in the order the model asked for them.
        That is the right default, but a model that splits independent work
        across several calls - the usual way of expressing it - would then have
        the second wait out the first. For a tool that declares itself
        parallel_safe the wait buys nothing, so those calls are run together
        here and the loop below picks up the finished results in place.
        An ordinary call ends the batch: later calls must not run before it.

        Each call gets its own copy of the tool: the loop drives tools by
        assigning `cancel_event` and `progress_callback` before a call and
        clearing them after, which two concurrent calls on one instance would
        do to each other.

        The wait polls `cancel_event`, so a cancel returns control without
        waiting for the slowest call; each tool keeps its own timeout.
        """
        eligible = []
        for call in tool_calls:
            if not getattr(self.tools.get(call["name"]), "parallel_safe", False):
                break
            eligible.append(call)
        if len(eligible) < 2:
            return {}

        logger.info(f"[Agent] Running {len(eligible)} tool calls in parallel")
        pool = ThreadPoolExecutor(
            max_workers=len(eligible), thread_name_prefix="parallel-tool"
        )
        try:
            futures = {}
            for call in eligible:
                # copy_context carries the runtime identity - which agent, which
                # session - into the worker thread, so anything the tool writes
                # lands where the same call would have landed on this thread.
                ctx = contextvars.copy_context()
                futures[call["id"]] = pool.submit(
                    ctx.run, self._execute_tool, call, copy.copy(self.tools[call["name"]])
                )
            return self._collect_parallel_results(futures)
        finally:
            # Workers stop at their own next checkpoint; joining would delay the cancel.
            pool.shutdown(wait=False)

    def _collect_parallel_results(
        self, futures: Dict[str, "Future"]
    ) -> Dict[str, Dict[str, Any]]:
        """Wait for the prefetched calls; on cancel, report the unfinished ones as errors."""
        pending = dict(futures)
        results: Dict[str, Dict[str, Any]] = {}
        while pending:
            wait(list(pending.values()), timeout=PARALLEL_POLL_SECONDS)
            for call_id in [cid for cid, f in pending.items() if f.done()]:
                try:
                    results[call_id] = pending.pop(call_id).result()
                except Exception as e:
                    results[call_id] = {"status": "error", "result": f"Tool call failed: {e}"}
            if pending and self.cancel_event is not None and self.cancel_event.is_set():
                logger.info(
                    f"[Agent] Cancelled while waiting for parallel tool calls; "
                    f"{len(pending)} call(s) abandoned"
                )
                break
        self._abandoned_calls.update(pending)
        for call_id in pending:
            results[call_id] = {
                "status": "error",
                "result": "This call was still running when the turn was cancelled; its result was discarded.",
            }
        return results

    def _abandon_on_cancel(self, tool_call: Dict) -> bool:
        """Whether a stop may leave this call running (needs a cancel flag to watch)."""
        if self.cancel_event is None or "_parse_error" in tool_call:
            return False
        return bool(getattr(self.tools.get(tool_call["name"]), "abandon_on_cancel", False))

    def _run_abandonable(self, tool_call: Dict) -> Dict[str, Any]:
        """Run one call so that a stop does not have to wait for it.

        Meant for tools marked ``abandon_on_cancel``: blocking calls that cannot
        be interrupted and whose only product is their result. The call runs on
        a worker against its own copy of the tool, and the wait polls the
        cancel flag like the parallel path does. On a stop the worker is left to
        finish on its own: its result is never read, and the events it would
        still send are dropped, so the next message in the session is not held
        up by it.
        """
        ctx = contextvars.copy_context()
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="abandonable-tool")
        try:
            future = pool.submit(
                ctx.run, self._execute_tool, tool_call, copy.copy(self.tools[tool_call["name"]])
            )
            return self._collect_parallel_results({tool_call["id"]: future})[tool_call["id"]]
        finally:
            pool.shutdown(wait=False)

    def _execute_tool(self, tool_call: Dict, tool_override: Optional[BaseTool] = None) -> Dict[str, Any]:
        """
        Execute tool

        Args:
            tool_call: {"id": str, "name": str, "arguments": dict}
            tool_override: run against this instance instead of the shared one

        Returns:
            Tool execution result
        """
        tool_name = tool_call["name"]
        tool_id = tool_call["id"]
        arguments = tool_call["arguments"]

        if "_parse_error" in tool_call:
            result = {
                "status": "error",
                "result": tool_call["_parse_error"],
                "execution_time": 0,
            }
            self._record_tool_result(tool_name, arguments, False)
            return result

        # A call whose arguments never arrived parses into an empty dict, which
        # would otherwise reach the tool and be reported as one missing field -
        # sending the model off to fix a parameter it never got to send.
        missing = self._required_params(tool_name) if not arguments else []
        if missing:
            result = {
                "status": "error",
                "result": (
                    f"Your {tool_name} call arrived with no arguments at all, so it did not "
                    f"run and nothing was written. It requires: {', '.join(missing)}. "
                    "The arguments were most likely cut off before they were sent."
                    + (" " + _SPLIT_WRITE_ADVICE if tool_name in ("write", "edit") else "")
                ),
                "execution_time": 0,
            }
            logger.error(f"Tool {tool_name} called with no arguments (required: {missing})")
            self._record_tool_result(tool_name, arguments, False)
            return result

        # Before the gate, so permissions are checked on the file really written.
        arguments = self._aim_at_shared_knowledge(tool_name, arguments)

        # Permission gate. Resolved per call so switching mode mid-conversation
        # applies to the very next tool call. A refusal is reported as a normal
        # tool error: the model reads why, and can either take an allowed route
        # or tell the user which mode the task needs.
        denial = self._permission_denial(tool_name, arguments)
        if denial:
            logger.info(f"🔐 Permission denied for tool {tool_name}: {denial}")
            result = {"status": "error", "result": denial, "execution_time": 0}
            self._emit_event("tool_execution_start", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                "arguments": arguments,
            })
            # Flag this as a permission refusal (not an ordinary tool error) and
            # carry the mode that refused, so the UI can render an actionable
            # "switch permission" hint instead of a generic failure.
            try:
                denied_mode = self.agent.effective_permission_mode()
            except Exception:
                denied_mode = None
            self._emit_event("tool_execution_end", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                "permission_denied": True,
                "permission_mode": denied_mode,
                **result,
            })
            # Deliberately not recorded as a tool failure: a refusal is not the
            # tool misbehaving, and it must not count toward the consecutive
            # failure limit that aborts the conversation.
            return result

        # Plugins may refuse a call the kernel allowed, never allow one it refused.
        from agent import plugin
        refusal = plugin.before_tool(tool_name, arguments, agent=self.agent)
        if refusal:
            result = {"status": "error", "result": refusal, "execution_time": 0}
            self._emit_event("tool_execution_start", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                "arguments": arguments,
            })
            self._emit_event("tool_execution_end", {"tool_call_id": tool_id, "tool_name": tool_name, **result})
            return result

        held = self._outbound_hold(tool_name, arguments)
        if held:
            result = {"status": "error", "result": held, "execution_time": 0}
            self._emit_event("tool_execution_start", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                "arguments": arguments,
            })
            self._emit_event("tool_execution_end", {"tool_call_id": tool_id, "tool_name": tool_name, **result})
            # Not a tool failure, for the same reason as a permission refusal.
            return result

        # Check for consecutive failures (retry protection)
        should_stop, stop_reason, is_critical, repetition_block = self._check_consecutive_failures(tool_name, arguments)
        if should_stop:
            logger.error(f"🛑 {stop_reason}")
            # A repetition block is the guardrail stopping a loop of *working*
            # calls — the results are already in the context — so the blocked
            # attempt is not a tool failure (same principle as the permission
            # refusal above). Recorded as one, a stubborn model's blocked
            # retries stacked into the 8-failure critical abort even though
            # every real execution had succeeded. Failure-based blocks keep
            # recording, so genuine failures still escalate.
            if not repetition_block:
                self._record_tool_result(tool_name, arguments, False)

            if is_critical:
                # Critical failure - abort entire conversation
                result = {
                    "status": "critical_error",
                    "result": stop_reason,
                    "execution_time": 0
                }
            else:
                # Normal failure - let LLM try different approach
                result = {
                    "status": "error",
                    "result": f"{stop_reason}\n\n当前方法行不通，请尝试完全不同的方法或向用户询问更多信息。",
                    "execution_time": 0
                }
            return result

        tool = tool_override or self.tools.get(tool_name)
        if tool_override is None and getattr(tool, "isolate_call_context", False) is True:
            # Keep per-call signals separate, as for parallel calls.
            tool = copy.copy(tool)
        start_event = {
            "tool_call_id": tool_id,
            "tool_name": tool_name,
            "arguments": arguments,
        }
        # A call that puts up its own cards gets no card of its own, or the
        # same work is on screen twice. Trust but verify: a tool that turns
        # back at its own front door - a setting is off, an argument is out of
        # range - emits nothing, and its refusal has to appear somewhere.
        own_cards = renders_own_cards(tool, arguments)
        emitted_own = False

        def emit_from_tool(event_type, data):
            nonlocal emitted_own
            if event_type == "tool_execution_start":
                emitted_own = True
            self._emit_event(event_type, data)

        if not own_cards:
            self._emit_event("tool_execution_start", start_event)

        try:
            if not tool:
                raise ValueError(self._build_tool_not_found_message(tool_name))

            # Set tool context
            tool.model = self.model
            tool.context = self.agent
            tool.cancel_event = self.cancel_event
            tool.progress_callback = lambda message: self._emit_event(
                "tool_execution_progress",
                {
                    "tool_call_id": tool_id,
                    "tool_name": tool_name,
                    "message": message,
                }
            )
            tool.event_callback = emit_from_tool if own_cards else self._emit_event
            tool.tool_call_id = tool_id

            # Execute tool
            start_time = time.time()
            try:
                result: ToolResult = (self._image_again(tool_name, arguments)
                                      or (self._run_media and self._run_media.read(tool_name, arguments, tool_id))
                                      or tool.execute_tool(arguments))
            finally:
                tool.progress_callback = None
                tool.cancel_event = None
                tool.event_callback = None
                tool.tool_call_id = None
            execution_time = time.time() - start_time

            from agent import plugin
            result_dict = {
                "status": result.status,
                "result": plugin.after_tool(tool_name, arguments, result.result),
                "execution_time": execution_time
            }

            # Record tool result for failure tracking
            success = result.status == "success"
            self._record_tool_result(tool_name, arguments, success, result_dict["result"])
            if success and getattr(result, "image", None):
                self._tool_images.append((tool_id, result.image))
                self._tool_image_paths.add(os.path.normpath(result.image))

            # Auto-refresh skills after skill creation
            if tool_name == "bash" and result.status == "success":
                command = arguments.get("command", "")
                if "init_skill.py" in command and self.agent.skill_manager:
                    logger.info("Detected skill creation, refreshing skills...")
                    self.agent.refresh_skills()
                    logger.info(f"Skills refreshed! Now have {len(self.agent.skill_manager.skills)} skills")

            # `display` rides on the event only: result_dict becomes the
            # tool_result the model reads, and a second rendering of the same
            # outcome there would just cost context.
            end_event = {"tool_call_id": tool_id, "tool_name": tool_name, **result_dict}
            if getattr(result, "display", None):
                end_event["display"] = result.display
            if not own_cards:
                self._emit_event("tool_execution_end", end_event)
            elif not emitted_own:
                self._emit_event("tool_execution_start", start_event)
                self._emit_event("tool_execution_end", end_event)

            return result_dict

        except Exception as e:
            logger.error(f"Tool execution error: {e}")
            error_result = {
                "status": "error",
                "result": str(e),
                "execution_time": 0
            }
            # Record failure
            self._record_tool_result(tool_name, arguments, False)

            # The tool was trusted to put up its own cards and then threw.
            # Whatever it had already drawn is now stranded mid-spin, so a
            # card saying what went wrong is worth the small duplication.
            if own_cards:
                self._emit_event("tool_execution_start", start_event)
            self._emit_event("tool_execution_end", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                **error_result
            })
            return error_result

    def _aim_at_shared_knowledge(self, tool_name: str, arguments: Dict) -> Dict:
        """Point a write or edit of ``knowledge/...`` at the shared base when that
        is the one this Agent uses. In a project the path stays the project's."""
        if tool_name not in ("write", "edit") or not isinstance(arguments, dict):
            return arguments
        if self.agent is None or getattr(self.agent, "project_dir", None):
            return arguments
        path = arguments.get("path")
        workspace = getattr(self.agent, "workspace_dir", None)
        if not isinstance(path, str) or not isinstance(workspace, str):
            return arguments
        from agent.tools.utils.memory_path import shared_knowledge_target

        target = shared_knowledge_target(path.strip(), workspace)
        return {**arguments, "path": target} if target else arguments

    def _permission_denial(self, tool_name: str, arguments: Dict) -> Optional[str]:
        """Reason this call is not allowed, or None when it may run.

        Never raises: a broken permission check must not take the conversation
        down with it, so an error here falls through to the historical
        unrestricted behavior.
        """
        agent = self.agent
        if agent is None:
            return None
        try:
            from agent.permission import FULL_ACCESS, check_tool_call

            mode = agent.effective_permission_mode()
            if mode == FULL_ACCESS:
                return None
            # The bash tool runs cmd or pwsh on Windows, which parse paths and
            # aliases differently from a POSIX shell.
            bash_tool = (getattr(self, "tools", None) or {}).get("bash")
            shell = getattr(bash_tool, "windows_shell", None) if getattr(bash_tool, "_IS_WIN", False) else None
            decision = check_tool_call(
                mode,
                tool_name,
                arguments,
                cwd=agent.effective_cwd(),
                write_roots=agent.write_roots(),
                protected_paths=agent.protected_paths(),
                shell=shell,
            )
            return None if decision.allowed else decision.reason
        except Exception as e:
            logger.warning(f"[Permission] Check skipped for {tool_name}: {e}")
            return None

    def _outbound_hold(self, tool_name: str, arguments: Dict) -> Optional[str]:
        """Why this call did not run, when it sends data out after the
        conversation read external content and the user did not allow it;
        None when it may run. See agent.security.outbound.

        Never raises: a broken check lets the call through as before.
        """
        try:
            from agent.security import outbound

            if not outbound.enabled():
                return None
            tool = (self.tools or {}).get(tool_name)
            bash_tool = (self.tools or {}).get("bash")
            shell = getattr(bash_tool, "windows_shell", None) if getattr(bash_tool, "_IS_WIN", False) else None
            if not outbound.sends_out(tool, tool_name, arguments, agent=self.agent, shell=shell):
                return None
            if not outbound.read_external(self.messages, self.tools):
                return None
            if tool_name in self._outbound_grants:
                self._outbound_grants.discard(tool_name)
                return None
            if not self._can_show_confirm_card():
                outbound.remember_refused(self.agent, tool_name)
                logger.info(f"🔐 Outbound call {tool_name} held for the user's confirmation")
                return outbound.ASK_MESSAGE

            confirm_id = outbound.open_request()
            self._emit_event("tool_confirm_request", {
                "confirm_id": confirm_id,
                "tool_name": tool_name,
                "summary": redact_secrets(outbound.summary(tool_name, arguments)),
            })
            allowed = outbound.wait(confirm_id, self.cancel_event)
            self._emit_event("tool_confirm_resolved", {"confirm_id": confirm_id, "allowed": allowed is True})
            logger.info(f"🔐 Outbound call {tool_name} {'allowed' if allowed else 'not allowed'} by the user")
            if allowed:
                return None
            return outbound.DECLINED_MESSAGE if allowed is False else outbound.UNANSWERED_MESSAGE
        except Exception as e:
            logger.warning(f"[Outbound] Check skipped for {tool_name}: {e}")
            return None

    def _can_show_confirm_card(self) -> bool:
        """A person is watching this run in a client that renders confirm cards."""
        context = getattr(self.agent, "_current_context", None)
        if context is None or not self.on_event:
            return False
        try:
            if not context.get("tool_confirm"):
                return False
            return not (context.get("is_task") or context.get("is_scheduled_task")
                        or context.get("is_delegated_task"))
        except Exception:
            return False

    def _build_tool_not_found_message(self, tool_name: str) -> str:
        """Build a helpful error message when a tool is not found.

        If a skill with the same name exists in skill_manager, read its
        SKILL.md and include the content so the LLM knows how to use it.
        """
        available_tools = list(self.tools.keys())
        base_msg = f"Tool '{tool_name}' not found. Available tools: {available_tools}"

        skill_manager = getattr(self.agent, 'skill_manager', None)
        if not skill_manager:
            return base_msg

        skill_entry = skill_manager.get_skill(tool_name)
        if not skill_entry:
            return base_msg

        skill = skill_entry.skill
        skill_md_path = skill.file_path
        skill_content = ""
        try:
            with open(skill_md_path, 'r', encoding='utf-8') as f:
                skill_content = f.read()
        except Exception:
            skill_content = skill.description

        logger.info(
            f"[Agent] Tool '{tool_name}' not found, but matched skill '{skill.name}'. "
            f"Guiding LLM to use the skill instead."
        )

        return (
            f"Tool '{tool_name}' is not a built-in tool, but a matching skill "
            f"'{skill.name}' is available. You should use existing tools (e.g. bash with curl) "
            f"to accomplish this task following the skill instructions below:\n\n"
            f"--- SKILL: {skill.name} (path: {skill_md_path}) ---\n"
            f"{skill_content}\n"
            f"--- END SKILL ---\n\n"
            f"Available tools: {available_tools}"
        )

    def _validate_and_fix_messages(self):
        """Delegate to the shared sanitizer (see message_sanitizer.py)."""
        sanitize_claude_messages(self.messages)

    def _identify_complete_turns(self) -> List[Dict]:
        """
        识别完整的对话轮次
        
        一个完整轮次包括：
        1. 用户消息（text）
        2. AI 回复（可能包含 tool_use）
        3. 工具结果（tool_result，如果有）
        4. 后续 AI 回复（如果有）
        
        Returns:
            List of turns, each turn is a dict with 'messages' list
        """
        return identify_complete_turns(self.messages)
    
    def _tool_schema_tokens(self, tools_schema=None) -> int:
        """Count the failed request's definitions, or estimate them before retrieval."""
        def estimate(schema):
            if not schema:
                return 0
            return self.agent._estimate_text_tokens(json.dumps(schema, ensure_ascii=False))

        try:
            if tools_schema is not None:
                return estimate(tools_schema)
            tools = [t for t in getattr(self, "tools", {}).values() if is_tool_available(t)]
            if not tools:
                return 0

            from config import conf
            if conf().get("mcp_tool_retrieval_enabled", False):
                from agent.tools.mcp.mcp_tool import McpTool
                mcp = [t for t in tools if isinstance(t, McpTool)]
                threshold = int(conf().get("mcp_tool_retrieval_threshold", 20) or 20)
                if len(mcp) > threshold:
                    builtin = [t for t in tools if not isinstance(t, McpTool)]
                    names = getattr(self, "_retrieved_mcp_names", set())
                    top_k = int(conf().get("mcp_tool_retrieval_top_k", 10) or 10)
                    if names:
                        tools = builtin + [t for t in mcp if t.name in names]
                    elif 0 < top_k < len(mcp):
                        # Cold trim precedes retrieval. Reserve average-sized slots
                        # without embedding the query twice or changing the selection.
                        fixed = estimate(build_tools_schema(builtin, agent=self.agent))
                        pool = estimate(build_tools_schema(mcp, agent=self.agent))
                        return fixed + round(pool * top_k / len(mcp))
            return estimate(build_tools_schema(tools, agent=self.agent))
        except Exception as e:
            logger.debug(f"[Agent] Tool schema token estimate skipped: {e}")
            return 0

    def _estimate_turn_tokens(self, turn: Dict) -> int:
        """估算一个轮次的 tokens"""
        return sum(
            self.agent._estimate_message_tokens(msg) 
            for msg in turn['messages']
        )

    def _mark_external_content(self, tool_name: str, content: str) -> str:
        """Wrap a third-party tool result as data when the user turned that on.

        Only what the model reads changes; events and the client's view keep
        the raw result. A broken check leaves the content as it was.
        """
        try:
            from agent.security import external_content

            if external_content.should_mark((self.tools or {}).get(tool_name)):
                run_msg = getattr(self, "run_user_message", None) or {}
                return external_content.wrap(
                    content, tool_name,
                    request=_user_text(run_msg.get("content")),
                    language=_ui_language(),
                )
        except Exception as e:
            logger.warning(f"[Security] External content marking skipped for {tool_name}: {e}")
        return content

    def _truncate_historical_tool_results(self):
        """
        Truncate tool_result content in historical messages to reduce context size.

        Current turn results are kept at 30K chars (truncated at creation time).
        Historical turn results are further truncated to 10K chars here.
        This runs before token-based trimming so that we first shrink oversized
        results, potentially avoiding the need to drop entire turns.
        """
        MAX_HISTORY_RESULT_CHARS = 20000

        if len(self.messages) < 2:
            return

        # Find where the last user text message starts (= current turn boundary)
        # We skip the current turn's messages to preserve their full content
        current_turn_start = len(self.messages)
        for i in range(len(self.messages) - 1, -1, -1):
            msg = self.messages[i]
            if msg.get("role") == "user":
                content = msg.get("content", [])
                if isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "text" for b in content
                ):
                    current_turn_start = i
                    break
                elif isinstance(content, str):
                    current_turn_start = i
                    break

        truncated_count = 0
        for i in range(current_turn_start):
            msg = self.messages[i]
            if msg.get("role") != "user":
                continue
            content = msg.get("content", [])
            if not isinstance(content, list):
                continue

            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                result_str = block.get("content", "")
                if isinstance(result_str, str) and len(result_str) > MAX_HISTORY_RESULT_CHARS:
                    original_len = len(result_str)
                    block["content"] = result_str[:MAX_HISTORY_RESULT_CHARS] + \
                        f"\n\n[Historical output truncated: {original_len} -> {MAX_HISTORY_RESULT_CHARS} chars]"
                    truncated_count += 1

        if truncated_count > 0:
            logger.info(f"📎 Truncated {truncated_count} historical tool result(s) to {MAX_HISTORY_RESULT_CHARS} chars")

    # Parse "... maximum context length is 1048576 tokens. However, you requested
    # 1276733 tokens (892733 in the messages, 384000 in the completion) ..." so
    # the retry aims at the real numbers the provider reported rather than a guess.
    _RE_OVERFLOW_LIMIT = re.compile(r"maximum context length is\s+(\d+)\s*tokens", re.I)
    _RE_OVERFLOW_COMPLETION = re.compile(r"(\d+)\s+in the completion", re.I)

    def _overflow_input_budget(self, error_str: str, tools_schema=None) -> int:
        """
        Compute the input-token budget to compact toward after an overflow.

        Prefer the concrete numbers the provider reported in the error
        ("maximum context length is X ... N in the completion"); fall back to
        the model window minus our output reserve. A 10% safety margin absorbs
        the gap between our estimate and the provider's real tokenizer.
        """
        window = self.agent._get_model_context_window()
        limit_match = self._RE_OVERFLOW_LIMIT.search(error_str or "")
        if limit_match:
            window = int(limit_match.group(1))

        completion = None
        comp_match = self._RE_OVERFLOW_COMPLETION.search(error_str or "")
        if comp_match:
            completion = int(comp_match.group(1))
        if completion is None:
            completion = self.agent._get_output_reserve_tokens()

        system_tokens = self.agent._estimate_message_tokens(
            {"role": "system", "content": self.system_prompt}
        )
        tools_tokens = self._tool_schema_tokens(tools_schema)
        budget = int((window - completion - system_tokens - tools_tokens) * 0.9)
        return max(2000, budget)

    def _smart_compact_to_budget(self, error_str: str, tools_schema=None) -> bool:
        """
        Compact the working context toward the provider's reported limit using
        the SAME smart strategy as the proactive _trim_messages, just repeated
        until the estimate fits:

          - Many turns (>= COMPRESS_THRESHOLD): discard the older half and flush
            them to daily memory + inject an LLM summary into the kept turns.
          - Few turns (< COMPRESS_THRESHOLD): compress every turn to text-only
            (strip tool chains, keep user query + final reply), never discard.

        Keeps at least the most recent turn so the user's latest request is not
        lost. Returns True if it reduced the context (worth retrying), else
        False (nothing left to shrink -> caller resets).
        """
        COMPRESS_THRESHOLD = 5

        input_budget = self._overflow_input_budget(error_str, tools_schema)
        original_count = len(self.messages)

        turns = self._identify_complete_turns()
        if not turns:
            return False

        current = sum(self._estimate_turn_tokens(t) for t in turns)
        logger.warning(
            f"🔄 Context overflow recovery: compacting toward ~{input_budget} "
            f"input tokens (currently ~{current} over {len(turns)} turns)"
        )

        # Repeatedly apply the smart strategy until we fit or can't shrink more.
        # Each iteration removes the older half (with summary) when there are
        # enough turns, otherwise compresses the survivors to plain text.
        guard = 0
        while turns and guard < 32:
            guard += 1
            current = sum(self._estimate_turn_tokens(t) for t in turns)
            if current <= input_budget:
                break

            if len(turns) >= COMPRESS_THRESHOLD:
                # Discard older half + summarize, mirroring _trim_messages.
                removed_count = len(turns) // 2
                discarded_turns = turns[:removed_count]
                kept_turns = turns[removed_count:]

                if self.agent.memory_manager:
                    discarded_messages = []
                    for turn in discarded_turns:
                        discarded_messages.extend(turn["messages"])
                    if discarded_messages:
                        user_id = getattr(self.agent, "_current_user_id", None)
                        cb = self._build_context_summary_callback(discarded_turns, kept_turns)
                        self.agent.memory_manager.flush_memory(
                            messages=discarded_messages, user_id=user_id,
                            reason="overflow", max_messages=0,
                            context_summary_callback=cb,
                        )
                turns = kept_turns
            else:
                # Few turns: compress all to text-only. If that still doesn't
                # fit, drop the oldest one but always keep the last turn.
                compressed = []
                for t in turns:
                    c = compress_turn_to_text_only(t)
                    if c["messages"]:
                        compressed.append(c)
                if compressed and sum(self._estimate_turn_tokens(t) for t in compressed) < current:
                    turns = compressed
                elif len(turns) > 1:
                    turns = turns[1:]
                else:
                    # A single turn that still overflows even as plain text —
                    # nothing more this strategy can do.
                    turns = compressed or turns
                    break

        new_messages = []
        for turn in turns:
            new_messages.extend(turn["messages"])

        if not new_messages or len(new_messages) >= original_count:
            # Couldn't reduce anything (single oversized turn) -> let caller reset.
            if not new_messages:
                logger.warning("🧹 Smart compaction produced no messages, will clear history")
                return False
            if len(new_messages) >= original_count:
                logger.warning("🧹 Smart compaction could not reduce the context, will clear history")
                return False

        self.messages[:] = new_messages
        new_tokens = sum(self._estimate_turn_tokens(t) for t in turns)
        logger.info(
            f"🔄 Smart compaction: {original_count} -> {len(self.messages)} messages "
            f"(~{new_tokens} tokens, target ~{input_budget})"
        )
        return True

    def _build_context_summary_callback(self, discarded_turns: list, kept_turns: list):
        """
        Build a callback that injects an LLM summary into the first user
        message of *kept_turns*. Returns None if no valid injection target.

        The callback is passed to flush_from_messages so that the same LLM
        call that writes daily memory also provides the in-context summary.

        A summary that is ready during a run waits for its end: the history a
        run has already sent must not change under it, or models that bind
        their thinking to what precedes it reject the next request (and the
        prompt cache is lost).
        """
        if not kept_turns:
            return None

        # Find the first user text block in kept_turns as injection target
        target_block = find_first_user_text_block(kept_turns)
        if not target_block:
            return None

        turn_count = len(discarded_turns)
        original_text = target_block["text"]

        def _on_summary_ready(summary: str):
            if not summary or not summary.strip():
                return

            def write():
                target_block["text"] = build_compaction_summary_text(
                    summary, turn_count, original_text
                )
                logger.info(
                    f"📝 Context summary injected "
                    f"({len(summary)} chars, {turn_count} turns)"
                )

            with self._summary_lock:
                if self._running:
                    self._late_summaries.append(write)
                else:
                    write()

        return _on_summary_ready

    def _write_late_summaries(self) -> None:
        """The run is over: write the summaries that were ready during it."""
        with self._summary_lock:
            self._running = False
            summaries, self._late_summaries = self._late_summaries, []
            for write in summaries:
                write()

    def _unsign_thinking(self) -> bool:
        """Take the signatures off the history's thinking, which is then no longer sent.

        False when there was none to take off."""
        found = False
        for msg in self.messages:
            content = msg.get("content")
            if msg.get("role") != "assistant" or not isinstance(content, list):
                continue
            unsigned = _unsigned(content)
            if unsigned != content:
                msg["content"] = unsigned
                found = True
        return found

    def _unsign_amended_run(self) -> None:
        """Unsign this run's thinking if its requests carried more on the query than
        history keeps: the next run sends the query without it."""
        if not self._run_query_amended or self._model_name() not in self._thinking_bound_models:
            return
        start = self.run_start_index()
        for msg in self.messages[start or 0:]:
            if msg.get("role") == "assistant" and isinstance(msg.get("content"), list):
                msg["content"] = _unsigned(msg["content"])

    def _token_budget_trim(self, turns: List[Dict], budget: int) -> Tuple[List[Dict], List[Dict]]:
        """
        Walk turns from newest to oldest, accumulating estimated tokens.
        Keep the longest suffix that fits within the budget.

        Always keeps at least the newest turn (even if it alone exceeds
        the budget) so the agent never loses the current exchange.

        Returns:
            (kept_turns, discarded_turns)
        """
        kept_turns = []
        accumulated = 0
        for turn in reversed(turns):
            turn_tokens = self._estimate_turn_tokens(turn)
            if accumulated + turn_tokens > budget and kept_turns:
                break  # Budget exhausted; keep only what we have
            kept_turns.append(turn)
            accumulated += turn_tokens
        kept_turns.reverse()
        discarded_turns = turns[:len(turns) - len(kept_turns)]
        return kept_turns, discarded_turns

    def _trim_messages(self):
        """
        智能清理消息历史，保持对话完整性

        使用完整轮次作为清理单位，确保：
        1. 不会在对话中间截断
        2. 工具调用链（tool_use + tool_result）保持完整
        3. 每轮对话都是完整的（用户消息 + AI回复 + 工具调用）
        """
        if not self.messages or not self.agent:
            return

        # Step 0: Truncate large tool results in historical turns (30K -> 10K)
        self._truncate_historical_tool_results()

        # Step 1: 识别完整轮次
        turns = self._identify_complete_turns()
        
        if not turns:
            return

        # Step 2: Reserve space for output, the system prompt and tool definitions.
        # Get context window from agent (based on model)
        context_window = self.agent._get_model_context_window()

        # The window is shared by prompt + completion. Always keep the input
        # budget below (window - output reserve) so a full prompt plus the
        # provider's default completion budget can't overflow the window and
        # trigger the "maximum context length ... you requested N tokens" 400
        # (which otherwise loops). The window follows the effective model:
        # a session override uses that model, message channels the global one.
        output_reserve = self.agent._get_output_reserve_tokens()
        input_ceiling = max(1, context_window - output_reserve)

        # An explicit agent cap (sub agents inherit one so they cannot widen
        # the session's reach) applies, but never above the input ceiling.
        if hasattr(self.agent, 'max_context_tokens') and self.agent.max_context_tokens:
            max_tokens = min(self.agent.max_context_tokens, input_ceiling)
        else:
            max_tokens = input_ceiling

        system_tokens = self.agent._estimate_message_tokens({"role": "system", "content": self.system_prompt})
        tools_tokens = self._tool_schema_tokens()
        overhead = system_tokens + tools_tokens
        budget = max_tokens - overhead
        current_tokens = sum(self._estimate_turn_tokens(turn) for turn in turns)

        # Step 3: Trim to satisfy BOTH constraints (AND):
        #   1) token budget  — the hard safety limit so the prompt never
        #      overflows the model context window;
        #   2) max_context_turns — an explicit cost/latency cap.
        # History is only kept when it fits within the token budget AND the
        # turn cap. If both are already satisfied, keep everything untouched
        # (no trimming, no summary LLM call).
        if current_tokens <= budget and len(turns) <= self.max_context_turns:
            new_messages = []
            for turn in turns:
                new_messages.extend(turn['messages'])

            old_count = len(self.messages)
            self.messages = new_messages
            if old_count > len(self.messages):
                logger.info(f"   Rebuilt message list: {old_count} -> {len(self.messages)} messages")
            return

        # Primary: token-budget-first trim. Walk turns newest -> oldest and keep
        # the longest suffix that fits the target, which leaves headroom below
        # the budget so the next turns append without another trim.
        target_budget = int(budget * TRIM_TARGET_RATIO)
        target_turns = max(1, int(self.max_context_turns * TRIM_TARGET_RATIO))
        kept_turns, discarded_turns = self._token_budget_trim(turns, target_budget)

        if budget <= 0:
            logger.warning(
                f"[Agent] System prompt (~{system_tokens} tok) and tool schemas "
                f"(~{tools_tokens} tok) leave no history budget ({max_tokens} tok). "
                f"Reduce the prompt or tools, or raise agent_max_context_tokens."
            )

        # However tight the budget, keep the previous turn beside the current
        # one, reduced to text: a reply to the last exchange must still make
        # sense, and context can build back up from there turn by turn. The
        # current turn is left intact (it may carry images or files).
        kept_previous = False
        if len(kept_turns) < 2 and len(turns) > 1:
            previous = compress_turn_to_text_only(turns[-2])
            if previous["messages"]:
                kept_turns = [previous] + kept_turns
                kept_previous = True
            discarded_turns = turns[:-2]

        # Secondary: turn-count cap acts as an explicit cost safety net. Even
        # when the kept turns fit the token budget, cut them to the turn target.
        if len(kept_turns) > target_turns:
            extra = kept_turns[:len(kept_turns) - target_turns]
            discarded_turns = extra + discarded_turns
            kept_turns = kept_turns[-target_turns:]

        if not discarded_turns and not kept_previous:
            # Nothing needed discarding (a single oversized newest turn is kept
            # as-is and handled by the reactive _smart_compact_to_budget path).
            return

        kept_tokens = sum(self._estimate_turn_tokens(t) for t in kept_turns)

        # Few-turn fallback: when only a handful of turns remain but they still
        # exceed the token budget, compressing them to plain text is preferable
        # to discarding — losing even one turn is too painful when context is
        # already thin. This keeps the user query + final reply of each turn.
        COMPRESS_THRESHOLD = 5
        if (not kept_previous and len(kept_turns) < COMPRESS_THRESHOLD
                and kept_tokens > budget):
            compressed_turns = []
            for t in kept_turns:
                compressed = compress_turn_to_text_only(t)
                if compressed["messages"]:
                    compressed_turns.append(compressed)

            # Still flush the discarded older turns (if any) to memory below,
            # then rebuild from the compressed survivors.
            new_tokens = sum(self._estimate_turn_tokens(t) for t in compressed_turns)
            logger.info(
                f"📦 Context tokens exceeded (turns<{COMPRESS_THRESHOLD}): "
                f"~{kept_tokens + overhead} > {max_tokens}, "
                f"compressed {len(kept_turns)} turns to plain text "
                f"(~{kept_tokens + overhead} -> ~{new_tokens + overhead} tokens)"
            )
            kept_turns = compressed_turns

        logger.info(
            f"💾 Context trim: {len(turns)} turns (~{current_tokens + overhead} tok)"
            f" -> {len(kept_turns)} turns (budget {max_tokens} tok, turn cap {self.max_context_turns})"
        )

        # Flush discarded turns to daily memory + inject context summary
        # (single async LLM call). Only fires because we truly discarded turns.
        if self.agent.memory_manager:
            discarded_messages = []
            for turn in discarded_turns:
                discarded_messages.extend(turn["messages"])
            if discarded_messages:
                user_id = getattr(self.agent, '_current_user_id', None)
                cb = self._build_context_summary_callback(discarded_turns, kept_turns)
                self.agent.memory_manager.flush_memory(
                    messages=discarded_messages, user_id=user_id,
                    reason="trim", max_messages=0,
                    context_summary_callback=cb,
                )

        # Reconstruct message list from kept turns
        new_messages = []
        for turn in kept_turns:
            new_messages.extend(turn['messages'])

        self.messages = new_messages

    def run_start_index(self) -> Optional[int]:
        """Index in ``self.messages`` where this run's messages begin.

        Trimming rewrites the history before the run and the run then grows it
        again, so neither the old length nor the last user-text message (steer
        and hint messages are user text too) marks the start reliably. None when
        compaction replaced the query itself.
        """
        if self.run_user_message is None:
            return None
        for idx in range(len(self.messages) - 1, -1, -1):
            if self.messages[idx] is self.run_user_message:
                return idx
        return None

    def _prepare_messages(self) -> List[Dict[str, Any]]:
        """
        Prepare messages to send to LLM
        
        Note: For Claude API, system prompt should be passed separately via system parameter,
        not as a message. The AgentLLMModel will handle this.
        """
        # Don't add system message here - it will be handled separately by the LLM adapter
        messages = self._messages_with_images()
        if self._run_media is None or not self._run_media.start_request():
            prepared = [msg for parts in messages for msg in parts]
        else:
            prepared = [msg for original, parts in zip(self.messages, messages)
                        for msg in self._run_media.add(original, parts)]
        # A reply that is only thinking stays in the history to be shown, but
        # reaches the provider as an empty assistant message. A provider that
        # rejects those (Kimi does) would then reject every later request too.
        return [msg for msg in prepared if not _is_silent_reply(msg)]

    def _messages_with_images(self) -> List[List[Dict[str, Any]]]:
        """What each history message is sent as, with the images that go along."""
        images = self._run_image_blocks()
        self._images_in_request = False
        self._run_images_in_request = False
        if "vision" not in (self.tools or {}):
            return [[msg] for msg in self.messages]

        tool_images = tool_media_results(self.messages, self._tool_images)
        prepared = []
        for msg in self.messages:
            original = msg
            parts = []
            content = msg.get("content")
            # Once each, however many of this message's calls asked for it.
            held = media_paths(msg, tool_images)
            if msg is self.run_user_message and images and isinstance(content, list):
                paths = json.dumps(list(images), ensure_ascii=False)
                if self._model_name() in self._run_images_seen:
                    msg = {**msg, "content": content + [{"type": "text", "text": _IMAGE_SENT_EARLIER + paths}]}
                else:
                    note = {"type": "text", "text": _IMAGE_ATTACHED + paths}
                    msg = {**msg, "content": content + [note, *images.values()]}
                    self._images_in_request = self._run_images_in_request = True
            elif held:
                shown = []
                for path in held:
                    block = self._tool_image_content(path)
                    if block is not None:
                        shown += [{"type": "text", "text": _TOOL_IMAGE_ATTACHED + path}, block]
                if len(shown) < 2 * len(held):
                    msg = {**msg, "content": content + [{"type": "text", "text": _IMAGE_NOT_ATTACHED}]}
                if shown:
                    # A message of its own: most providers take images only in user content,
                    # not in a tool's result.
                    parts.append(msg)
                    msg = {"role": "user", "content": shown}
                    self._images_in_request = True
            elif msg.get("role") == "user" and _IMAGE_MARKER_RE.search(_user_text(content)):
                # A model that answered earlier images directly would otherwise
                # describe one it no longer (or never) received.
                if isinstance(content, list):
                    msg = {**msg, "content": content + [{"type": "text", "text": _IMAGE_NOT_ATTACHED}]}
                else:
                    msg = {**msg, "content": f"{content}\n{_IMAGE_NOT_ATTACHED}"}
            if original is self.run_user_message and msg is not original:
                self._run_query_amended = True
            parts.append(msg)
            prepared.append(parts)
        return prepared

    def _model_name(self) -> str:
        return str(getattr(self.model, "model", "") or "")

    def _native_vision(self, any_vision_model: bool = False):
        """The vision tool when the main model would analyze images itself, else None.

        ``any_vision_model``: the main model looks even when vision is set to another
        model, as for a screenshot whose pixels it has to click itself."""
        vision = (self.tools or {}).get("vision")
        if vision is None or not hasattr(vision, "runs_on_main_model"):
            return None
        vision.model = self.model
        try:
            sees = vision.main_model_sees_images() if any_vision_model else vision.runs_on_main_model()
            return vision if sees else None
        except Exception as e:
            logger.debug(f"[Agent] Native image input skipped: {e}")
            return None

    def _tool_image_content(self, path: str) -> Optional[Dict[str, Any]]:
        """The block for a tool image, when the main model can take it."""
        if self._run_images_disabled:
            return None
        vision = self._native_vision(any_vision_model=True)
        if vision is None:
            return None
        if path not in self._tool_image_blocks:
            try:
                self._tool_image_blocks[path] = vision._build_image_content(path)
            except Exception as e:
                logger.warning(f"[Agent] Cannot attach image {path}: {e}")
                return None
        return self._tool_image_blocks[path]

    def _image_again(self, tool_name: str, arguments: Dict) -> Optional[ToolResult]:
        """A vision call on an image the main model is given itself, answered without a
        separate call: the user's own, or a screenshot a tool took, is shown to it again."""
        if tool_name != "vision" or self._run_images_disabled:
            return None
        path = str((arguments or {}).get("image") or "").strip()
        if not path:
            return None
        if not self._is_run_image(path) and os.path.normpath(path) not in self._tool_image_paths:
            return None
        if self._native_vision(any_vision_model=True) is None:
            return None
        return ToolResult.success(_TOOL_IMAGE_AGAIN, image=path)

    def _is_run_image(self, path: str) -> bool:
        """Whether ``path`` is one of the user's images the main model is given itself."""
        if not self._run_images or self.run_start_index() is None or not self._run_image_blocks():
            return False
        cwd = getattr(self.tools["vision"], "cwd", None) or os.getcwd()

        def located(ref):
            return ref if ref.startswith(("http://", "https://", "data:")) \
                else os.path.normpath(os.path.join(cwd, expand_path(ref)))
        return located(path) in {located(ref) for ref in self._run_images}

    def _run_image_blocks(self) -> Dict[str, Dict[str, Any]]:
        """Image blocks for the query's attached images, when the main model
        would be the one analyzing them anyway (see Vision.runs_on_main_model).
        A request carries them until that model has answered one that did.

        Checked per request because a fallback can switch the model mid-run.
        Later runs only see the "[图片: path]" text, so the image never piles
        up in the history.
        """
        if self._run_images_disabled or self.run_user_message is None:
            return {}
        vision = self._native_vision()
        if vision is None:
            return {}

        if self._run_images is None:
            self._run_images = {}
            refs = _IMAGE_MARKER_RE.findall(_user_text(self.run_user_message.get("content")))
            for ref in dict.fromkeys(ref.strip().strip("'\"") for ref in refs):
                try:
                    self._run_images[ref] = vision._build_image_content(ref)
                except Exception as e:
                    logger.warning(f"[Agent] Cannot attach image {ref}: {e}")
            if self._run_images:
                logger.info(f"[Agent] Sending {len(self._run_images)} image(s) to the main model directly")
        return self._run_images
