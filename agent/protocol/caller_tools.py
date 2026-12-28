"""Tools that whoever sent the request runs, not this process.

The model is offered them like any other tool. When it calls them the run ends
with the calls handed back, and a later run carries on from the results.
"""

from __future__ import annotations

from agent.tools.base_tool import BaseTool, ToolResult

_PROMPT_NOTE = (
    "## Tools in this request\n\n"
    "The tools listed above were supplied by the application that sent this request and run "
    "on its side, not on this machine. They cannot reach the workspace, memory, knowledge or "
    "skill files described above, so never use them for those paths. Your own tools are not "
    "available in this request."
)


class CallerTool(BaseTool):
    """One caller-supplied function; it is only ever described here, never run."""

    def __init__(self, name: str, description: str = "", params: dict | None = None):
        self.name = name
        self.description = description
        self.params = params or {"type": "object", "properties": {}}

    def execute(self, params: dict) -> ToolResult:
        # Reached only when the batch could not be handed over (see below).
        return ToolResult.fail(
            "Not run: another tool call made at the same time was invalid. "
            "Make all the calls you still need again."
        )


def can_hand_over(tool_calls: list, tools: dict) -> bool:
    """Whether the caller can run every call of this batch.

    A call to an unknown tool, or one whose arguments did not parse, means
    nothing to the caller. The whole batch then goes back to the model with
    errors, as handing over the rest would silently lose that call.
    """
    return bool(tool_calls) and all(
        isinstance(tools.get(call["name"]), CallerTool) and not call.get("_parse_error")
        for call in tool_calls
    )


def use_caller_tools(agent, tools: list) -> None:
    """Swap the Agent's own tools for the caller's. Only for a runtime that is
    dropped after this request: nothing puts the original tools back."""
    agent.tools = list(tools)
    # Keeps MCP and plugin tools from being added while the run is going.
    agent.tool_allowlist = frozenset()
    # Skills are followed by reading files here, which no caller tool can do.
    agent.skill_manager = None
    agent.extra_system_suffix = _PROMPT_NOTE
