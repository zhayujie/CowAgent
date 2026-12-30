import json
import os
import sys
import time

from agent.protocol.agent_stream import model_error_text
from bridge.context import *
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel, check_prefix
from channel.chat_message import ChatMessage
from common.log import logger
from config import conf


_MAX_REMOTE_IMAGE_BYTES = 10 * 1024 * 1024
_MAX_REMOTE_IMAGE_PIXELS = 40_000_000
_MAX_REMOTE_IMAGE_SECONDS = 60


class _Style:
    """ANSI escape codes for terminal styling. Disabled when not a tty."""

    enabled = sys.stdout.isatty()

    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"

    GRAY = "\033[90m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"

    @classmethod
    def wrap(cls, text, *codes):
        if not cls.enabled or not codes:
            return text
        return "".join(codes) + text + cls.RESET


class TerminalAgentRenderer:
    """Render agent stream events to the terminal in real time.

    Reuses the same `on_event` mechanism as the web channel so the terminal
    can show reasoning, tool calls and streaming answer text just like the web UI.
    """

    def __init__(self):
        self._reasoning_active = False
        self._answer_active = False
        self._has_output = False
        # Track tool execution start time as a fallback when the event omits it
        self._tool_started_at = {}

    def _print(self, text, end="", flush=True):
        sys.stdout.write(text)
        if end:
            sys.stdout.write(end)
        if flush:
            sys.stdout.flush()
        self._has_output = True

    def _close_section(self):
        """Finish the currently open streaming section (reasoning or answer)."""
        if self._reasoning_active:
            self._print("", end="\n")
            self._reasoning_active = False
        if self._answer_active:
            self._print("", end="\n")
            self._answer_active = False

    def _format_arguments(self, arguments):
        try:
            if isinstance(arguments, (dict, list)):
                text = json.dumps(arguments, ensure_ascii=False)
            else:
                text = str(arguments)
        except Exception:
            text = str(arguments)
        # Keep tool input compact in the terminal
        if len(text) > 300:
            text = text[:300] + "…"
        return text

    def handle_event(self, event: dict):
        try:
            self._handle_event(event)
        except Exception as e:
            logger.debug(f"[Terminal] render event error: {e}")

    def _handle_event(self, event: dict):
        event_type = event.get("type")
        data = event.get("data", {}) or {}

        if event_type == "agent_start":
            self._print("\n" + _Style.wrap("Agent: ", _Style.BOLD, _Style.GREEN), end="\n")

        elif event_type == "reasoning_update":
            delta = data.get("delta", "")
            if not delta:
                return
            if self._answer_active:
                self._close_section()
            if not self._reasoning_active:
                self._print(_Style.wrap("💭 思考  ", _Style.DIM, _Style.MAGENTA), end="\n")
                self._reasoning_active = True
            self._print(_Style.wrap(delta, _Style.DIM, _Style.ITALIC))

        elif event_type == "message_update":
            delta = data.get("delta", "")
            if not delta:
                return
            if self._reasoning_active:
                self._close_section()
            self._answer_active = True
            self._print(delta)

        elif event_type == "tool_execution_start":
            self._close_section()
            tool_name = data.get("tool_name", "tool")
            tool_id = data.get("tool_call_id")
            arguments = data.get("arguments", {})
            self._tool_started_at[tool_id] = time.time()
            header = _Style.wrap(f"🔧 {tool_name}", _Style.BOLD, _Style.CYAN)
            args_str = self._format_arguments(arguments)
            self._print(f"{header} {_Style.wrap(args_str, _Style.GRAY)}", end="\n")

        elif event_type == "tool_execution_end":
            tool_name = data.get("tool_name", "tool")
            tool_id = data.get("tool_call_id")
            status = data.get("status", "success")
            result = data.get("result", "")
            exec_time = data.get("execution_time")
            if exec_time is None and tool_id in self._tool_started_at:
                exec_time = time.time() - self._tool_started_at.pop(tool_id, time.time())
            success = status == "success"
            icon = "✓" if success else "✗"
            color = _Style.GREEN if success else _Style.RED
            result_str = str(result)
            if len(result_str) > 500:
                result_str = result_str[:500] + "…"
            # Indent multi-line tool output for readability
            result_str = result_str.replace("\n", "\n   ")
            cost = f" ({exec_time:.2f}s)" if isinstance(exec_time, (int, float)) else ""
            self._print(
                _Style.wrap(f"   {icon} {tool_name}{cost}", color) + "  " + _Style.wrap(result_str, _Style.GRAY),
                end="\n",
            )

        elif event_type == "file_to_send":
            self._close_section()
            file_path = data.get("path", "")
            file_name = data.get("file_name", "")
            label = file_name or file_path
            self._print(_Style.wrap(f"📎 文件: {label}", _Style.BLUE), end="\n")

        elif event_type == "error":
            self._close_section()
            err_msg = model_error_text(data.get("error") or "unknown error", data.get("detail") or "")
            self._print(_Style.wrap(f"❌ {err_msg}", _Style.BOLD, _Style.RED), end="\n")

        elif event_type == "agent_cancelled":
            self._close_section()
            self._print(_Style.wrap("⏹ 已中止", _Style.YELLOW), end="\n")

        elif event_type == "agent_end":
            self._close_section()

    def finish(self):
        """Ensure any open section is closed at the end of a turn."""
        self._close_section()


