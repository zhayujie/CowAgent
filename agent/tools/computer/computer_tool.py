import importlib.util
import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, Optional

from agent.guest.contacts import is_admin_turn
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.computer.activity import activity
from common.deployment import is_desktop, is_mobile
from common.log import logger

ACTIONS = ("open", "screen", "click", "type", "key", "scroll", "screenshot")
TEXT_LIMIT = 2000
SCREEN_LIMIT = 9000
# After a step the window is read until it settles: changed, then the same on two reads in a
# row; or unchanged after REACT_S; or whatever it shows after SETTLE_CAP_S, as a window with a
# running animation never stays the same.
POLL_S = 0.1
REACT_S = 0.35
SETTLE_CAP_S = 1.2
# Screenshots older than this are deleted when a new one is taken.
SHOT_KEEP_S = 3600
OPEN_WAIT_S = 8.0
# A screenshot's long edge, in pixels. Larger ones are shrunk on the model's side, and the
# point it reads off would no longer be the point it clicks.
SHOT_MAX = 1400

_ERRORS = {
    "no_access": "CowAgent is not allowed to operate apps yet. macOS has asked the user; tell them to turn on "
                 "{host} in System Settings > Privacy & Security > Accessibility, then try again; if it is "
                 "already on, quit and reopen {host}.",
    "no_capture": "CowAgent is not allowed to capture the screen. Tell the user to turn on {host} in System "
                  "Settings > Privacy & Security > Screen & System Audio Recording (Screen Recording on older "
                  "macOS) and reopen {host}; until then, work from "
                  "the element list.",
    "no_target": "No app is open to operate. Open one by name first.",
    "system_prompt": "That is a system permission or password prompt. Do not answer it: tell the user it is "
                     "waiting for them.",
    "elevated": "That app runs as administrator, so it cannot be operated from here. Ask the user to do this "
                "step themselves.",
    "not_front": "The app could not be brought to the front, so nothing was done. Open it again, or ask the "
                 "user to bring it up.",
    "no_app": "No app with that name is installed.",
    "not_opened": "The app did not come to the front. Try open again, or ask the user to bring it up.",
    "in_tray": "The app is running in the tray, and only the user can bring its window back from there. "
               "Ask them to open it from its tray icon, then open it again.",
    "no_window": "The app has no open window.",
    "no_element": "There is no such element on the last screen. Read the screen again for current numbers.",
    "password_field": "That is a password field: ask the user to fill it in themselves.",
    "no_shot": "x/y refer to the last screenshot, and there is none. Take one first.",
    "outside_shot": "That point is outside the last screenshot.",
    "escape": "Escape is how the user stops you, so it is not sent. Close the dialog with its Cancel or close "
              "button instead.",
    "bad_keys": "Unknown keys. Use names like \"enter\", \"tab\", \"down\", \"cmd+a\" or \"cmd+shift+t\".",
    "cancelled": "Stopped by the user.",
}


