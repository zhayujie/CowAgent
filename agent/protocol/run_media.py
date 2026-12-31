# encoding:utf-8

"""
Audio and video given to the main model itself, for the run they belong to.

Files the user attached go along with their message, and files opened with
``read`` along with its result. They are added to the requests only and never
to the history, which keeps their paths; a later turn opens them again.
"""

import json
import os
import re
import threading
from typing import Any, Dict, List, Optional

from agent.tools.base_tool import ToolResult
from common.log import logger
from common.utils import expand_path
from models.openai.native_media import MediaError, MediaUploads, endpoint_for, media_kind

# File references the channels append to the user query, e.g. "[视频: tmp/a.mp4]".
_FILE_MARKER_RE = re.compile(
    r"\[(?:文件|檔案|File|视频|影片|Video|工作空间文件|工作空間檔案|Workspace file):\s*([^\]]+)\]",
    re.IGNORECASE,
)
_MAX_FILES = 5

_ATTACHED = ("These audio/video files are attached to this request; listen to or watch them directly "
             "instead of opening them with a tool, and say so if one did not reach you. Their paths, in order, are: ")
_NOT_ATTACHED = ("(The audio/video files referenced above are not attached to this request; "
                 "use the read tool if you need their content.)")
_RECORDING_ATTACHED = ("The recording this message was transcribed from is attached, for its tone only. "
                       "The text above is the message.")
_READ_ATTACHED = "The file is attached below; listen to or watch it directly."
_READ_AGAIN = "This file is already attached above; listen to or watch it directly."
_READ_SHOWN = "The file from the tool result above is attached: "


def _tool_results(message: Dict) -> List[Dict]:
    content = message.get("content")
    if message.get("role") != "user" or not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]


def tool_media_results(messages: List[Dict], files: List[tuple]) -> Dict[str, Dict]:
    """Match each (call ID, path) to its result block, keyed by path.

    IDs can repeat across replies. Only results since the last assistant
    message can belong to tools that just ran.
    """
    if not files:
        return {}
    results = {}
    for msg in reversed(messages):
        if msg.get("role") == "assistant":
            break
        for block in _tool_results(msg):
            results[block.get("tool_use_id")] = block
    return {path: results[call_id] for call_id, path in files if call_id in results}


def media_paths(message: Dict, files: Dict[str, Dict]) -> List[str]:
    """Only the original result owns a file, even if a later result is identical."""
    if not files:
        return []
    results = {id(block) for block in _tool_results(message)}
    return [path for path, owner in files.items() if id(owner) in results]


