import json
import re
from typing import Any, Dict, Optional

from agent.tools.base_tool import ToolResult
from agent.tools.phone.base import PhoneTool

ACTIONS = ("start", "screen", "tap", "type", "submit", "scroll", "back", "finish")
TEXT_LIMIT = 500
SUMMARY_LIMIT = 60

_ERRORS = {
    "control_off": "App control is off. Ask the user to turn on \"CowAgent app control\" in the phone's "
                   "Settings > Accessibility, then try again.",
    "not_started": "No app is being operated. Call start first; the user is asked to allow it.",
    "taken_over": "The user took over. Stop operating the app and tell them where you got to.",
    "self_app": "CowAgent cannot operate itself.",
    "no_app": "No app with that name is installed.",
    "no_screen": "The screen cannot be read right now; try screen again in a moment.",
    "password_field": "That is a password field: ask the user to fill it in themselves.",
}


def _control():
    """The Android app's controller, when this kernel runs inside it."""
    try:
        from java import jclass  # only present when embedded in the Android app
        return jclass("ai.cowagent.app.control.AppControl")
    except Exception:
        return None


class PhoneUi(PhoneTool):
    name: str = "phone_ui"
    description: str = (
        "Operate another app on the user's Android phone through its screen, one step at a time. "
        "Use it when the user wants something done in an app, such as searching in it or changing a setting. "
        "start opens the app by name and asks the user to allow it. start and every step return the screen, "
        "which lists its elements by number: tap, type into or scroll them; submit presses enter in a text "
        "field, e.g. to search; back goes back; screen reads it again; call finish once done. The user sees "
        "every step and can take over at any time, which ends it; when your reply ends they are offered the "
        "way back to the chat."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "app": {"type": "string", "description": "start: the app's name as shown on the phone, e.g. \"Settings\"."},
            "element": {"type": "integer", "description": "tap / type / submit: the element's number from the last "
                        "screen; submit defaults to the field typed into last."},
            "text": {"type": "string", "description": "type: the text to enter."},
            "direction": {"type": "string", "enum": ["down", "up"], "description": "scroll: default down."},
        },
        "required": ["action"],
    }
    platforms = ("android",)
    # Each step waits for the app to settle; start also waits for the user.
    timeout: float = 120.0

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.fail(f"Error: action must be one of {', '.join(ACTIONS)}.")
        control = _control()
        if control is None:
            return ToolResult.fail("Error: This phone cannot do that.")
        if action == "start":
            app = str(args.get("app") or "").strip()
            if not app:
                return ToolResult.fail("Error: start needs the app's name.")
            # Goes to the app even with control off: it asks the user, then opens the
            # accessibility settings where control is turned on.
            result = self.run_on_phone({"app": app[:60]}, errors=_ERRORS)
            if result.status == "error":
                return result
            return ToolResult.success(_as_dict(result.result))
        if not control.ready():
            return ToolResult.fail(f"Error: {_ERRORS['control_off']}")
        step: Dict[str, Any] = {}
        if action in ("tap", "type") or (action == "submit" and args.get("element") is not None):
            try:
                step["element"] = int(args.get("element"))
            except (TypeError, ValueError):
                return ToolResult.fail(f"Error: {action} needs the element's number from the last screen.")
        if action == "type":
            step["text"] = str(args.get("text") or "")[:TEXT_LIMIT]
        if action == "scroll":
            step["direction"] = "up" if str(args.get("direction") or "").lower() == "up" else "down"
        answer = _as_dict(json.loads(str(control.call(action, json.dumps(step)))))
        code = answer.get("error")
        if code:
            return ToolResult.fail(f"Error: {_ERRORS.get(code) or answer.get('message') or code}")
        return ToolResult.success(answer)

    def run_end(self, final_response: str, cancelled: bool) -> None:
        control = _control()
        if control is not None and control.active():
            control.done(_summary(final_response))


def _summary(reply: str) -> str:
    """The reply's first line, as plain text short enough for the overlay."""
    for line in (reply or "").splitlines():
        line = re.sub(r"[*`#>]|^\s*[-+]\s+|\[([^\]]*)\]\([^)]*\)", r"\1", line).strip()
        if line:
            return line if len(line) <= SUMMARY_LIMIT else line[:SUMMARY_LIMIT - 1] + "…"
    return ""


def _as_dict(value: Optional[Any]) -> Dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {"result": value}
    return value if isinstance(value, dict) else {}
