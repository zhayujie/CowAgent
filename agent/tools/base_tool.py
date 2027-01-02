import math
from enum import Enum
from typing import Any, Optional
from common.log import logger


class ToolStage(Enum):
    """Enum representing tool decision stages"""
    PRE_PROCESS = "pre_process"  # Tools that need to be actively selected by the agent
    POST_PROCESS = "post_process"  # Tools that automatically execute after final_answer


class ToolResult:
    """Tool execution result

    ``result`` is what the model reads, so it is written for a model: JSON,
    exit codes, whatever parses cleanly. ``display`` is the same outcome
    written for a person, and clients render it instead when it is set. A tool
    whose result is already readable leaves it None and the two stay one thing.
    ``image`` is a local image file the model should look at: a model that sees
    images gets it with its next request, any other is pointed to the vision tool.
    """

    def __init__(self, status: str = None, result: Any = None, ext_data: Any = None,
                 display: Optional[str] = None, image: Optional[str] = None):
        self.status = status
        self.result = result
        self.ext_data = ext_data
        self.display = display
        self.image = image

    @staticmethod
    def success(result, ext_data: Any = None, display: Optional[str] = None, image: Optional[str] = None):
        return ToolResult(status="success", result=result, ext_data=ext_data, display=display, image=image)

    @staticmethod
    def fail(result, ext_data: Any = None, display: Optional[str] = None):
        return ToolResult(status="error", result=result, ext_data=ext_data, display=display)


def _as_int(value) -> Optional[int]:
    """An integer argument as an int: accepts "2", " 2 ", "2.0" and 2.0, refuses booleans."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        value = value.strip()
        try:
            return int(value)
        except ValueError:
            try:
                value = float(value)
            except ValueError:
                return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _as_number(value) -> Optional[float]:
    """A number argument: accepts "0.3", refuses booleans, NaN and infinity."""
    whole = _as_int(value)
    if whole is not None or isinstance(value, bool):
        return whole
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_bool(value) -> bool:
    """A boolean argument as a bool: a quoted "false" is not true."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


# JSON schema type -> (converter, how an error names it). A list type such as
# ["number", "null"] is left alone.
_COERCE = {
    "integer": (_as_int, "an integer"),
    "number": (_as_number, "a number"),
    "boolean": (_as_bool, "a boolean"),
}


def is_tool_available(tool) -> bool:
    """Availability of a tool that may not implement the check at all.

    Errs towards offering it: a check that breaks should cost the agent a log
    line, not a capability.
    """
    try:
        return bool(tool.is_available())
    except Exception as e:
        logger.debug(f"[{getattr(tool, 'name', '?')}] availability check failed: {e}")
        return True


def renders_own_cards(tool, arguments: dict) -> bool:
    """Whether a call reports itself. Errs towards the generic card, which is
    never wrong, only sometimes redundant."""
    if tool is None:
        return False
    try:
        return bool(tool.renders_own_cards(arguments))
    except Exception as e:
        logger.debug(f"[{getattr(tool, 'name', '?')}] card check failed: {e}")
        return False


