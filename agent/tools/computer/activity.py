"""What the computer tool is doing, for the desktop app to show over the screen.

The desktop app long-polls ``/api/computer/activity`` and draws an overlay on
the app being operated while a run uses it; its stop control lands in
``stop``, which cancels that run.
"""

import threading
import time
from typing import Any, Dict, Optional

WAIT_MAX = 25.0


class Activity:
    def __init__(self):
        self._cond = threading.Condition()
        self._seq = 0
        self._state: Dict[str, Any] = {"active": False}
        self._cancel: Optional[threading.Event] = None
        self._owner = None

    def _publish(self, state: Dict[str, Any]):
        with self._cond:
            self._seq += 1
            self._state = {**state, "at": time.time()}
            self._cond.notify_all()

    def step(self, owner, cancel_event: Optional[threading.Event], app: str, action: str,
             target: str = "", point=None, frame=None):
        """``owner``'s run is about to do ``action`` in ``app``; ``point`` and ``frame`` are screen points."""
        with self._cond:
            self._owner = owner
            self._cancel = cancel_event
        self._publish({
            "active": True, "app": app, "action": action, "target": target,
            "point": [round(v) for v in point] if point else None,
            "frame": [round(v) for v in frame] if frame else None,
        })

    def end(self, owner=None):
        """Hide the overlay once the run showing it is over; ``None`` ends whichever it is."""
        with self._cond:
            if owner is not None and owner != self._owner:
                return
            self._owner = None
            self._cancel = None
            if not self._state.get("active"):
                return
        self._publish({"active": False})

    def stop(self) -> bool:
        """The user asked to stop: cancel the run operating the computer, if one is."""
        with self._cond:
            cancel = self._cancel
        if cancel is None:
            return False
        cancel.set()
        self.end()
        return True

    def wait(self, since: int, timeout: float) -> Dict[str, Any]:
        """The state once it differs from ``since``, or as it stands after ``timeout`` seconds.
        A ``since`` from before a restart differs at once."""
        timeout = max(0.0, min(float(timeout), WAIT_MAX))
        with self._cond:
            end = time.monotonic() + timeout
            while self._seq == since:
                left = end - time.monotonic()
                if left <= 0:
                    break
                self._cond.wait(left)
            return {"seq": self._seq, **self._state}


activity = Activity()
