import re
from datetime import date
from typing import Any, Dict

from agent.tools.base_tool import ToolResult
from agent.tools.phone.base import PhoneTool

_TYPES = ("steps", "sleep", "heart_rate", "oxygen", "exercise")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MAX_DAYS = 31


class PhoneHealth(PhoneTool):
    name: str = "phone_health"
    description: str = (
        "Read the user's health and fitness records from the phone's health store: Health Connect "
        "on Android (only offered when Health Connect is present on the phone—built in on Android "
        "14+, or as a Play Store app on earlier versions), which health apps and wearables sync "
        "into, and Apple Health on iOS. Read-only. "
        "steps: steps per day. sleep: each night's sleep with when it began and ended, and deep, "
        "light, REM and awake minutes when the source records them. heart_rate: daily average, "
        "lowest and highest bpm. oxygen: daily average and lowest blood oxygen. exercise: workouts "
        "with their type and duration. "
        "Dates are the phone's local dates, YYYY-MM-DD; both ends are included, at most 31 days, "
        "the last 7 days by default. Ask only for the types the question needs. "
        "The first use asks the user for access. Nothing found usually means no app syncs that "
        "data into the health store, or access to it is off; say so rather than guessing."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "types": {
                "type": "array",
                "items": {"type": "string", "enum": list(_TYPES)},
                "description": "Which data to read (default: all).",
            },
            "start": {"type": "string", "description": "First day, YYYY-MM-DD."},
            "end": {"type": "string", "description": "Last day, YYYY-MM-DD (default: today)."},
        },
        "required": [],
    }
    platforms = ("android", "ios")

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        raw = args.get("types") or []
        if isinstance(raw, str):
            raw = [t for t in re.split(r"[,\s]+", raw) if t]
        types = [str(t).strip().lower() for t in raw]
        unknown = [t for t in types if t not in _TYPES]
        if unknown:
            return ToolResult.fail(f"Error: unknown types {', '.join(unknown)}; use {', '.join(_TYPES)}.")
        request: Dict[str, Any] = {"types": list(dict.fromkeys(types)) or list(_TYPES)}
        days = {}
        for key in ("start", "end"):
            value = str(args.get(key) or "").strip()
            if not value:
                continue
            try:
                if not _DATE_RE.match(value):
                    raise ValueError
                days[key] = date.fromisoformat(value)
            except ValueError:
                return ToolResult.fail(f"Error: {key} must be a date, YYYY-MM-DD.")
            request[key] = value
        if len(days) == 2:
            span = (days["end"] - days["start"]).days
            if span < 0:
                return ToolResult.fail("Error: end must not come before start.")
            if span >= _MAX_DAYS:
                return ToolResult.fail(f"Error: ask for at most {_MAX_DAYS} days at a time.")
        return self.run_on_phone(request)