class TerminalMessage(ChatMessage):
    def __init__(
        self,
        msg_id,
        content,
        ctype=ContextType.TEXT,
        from_user_id="User",
        to_user_id="Chatgpt",
        other_user_id="Chatgpt",
    ):
        self.msg_id = msg_id
        self.ctype = ctype
        self.content = content
        self.from_user_id = from_user_id
        self.to_user_id = to_user_id
        self.other_user_id = other_user_id


class TerminalChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = [ReplyType.VOICE]

    def __init__(self):
        super().__init__()
        # Per-request renderers keyed by request_id; used to detect whether
        # agent text was already streamed so send() can avoid duplicate output.
        self._renderers = {}
        # Callback that restores TTY attributes on exit (set in startup).
        self._restore_terminal = None
        self._muted_handlers = []

    def send(self, reply: Reply, context: Context):
        request_id = context.get("request_id") if context else None
        renderer = self._renderers.pop(request_id, None) if request_id else None
        streamed = renderer is not None and renderer._has_output

        if renderer is not None:
            renderer.finish()

        if reply.type == ReplyType.IMAGE:
            from PIL import Image

            image_storage = reply.content
            image_storage.seek(0)
            img = Image.open(image_storage)
            if not streamed:
                print("\nAgent: ")
            print("<IMAGE>")
            img.show()
        elif reply.type == ReplyType.IMAGE_URL:  # download image from url
            import io

            import requests
            from PIL import Image

            img_url = reply.content
            if not streamed:
                print("\nAgent: ")
            try:
                deadline = time.monotonic() + _MAX_REMOTE_IMAGE_SECONDS
                pic_res = requests.get(img_url, stream=True, timeout=(5, 15))
                try:
                    pic_res.raise_for_status()
                    try:
                        content_length = int(pic_res.headers.get("Content-Length", 0))
                    except (TypeError, ValueError):
                        content_length = 0
                    if content_length > _MAX_REMOTE_IMAGE_BYTES:
                        raise ValueError("remote image exceeds 10 MB")
                    with io.BytesIO() as image_storage:
                        for block in pic_res.iter_content(chunk_size=8192):
                            if time.monotonic() > deadline:
                                raise ValueError("remote image download timed out")
                            if image_storage.tell() + len(block) > _MAX_REMOTE_IMAGE_BYTES:
                                raise ValueError("remote image exceeds 10 MB")
                            image_storage.write(block)
                        image_storage.seek(0)
                        with Image.open(image_storage) as img:
                            if img.width * img.height > _MAX_REMOTE_IMAGE_PIXELS:
                                raise ValueError("remote image dimensions are too large")
                            img.load()
                            print(img_url)
                            img.show()
                finally:
                    pic_res.close()
            except (
                requests.RequestException,
                Image.DecompressionBombError,
                OSError,
                ValueError,
            ) as e:
                logger.warning(f"[Terminal] remote image unavailable: {type(e).__name__}")
                print("Image unavailable")
        else:
            # When agent already streamed the answer, skip re-printing the
            # final text to avoid duplication; just emit a trailing newline.
            if streamed:
                print()
            else:
                print("\nAgent: ")
                print(reply.content)
        print("\nUser: ", end="")
        sys.stdout.flush()
        return

    def _silence_console_logging(self):
        """Mute console log output so background-thread logs (web/MCP/scheduler)
        don't flood the interactive terminal. Logs still go to run.log in full.

        Configurable via `terminal_log_level` (default ERROR). The file handler
        is untouched, so run.log keeps the complete log.
        """
        import logging

        level_name = str(conf().get("terminal_log_level", "ERROR")).upper()
        level = getattr(logging, level_name, logging.ERROR)
        root_logger = logging.getLogger("log")
        self._muted_handlers = []
        for handler in root_logger.handlers:
            # Only raise the level of the stdout/stderr stream handler;
            # keep FileHandler at the logger's level so run.log stays complete.
            if isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler):
                self._muted_handlers.append((handler, handler.level))
                handler.setLevel(level)

    def _restore_console_logging(self):
        for handler, level in self._muted_handlers:
            handler.setLevel(level)
        self._muted_handlers = []

    def _install_terminal_guard(self):
        """Save TTY attributes and register restore hooks so the terminal is
        never left in a broken state (no echo / raw mode / leftover ANSI) after
        the process exits, especially when Ctrl+C interrupts a blocking input().
        """
        if not sys.stdin.isatty():
            return
        try:
            import atexit
            import termios

            saved_attrs = termios.tcgetattr(sys.stdin.fileno())

            def _restore():
                try:
                    termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, saved_attrs)
                except Exception:
                    pass
                try:
                    if _Style.enabled:
                        sys.stdout.write(_Style.RESET)
                        sys.stdout.flush()
                except Exception:
                    pass

            self._restore_terminal = _restore
            atexit.register(_restore)
        except Exception as e:
            # termios is unavailable on Windows; skip the guard there.
            logger.debug(f"[Terminal] terminal guard not installed: {e}")
            self._restore_terminal = None

    def _leave_without_terminal(self):
        """End only this channel's thread; the rest of the service keeps running."""
        self._restore_console_logging()
        logger.warning("[Terminal] no interactive terminal on stdin, terminal channel stopped")
        self.report_startup_error("no interactive terminal")

    def startup(self):
        if sys.stdin is None or sys.stdin.closed:
            self._leave_without_terminal()
            return
        context = Context()
        self._silence_console_logging()
        self._install_terminal_guard()
        print("\nPlease input your question:\nUser: ", end="")
        sys.stdout.flush()
        msg_id = 0
        while True:
            try:
                prompt = self.get_input()
            except EOFError:
                # Ctrl+D on a terminal quits; a detached stdin (daemon,
                # container) must not take the service down.
                if not sys.stdin.isatty():
                    self._leave_without_terminal()
                    return
                self._shutdown()
            except KeyboardInterrupt:
                self._shutdown()
            msg_id += 1
            # An empty or null list means no prefix is required.
            trigger_prefixs = conf().get("single_chat_prefix") or [""]
            if check_prefix(prompt, trigger_prefixs) is None:
                prompt = trigger_prefixs[0] + prompt  # add trigger prefix to untriggered messages

            context = self._compose_context(ContextType.TEXT, prompt, msg=TerminalMessage(msg_id, prompt))
            context["isgroup"] = False
            if context:
                # Attach an agent event renderer so reasoning / tool calls /
                # streaming answer show up live in the terminal (web-like UX).
                request_id = str(msg_id)
                context["request_id"] = request_id
                renderer = TerminalAgentRenderer()
                self._renderers[request_id] = renderer
                context["on_event"] = renderer.handle_event
                self.produce(context)
            else:
                raise Exception("context is None")

    def _shutdown(self):
        """Restore terminal state and terminate the whole process.

        startup() runs in a daemon sub-thread, so sys.exit() would only kill
        this thread and leave the main process (and web/MCP/scheduler threads)
        alive, holding the terminal in a half-occupied state -> laggy input.
        We reset any leftover ANSI styling and hard-exit the process instead.
        """
        # Restore TTY attributes and reset any leftover ANSI styling
        # (e.g. interrupted mid-stream output) before terminating.
        if self._restore_terminal:
            self._restore_terminal()
        elif _Style.enabled:
            sys.stdout.write(_Style.RESET)
        sys.stdout.write("\nExiting...\n")
        sys.stdout.flush()
        # Hard-exit the entire process from a daemon thread.
        os._exit(0)

    def get_input(self):
        """
        Multi-line input function
        """
        sys.stdout.flush()
        line = input()
        return line