class RunMedia:
    def __init__(self, executor):
        self._ex = executor
        self._lock = threading.Lock()
        self._uploads = MediaUploads(self._cancelled)
        # Set once the model rejected a request carrying media.
        self.disabled = False
        # Whether the request being built carries any audio or video.
        self.in_request = False
        self._endpoint = None
        # What each file became: its block, or the MediaError it failed with.
        self._built: Dict[str, Any] = {}
        # A read runs before its result block exists. Once it does, the
        # file goes with that block for as long as it stays in context.
        self._pending: List[tuple] = []
        self._read: Dict[str, Dict] = {}

    def close(self) -> None:
        self._uploads.close()

    def _cancelled(self) -> bool:
        event = getattr(self._ex, "cancel_event", None)
        return event is not None and event.is_set()

    # ------------------------------------------------------------------ #
    # Requests
    # ------------------------------------------------------------------ #

    def _set_endpoint(self, endpoint: Optional[Dict[str, Any]]) -> None:
        # File IDs and upload failures belong to one account. A fallback
        # can change credentials even when the Files URL stays the same.
        with self._lock:
            if endpoint != self._endpoint:
                self._built.clear()
                self._endpoint = endpoint

    def start_request(self) -> bool:
        """Whether this request may need media or a note about it. Checked per
        request because a fallback can switch the model mid-run."""
        self.in_request = False
        self._set_endpoint(endpoint_for(self._ex.model) if self._reader() is not None else None)
        if self._read:
            # Compaction can remove a result. Allow another read to show its file again.
            present = {id(block) for msg in self._ex.messages for block in _tool_results(msg)}
            self._read = {path: block for path, block in self._read.items() if id(block) in present}
        if self._pending:
            self._read.update(tool_media_results(self._ex.messages, self._pending))
            self._pending.clear()
        # A file ``read`` promised still needs a word when it can't be sent.
        return self._endpoint is not None or bool(self._read)

    def add(self, message: Dict, parts: List[Dict]) -> List[Dict]:
        """``parts``: the messages ``message`` is sent as so far. Returns them with
        its audio and video; the originals are left untouched."""
        if message.get("role") != "user":
            return parts
        if message is self._ex.run_user_message:
            return [self._with_content(parts[0], self._query_blocks(message))] + parts[1:]
        held = media_paths(message, self._read)
        if held:
            shown = []
            for path in held:
                block = self._block(path)
                if isinstance(block, dict):
                    shown += [_text(_READ_SHOWN + path), block]
                    self.in_request = self.in_request or block["type"] != "text"
                else:
                    shown.append(_text(f"{path} could not be attached: {block}"))
            return parts + [{"role": "user", "content": shown}]
        if self._endpoint is not None and self._references(message):
            return [self._with_content(parts[0], [_text(_NOT_ATTACHED)])] + parts[1:]
        return parts

    def _query_blocks(self, message: Dict) -> List[Dict]:
        extra = []
        references = self._references(message)
        blocks = {}
        for path in references[:_MAX_FILES] if self._endpoint is not None else []:
            block = self._block(path)
            if isinstance(block, dict):
                blocks[path] = block
        if blocks:
            extra += [_text(_ATTACHED + json.dumps(list(blocks), ensure_ascii=False)), *blocks.values()]
        if len(blocks) < len(references) and self._endpoint is not None:
            extra.append(_text(_NOT_ATTACHED if not blocks else "(Any other audio/video file is not attached.)"))
            # Say why, so that another way of looking is not passed off as this one.
            failed = [f"{os.path.basename(p)}: {self._built[p]}" for p in references[:_MAX_FILES]
                      if isinstance(self._built.get(p), MediaError)]
            if failed:
                extra.append(_text("Tell the user these could not be given to the model directly, and why: "
                                   + "; ".join(failed)))
        recording = self._recording()
        block = self._block(recording) if recording else None
        if isinstance(block, dict):
            extra += [_text(_RECORDING_ATTACHED), block]
        if any(b["type"] != "text" for b in blocks.values()) or isinstance(block, dict):
            self.in_request = True
        return extra

    @staticmethod
    def _with_content(message: Dict, extra: List[Dict]) -> Dict:
        if not extra:
            return message
        content = message.get("content")
        if not isinstance(content, list):
            content = [_text(str(content or ""))]
        return {**message, "content": content + extra}

    # ------------------------------------------------------------------ #
    # The read tool
    # ------------------------------------------------------------------ #

    def read(self, tool_name: str, arguments: Dict, tool_use_id: str) -> Optional[ToolResult]:
        """The result of a ``read`` call on audio or video the main model takes
        itself, or None when the tool should run as usual."""
        if tool_name != "read" or self.disabled or self._reader() is None:
            return None
        arguments = arguments or {}
        path = self._local_file(str(arguments.get("path") or arguments.get("location") or "").strip())
        if not path:
            return None
        self._set_endpoint(endpoint_for(self._ex.model))
        if self._endpoint is None:
            return None
        if path in self._read or any(held == path for _, held in self._pending) or self._sent_with_query(path):
            return ToolResult.success(_READ_AGAIN)
        block = self._block(path)
        if isinstance(block, dict):
            self._pending.append((tool_use_id, path))
            return ToolResult.success(_READ_ATTACHED)
        result = self._ex.tools["read"].execute_tool(arguments)
        if isinstance(result.result, dict):
            result.result["not_attached"] = str(block)
        return result

    def _sent_with_query(self, path: str) -> bool:
        query = self._ex.run_user_message
        return (query is not None and self._ex.run_start_index() is not None
                and path in self._references(query)[:_MAX_FILES] and isinstance(self._built.get(path), dict))

    # ------------------------------------------------------------------ #
    # Files
    # ------------------------------------------------------------------ #

    def _block(self, path: str):
        """The file's content block, or the reason there is none."""
        if self.disabled:
            return "the model did not accept it"
        if self._endpoint is None:
            return "the current model does not take audio or video"
        with self._lock:
            if path not in self._built:
                try:
                    self._built[path] = self._uploads.block(path, self._endpoint, self._request_text())
                    logger.info(f"[Agent] Sending {os.path.basename(path)} to the main model directly")
                except MediaError as e:
                    logger.warning(f"[Agent] Cannot attach {os.path.basename(path)}: {e}")
                    self._built[path] = e
            return self._built[path]

    def _request_text(self) -> str:
        content = (self._ex.run_user_message or {}).get("content")
        if isinstance(content, list):
            content = "\n".join(b.get("text") or "" for b in content
                                if isinstance(b, dict) and b.get("type") == "text")
        return content if isinstance(content, str) else ""

    def _reader(self):
        """The agent's ``read`` tool. Attaching a file reads it, so an agent without
        the tool gets none, nor does one whose tool is confined to some folders."""
        from agent.tools.read.read import Read
        tool = (self._ex.tools or {}).get("read")
        return tool if isinstance(tool, Read) else None

    def _references(self, message: Dict) -> List[str]:
        """Audio and video files a user message points to, in order."""
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(b.get("text") or "" for b in content
                                if isinstance(b, dict) and b.get("type") == "text")
        if not isinstance(content, str):
            return []
        paths = (self._local_file(ref.strip().strip("'\"")) for ref in _FILE_MARKER_RE.findall(content))
        return list(dict.fromkeys(path for path in paths if path))

    def _local_file(self, ref: str) -> Optional[str]:
        """The audio or video file a reference names, under the read tool's own rules."""
        if not ref or media_kind(ref) is None:
            return None
        from agent.tools.utils.credentials import is_credential_path
        cwd = getattr(self._reader(), "cwd", None) or os.getcwd()
        path = os.path.normpath(os.path.join(cwd, expand_path(ref)))
        return path if os.path.isfile(path) and not is_credential_path(path) else None

    def _recording(self) -> Optional[str]:
        """The recording behind a spoken message, when it is set to be sent along."""
        from config import conf
        if self._endpoint is None or not conf().get("voice_native_audio", False):
            return None
        context = getattr(self._ex.agent, "_current_context", None)
        url = context.get("voice_url") if context else None
        if not url:
            return None
        from voice.recordings import resolve
        return resolve(url, getattr(self._ex.agent, "_current_agent_id", None))


def _text(text: str) -> Dict[str, str]:
    return {"type": "text", "text": text}