class _State:
    """The app being operated and what was last read from it. One computer, one operator at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.app = None
        self.app_name = ""
        self.snapshot = None
        self.shot_frame = None
        self.shot_scale = 1.0
        self.prompted_at = 0.0
        self.apps_warmed = False

    def set_app(self, system, pid: int, name: str):
        refusal = system.refusal_for(pid)
        if refusal:
            raise _Refusal(refusal)
        if self.app is not None and self.app.pid == pid:
            if name:
                self.app_name = name
            return
        self.drop_snapshot()
        if self.app is not None:
            self.app.close()
        self.app = system.AppHandle(pid)
        self.app_name = name
        self.shot_frame = None

    def drop_snapshot(self):
        if self.snapshot is not None:
            self.snapshot.release()
            self.snapshot = None


_state = _State()


_PLATFORMS = ("darwin", "win32")


def _system():
    if sys.platform == "win32":
        from agent.tools.computer import windows
        return windows
    from agent.tools.computer import macos
    return macos


class Computer(BaseTool):
    name: str = "computer"
    description: str = (
        "Operate apps on the user's computer through their windows, one step at a time. Use it when the user "
        "wants something done in a desktop app. open brings an app to the front by name; screen reads the app "
        "in front. Every step returns the app's window, which lists its elements by number: click, type into or "
        "scroll them; key presses keys or shortcuts such as \"enter\" or \"cmd+l\". When the list lacks "
        "something, take a screenshot of the window; click then takes x/y in its pixels. The user watches "
        "every step and can stop you at any time. Ask before sending messages, deleting, paying or anything "
        "else hard to undo, unless the user asked for exactly that."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "app": {"type": "string", "description": "open: the app's name, e.g. \"Notes\"."},
            "element": {"type": "integer", "description": "click / type / scroll: the element's number from "
                        "the last screen; type without it goes to the focused element."},
            "text": {"type": "string", "description": "type: the text to enter; into an element, it replaces "
                     "what the field holds."},
            "keys": {"type": "string", "description": "key: e.g. \"enter\", \"tab\", \"cmd+a\"."},
            "x": {"type": "number", "description": "click: x in the last screenshot's pixels."},
            "y": {"type": "number", "description": "click: y in the last screenshot's pixels."},
            "double": {"type": "boolean", "description": "click: double-click."},
            "direction": {"type": "string", "enum": ["down", "up"], "description": "scroll: default down."},
        },
        "required": ["action"],
    }

    def is_available(self) -> bool:
        if sys.platform not in _PLATFORMS or is_mobile():
            return False
        if sys.platform == "win32" and importlib.util.find_spec("comtypes") is None:
            return False
        if self._by_admin() is False:
            return False
        if sys.platform == "win32" and not _state.apps_warmed:
            # The first open would otherwise wait seconds for the Start menu to be read.
            _state.apps_warmed = True
            try:
                _system().warm_apps()
            except Exception as e:
                logger.debug(f"[Computer] Could not read the installed apps ahead: {e}")
        return True

    def _by_admin(self) -> Optional[bool]:
        """Whether the current turn comes from an admin, or from a task one set up; None before any turn."""
        turn = getattr(getattr(self, "context", None), "_current_context", None)
        if turn is None:
            return None
        return is_admin_turn(turn)

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.fail(f"Error: action must be one of {', '.join(ACTIONS)}.")
        if sys.platform not in _PLATFORMS:
            return ToolResult.fail("Error: Operating apps is only available on macOS and Windows.")
        system = _system()
        if not system.accessibility_granted():
            now = time.monotonic()
            if now - _state.prompted_at > 30:
                _state.prompted_at = now
                system.accessibility_granted(prompt=True)
            return _fail("no_access")
        with _state.lock:
            if self.is_cancelled():
                return _fail("cancelled")
            try:
                return getattr(self, f"_do_{action}")(system, args)
            except _Refusal as refusal:
                return _fail(refusal.code)

    def run_end(self, final_response: str, cancelled: bool) -> None:
        activity.end(self._owner())

    def _owner(self) -> str:
        return str(getattr(getattr(self, "model", None), "session_id", "") or id(self))

    # -- actions ---------------------------------------------------------------

    def _do_open(self, system, args) -> ToolResult:
        name = str(args.get("app") or "").strip()[:80]
        if not name:
            return ToolResult.fail("Error: open needs the app's name.")
        found = system.find_app(name)
        if not found:
            raise _Refusal("no_app")
        app, label = found
        # What was read from the app before no longer applies, its window frame included.
        _state.drop_snapshot()
        self._announce(label, "open", label)
        tray = system.in_tray(app)
        if tray and not system.starts_from_shortcut(app):
            raise _Refusal("in_tray")
        before = system.front_app()
        if not system.launch(app):
            raise _Refusal("not_opened")
        deadline = time.monotonic() + OPEN_WAIT_S
        pid = None
        while time.monotonic() < deadline:
            if self.is_cancelled():
                raise _Refusal("cancelled")
            if tray:
                # The copy in the tray brings its window back, wherever it lands.
                if system.has_window(tray):
                    pid = tray
                    break
            else:
                front = system.front_app()
                matches = system.app_matches(front[0], app) if front else False
                # None: the app cannot be told from its process, so the one that just came up is taken.
                if matches or (matches is None and front != before):
                    pid = front[0]
                    label = front[1] or label
                    break
            time.sleep(0.2)
        if tray:
            # The start may also open a second copy, not the one the user works in.
            system.close_other_copies(tray)
            if pid is None:
                raise _Refusal("in_tray")
        elif pid is None:
            pid = system.running_app(app)
        if pid is None:
            raise _Refusal("not_opened")
        _state.set_app(system, pid, label)
        _state.app.activate()
        return self._screen(system, f"Opened {label}.", settle=True)

    def _do_screen(self, system, args) -> ToolResult:
        self._target(system)
        return self._screen(system, "")

    def _do_click(self, system, args) -> ToolResult:
        self._target(system)
        double = _flag(args.get("double"))
        if args.get("x") is not None and args.get("y") is not None:
            point = self._shot_point(args)
            self._announce(_state.app_name, "click", "", point)
            self._front(system)
            system.click_at(*point, double=double)
            return self._screen(system, f"Clicked at ({args.get('x')}, {args.get('y')}).", settle=True)
        node = self._element(args)
        self._announce(_state.app_name, "click", node.label, node.center)
        self._front(system)
        if double or not system.press(node):
            system.click_at(*node.center, double=double)
        return self._screen(system, f"Clicked {system.describe(node)}.", settle=True)

    def _do_type(self, system, args) -> ToolResult:
        self._target(system)
        text = str(args.get("text") or "")[:TEXT_LIMIT]
        if not text:
            return ToolResult.fail("Error: type needs the text to enter.")
        node = self._element(args) if args.get("element") is not None else None
        if node is not None and node.subrole == "AXSecureTextField":
            raise _Refusal("password_field")
        self._announce(_state.app_name, "type", text[:40], node.center if node else None)
        self._front(system)
        if node is not None:
            if not system.focus(node.ref):
                system.click_at(*node.center)
            time.sleep(0.15)
            if isinstance(node.value, str) and node.value:
                system.press_keys(*system.parse_keys("cmd+a"))
        system.type_text(text)
        return self._screen(system, f"Typed {len(text)} characters.", settle=True)

    def _do_key(self, system, args) -> ToolResult:
        self._target(system)
        combo = str(args.get("keys") or "").strip()
        parsed = system.parse_keys(combo)
        if parsed is None:
            raise _Refusal("bad_keys")
        # The desktop app takes Esc to stop the run while it operates an app.
        if is_desktop() and parsed == system.parse_keys("escape"):
            raise _Refusal("escape")
        self._announce(_state.app_name, "key", combo)
        self._front(system)
        system.press_keys(*parsed)
        return self._screen(system, f"Pressed {combo}.", settle=True)

    def _do_scroll(self, system, args) -> ToolResult:
        self._target(system)
        down = str(args.get("direction") or "down").lower() != "up"
        if args.get("element") is not None:
            node = self._element(args)
            frame = node.frame
        else:
            frame = (_state.snapshot.window_frame if _state.snapshot else None) or self._window_frame(system)
        x, y, w, h = frame
        center = (x + w / 2, y + h / 2)
        self._announce(_state.app_name, "scroll", "down" if down else "up", center)
        self._front(system)
        system.scroll_at(*center, int(max(200, h * 0.6)) * (1 if down else -1))
        return self._screen(system, f"Scrolled {'down' if down else 'up'}.", settle=True)

    def _do_screenshot(self, system, args) -> ToolResult:
        self._target(system)
        if not system.screen_capture_granted(prompt=True):
            raise _Refusal("no_capture")
        frame = self._window_frame(system)
        self._announce(_state.app_name, "look", "", None)
        folder = os.path.join(self.cwd or os.getcwd(), "tmp")
        os.makedirs(folder, exist_ok=True)
        _drop_old_shots(folder)
        path = os.path.join(folder, f"screen_{uuid.uuid4().hex[:8]}.png")
        if not system.capture_region(path, frame):
            return ToolResult.fail("Error: The screenshot could not be taken.")
        width, height = _shrink(path, frame)
        _state.shot_frame = frame
        _state.shot_scale = width / frame[2] if frame[2] else 1.0
        return ToolResult.success(
            f"Screenshot of {_state.app_name} saved to: {path}\n"
            f"{width}x{height} pixels: click with x/y in these pixels.",
            image=path,
        )

    # -- helpers ---------------------------------------------------------------

    def _target(self, system):
        """The app being operated, picking the one in front when none is yet."""
        if _state.app is not None and system.app_alive(_state.app.pid):
            return
        front = system.front_app()
        if front is None:
            raise _Refusal("no_target")
        _state.set_app(system, front[0], front[1])

    def _element(self, args):
        try:
            number = int(args.get("element"))
        except (TypeError, ValueError):
            raise _Refusal("no_element")
        nodes = _state.snapshot.nodes if _state.snapshot else []
        if number < 1 or number > len(nodes):
            raise _Refusal("no_element")
        return nodes[number - 1]

    def _window_frame(self, system):
        frame = system.window_frame(_state.app)
        if not frame:
            raise _Refusal("no_window")
        return frame

    def _shot_point(self, args):
        frame = _state.shot_frame
        if frame is None:
            raise _Refusal("no_shot")
        scale = _state.shot_scale or 1.0
        x, y = float(args.get("x")) / scale, float(args.get("y")) / scale
        if x < 0 or y < 0 or x > frame[2] or y > frame[3]:
            raise _Refusal("outside_shot")
        return frame[0] + x, frame[1] + y

    def _announce(self, app: str, action: str, target: str = "", point=None, frame=None):
        if frame is None and _state.snapshot is not None:
            frame = _state.snapshot.window_frame
        activity.step(self._owner(), getattr(self, "cancel_event", None), app, action, target, point, frame)

    def _front(self, system):
        """Bring the app being operated to the front, where clicks and keys land, or refuse:
        anything sent while another app is in front would land in that app."""
        if self._in_front(system):
            return
        _state.app.activate()
        for _ in range(10):
            time.sleep(0.1)
            if self._in_front(system):
                return
        raise _Refusal("not_front")

    def _in_front(self, system) -> bool:
        front = system.front_app()
        return _state.app.is_front() and front is not None and front[0] == _state.app.pid

    def _screen(self, system, lead: str, settle: bool = False) -> ToolResult:
        """Read the app's window again, once it settles after a step. Another app that came to the
        front is only named, never taken over: it may be the user's own work, or a prompt that is
        theirs to answer."""
        if settle:
            before = _signature(_state.snapshot)
            _state.drop_snapshot()
            _state.snapshot = self._settled(system, before)
        if self.is_cancelled():
            raise _Refusal("cancelled")
        front = system.front_app()
        if front and front[0] != _state.app.pid:
            if system.is_system_prompt(front[0]):
                note = f"A system prompt is now in front ({front[1]}); it is waiting for the user."
            else:
                note = f"{front[1]} is now in front; open it to operate it."
            lead = f"{lead}\n{note}" if lead else note
        if not settle:
            _state.drop_snapshot()
            _state.snapshot = system.read_snapshot(_state.app)
        if len(_state.snapshot.nodes) < 3:
            # A Chromium app builds its tree a moment after first being asked.
            _state.drop_snapshot()
            time.sleep(0.5)
            _state.snapshot = system.read_snapshot(_state.app)
        snap = _state.snapshot
        self._announce(_state.app_name, "look", frame=snap.window_frame)
        return ToolResult.success(_format(system, snap, lead))

    def _settled(self, system, before):
        """The window once it settles after a step; ``before`` is its signature from before the
        step, None when there is none to compare with."""
        start = time.monotonic()
        time.sleep(POLL_S)
        snap = system.read_snapshot(_state.app)
        cost = time.monotonic() - start - POLL_S
        last = _signature(snap)
        changed = before is None or last != before
        while not self.is_cancelled():
            elapsed = time.monotonic() - start
            # A large window takes long to read: no read that would end past the cap.
            if elapsed + POLL_S + cost >= SETTLE_CAP_S + POLL_S / 2 or (not changed and elapsed >= REACT_S):
                break
            time.sleep(POLL_S)
            snap.release()
            began = time.monotonic()
            snap = system.read_snapshot(_state.app)
            cost = time.monotonic() - began
            current = _signature(snap)
            if changed and current == last:
                break
            changed = changed or current != before
            last = current
        return snap


class _Refusal(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _host_app() -> str:
    if sys.platform != "darwin":
        return ""
    try:
        return _system().host_app()
    except Exception:
        return ""


def _flag(value) -> bool:
    """Read a boolean argument; a quoted "false" must not count as true."""
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1")
    return bool(value)


def _fail(code: str) -> ToolResult:
    # macOS grants these permissions to the app CowAgent runs in: its own, or the terminal it was started from.
    host = "CowAgent" if is_desktop() else _host_app() or "the terminal app CowAgent runs in"
    return ToolResult.fail(f"Error: {_ERRORS[code].replace('{host}', host)}")


def _signature(snap):
    """What a read of the window shows, to tell whether the window changed between two reads."""
    if snap is None:
        return None
    return snap.window_title, snap.window_frame, tuple(
        (node.role, node.label, node.value if isinstance(node.value, (str, int, float)) else None,
         tuple(round(v) for v in node.frame) if node.frame else None, node.focused)
        for node in snap.nodes
    )


_WINDOW_BUTTONS = frozenset({"AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"})


def _format(system, snap, lead: str) -> str:
    lines = []
    if lead:
        lines.append(lead)
    title = f' — window "{snap.window_title}"' if snap.window_title else ""
    lines.append(f"App: {_state.app_name}{title}")
    others = system.other_apps(_state.app.pid)
    if others:
        lines.append("Other open apps: " + ", ".join(others))
    if snap.window_frame is None and not snap.nodes:
        lines.append("The app has no open window.")
        return "\n".join(lines)
    unreadable = "Nothing in this window can be read. Take a screenshot to look at it."
    if not snap.nodes:
        lines.append(unreadable)
        return "\n".join(lines)
    if all(node.subrole in _WINDOW_BUTTONS for node in snap.nodes):
        lines.append(unreadable)
    size = sum(len(line) + 1 for line in lines)
    shown = 0
    for index, node in enumerate(snap.nodes, 1):
        line = f"[{index}] {system.describe(node)}"
        if size + len(line) > SCREEN_LIMIT:
            break
        lines.append(line)
        size += len(line) + 1
        shown += 1
    if shown < len(snap.nodes) or snap.truncated:
        lines.append("(More of the window is not listed; scroll, or take a screenshot.)")
    return "\n".join(lines)


def _drop_old_shots(folder: str):
    cutoff = time.time() - SHOT_KEEP_S
    for entry in os.scandir(folder):
        if entry.name.startswith("screen_") and entry.name.endswith(".png"):
            try:
                if entry.stat().st_mtime < cutoff:
                    os.remove(entry.path)
            except OSError:
                pass


def _shrink(path: str, frame) -> tuple:
    """Shrink a Retina capture to one pixel per screen point, or fewer for a window wider than
    SHOT_MAX, so that its pixels map back to the screen by a single scale."""
    scale = min(1.0, SHOT_MAX / max(frame[2], frame[3], 1))
    width, height = int(round(frame[2] * scale)), int(round(frame[3] * scale))
    try:
        from PIL import Image
        with Image.open(path) as img:
            if img.size != (width, height):
                img.resize((width, height), Image.LANCZOS).save(path)
    except Exception as e:
        logger.debug(f"[computer] Screenshot resize failed: {e}")
    return width, height
