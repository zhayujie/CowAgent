"""Reading and operating macOS apps through the accessibility API.

Plain ctypes over CoreFoundation, ApplicationServices and CoreGraphics, so the
bundled backend needs no extra packages. The backend runs as a child of the
desktop app, and macOS attributes its Accessibility and Screen Recording access
to that app, so the user grants them to CowAgent once.
"""

import ctypes
import os
import subprocess
import time
from ctypes import POINTER, Structure, byref, c_bool, c_char_p, c_double, c_float, c_int32, c_int64, \
    c_long, c_uint16, c_uint32, c_uint64, c_ulong, c_void_p
from typing import Any, Dict, List, Optional, Tuple

_FRAMEWORKS = "/System/Library/Frameworks/"
_cf = ctypes.cdll.LoadLibrary(_FRAMEWORKS + "CoreFoundation.framework/CoreFoundation")
_ax = ctypes.cdll.LoadLibrary(_FRAMEWORKS + "ApplicationServices.framework/ApplicationServices")
_cg = ctypes.cdll.LoadLibrary(_FRAMEWORKS + "CoreGraphics.framework/CoreGraphics")
_libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")


class CGPoint(Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


class CGSize(Structure):
    _fields_ = [("width", c_double), ("height", c_double)]


class CGRect(Structure):
    _fields_ = [("origin", CGPoint), ("size", CGSize)]


def _sig(lib, name, restype, *argtypes):
    fn = getattr(lib, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


_UTF8 = 0x08000100
CFRelease = _sig(_cf, "CFRelease", None, c_void_p)
CFRetain = _sig(_cf, "CFRetain", c_void_p, c_void_p)
CFEqual = _sig(_cf, "CFEqual", c_bool, c_void_p, c_void_p)
CFGetTypeID = _sig(_cf, "CFGetTypeID", c_ulong, c_void_p)
CFStringCreateWithCString = _sig(_cf, "CFStringCreateWithCString", c_void_p, c_void_p, c_char_p, c_uint32)
CFStringGetLength = _sig(_cf, "CFStringGetLength", c_long, c_void_p)
CFStringGetMaximumSizeForEncoding = _sig(_cf, "CFStringGetMaximumSizeForEncoding", c_long, c_long, c_uint32)
CFStringGetCString = _sig(_cf, "CFStringGetCString", c_bool, c_void_p, c_char_p, c_long, c_uint32)
CFAttributedStringGetString = _sig(_cf, "CFAttributedStringGetString", c_void_p, c_void_p)
CFArrayCreate = _sig(_cf, "CFArrayCreate", c_void_p, c_void_p, POINTER(c_void_p), c_long, c_void_p)
CFArrayGetCount = _sig(_cf, "CFArrayGetCount", c_long, c_void_p)
CFArrayGetValueAtIndex = _sig(_cf, "CFArrayGetValueAtIndex", c_void_p, c_void_p, c_long)
CFDictionaryCreate = _sig(_cf, "CFDictionaryCreate", c_void_p, c_void_p, POINTER(c_void_p),
                          POINTER(c_void_p), c_long, c_void_p, c_void_p)
CFDictionaryGetValue = _sig(_cf, "CFDictionaryGetValue", c_void_p, c_void_p, c_void_p)
CFBooleanGetValue = _sig(_cf, "CFBooleanGetValue", c_bool, c_void_p)
CFNumberGetValue = _sig(_cf, "CFNumberGetValue", c_bool, c_void_p, c_long, c_void_p)
_STRING_TYPE = _sig(_cf, "CFStringGetTypeID", c_ulong)()
_ATTRIBUTED_TYPE = _sig(_cf, "CFAttributedStringGetTypeID", c_ulong)()
_ARRAY_TYPE = _sig(_cf, "CFArrayGetTypeID", c_ulong)()
_BOOL_TYPE = _sig(_cf, "CFBooleanGetTypeID", c_ulong)()
_NUMBER_TYPE = _sig(_cf, "CFNumberGetTypeID", c_ulong)()
_ARRAY_CALLBACKS = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeArrayCallBacks"))
_DICT_KEY_CALLBACKS = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeDictionaryKeyCallBacks"))
_DICT_VALUE_CALLBACKS = ctypes.addressof(c_void_p.in_dll(_cf, "kCFTypeDictionaryValueCallBacks"))
_TRUE = c_void_p.in_dll(_cf, "kCFBooleanTrue").value
_FALSE = c_void_p.in_dll(_cf, "kCFBooleanFalse").value

AXIsProcessTrusted = _sig(_ax, "AXIsProcessTrusted", c_bool)
AXIsProcessTrustedWithOptions = _sig(_ax, "AXIsProcessTrustedWithOptions", c_bool, c_void_p)
AXUIElementCreateApplication = _sig(_ax, "AXUIElementCreateApplication", c_void_p, c_int32)
AXUIElementCopyAttributeValue = _sig(_ax, "AXUIElementCopyAttributeValue", c_int32, c_void_p, c_void_p,
                                     POINTER(c_void_p))
AXUIElementCopyMultipleAttributeValues = _sig(_ax, "AXUIElementCopyMultipleAttributeValues", c_int32,
                                              c_void_p, c_void_p, c_uint32, POINTER(c_void_p))
AXUIElementSetAttributeValue = _sig(_ax, "AXUIElementSetAttributeValue", c_int32, c_void_p, c_void_p, c_void_p)
AXUIElementCopyActionNames = _sig(_ax, "AXUIElementCopyActionNames", c_int32, c_void_p, POINTER(c_void_p))
AXUIElementPerformAction = _sig(_ax, "AXUIElementPerformAction", c_int32, c_void_p, c_void_p)
AXUIElementSetMessagingTimeout = _sig(_ax, "AXUIElementSetMessagingTimeout", c_int32, c_void_p, c_float)
_AX_ELEMENT_TYPE = _sig(_ax, "AXUIElementGetTypeID", c_ulong)()
_AX_VALUE_TYPE = _sig(_ax, "AXValueGetTypeID", c_ulong)()
AXValueGetType = _sig(_ax, "AXValueGetType", c_uint32, c_void_p)
AXValueGetValue = _sig(_ax, "AXValueGetValue", c_bool, c_void_p, c_uint32, c_void_p)
_AX_PROMPT = c_void_p.in_dll(_ax, "kAXTrustedCheckOptionPrompt").value

CGEventCreateMouseEvent = _sig(_cg, "CGEventCreateMouseEvent", c_void_p, c_void_p, c_uint32, CGPoint, c_uint32)
CGEventCreateKeyboardEvent = _sig(_cg, "CGEventCreateKeyboardEvent", c_void_p, c_void_p, c_uint16, c_bool)
CGEventCreateScrollWheelEvent2 = _sig(_cg, "CGEventCreateScrollWheelEvent2", c_void_p, c_void_p, c_uint32,
                                      c_uint32, c_int32, c_int32, c_int32)
CGEventKeyboardSetUnicodeString = _sig(_cg, "CGEventKeyboardSetUnicodeString", None, c_void_p, c_ulong,
                                       POINTER(c_uint16))
CGEventSetFlags = _sig(_cg, "CGEventSetFlags", None, c_void_p, c_uint64)
CGEventSetIntegerValueField = _sig(_cg, "CGEventSetIntegerValueField", None, c_void_p, c_uint32, c_int64)
CGEventPost = _sig(_cg, "CGEventPost", None, c_uint32, c_void_p)
CGWindowListCopyWindowInfo = _sig(_cg, "CGWindowListCopyWindowInfo", c_void_p, c_uint32, c_uint32)
CGRectMakeWithDictionaryRepresentation = _sig(_cg, "CGRectMakeWithDictionaryRepresentation", c_bool, c_void_p,
                                              POINTER(CGRect))
CGPreflightScreenCaptureAccess = _sig(_cg, "CGPreflightScreenCaptureAccess", c_bool)
CGRequestScreenCaptureAccess = _sig(_cg, "CGRequestScreenCaptureAccess", c_bool)
_WINDOW_OWNER_PID = c_void_p.in_dll(_cg, "kCGWindowOwnerPID").value
_WINDOW_OWNER_NAME = c_void_p.in_dll(_cg, "kCGWindowOwnerName").value
_WINDOW_LAYER = c_void_p.in_dll(_cg, "kCGWindowLayer").value
_WINDOW_BOUNDS = c_void_p.in_dll(_cg, "kCGWindowBounds").value
proc_pidpath = _sig(_libc, "proc_pidpath", ctypes.c_int, ctypes.c_int, c_char_p, c_uint32)

_AX_OK = 0
_AX_API_DISABLED = -25211
_AX_POINT, _AX_SIZE, _AX_ERROR = 1, 2, 5
_NUMBER_DOUBLE = 13
_MOUSE_DOWN, _MOUSE_UP, _MOUSE_MOVED = 1, 2, 5
_CLICK_STATE = 1
_HID_TAP = 0
_SCROLL_PIXEL = 0
_ON_SCREEN, _NO_DESKTOP = 1 << 0, 1 << 4

_strings: Dict[str, int] = {}


def _cfstr(text: str) -> int:
    """A CFString for ``text``, kept for the life of the process: attribute and action names repeat."""
    ref = _strings.get(text)
    if ref is None:
        ref = CFStringCreateWithCString(None, text.encode("utf-8"), _UTF8)
        _strings[text] = ref
    return ref


def _to_str(ref) -> str:
    length = CFStringGetLength(ref)
    if length <= 0:
        return ""
    size = CFStringGetMaximumSizeForEncoding(length, _UTF8) + 1
    buf = ctypes.create_string_buffer(size)
    if not CFStringGetCString(ref, buf, size, _UTF8):
        return ""
    return buf.value.decode("utf-8", "replace")


_OPAQUE = object()


def _to_py(ref) -> Any:
    """A plain value for a borrowed CF reference; ``_OPAQUE`` for elements, arrays and the like."""
    if not ref:
        return None
    kind = CFGetTypeID(ref)
    if kind == _STRING_TYPE:
        return _to_str(ref)
    if kind == _ATTRIBUTED_TYPE:
        return _to_str(CFAttributedStringGetString(ref))
    if kind == _BOOL_TYPE:
        return bool(CFBooleanGetValue(ref))
    if kind == _NUMBER_TYPE:
        number = c_double()
        CFNumberGetValue(ref, _NUMBER_DOUBLE, byref(number))
        return number.value
    if kind == _AX_VALUE_TYPE:
        value_type = AXValueGetType(ref)
        if value_type == _AX_POINT:
            point = CGPoint()
            AXValueGetValue(ref, _AX_POINT, byref(point))
            return (point.x, point.y)
        if value_type == _AX_SIZE:
            size = CGSize()
            AXValueGetValue(ref, _AX_SIZE, byref(size))
            return (size.width, size.height)
        return None
    return _OPAQUE


def _array(ref) -> List[int]:
    if not ref or CFGetTypeID(ref) != _ARRAY_TYPE:
        return []
    return [CFArrayGetValueAtIndex(ref, i) for i in range(CFArrayGetCount(ref))]


def _cfarray(refs: List[int]) -> int:
    values = (c_void_p * len(refs))(*refs)
    return CFArrayCreate(None, values, len(refs), _ARRAY_CALLBACKS)


def _copy(element, attribute: str) -> Optional[int]:
    """An owned reference to an attribute's value, or None."""
    value = c_void_p()
    if AXUIElementCopyAttributeValue(element, _cfstr(attribute), byref(value)) != _AX_OK:
        return None
    return value.value


def get_attribute(element, attribute: str) -> Any:
    ref = _copy(element, attribute)
    if ref is None:
        return None
    try:
        value = _to_py(ref)
        return None if value is _OPAQUE else value
    finally:
        CFRelease(ref)


def set_attribute(element, attribute: str, value) -> bool:
    return AXUIElementSetAttributeValue(element, _cfstr(attribute), value) == _AX_OK


def focus(element) -> bool:
    return set_attribute(element, "AXFocused", _TRUE)


def actions_of(element) -> List[str]:
    names = c_void_p()
    if AXUIElementCopyActionNames(element, byref(names)) != _AX_OK or not names.value:
        return []
    try:
        return [_to_str(n) for n in _array(names.value)]
    finally:
        CFRelease(names.value)


def perform(element, action: str) -> bool:
    return AXUIElementPerformAction(element, _cfstr(action)) == _AX_OK


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

def accessibility_granted(prompt: bool = False) -> bool:
    """Whether this app may read and operate others; ``prompt`` has macOS ask the user."""
    if not prompt:
        return bool(AXIsProcessTrusted())
    keys = (c_void_p * 1)(_AX_PROMPT)
    values = (c_void_p * 1)(_TRUE)
    options = CFDictionaryCreate(None, keys, values, 1, _DICT_KEY_CALLBACKS, _DICT_VALUE_CALLBACKS)
    try:
        return bool(AXIsProcessTrustedWithOptions(options))
    finally:
        CFRelease(options)


def screen_capture_granted(prompt: bool = False) -> bool:
    if CGPreflightScreenCaptureAccess():
        return True
    if prompt:
        CGRequestScreenCaptureAccess()
    return False


# ---------------------------------------------------------------------------
# Apps and windows
# ---------------------------------------------------------------------------

def process_path(pid: int) -> str:
    buf = ctypes.create_string_buffer(4096)
    if proc_pidpath(pid, buf, 4096) <= 0:
        return ""
    return buf.value.decode("utf-8", "replace")


def bundle_of(path: str) -> str:
    """The outermost .app a binary lives in, or ''."""
    marker = path.find(".app/")
    return path[:marker + 4] if marker >= 0 else ""


def _own_bundle() -> str:
    """The app this backend ships in, or, in a source run, the desktop shell that started it."""
    import sys
    return bundle_of(os.path.realpath(sys.executable)) or bundle_of(process_path(os.getppid()))


_OWN = {"bundle": None}


def is_own_pid(pid: int) -> bool:
    if pid in (os.getpid(), os.getppid()):
        return True
    if _OWN["bundle"] is None:
        _OWN["bundle"] = _own_bundle()
    bundle = _OWN["bundle"]
    return bool(bundle) and bundle_of(process_path(pid)) == bundle


def visible_windows() -> List[Dict[str, Any]]:
    """Normal windows on screen, front to back: ``{pid, app, frame}``."""
    info = CGWindowListCopyWindowInfo(_ON_SCREEN | _NO_DESKTOP, 0)
    if not info:
        return []
    windows = []
    try:
        for entry in _array(info):
            if _to_py(CFDictionaryGetValue(entry, _WINDOW_LAYER)) != 0:
                continue
            pid = _to_py(CFDictionaryGetValue(entry, _WINDOW_OWNER_PID))
            if pid is None:
                continue
            rect = CGRect()
            bounds = CFDictionaryGetValue(entry, _WINDOW_BOUNDS)
            if not bounds or not CGRectMakeWithDictionaryRepresentation(bounds, byref(rect)):
                continue
            if rect.size.width < 40 or rect.size.height < 40:
                continue
            windows.append({
                "pid": int(pid),
                "app": _to_py(CFDictionaryGetValue(entry, _WINDOW_OWNER_NAME)) or "",
                "frame": (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height),
            })
    finally:
        CFRelease(info)
    return windows


def front_app(exclude_own: bool = True) -> Optional[Tuple[int, str]]:
    """The app whose window is in front, skipping this app's own windows."""
    for window in visible_windows():
        if exclude_own and is_own_pid(window["pid"]):
            continue
        return window["pid"], window["app"]
    return None


def other_apps(skip_pid: int, limit: int = 8) -> List[str]:
    names: List[str] = []
    for window in visible_windows():
        if window["pid"] == skip_pid or is_own_pid(window["pid"]) or not window["app"]:
            continue
        if window["app"] not in names:
            names.append(window["app"])
        if len(names) >= limit:
            break
    return names


def find_app_bundle(name: str) -> str:
    """The installed app called ``name``, by its file name or the name shown in Finder."""
    wanted = name.strip().lower().removesuffix(".app")
    if not wanted:
        return ""
    partial = ""
    for folder in _app_folders():
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for entry in entries:
            if not entry.endswith(".app"):
                continue
            stem = entry[:-4].lower()
            if stem == wanted:
                return os.path.join(folder, entry)
            if not partial and wanted in stem:
                partial = os.path.join(folder, entry)
    # Localized names ("微信" for WeChat.app) are only known to Spotlight.
    return _spotlight_app(name.strip(), exact=True) or partial or _spotlight_app(name.strip(), exact=False)


def _app_folders() -> List[str]:
    return ["/Applications", "/System/Applications", "/System/Applications/Utilities", "/Applications/Utilities",
            os.path.expanduser("~/Applications"), "/System/Library/CoreServices"]


def _spotlight_app(name: str, exact: bool) -> str:
    pattern = _mdquote(name) if exact else f"*{_mdquote(name)}*"
    query = f'kMDItemContentType == "com.apple.application-bundle" && kMDItemDisplayName == "{pattern}"cd'
    try:
        found = subprocess.run(["mdfind", query], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    # Only installed apps: not an app still sitting in Downloads, nor one inside another app.
    roots = tuple(folder + "/" for folder in _app_folders())
    paths = [p for p in found.splitlines()
             if p.endswith(".app") and p.startswith(roots) and ".app/" not in p[:-4]]
    paths.sort(key=lambda p: (p.count("/"), len(p)))
    return paths[0] if paths else ""


def _mdquote(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("*", "")


def launch(bundle_path: str) -> bool:
    try:
        return subprocess.run(["open", bundle_path], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def running_pid(bundle_path: str) -> Optional[int]:
    """A visible app process inside ``bundle_path``."""
    for window in visible_windows():
        if bundle_of(process_path(window["pid"])) == bundle_path:
            return window["pid"]
    return None


# ---------------------------------------------------------------------------
# Elements
# ---------------------------------------------------------------------------

_ATTRS = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPlaceholderValue",
          "AXPosition", "AXSize", "AXEnabled", "AXChildren")
_attrs_array: Dict[str, int] = {}


def _attributes(element) -> Optional[List[Any]]:
    """The attributes in ``_ATTRS`` in one round trip; children come back retained."""
    if "ref" not in _attrs_array:
        _attrs_array["ref"] = _cfarray([_cfstr(a) for a in _ATTRS])
    values = c_void_p()
    if AXUIElementCopyMultipleAttributeValues(element, _attrs_array["ref"], 0, byref(values)) != _AX_OK:
        return None
    if not values.value:
        return None
    try:
        out: List[Any] = []
        for i, ref in enumerate(_array(values.value)):
            if _ATTRS[i] == "AXChildren":
                out.append([CFRetain(c) for c in _array(ref)])
                continue
            value = _to_py(ref)
            out.append(None if value is _OPAQUE else value)
        return out
    finally:
        CFRelease(values.value)


class AppHandle:
    """An app's accessibility root. Holds its references until closed."""

    def __init__(self, pid: int):
        self.pid = pid
        self.element = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(self.element, 1.5)
        # Chromium and Electron apps build their tree only once an assistive app asks for it.
        set_attribute(self.element, "AXManualAccessibility", _TRUE)

    def close(self):
        if self.element:
            CFRelease(self.element)
            self.element = None

    def activate(self) -> bool:
        return set_attribute(self.element, "AXFrontmost", _TRUE)

    def is_front(self) -> bool:
        return bool(get_attribute(self.element, "AXFrontmost"))

    def window(self) -> Optional[int]:
        """An owned reference to the window the user works in."""
        for attribute in ("AXFocusedWindow", "AXMainWindow"):
            ref = _copy(self.element, attribute)
            if ref:
                return ref
        windows = _copy(self.element, "AXWindows")
        if not windows:
            return None
        try:
            items = _array(windows)
            return CFRetain(items[0]) if items else None
        finally:
            CFRelease(windows)

    def popups(self) -> List[int]:
        """Owned references to menus open on top of the app's windows."""
        children = _copy(self.element, "AXChildren")
        if not children:
            return []
        try:
            return [CFRetain(c) for c in _array(children) if get_attribute(c, "AXRole") == "AXMenu"]
        finally:
            CFRelease(children)

    def focused_element(self) -> Optional[int]:
        return _copy(self.element, "AXFocusedUIElement")


class Node:
    __slots__ = ("ref", "role", "subrole", "label", "value", "frame", "enabled", "focused", "depth")

    def __init__(self, ref, role, subrole, label, value, frame, enabled, depth):
        self.ref = ref
        self.role = role
        self.subrole = subrole
        self.label = label
        self.value = value
        self.frame = frame
        self.enabled = enabled
        self.focused = False
        self.depth = depth

    @property
    def center(self) -> Tuple[float, float]:
        x, y, w, h = self.frame
        return x + w / 2, y + h / 2


# Controls a person acts on: listed with whatever text they carry, and they absorb the
# text inside them so it is not listed a second time.
_CONTROLS = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXComboBox",
    "AXTextField", "AXTextArea", "AXSlider", "AXIncrementor", "AXLink", "AXDisclosureTriangle",
    "AXMenuItem", "AXMenuBarItem", "AXColorWell", "AXDateField", "AXRow", "AXTab",
    "AXSegmentedControl", "AXSearchField", "AXSwitch", "AXToggle",
}
_TEXT_ROLES = {"AXStaticText", "AXHeading"}
_ROW_PARTS = {"AXCell", "AXTextField", "AXTextArea", "AXImage", "AXGroup"}
_SKIP_ROLES = {"AXScrollBar", "AXValueIndicator", "AXGrowArea", "AXRuler", "AXUnknown"}
_FIELD_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
LABEL_LIMIT = 80


class Snapshot:
    """The elements of an app's front window, numbered from 1, with references held."""

    def __init__(self):
        self.nodes: List[Node] = []
        self.window_title = ""
        self.window_frame: Optional[Tuple[float, float, float, float]] = None
        self.truncated = False
        self._refs: List[int] = []

    def release(self):
        for ref in self._refs:
            CFRelease(ref)
        self._refs = []
        self.nodes = []

    def keep(self, ref: int) -> int:
        self._refs.append(ref)
        return ref


def _clip(text: Any, limit: int = LABEL_LIMIT) -> str:
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _visible(frame, bounds) -> bool:
    if frame is None:
        return False
    x, y, w, h = frame
    if w < 2 or h < 2:
        return False
    if bounds is None:
        return True
    bx, by, bw, bh = bounds
    return x < bx + bw and x + w > bx and y < by + bh and y + h > by


def read_snapshot(app: AppHandle, max_nodes: int = 600, max_visits: int = 3000,
                  budget_s: float = 3.0) -> Snapshot:
    """Walk the app's front window and any open menu, listing what can be seen or acted on."""
    snap = Snapshot()
    window = app.window()
    roots: List[int] = []
    if window:
        snap.keep(window)
        snap.window_title = _clip(get_attribute(window, "AXTitle"), 120)
        position = get_attribute(window, "AXPosition")
        size = get_attribute(window, "AXSize")
        if position and size:
            snap.window_frame = (position[0], position[1], size[0], size[1])
        roots.append(window)
    roots.extend(snap.keep(m) for m in app.popups())
    if not roots:
        return snap

    deadline = time.monotonic() + budget_s
    visits = 0
    focused = app.focused_element()

    def walk(element, depth: int, bounds, inside_control: bool, in_row: bool) -> List[str]:
        """Visit ``element``; return the texts it holds that no listed control claimed."""
        nonlocal visits
        if visits >= max_visits or time.monotonic() > deadline:
            snap.truncated = True
            return []
        visits += 1
        attrs = _attributes(element)
        if attrs is None:
            return []
        role, subrole, title, description, value, placeholder, position, size, enabled, children = attrs
        for child in children:
            snap.keep(child)
        frame = (position[0], position[1], size[0], size[1]) if position and size else None
        if role in _SKIP_ROLES:
            return []
        own = _clip(title) or _clip(description)
        # Inside a row (a file, a chat, a message) the cells, names and icons are what the
        # row says, not things to act on one by one.
        as_text = role in _TEXT_ROLES or (in_row and role in _ROW_PARTS) or (
            inside_control and role in ("AXImage", "AXGroup"))
        is_control = not as_text and (
            role in _CONTROLS or (role in ("AXImage", "AXGroup") and bool(own)))
        clip_bounds = bounds
        if role == "AXScrollArea" and frame:
            clip_bounds = frame
        index = None
        if is_control and _visible(frame, bounds) and len(snap.nodes) < max_nodes:
            index = len(snap.nodes)
            snap.nodes.append(Node(element, role, subrole or "", "", None, frame,
                                   enabled is not False, depth))
        texts: List[str] = []
        for child in children:
            texts.extend(walk(child, depth + 1, clip_bounds, inside_control or index is not None,
                              in_row or role == "AXRow"))
        if as_text:
            text = own or (_clip(value) if role != "AXImage" else "")
            if text:
                texts.insert(0, text)
            if not texts or not _visible(frame, bounds):
                return []
            if inside_control:
                return texts
            if len(snap.nodes) < max_nodes:
                snap.nodes.append(Node(element, role, subrole or "", _clip(" ".join(texts)), None, frame,
                                       True, depth))
            return []
        if index is not None:
            node = snap.nodes[index]
            node.label = own or _clip(" ".join(texts)) or _clip(placeholder)
            if role in _FIELD_ROLES or role in ("AXCheckBox", "AXRadioButton", "AXSlider", "AXSwitch",
                                                "AXToggle", "AXPopUpButton", "AXIncrementor"):
                node.value = value if subrole != "AXSecureTextField" else None
                if role in _FIELD_ROLES and not own and placeholder:
                    node.label = _clip(placeholder)
            return []
        return texts

    for root in roots:
        walk(root, 0, snap.window_frame if root == window else None, False, False)
    if focused:
        for node in snap.nodes:
            if CFEqual(node.ref, focused):
                node.focused = True
                break
        CFRelease(focused)
    return snap


_ROLE_NAMES = {
    "AXButton": "button", "AXCheckBox": "checkbox", "AXRadioButton": "radio", "AXPopUpButton": "popup",
    "AXMenuButton": "menu button", "AXComboBox": "combo box", "AXTextField": "text field",
    "AXTextArea": "text area", "AXSlider": "slider", "AXIncrementor": "stepper", "AXLink": "link",
    "AXDisclosureTriangle": "disclosure", "AXMenuItem": "menu item", "AXMenuBarItem": "menu",
    "AXColorWell": "color well", "AXDateField": "date field", "AXRow": "row", "AXCell": "cell",
    "AXTab": "tab", "AXSegmentedControl": "segmented", "AXSearchField": "search field",
    "AXSwitch": "switch", "AXToggle": "toggle", "AXImage": "image", "AXGroup": "group",
    "AXStaticText": "text", "AXHeading": "heading",
}
_SUBROLE_NAMES = {"AXSearchField": "search field", "AXSecureTextField": "password field",
                  "AXTabButton": "tab", "AXSwitch": "switch", "AXToggle": "toggle",
                  "AXCloseButton": "close window button", "AXMinimizeButton": "minimize window button",
                  "AXZoomButton": "zoom window button", "AXFullScreenButton": "full screen button"}

# Processes that ask the user for permission or a password. They are the user's to answer.
_SYSTEM_PROMPTS = {"universalAccessAuthWarn", "SecurityAgent", "coreautha", "loginwindow",
                   "UserNotificationCenter", "AuthenticationServicesAgent"}


def is_system_prompt(pid: int) -> bool:
    return os.path.basename(process_path(pid)) in _SYSTEM_PROMPTS


def describe(node: Node) -> str:
    kind = _SUBROLE_NAMES.get(node.subrole) or _ROLE_NAMES.get(node.role) or node.role.removeprefix("AX").lower()
    parts = [kind]
    if node.label:
        parts.append(f'"{node.label}"')
    value = node.value
    if node.role in ("AXCheckBox", "AXSwitch", "AXToggle") or (node.role == "AXRadioButton"):
        if isinstance(value, (int, float, bool)):
            parts.append("on" if value else "off")
    elif isinstance(value, str) and value.strip() and value.strip() != node.label:
        parts.append(f'value="{_clip(value)}"')
    elif isinstance(value, float) and node.role in ("AXSlider", "AXIncrementor"):
        parts.append(f"value={value:g}")
    if node.focused:
        parts.append("(focused)")
    if not node.enabled:
        parts.append("(disabled)")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

_MODIFIERS = {
    "cmd": 1 << 20, "command": 1 << 20, "meta": 1 << 20, "super": 1 << 20,
    "shift": 1 << 17, "ctrl": 1 << 18, "control": 1 << 18,
    "alt": 1 << 19, "option": 1 << 19, "opt": 1 << 19, "fn": 1 << 23,
}
_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
    "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, "`": 50,
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 51, "escape": 53,
    "esc": 53, "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
}


def parse_keys(combo: str) -> Optional[Tuple[int, int]]:
    """``"cmd+shift+t"`` as (keycode, modifier flags), or None when a part is unknown."""
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    if not parts:
        return None
    flags = 0
    for part in parts[:-1]:
        if part not in _MODIFIERS:
            return None
        flags |= _MODIFIERS[part]
    key = parts[-1]
    if key not in _KEYCODES:
        return None
    return _KEYCODES[key], flags


def press_keys(keycode: int, flags: int = 0):
    for down in (True, False):
        event = CGEventCreateKeyboardEvent(None, keycode, down)
        CGEventSetFlags(event, flags)
        CGEventPost(_HID_TAP, event)
        CFRelease(event)
        time.sleep(0.01)


def type_text(text: str):
    """Type ``text`` as the keyboard would, one character at a time; a newline is shift+return
    so chat boxes take it as a line break rather than sending."""
    for char in text:
        if char == "\n":
            press_keys(_KEYCODES["return"], _MODIFIERS["shift"])
            continue
        units = char.encode("utf-16-le")
        buffer = (c_uint16 * (len(units) // 2)).from_buffer_copy(units)
        for down in (True, False):
            event = CGEventCreateKeyboardEvent(None, 0, down)
            CGEventSetFlags(event, 0)
            CGEventKeyboardSetUnicodeString(event, len(buffer), buffer)
            CGEventPost(_HID_TAP, event)
            CFRelease(event)
        time.sleep(0.004)


def _mouse(kind: int, x: float, y: float, clicks: int = 1):
    event = CGEventCreateMouseEvent(None, kind, CGPoint(x, y), 0)
    if kind != _MOUSE_MOVED:
        CGEventSetIntegerValueField(event, _CLICK_STATE, clicks)
    CGEventPost(_HID_TAP, event)
    CFRelease(event)


def click_at(x: float, y: float, double: bool = False):
    _mouse(_MOUSE_MOVED, x, y)
    time.sleep(0.03)
    for clicks in ((1, 2) if double else (1,)):
        _mouse(_MOUSE_DOWN, x, y, clicks)
        _mouse(_MOUSE_UP, x, y, clicks)
        time.sleep(0.04)


def scroll_at(x: float, y: float, pixels: int):
    """Scroll the view under (x, y); positive ``pixels`` move the content up, as scrolling down does."""
    _mouse(_MOUSE_MOVED, x, y)
    time.sleep(0.03)
    step = 120
    remaining = abs(pixels)
    while remaining > 0:
        amount = min(step, remaining)
        event = CGEventCreateScrollWheelEvent2(None, _SCROLL_PIXEL, 1, -amount if pixels > 0 else amount, 0, 0)
        CGEventPost(_HID_TAP, event)
        CFRelease(event)
        remaining -= amount
        time.sleep(0.015)


def capture_region(path: str, frame: Tuple[float, float, float, float]) -> bool:
    x, y, w, h = (int(round(v)) for v in frame)
    try:
        done = subprocess.run(["screencapture", "-x", "-o", "-R", f"{x},{y},{w},{h}", path],
                              capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and os.path.exists(path)