class BaseTool:
    """Base class for all tools."""

    # Default decision stage is pre-process
    stage = ToolStage.PRE_PROCESS

    # Class attributes must be inherited
    name: str = "base_tool"
    description: str = "Base tool"
    params: dict = {}  # Store JSON Schema
    model: Optional[Any] = None  # LLM model instance, type depends on bot implementation
    progress_callback = None
    cancel_event = None
    event_callback = None
    # Id of the call currently running, injected per call by the agent loop. A
    # tool that reports work of its own through `emit_event` needs it to say
    # which entry in the client's view that work belongs under.
    tool_call_id: Optional[str] = None
    # Workspace directory, injected per run. Declared here so a tool that
    # resolves relative paths cannot silently miss the injection.
    cwd: Optional[str] = None
    # Whether several calls to this tool in one turn may run at the same time.
    # Off by default: the agent loop runs tools in the order the model asked
    # for them, and most tools are written expecting exactly that. Turn it on
    # only for work that is independent by construction and slow enough that
    # queueing it is the dominant cost.
    parallel_safe: bool = False
    # Whether a stop may leave this tool's call running and move on without it.
    # For blocking calls that cannot be interrupted - a long HTTP request - and
    # whose only effect is the result they return: the agent loop then returns
    # at once instead of waiting the call out, and drops whatever it produces
    # later. Never turn this on for a tool that changes something.
    abandon_on_cancel: bool = False
    # Whether results carry text written by a third party (web pages, search
    # results, remote services) rather than by the user or this machine. Such
    # results can be marked as data before the model reads them; see
    # agent.security.external_content.
    external_content: bool = False
    # Arguments whose values are credentials. The agent loop leaves them out of
    # the line it logs for each call.
    secret_params: tuple = ()

    def renders_own_cards(self, arguments: dict) -> bool:
        """Whether this call reports itself, so the caller should stay quiet.

        A tool that runs several units of work at once can say which of them
        is still going, and the generic card wrapped around the whole call
        then shows the same thing a second time with every unit's arguments
        and every unit's output run together. Answering True for such a call
        leaves only the cards the tool emits itself. A failure that stops the
        tool before it emits anything still gets a card, otherwise it would
        vanish.
        """
        return False

    def is_available(self) -> bool:
        """Whether this tool should be offered to the model right now.

        Read once per turn, so a tool behind a setting the user can change
        mid-conversation answers for the setting as it stands rather than as
        it stood when the Agent was built. A tool that is always usable - the
        overwhelming majority - leaves this alone.
        """
        return True

    def is_cancelled(self) -> bool:
        """True once the user asked to stop the run.

        Long-running tools should poll this and abort early; the agent loop
        checkpoint right after the tool returns turns it into a clean cancel.
        """
        event = getattr(self, "cancel_event", None)
        return event is not None and event.is_set()

    def report_progress(self, message: str):
        callback = getattr(self, "progress_callback", None)
        if not callback:
            return
        try:
            callback(str(message))
        except Exception as e:
            logger.debug(f"[{self.name}] progress callback failed: {e}")

    def emit_event(self, event_type: str, data: dict):
        """Report a unit of work running inside this call.

        One call is one entry in the client's view of the run. A tool that
        drives several independent pieces of work at once - and only such a
        tool - can announce each of them here, so the client can follow them
        separately instead of watching a single spinner stand in for all of
        them. Silent when nothing is listening.
        """
        callback = getattr(self, "event_callback", None)
        if not callback:
            return
        try:
            callback(event_type, data)
        except Exception as e:
            logger.debug(f"[{self.name}] event callback failed: {e}")

    def get_json_schema(self) -> dict:
        """The tool as the model sees it.

        Bound to the instance, not the class, so a tool whose name, wording or
        parameters depend on runtime state can override any of them in
        __init__ and have both this and the agent loop's direct read of
        `.description` agree.
        """
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.params
        }

    def execute_tool(self, params: dict) -> ToolResult:
        """Run the tool; an exception becomes a failed result, never None."""
        try:
            params, error = self._coerce_args(params)
            if error:
                return ToolResult.fail(error)
            return self.execute(params)
        except Exception as e:
            logger.error(f"[{self.name}] execution failed: {e}", exc_info=True)
            return ToolResult.fail(f"Error: {type(e).__name__}: {e}")

    def _coerce_args(self, params):
        """Models often quote numbers and booleans ("offset": "2", "kill": "false");
        convert every argument that the schema declares as one, so each tool only
        checks its own range."""
        properties = (self.params or {}).get("properties") or {}
        if not isinstance(params, dict):
            return params, None
        coerced = dict(params)
        for name, value in params.items():
            kind = (properties.get(name) or {}).get("type")
            if value is None or not isinstance(kind, str) or kind not in _COERCE:
                continue
            convert, expected = _COERCE[kind]
            coerced[name] = convert(value)
            if coerced[name] is None:
                return params, f"Error: {name} must be {expected}, got {value!r}"
        return coerced, None

    def execute(self, params: dict) -> ToolResult:
        """Specific logic to be implemented by subclasses"""
        raise NotImplementedError

    @classmethod
    def _parse_schema(cls) -> dict:
        """Convert JSON Schema to Pydantic fields"""
        fields = {}
        for name, prop in cls.params["properties"].items():
            # Convert JSON Schema types to Python types
            type_map = {
                "string": str,
                "number": float,
                "integer": int,
                "boolean": bool,
                "array": list,
                "object": dict
            }
            fields[name] = (
                type_map[prop["type"]],
                prop.get("default", ...)
            )
        return fields

    def should_auto_execute(self, context) -> bool:
        """
        Determine if this tool should be automatically executed based on context.

        :param context: The agent context
        :return: True if the tool should be executed, False otherwise
        """
        # Only tools in post-process stage will be automatically executed
        return self.stage == ToolStage.POST_PROCESS

    def run_end(self, final_response: str, cancelled: bool) -> None:
        """
        Called once the agent's turn is over, whether or not this tool was used,
        so a tool can wind down what it left running for the user to see.

        By default, this method does nothing.
        """
        pass

    def close(self):
        """
        Close any resources used by the tool.
        This method should be overridden by tools that need to clean up resources
        such as browser connections, file handles, etc.

        By default, this method does nothing.
        """
        pass
