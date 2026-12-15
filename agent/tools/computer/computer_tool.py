import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, Optional

from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.computer.activity import activity
from common.deployment import is_desktop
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
# Controls that do what a click would when pressed through accessibility, without the pointer.
_PRESSABLE = {"AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXLink",
              "AXDisclosureTriangle", "AXMenuItem", "AXMenuBarItem", "AXTab", "AXSwitch", "AXToggle"}

_ERRORS = {
    "no_access": "CowAgent is not allowed to operate apps yet. macOS has asked the user; tell them to turn on "
                 "CowAgent in System Settings > Privacy & Security > Accessibility, then try again.",
    "no_capture": "CowAgent is not allowed to capture the screen. Tell the user to turn on CowAgent in System "
                  "Settings > Privacy & Security > Screen Recording and reopen CowAgent; until then, work from "
                  "the element list.",
    "not_desktop": "Apps can only be operated from a chat in the desktop app on this computer.",
    "no_target": "No app is open to operate. Open one by name first.",
    "system_prompt": "That is a system permission or password prompt. Do not answer it: tell the user it is "
                     "waiting for them.",
    "not_front": "The app could not be brought to the front, so nothing was done. Open it again, or ask the "
                 "user to bring it up.",
    "no_app": "No app with that name is installed.",
    "not_opened": "The app did not come to the front. Try open again, or ask the user to bring it up.",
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

    def set_app(self, mac, pid: int, name: str):
        if mac.is_system_prompt(pid):
            raise _Refusal("system_prompt")
        if self.app is not None and self.app.pid == pid:
            if name:
                self.app_name = name
            return
        self.drop_snapshot()
        if self.app is not None:
            self.app.close()
        self.app = mac.AppHandle(pid)
        self.app_name = name
        self.shot_frame = None

    def drop_snapshot(self):
        if self.snapshot is not None:
            self.snapshot.release()
            self.snapshot = None


_state = _State()


def _mac():
    from agent.tools.computer import macos
    return macos


class Computer(BaseTool):
    name: str = "computer"
    description: str = (
        "Operate apps on the user's computer through their windows, one step at a time. Use it when the user "
        "wants something done in a desktop app. open brings an app to the front by name; screen reads the app "
        "in front. Every step returns the app's window, which lists its elements by number: click, type into or "
        "scroll them; key presses keys or shortcuts such as \"enter\" or \"cmd+l\". When the list lacks "
        "something, take a screenshot of the window; click then takes x/y in its pixels. The user watches every step and can stop you at any time. Ask before sending messages, "
        "deleting, paying or anything else hard to undo, unless the user asked for exactly that."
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
        if sys.platform != "darwin" or not is_desktop():
            return False
        # Only the user's own conversations: a chat channel may carry messages from anyone.
        if getattr(getattr(self, "model", None), "channel_type", None) != "web":
            return False
        return self._from_desktop_app() is not False

    def _from_desktop_app(self) -> Optional[bool]:
        """Whether the current turn was sent from the desktop app's window on this computer, rather
        than from a browser reaching the console over the network; None before any turn."""
        turn = getattr(getattr(self, "context", None), "_current_context", None)
        if turn is None:
            return None
        return bool(turn.get("from_desktop_app"))

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = str(args.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return ToolResult.fail(f"Error: action must be one of {', '.join(ACTIONS)}.")
        if sys.platform != "darwin":
            return ToolResult.fail("Error: Operating apps is only available on macOS for now.")
        if not self._from_desktop_app():
            return _fail("not_desktop")
        mac = _mac()
        if not mac.accessibility_granted():
            now = time.monotonic()
            if now - _state.prompted_at > 30:
                _state.prompted_at = now
                mac.accessibility_granted(prompt=True)
            return _fail("no_access")
        with _state.lock:
            if self.is_cancelled():
                return _fail("cancelled")
            try:
                return getattr(self, f"_do_{action}")(mac, args)
            except _Refusal as refusal:
                return _fail(refusal.code)

    def run_end(self, final_response: str, cancelled: bool) -> None:
        activity.end(self._owner())

    def _owner(self) -> str:
        return str(getattr(getattr(self, "model", None), "session_id", "") or id(self))

    # -- actions ---------------------------------------------------------------

    def _do_open(self, mac, args) -> ToolResult:
        name = str(args.get("app") or "").strip()[:80]
        if not name:
            return ToolResult.fail("Error: open needs the app's name.")
        bundle = mac.find_app_bundle(name)
        if not bundle:
            raise _Refusal("no_app")
        label = os.path.basename(bundle)[:-4]
        # What was read from the app before no longer applies, its window frame included.
        _state.drop_snapshot()
        self._announce(label, "open", label)
        if not mac.launch(bundle):
            raise _Refusal("not_opened")
        deadline = time.monotonic() + OPEN_WAIT_S
        pid = None
        while time.monotonic() < deadline:
            if self.is_cancelled():
                raise _Refusal("cancelled")
            front = mac.front_app()
            if front and mac.bundle_of(mac.process_path(front[0])) == bundle:
                pid = front[0]
                label = front[1] or label
                break
            time.sleep(0.2)
        if pid is None:
            pid = mac.running_pid(bundle)
        if pid is None:
            raise _Refusal("not_opened")
        _state.set_app(mac, pid, label)
        _state.app.activate()
        return self._screen(mac, f"Opened {label}.", settle=True)

    def _do_screen(self, mac, args) -> ToolResult:
        self._target(mac)
        return self._screen(mac, "")

    def _do_click(self, mac, args) -> ToolResult:
        self._target(mac)
        if args.get("x") is not None and args.get("y") is not None:
            point = self._shot_point(args)
            self._announce(_state.app_name, "click", "", point)
            self._front(mac)
            mac.click_at(*point, double=bool(args.get("double")))
            return self._screen(mac, f"Clicked at ({args.get('x')}, {args.get('y')}).", settle=True)
        node = self._element(args)
        self._announce(_state.app_name, "click", node.label, node.center)
        self._front(mac)
        done = False
        if not args.get("double") and node.role in _PRESSABLE and "AXPress" in mac.actions_of(node.ref):
            done = mac.perform(node.ref, "AXPress")
        if not done:
            mac.click_at(*node.center, double=bool(args.get("double")))
        return self._screen(mac, f"Clicked {mac.describe(node)}.", settle=True)

    def _do_type(self, mac, args) -> ToolResult:
        self._target(mac)
        text = str(args.get("text") or "")[:TEXT_LIMIT]
        if not text:
            return ToolResult.fail("Error: type needs the text to enter.")
        node = self._element(args) if args.get("element") is not None else None
        if node is not None and node.subrole == "AXSecureTextField":
            raise _Refusal("password_field")
        self._announce(_state.app_name, "type", text[:40], node.center if node else None)
        self._front(mac)
        if node is not None:
            if not mac.focus(node.ref):
                mac.click_at(*node.center)
            time.sleep(0.15)
            if isinstance(node.value, str) and node.value:
                mac.press_keys(*mac.parse_keys("cmd+a"))
        mac.type_text(text)
        return self._screen(mac, f"Typed {len(text)} characters.", settle=True)

    def _do_key(self, mac, args) -> ToolResult:
        self._target(mac)
        combo = str(args.get("keys") or "").strip()
        parsed = mac.parse_keys(combo)
        if parsed is None:
            raise _Refusal("bad_keys")
        if parsed == mac.parse_keys("escape"):
            raise _Refusal("escape")
        self._announce(_state.app_name, "key", combo)
        self._front(mac)
        mac.press_keys(*parsed)
        return self._screen(mac, f"Pressed {combo}.", settle=True)

    def _do_scroll(self, mac, args) -> ToolResult:
        self._target(mac)
        down = str(args.get("direction") or "down").lower() != "up"
        if args.get("element") is not None:
            node = self._element(args)
            frame = node.frame
        else:
            frame = (_state.snapshot.window_frame if _state.snapshot else None) or self._window_frame(mac)
        x, y, w, h = frame
        center = (x + w / 2, y + h / 2)
        self._announce(_state.app_name, "scroll", "down" if down else "up", center)
        self._front(mac)
        mac.scroll_at(*center, int(max(200, h * 0.6)) * (1 if down else -1))
        return self._screen(mac, f"Scrolled {'down' if down else 'up'}.", settle=True)

    def _do_screenshot(self, mac, args) -> ToolResult:
        self._target(mac)
        if not mac.screen_capture_granted(prompt=True):
            raise _Refusal("no_capture")
        frame = self._window_frame(mac)
        self._announce(_state.app_name, "look", "", None)
        folder = os.path.join(self.cwd or os.getcwd(), "tmp")
        os.makedirs(folder, exist_ok=True)
        _drop_old_shots(folder)
        path = os.path.join(folder, f"screen_{uuid.uuid4().hex[:8]}.png")
        if not mac.capture_region(path, frame):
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

    def _target(self, mac):
        """The app being operated, picking the one in front when none is yet."""
        if _state.app is not None and mac.process_path(_state.app.pid):
            return
        front = mac.front_app()
        if front is None:
            raise _Refusal("no_target")
        _state.set_app(mac, front[0], front[1])

    def _element(self, args):
        try:
            number = int(args.get("element"))
        except (TypeError, ValueError):
            raise _Refusal("no_element")
        nodes = _state.snapshot.nodes if _state.snapshot else []
        if number < 1 or number > len(nodes):
            raise _Refusal("no_element")
        return nodes[number - 1]

    def _window_frame(self, mac):
        window = _state.app.window()
        if not window:
            raise _Refusal("no_window")
        try:
            position = mac.get_attribute(window, "AXPosition")
            size = mac.get_attribute(window, "AXSize")
        finally:
            mac.CFRelease(window)
        if not position or not size:
            raise _Refusal("no_window")
        return position[0], position[1], size[0], size[1]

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

    def _front(self, mac):
        """Bring the app being operated to the front, where clicks and keys land, or refuse:
        anything sent while another app is in front would land in that app."""
        if self._in_front(mac):
            return
        _state.app.activate()
        for _ in range(10):
            time.sleep(0.1)
            if self._in_front(mac):
                return
        raise _Refusal("not_front")

    def _in_front(self, mac) -> bool:
        front = mac.front_app()
        return _state.app.is_front() and front is not None and front[0] == _state.app.pid

    def _screen(self, mac, lead: str, settle: bool = False) -> ToolResult:
        """Read the app's window again, once it settles after a step. Another app that came to the
        front is only named, never taken over: it may be the user's own work, or a prompt that is
        theirs to answer."""
        if settle:
            before = _signature(_state.snapshot)
            _state.drop_snapshot()
            _state.snapshot = self._settled(mac, before)
        if self.is_cancelled():
            raise _Refusal("cancelled")
        front = mac.front_app()
        if front and front[0] != _state.app.pid:
            if mac.is_system_prompt(front[0]):
                note = f"A system prompt is now in front ({front[1]}); it is waiting for the user."
            else:
                note = f"{front[1]} is now in front; open it to operate it."
            lead = f"{lead}\n{note}" if lead else note
        if not settle:
            _state.drop_snapshot()
            _state.snapshot = mac.read_snapshot(_state.app)
        if len(_state.snapshot.nodes) < 3:
            # A Chromium app builds its tree a moment after first being asked.
            _state.drop_snapshot()
            time.sleep(0.5)
            _state.snapshot = mac.read_snapshot(_state.app)
        snap = _state.snapshot
        self._announce(_state.app_name, "look", frame=snap.window_frame)
        return ToolResult.success(_format(mac, snap, lead))

    def _settled(self, mac, before):
        """The window once it settles after a step; ``before`` is its signature from before the
        step, None when there is none to compare with."""
        start = time.monotonic()
        time.sleep(POLL_S)
        snap = mac.read_snapshot(_state.app)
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
            snap = mac.read_snapshot(_state.app)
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


def _fail(code: str) -> ToolResult:
    return ToolResult.fail(f"Error: {_ERRORS[code]}")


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


def _format(mac, snap, lead: str) -> str:
    lines = []
    if lead:
        lines.append(lead)
    title = f' — window "{snap.window_title}"' if snap.window_title else ""
    lines.append(f"App: {_state.app_name}{title}")
    others = mac.other_apps(_state.app.pid)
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
        line = f"[{index}] {mac.describe(node)}"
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
