"""Read and operate other apps on Windows: UI Automation for their windows, SendInput for input.

Coordinates are physical pixels of the virtual screen: the process is made per-monitor DPI aware
before anything is read, so window rects, UI Automation rects, input and capture agree on every
monitor, whatever its scale.

The mappings (control types to roles, key names, app references) are plain Python and import on
any OS; everything that calls Windows is reached only on Windows.
"""

import ctypes
import ntpath
import os
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from agent.tools.computer.elements import PRESSABLE, Element, Snapshot, clip, collect, describe  # noqa: F401
from common.log import logger

# ---------------------------------------------------------------------------
# Control types to the roles the element list uses
# ---------------------------------------------------------------------------

# UIA_*ControlTypeId
_BUTTON, _CALENDAR, _CHECK_BOX, _COMBO_BOX, _EDIT, _HYPERLINK, _IMAGE, _LIST_ITEM = range(50000, 50008)
_MENU_ITEM, _RADIO_BUTTON, _SCROLL_BAR, _SLIDER, _SPINNER = 50011, 50013, 50014, 50015, 50016
_TAB_ITEM, _TEXT, _TREE_ITEM, _THUMB, _DATA_ITEM, _DOCUMENT = 50019, 50020, 50024, 50027, 50029, 50030
_SPLIT_BUTTON, _HEADER_ITEM, _TITLE_BAR, _SEPARATOR, _MENU_BAR = 50031, 50035, 50037, 50038, 50010

_ROLES = {
    _BUTTON: "AXButton", _CHECK_BOX: "AXCheckBox", _COMBO_BOX: "AXComboBox", _EDIT: "AXTextField",
    _HYPERLINK: "AXLink", _IMAGE: "AXImage", _LIST_ITEM: "AXRow", _TREE_ITEM: "AXRow", _DATA_ITEM: "AXRow",
    _MENU_ITEM: "AXMenuItem", _RADIO_BUTTON: "AXRadioButton", _SLIDER: "AXSlider", _SPINNER: "AXIncrementor",
    _TAB_ITEM: "AXTab", _TEXT: "AXStaticText", _SPLIT_BUTTON: "AXMenuButton", _HEADER_ITEM: "AXButton",
    _SCROLL_BAR: "AXScrollBar", _THUMB: "AXUnknown", _SEPARATOR: "AXUnknown",
}
# Panes, groups, lists, toolbars and the like only hold other elements. They are walked, never
# listed: a named container would otherwise take the texts inside it as its own label.
_CONTAINER = "AXPane"
_CAPTION_BUTTONS = {"close": "AXCloseButton", "minimize": "AXMinimizeButton", "maximize": "AXZoomButton",
                    "restore": "AXZoomButton"}


def role_of(control_type: int, parent_type: Optional[int], automation_id: str = "", name: str = "",
            is_password: bool = False, text_editor: bool = False) -> Tuple[str, str]:
    """(role, subrole) for an element of ``control_type`` inside one of ``parent_type``."""
    if parent_type == _TITLE_BAR:
        if control_type == _MENU_BAR:
            # The system menu: the window's own menu, not the app's.
            return "AXUnknown", ""
        if control_type == _BUTTON:
            for key in (automation_id, name):
                subrole = _CAPTION_BUTTONS.get((key or "").strip().lower())
                if subrole:
                    return "AXButton", subrole
    if control_type == _MENU_ITEM and parent_type == _MENU_BAR:
        return "AXMenuBarItem", ""
    if control_type == _EDIT:
        return "AXTextField", "AXSecureTextField" if is_password else ""
    if control_type == _DOCUMENT:
        # A web page is a document too; only one that is a text editor is a field.
        return ("AXTextArea" if text_editor else _CONTAINER), ""
    return _ROLES.get(control_type, _CONTAINER), ""


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------

SHIFT, CTRL, ALT, WIN = 1, 2, 4, 8
_MODIFIERS = {
    "shift": SHIFT, "ctrl": CTRL, "control": CTRL, "alt": ALT, "option": ALT, "opt": ALT,
    # Shortcuts written for a Mac ("cmd+a") mean the same with Ctrl on Windows.
    "cmd": CTRL, "command": CTRL, "meta": CTRL,
    "win": WIN, "super": WIN, "windows": WIN,
}
_MODIFIER_KEYS = ((SHIFT, 0x10), (CTRL, 0x11), (ALT, 0x12), (WIN, 0x5B))
_KEYCODES = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E,
    "forwarddelete": 0x2E, "del": 0x2E, "insert": 0x2D, "escape": 0x1B, "esc": 0x1B,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
_KEYCODES.update({chr(c).lower(): c for c in range(0x41, 0x5B)})
_KEYCODES.update({str(d): 0x30 + d for d in range(10)})
_KEYCODES.update({f"f{n}": 0x6F + n for n in range(1, 13)})
# Keys that live outside the numeric keypad; without the flag they would arrive as keypad keys.
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}


def parse_keys(combo: str) -> Optional[Tuple[int, int]]:
    """``"ctrl+shift+t"`` as (virtual-key code, modifier flags), or None when a part is unknown."""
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


# ---------------------------------------------------------------------------
# Apps: what open names, and how it is told apart once running
# ---------------------------------------------------------------------------

class AppRef(NamedTuple):
    """An installed app. ``target`` is what launches it (a shortcut, an executable or a
    shell:AppsFolder entry); ``exe`` and ``family`` tell its process, when known; ``name`` is
    what the Start menu calls it."""
    target: str
    exe: str = ""
    family: str = ""
    name: str = ""


def _norm(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path)) if path else ""


def _same_app(process_path: str, exe: str, system_root: str) -> bool:
    """Whether a process runs the app whose executable is ``exe``. A launcher (Update.exe) starts the
    app's real executable from a folder beside it, so a process under the app's own folder counts;
    the Windows folder holds every system tool, so there the executable has to be the same."""
    process_path, exe = _norm(process_path), _norm(exe)
    if not process_path or not exe:
        return False
    if process_path == exe:
        return True
    folder = ntpath.dirname(exe)
    root = _norm(system_root)
    if not folder or (root and (folder == root or folder.startswith(root + "\\"))):
        return False
    return process_path.startswith(folder + "\\")


def pick_app(wanted: str, apps: List[Tuple[str, AppRef]]) -> Optional[Tuple[AppRef, str]]:
    """The app called ``wanted`` among (name, ref) pairs: by its name, then by its executable,
    then by a part of its name, the shortest first."""
    wanted = wanted.strip().lower()
    for suffix in (".exe", ".lnk"):
        if wanted.endswith(suffix):
            wanted = wanted[:-len(suffix)]
    if not wanted:
        return None
    for name, ref in apps:
        if name.lower() == wanted:
            return ref, name
    for name, ref in apps:
        if ref.exe and ntpath.splitext(ntpath.basename(ref.exe))[0].lower() == wanted:
            return ref, name
    partial = sorted((len(name), name, ref) for name, ref in apps if wanted in name.lower())
    return (partial[0][2], partial[0][1]) if partial else None


def start_app_ref(app_id: str, resolve_folder, shortcuts: Dict[str, Tuple[str, str]], name: str) -> AppRef:
    """An entry of Get-StartApps as an AppRef: a packaged app's id carries its package family;
    a path, or a known folder's GUID and a path, names its executable. ``shortcuts`` maps a Start
    menu name to its (.lnk path, executable)."""
    target = "shell:AppsFolder\\" + app_id
    if "!" in app_id:
        return AppRef(target, family=app_id.split("!", 1)[0])
    # Started from its shortcut, a desktop app hands over to a copy already running; started from
    # its bare executable, some open a second copy instead.
    shortcut, shortcut_exe = shortcuts.get(name.lower(), ("", ""))
    target = shortcut or target
    path = app_id
    if app_id.startswith("{") and "}" in app_id:
        folder = resolve_folder(app_id[:app_id.index("}") + 1])
        path = ntpath.join(folder, app_id[app_id.index("}") + 1:].lstrip("\\")) if folder else ""
    if path.lower().endswith(".exe"):
        return AppRef(target, exe=path)
    return AppRef(target, exe=shortcut_exe)


# ---------------------------------------------------------------------------
# Win32
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    from ctypes import POINTER, Structure, Union, WINFUNCTYPE, byref, c_size_t, c_void_p, wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32")
    ole32 = ctypes.WinDLL("ole32")
    version = ctypes.WinDLL("version")
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
    except OSError:
        dwmapi = None

    HWND, DWORD, BOOL, LONG = wintypes.HWND, wintypes.DWORD, wintypes.BOOL, wintypes.LONG
    ULONG_PTR = c_size_t

    class _MOUSEINPUT(Structure):
        _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD), ("dwFlags", DWORD),
                    ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _KEYBDINPUT(Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", DWORD),
                    ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]

    class _HARDWAREINPUT(Structure):
        _fields_ = [("uMsg", DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(Structure):
        _fields_ = [("type", DWORD), ("u", _INPUTUNION)]

    class _GUITHREADINFO(Structure):
        _fields_ = [("cbSize", DWORD), ("flags", DWORD), ("hwndActive", HWND), ("hwndFocus", HWND),
                    ("hwndCapture", HWND), ("hwndMenuOwner", HWND), ("hwndMoveSize", HWND),
                    ("hwndCaret", HWND), ("rcCaret", wintypes.RECT)]

    class _PROCESSENTRY32W(Structure):
        _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD),
                    ("th32DefaultHeapID", ULONG_PTR), ("th32ModuleID", DWORD), ("cntThreads", DWORD),
                    ("th32ParentProcessID", DWORD), ("pcPriClassBase", LONG), ("dwFlags", DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    _WNDENUMPROC = WINFUNCTYPE(BOOL, HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [HWND, _WNDENUMPROC, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [HWND, POINTER(DWORD)]
    user32.GetWindowThreadProcessId.restype = DWORD
    user32.GetClassNameW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [HWND]
    user32.GetWindowRect.argtypes = [HWND, POINTER(wintypes.RECT)]
    user32.IsWindowVisible.argtypes = [HWND]
    user32.IsIconic.argtypes = [HWND]
    user32.GetForegroundWindow.restype = HWND
    user32.SetForegroundWindow.argtypes = [HWND]
    user32.BringWindowToTop.argtypes = [HWND]
    user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
    user32.PostMessageW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetWindowLongW.argtypes = [HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = LONG
    user32.GetWindow.argtypes = [HWND, wintypes.UINT]
    user32.GetWindow.restype = HWND
    user32.AttachThreadInput.argtypes = [DWORD, DWORD, BOOL]
    user32.SendInput.argtypes = [wintypes.UINT, POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.GetGUIThreadInfo.argtypes = [DWORD, POINTER(_GUITHREADINFO)]
    user32.SendMessageTimeoutW.argtypes = [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                           wintypes.UINT, wintypes.UINT, POINTER(ULONG_PTR)]
    user32.SendMessageTimeoutW.restype = wintypes.LPARAM
    kernel32.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, DWORD, wintypes.LPWSTR, POINTER(DWORD)]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, POINTER(DWORD)]
    kernel32.CreateToolhelp32Snapshot.argtypes = [DWORD, DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, POINTER(_PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, POINTER(_PROCESSENTRY32W)]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, DWORD, POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, c_void_p, DWORD, POINTER(DWORD)]
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, POINTER(DWORD)]
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, DWORD, DWORD, c_void_p]
    version.VerQueryValueW.argtypes = [c_void_p, wintypes.LPCWSTR, POINTER(c_void_p), POINTER(wintypes.UINT)]
    shell32.SHGetKnownFolderPath.argtypes = [c_void_p, DWORD, wintypes.HANDLE, POINTER(c_void_p)]
    ole32.CoTaskMemFree.argtypes = [c_void_p]
    if dwmapi is not None:
        dwmapi.DwmGetWindowAttribute.argtypes = [HWND, DWORD, c_void_p, DWORD]

_INVALID_HANDLE = ctypes.c_void_p(-1).value
_QUERY_LIMITED = 0x1000
_STILL_ACTIVE = 259
_GWL_STYLE, _GWL_EXSTYLE = -16, -20
_WS_EX_TOOLWINDOW, _WS_EX_APPWINDOW = 0x80, 0x40000
_WS_CAPTION, _GW_OWNER = 0x00C00000, 4
_WM_CLOSE = 0x0010
_DWMWA_EXTENDED_FRAME_BOUNDS, _DWMWA_CLOAKED = 9, 14
_FRAME_HOST = "ApplicationFrameWindow"
_CORE_WINDOW = "Windows.UI.Core.CoreWindow"
_MENU_CLASS = "#32768"
# The taskbar and the desktop are always there; they are not apps.
_SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "NotifyIconOverflowWindow",
                  "tooltips_class32", "SysShadow"}
# Processes that ask the user for consent, a password or a PIN. They are the user's to answer.
_SYSTEM_PROMPTS = {"consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe"}
# Where walking up from this backend to the app it ships in stops: a shell, not the app.
_NOT_OWN = {"explorer.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe",
            "openconsole.exe", "services.exe", "svchost.exe", "wininit.exe"}


def _dpi_aware():
    for call in (lambda: user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
                 lambda: ctypes.WinDLL("shcore").SetProcessDpiAwareness(2) == 0,
                 lambda: user32.SetProcessDPIAware()):
        try:
            if call():
                return
        except (AttributeError, OSError):
            continue


if sys.platform == "win32":
    _dpi_aware()


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    n = user32.GetClassNameW(hwnd, buf, 256)
    return buf.value[:n] if n > 0 else ""


def _window_text(hwnd) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _window_pid(hwnd) -> int:
    pid = DWORD()
    user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return pid.value


def _children(hwnd) -> List[int]:
    found: List[int] = []

    def visit(child, _):
        found.append(child)
        return True

    user32.EnumChildWindows(hwnd, _WNDENUMPROC(visit), 0)
    return found


def _owner_pid(hwnd, cls: str) -> int:
    """The process a window belongs to. A Store app is drawn inside a frame of
    ApplicationFrameHost, which all Store apps share: it is the app's CoreWindow inside that
    tells which app the frame shows."""
    pid = _window_pid(hwnd)
    if cls == _FRAME_HOST:
        for child in _children(hwnd):
            child_pid = _window_pid(child)
            if child_pid != pid and _class_name(child) == _CORE_WINDOW:
                return child_pid
    return pid


def _cloaked(hwnd) -> bool:
    """Hidden by the system: on another virtual desktop, or a suspended Store app."""
    if dwmapi is None:
        return False
    value = DWORD()
    return dwmapi.DwmGetWindowAttribute(hwnd, _DWMWA_CLOAKED, byref(value), ctypes.sizeof(value)) == 0 \
        and value.value != 0


def _frame(hwnd) -> Optional[Tuple[float, float, float, float]]:
    rect = wintypes.RECT()
    # The extended frame leaves out the invisible resize borders the window rect includes.
    if dwmapi is None or dwmapi.DwmGetWindowAttribute(
            hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, byref(rect), ctypes.sizeof(rect)) != 0:
        if not user32.GetWindowRect(hwnd, byref(rect)):
            return None
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        return None
    return float(rect.left), float(rect.top), float(width), float(height)


class _Window(NamedTuple):
    hwnd: int
    pid: int
    cls: str
    frame: Tuple[float, float, float, float]
    main: bool


def _owned_popup(hwnd) -> bool:
    """A window without a title bar that a visible window of the app owns, such as a WinUI
    flyout or tooltip host. Dialogs have a title bar; a main window may be owned by a hidden one."""
    owner = user32.GetWindow(hwnd, _GW_OWNER)
    if not owner or not user32.IsWindowVisible(owner):
        return False
    return user32.GetWindowLongW(hwnd, _GWL_STYLE) & _WS_CAPTION != _WS_CAPTION


def _windows(minimized: bool = False) -> List[_Window]:
    """Visible top-level windows, front to back, minimized ones too with ``minimized``. ``main``: a
    window an app works in, rather than one of its menus or tooltips."""
    handles: List[int] = []

    def visit(hwnd, _):
        handles.append(hwnd)
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    windows = []
    for hwnd in handles:
        if not user32.IsWindowVisible(hwnd):
            continue
        iconic = bool(user32.IsIconic(hwnd))
        if iconic and not minimized:
            continue
        cls = _class_name(hwnd)
        if cls in _SHELL_CLASSES or _cloaked(hwnd):
            continue
        frame = _frame(hwnd)
        if frame is None or (not iconic and (frame[2] < 2 or frame[3] < 2)):
            continue
        ex_style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        tool = bool(ex_style & _WS_EX_TOOLWINDOW) and not ex_style & _WS_EX_APPWINDOW
        main = not tool and cls != _MENU_CLASS and not _owned_popup(hwnd) \
            and (iconic or (frame[2] >= 40 and frame[3] >= 40))
        windows.append(_Window(hwnd, _owner_pid(hwnd, cls), cls, frame, main))
    return windows


def _open_process(pid: int):
    return kernel32.OpenProcess(_QUERY_LIMITED, False, pid) if pid > 0 else None


def process_path(pid: int) -> str:
    handle = _open_process(pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(handle, 0, buf, byref(size)) else ""
    finally:
        kernel32.CloseHandle(handle)


def app_alive(pid: int) -> bool:
    handle = _open_process(pid)
    if not handle:
        return False
    try:
        code = DWORD()
        return bool(kernel32.GetExitCodeProcess(handle, byref(code))) and code.value == _STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _elevated(pid: int) -> bool:
    """Whether a process runs as administrator. One whose token cannot even be read runs above
    this one, which is as far out of reach."""
    handle = _open_process(pid)
    if not handle:
        return False
    try:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(handle, 0x0008, byref(token)):
            return ctypes.get_last_error() == 5
        try:
            elevation, size = DWORD(), DWORD()
            if not advapi32.GetTokenInformation(token, 20, byref(elevation), ctypes.sizeof(elevation), byref(size)):
                return False
            return bool(elevation.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(handle)


def _package_family(pid: int) -> Optional[str]:
    """A Store app's package family, '' for any other app; None where Windows has no packages."""
    getter = getattr(kernel32, "GetPackageFamilyName", None)
    if getter is None:
        return None
    handle = _open_process(pid)
    if not handle:
        return ""
    try:
        length = ctypes.c_uint32(256)
        buf = ctypes.create_unicode_buffer(256)
        return buf.value if getter(wintypes.HANDLE(handle), byref(length), buf) == 0 else ""
    finally:
        kernel32.CloseHandle(handle)


_NAMES: Dict[str, str] = {}


def _app_name(pid: int) -> str:
    """What the user calls an app: its executable's description ("Google Chrome"), else its file name."""
    path = process_path(pid)
    if not path:
        return ""
    if path not in _NAMES:
        _NAMES[path] = _file_description(path) or os.path.splitext(os.path.basename(path))[0]
    return _NAMES[path]


def _file_description(path: str) -> str:
    size = version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    pointer, length = c_void_p(), wintypes.UINT()
    languages = [(0x0409, 0x04B0)]
    if version.VerQueryValueW(data, "\\VarFileInfo\\Translation", byref(pointer), byref(length)) and length.value >= 4:
        pairs = ctypes.cast(pointer, POINTER(wintypes.WORD))
        languages = [(pairs[i * 2], pairs[i * 2 + 1]) for i in range(length.value // 4)] + languages
    for language, codepage in languages:
        key = "\\StringFileInfo\\%04x%04x\\FileDescription" % (language, codepage)
        if version.VerQueryValueW(data, key, byref(pointer), byref(length)) and length.value > 1:
            text = ctypes.wstring_at(pointer, length.value).rstrip("\0").strip()
            if text:
                return text
    return ""


_OWN: Dict[str, Any] = {}


def _own_pids() -> set:
    """This backend and the desktop app it runs in, whose windows are never operated."""
    if "pids" not in _OWN:
        parents: Dict[int, Tuple[int, str]] = {}
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
        if snapshot and snapshot != _INVALID_HANDLE:
            try:
                entry = _PROCESSENTRY32W()
                entry.dwSize = ctypes.sizeof(entry)
                ok = kernel32.Process32FirstW(snapshot, byref(entry))
                while ok:
                    parents[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
                    ok = kernel32.Process32NextW(snapshot, byref(entry))
            finally:
                kernel32.CloseHandle(snapshot)
        pids = {os.getpid()}
        pid = os.getpid()
        for _ in range(2):
            parent = parents.get(pid, (0, ""))[0]
            if not parent or parents.get(parent, (0, ""))[1] in _NOT_OWN:
                break
            pids.add(parent)
            pid = parent
        _OWN["pids"] = pids
    return _OWN["pids"]


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

def accessibility_granted(prompt: bool = False) -> bool:
    """Windows asks no permission to read or operate other apps."""
    return True


def screen_capture_granted(prompt: bool = False) -> bool:
    return True


def is_system_prompt(pid: int) -> bool:
    return os.path.basename(process_path(pid)).lower() in _SYSTEM_PROMPTS


def refusal_for(pid: int) -> Optional[str]:
    """Why the app with ``pid`` is not to be operated, as an error code, or None."""
    if is_system_prompt(pid):
        return "system_prompt"
    # Windows drops input sent to an app that runs as administrator from one that does not.
    if "elevated" not in _OWN:
        _OWN["elevated"] = _elevated(os.getpid())
    if not _OWN["elevated"] and _elevated(pid):
        return "elevated"
    return None


# ---------------------------------------------------------------------------
# Apps and windows
# ---------------------------------------------------------------------------

def front_app(exclude_own: bool = True) -> Optional[Tuple[int, str]]:
    """The app whose window is in front, skipping this app's own windows."""
    own = _own_pids() if exclude_own else set()
    foreground = user32.GetForegroundWindow()
    windows = _windows()
    for window in sorted(windows, key=lambda w: w.hwnd != foreground):
        if window.main and window.pid not in own:
            return window.pid, _app_name(window.pid)
    return None


def other_apps(skip_pid: int, limit: int = 8) -> List[str]:
    own = _own_pids()
    names: List[str] = []
    for window in _windows():
        if not window.main or window.pid == skip_pid or window.pid in own:
            continue
        name = _app_name(window.pid)
        if name and name not in names:
            names.append(name)
        if len(names) >= limit:
            break
    return names


_APPS: Dict[str, Any] = {"at": 0.0, "list": [], "loading": None}
_APPS_LOCK = threading.Lock()
_APPS_KEEP_S = 300
# Reading the Start menu takes seconds; an open waits this long for a first read under way.
_APPS_WAIT_S = 30


def _start_menu_shortcuts() -> List[Tuple[str, str]]:
    """(name, .lnk path) for every shortcut in the Start menu."""
    folders = [os.path.join(os.environ.get(var, ""), "Microsoft", "Windows", "Start Menu", "Programs")
               for var in ("APPDATA", "PROGRAMDATA")]
    shortcuts = []
    for folder in folders:
        for root, _, files in os.walk(folder):
            for name in files:
                if name.lower().endswith(".lnk"):
                    shortcuts.append((name[:-4], os.path.join(root, name)))
    return shortcuts


def _shortcut_targets(paths: List[str]) -> Dict[str, str]:
    """What each shortcut points at, where it points at a file."""
    try:
        _co_init()
        import comtypes.client
        from comtypes.persist import IPersistFile
        from comtypes.shelllink import IShellLinkW, ShellLink

        link = comtypes.client.CreateObject(ShellLink, interface=IShellLinkW)
        loader = link.QueryInterface(IPersistFile)
    except Exception:
        return {}
    targets = {}
    for path in paths:
        try:
            loader.Load(path, 0)
            targets[path] = link.GetPath(0x2) or ""
        except Exception:
            continue
    return targets


def _known_folder(guid: str) -> str:
    try:
        _co_init()
        from comtypes import GUID
        folder_id = GUID(guid)
    except Exception:
        return ""
    pointer = c_void_p()
    if shell32.SHGetKnownFolderPath(byref(folder_id), 0, None, byref(pointer)) != 0:
        return ""
    try:
        return ctypes.wstring_at(pointer.value)
    finally:
        ole32.CoTaskMemFree(pointer)


def _start_apps() -> List[Tuple[str, str]]:
    """(name, app id) for every app in the Start menu's All apps list, under the names the user sees."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "Get-StartApps | ForEach-Object { $_.Name + \"`t\" + $_.AppID }")
    shell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                         "powershell.exe")
    try:
        done = subprocess.run([shell if os.path.exists(shell) else "powershell", "-NoProfile", "-NonInteractive",
                               "-Command", script], capture_output=True, timeout=15, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return []
    apps = []
    for line in done.stdout.decode("utf-8-sig", "replace").splitlines():
        name, _, app_id = line.strip().partition("\t")
        if name and app_id:
            apps.append((name.strip(), app_id.strip()))
    return apps


def warm_apps() -> threading.Thread:
    """Read the installed apps in the background, unless a read is under way."""
    with _APPS_LOCK:
        loading = _APPS["loading"]
        if loading is None or not loading.is_alive():
            loading = threading.Thread(target=_load_apps, name="computer-apps", daemon=True)
            _APPS["loading"] = loading
            loading.start()
        return loading


def _installed_apps(fresh: bool = False) -> List[Tuple[str, AppRef]]:
    """The installed apps. Once read, a stale list is still answered while it is read again, unless
    ``fresh``."""
    age = time.monotonic() - _APPS["at"]
    if not _APPS["list"] or (fresh and age > 10):
        warm_apps().join(_APPS_WAIT_S)
    elif age >= _APPS_KEEP_S:
        warm_apps()
    return _APPS["list"]


def _load_apps():
    try:
        _APPS["list"] = _read_apps()
        _APPS["at"] = time.monotonic()
    except Exception as e:
        logger.warning(f"[Computer] Could not read the installed apps: {e}")


def _read_apps() -> List[Tuple[str, AppRef]]:
    shortcuts = _start_menu_shortcuts()
    targets = _shortcut_targets([path for _, path in shortcuts])
    by_name: Dict[str, Tuple[str, str]] = {}
    apps: List[Tuple[str, AppRef]] = []
    for name, path in shortcuts:
        target = targets.get(path, "")
        exe = target if target.lower().endswith(".exe") else ""
        if exe:
            by_name.setdefault(name.lower(), (path, exe))
        apps.append((name, AppRef(path, exe=exe)))
    # The All apps list has Store apps too, and the names Windows shows in the user's language.
    started = [(name, start_app_ref(app_id, _known_folder, by_name, name)) for name, app_id in _start_apps()]
    return started + apps


def _exe_on_path(name: str) -> str:
    """An executable the shell would run by this name: notepad, mspaint, calc."""
    import shutil
    base = name.strip()
    if not base or any(c in base for c in "\\/:"):
        return ""
    if not base.lower().endswith(".exe"):
        base += ".exe"
    try:
        import winreg
        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + base
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    path = os.path.expandvars(str(winreg.QueryValue(handle, None) or "").strip('"'))
                    if path and os.path.exists(path):
                        return path
            except OSError:
                continue
    except ImportError:
        pass
    return shutil.which(base) or ""


def find_app(name: str) -> Optional[Tuple[AppRef, str]]:
    """The installed app called ``name``, as (ref, name)."""
    found = pick_app(name, _installed_apps())
    if not found:
        # It may have been installed since the list was read.
        found = pick_app(name, _installed_apps(fresh=True))
    if found:
        return found[0]._replace(name=found[1]), found[1]
    exe = _exe_on_path(name)
    if exe:
        return AppRef(exe, exe=exe), os.path.splitext(os.path.basename(exe))[0]
    return None


def app_matches(pid: int, ref: AppRef) -> Optional[bool]:
    """Whether the app with ``pid`` is ``ref``; None when that cannot be told from its process,
    as for a shortcut that starts something other than what it points at."""
    if ref.family:
        family = _package_family(pid)
        if family is not None:
            return family.lower() == ref.family.lower()
    if ref.exe and _same_app(process_path(pid), ref.exe, os.environ.get("SystemRoot", r"C:\Windows")):
        return True
    return None


def running_app(ref: AppRef) -> Optional[int]:
    """A process of ``ref`` with a window open."""
    for window in _windows(minimized=True):
        if window.main and app_matches(window.pid, ref):
            return window.pid
    return None


def _tray_window(ref: AppRef) -> Optional[int]:
    """The main window of a running copy of ``ref`` hidden away in the tray, the largest one when
    there are several. Apps keep other hidden windows too, to receive messages: only one titled with
    the app's name is taken. A window shown from outside still counts while the system keeps it
    cloaked: the app itself has not brought it back."""
    name = ref.name.strip().casefold()
    if not name:
        return None
    handles: List[int] = []

    def visit(hwnd, _):
        handles.append(hwnd)
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    best, best_area, matches = None, 0.0, {}
    for hwnd in handles:
        if user32.GetWindow(hwnd, _GW_OWNER) or (user32.IsWindowVisible(hwnd) and not _cloaked(hwnd)):
            continue
        if name not in _window_text(hwnd).casefold():
            continue
        ex_style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if ex_style & _WS_EX_TOOLWINDOW and not ex_style & _WS_EX_APPWINDOW:
            continue
        frame = _frame(hwnd)
        if frame is None or frame[2] < 200 or frame[3] < 150 or frame[2] * frame[3] <= best_area:
            continue
        pid = _window_pid(hwnd)
        if pid not in matches:
            matches[pid] = app_matches(pid, ref) is True
        if matches[pid]:
            best, best_area = hwnd, frame[2] * frame[3]
    return best


def in_tray(ref: AppRef) -> Optional[int]:
    """The process of ``ref`` running with its window put away in the tray, or None. Only the app
    brings such a window back: shown from outside, it stays blank to clicks; started from its bare
    executable, the app may open a second copy."""
    if running_app(ref) is not None:
        return None
    hwnd = _tray_window(ref)
    return _window_pid(hwnd) if hwnd else None


def starts_from_shortcut(ref: AppRef) -> bool:
    """Whether ``ref`` is started from its Start menu shortcut, which asks a copy already running
    to bring its window back."""
    return ref.target.lower().endswith(".lnk")


def has_window(pid: int) -> bool:
    """Whether the process ``pid`` has a window up that the user works in."""
    return any(window.main and window.pid == pid for window in _windows(minimized=True))


def close_other_copies(keep: int) -> int:
    """Ask the windows of every other process running the executable of ``keep`` to close, as
    their close button would; the number asked."""
    exe = _norm(process_path(keep))
    if not exe:
        return 0
    asked = 0
    for window in _windows(minimized=True):
        if window.main and window.pid != keep and _norm(process_path(window.pid)) == exe:
            user32.PostMessageW(window.hwnd, _WM_CLOSE, 0, 0)
            asked += 1
    return asked


def launch(ref: AppRef) -> bool:
    """Start the app, or bring it up when it already has a window, as opening it from the Start
    menu would for most apps."""
    pid = running_app(ref)
    if pid is not None:
        AppHandle(pid).activate()
        return True
    # Started by the shell, as a double-click starts it: started from this process, a shortcut
    # may open a second copy of an app instead of handing over to the one running.
    starters = [lambda: subprocess.Popen(["explorer.exe", ref.target], creationflags=0x08000000),
                lambda: os.startfile(ref.target)]
    if not starts_from_shortcut(ref):
        starters.reverse()
    for start in starters:
        try:
            start()
            return True
        except OSError:
            continue
    return False


def _key(vk: int, up: bool) -> "_INPUT":
    event = _INPUT(type=1)
    event.u.ki = _KEYBDINPUT(wVk=vk, wScan=user32.MapVirtualKeyW(vk, 0) & 0xFF,
                             dwFlags=(0x2 if up else 0) | (0x1 if vk in _EXTENDED else 0))
    return event


def _send(events: List["_INPUT"]):
    if events:
        user32.SendInput(len(events), (_INPUT * len(events))(*events), ctypes.sizeof(_INPUT))


def _bring_front(hwnd) -> bool:
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    if user32.SetForegroundWindow(hwnd) and user32.GetForegroundWindow() == hwnd:
        return True
    # Windows hands the foreground only to the app the user last gave input to. Joining the input
    # of the window in front shares that right; failing that, an Alt press is input of this app.
    foreground = user32.GetForegroundWindow()
    thread = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    own = kernel32.GetCurrentThreadId()
    if thread and thread != own and user32.AttachThreadInput(own, thread, True):
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            user32.AttachThreadInput(own, thread, False)
    if user32.GetForegroundWindow() != hwnd:
        _send([_key(0x12, False)])
        user32.SetForegroundWindow(hwnd)
        _send([_key(0x12, True)])
    return user32.GetForegroundWindow() == hwnd


class AppHandle:
    """An app being operated, by its process. Windows are looked up as they come and go."""

    def __init__(self, pid: int):
        self.pid = pid

    def close(self):
        pass

    def _own_windows(self) -> List[_Window]:
        return [w for w in _windows(minimized=True) if w.pid == self.pid]

    def window(self) -> Optional[int]:
        """The window the user works in: the app's frontmost one."""
        for window in self._own_windows():
            if window.main:
                return window.hwnd
        return None

    def popups(self) -> List[int]:
        """The app's menus and drop-downs open in front of its window."""
        found = []
        for window in self._own_windows():
            if window.main:
                break
            found.append(window.hwnd)
        return found[:3]

    def activate(self) -> bool:
        return _bring_front(self.window())

    def is_front(self) -> bool:
        foreground = user32.GetForegroundWindow()
        return bool(foreground) and _owner_pid(foreground, _class_name(foreground)) == self.pid


def window_frame(app: AppHandle) -> Optional[Tuple[float, float, float, float]]:
    hwnd = app.window()
    return _frame(hwnd) if hwnd else None


# ---------------------------------------------------------------------------
# UI Automation
# ---------------------------------------------------------------------------

# UIA_*PropertyId
_P_BOUNDS, _P_TYPE, _P_NAME, _P_FOCUSED, _P_ENABLED = 30001, 30003, 30005, 30008, 30010
_P_AUTOMATION_ID, _P_HELP, _P_PASSWORD, _P_OFFSCREEN, _P_FOCUSABLE = 30011, 30013, 30019, 30022, 30009
_P_HAS_TEXT, _P_HAS_VALUE, _P_VALUE, _P_READ_ONLY, _P_RANGE = 30040, 30043, 30045, 30046, 30047
_P_SELECTED, _P_TOGGLE = 30079, 30086
_PROPERTIES = (_P_BOUNDS, _P_TYPE, _P_NAME, _P_FOCUSED, _P_ENABLED, _P_AUTOMATION_ID, _P_HELP, _P_PASSWORD,
               _P_OFFSCREEN, _P_FOCUSABLE, _P_HAS_TEXT, _P_HAS_VALUE, _P_VALUE, _P_READ_ONLY, _P_RANGE,
               _P_SELECTED, _P_TOGGLE)
# UIA_*PatternId
_INVOKE, _VALUE, _EXPAND, _SELECTION_ITEM, _TOGGLE, _LEGACY = 10000, 10002, 10005, 10010, 10015, 10018
_TREE_SUBTREE, _TREE_ELEMENT, _TREE_CHILDREN = 7, 1, 2
# A UIA call into an app that hangs gives up after this, rather than holding the step.
_UIA_TIMEOUT_MS = 2000
# A press that opens a modal dialog may not return until the dialog closes; the step moves on.
_PRESS_WAIT_S = 1.0

_UIA: Dict[str, Any] = {}
_UIA_LOCK = threading.Lock()


def _co_init():
    """Join the multithreaded apartment, where UI Automation objects work from any thread."""
    if "comtypes" not in sys.modules:
        # Importing comtypes joins the thread to a single-threaded apartment unless told otherwise.
        sys.coinit_flags = 0
    import comtypes
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass


def _uia():
    if "client" in _UIA:
        _co_init()
        return _UIA
    with _UIA_LOCK:
        if "client" in _UIA:
            return _UIA
        _co_init()
        import comtypes
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        client = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        try:
            timeouts = client.QueryInterface(UIA.IUIAutomation2)
            timeouts.ConnectionTimeout = _UIA_TIMEOUT_MS
            timeouts.TransactionTimeout = _UIA_TIMEOUT_MS
        except Exception:
            pass
        caches = {}
        for scope in (_TREE_SUBTREE, _TREE_ELEMENT):
            cache = client.CreateCacheRequest()
            for prop in _PROPERTIES:
                cache.AddProperty(prop)
            cache.TreeScope = scope
            cache.TreeFilter = client.ControlViewCondition
            caches[scope] = cache
        _UIA.update(module=UIA, caches=caches, view=client.ControlViewCondition, error=comtypes.COMError)
        _UIA["client"] = client
    return _UIA


def _cached(element, prop):
    value = element.GetCachedPropertyValue(prop)
    return value if isinstance(value, (str, int, float, bool)) else None


def _element_array(array) -> List[Any]:
    if not array:
        return []
    return [array.GetElement(i) for i in range(array.Length)]


def _reader(uia, lazy: bool):
    parents: Dict[int, int] = {}

    def read(element) -> Optional[Element]:
        try:
            control_type = element.CachedControlType
            if lazy:
                children = _element_array(element.FindAllBuildCache(
                    _TREE_CHILDREN, uia["view"], uia["caches"][_TREE_ELEMENT]))
            else:
                children = _element_array(element.GetCachedChildren())
            for child in children:
                parents[id(child)] = control_type
            rect = element.CachedBoundingRectangle
            frame = None
            if not element.CachedIsOffscreen and rect.right > rect.left and rect.bottom > rect.top:
                frame = (float(rect.left), float(rect.top), float(rect.right - rect.left),
                         float(rect.bottom - rect.top))
            is_password = bool(element.CachedIsPassword)
            text_editor = control_type == _DOCUMENT and (
                (_cached(element, _P_HAS_VALUE) and _cached(element, _P_READ_ONLY) is False)
                or (not children and _cached(element, _P_HAS_TEXT) and _cached(element, _P_FOCUSABLE)))
            name = element.CachedName or ""
            role, subrole = role_of(control_type, parents.pop(id(element), None), element.CachedAutomationId or "",
                                    name, is_password, bool(text_editor))
            value = None
            if is_password:
                pass
            elif role == "AXCheckBox":
                state = _cached(element, _P_TOGGLE)
                value = state if state in (0, 1) else None
            elif role == "AXRadioButton":
                value = _cached(element, _P_SELECTED)
            elif role in ("AXSlider", "AXIncrementor"):
                value = _cached(element, _P_RANGE)
            elif role in ("AXTextField", "AXTextArea", "AXComboBox"):
                value = _cached(element, _P_VALUE)
            return Element(role, subrole, name, "", value, element.CachedHelpText or "", frame,
                           bool(element.CachedIsEnabled), children, bool(element.CachedHasKeyboardFocus))
        except (uia["error"], OSError, ValueError):
            return None

    return read


def _root(uia, hwnd) -> Tuple[Any, bool]:
    """The window's element with its whole tree cached in one call, or, when the tree is too large
    to cache in time, with only itself, its children then read level by level."""
    client = uia["client"]
    try:
        return client.ElementFromHandleBuildCache(hwnd, uia["caches"][_TREE_SUBTREE]), False
    except uia["error"]:
        return client.ElementFromHandleBuildCache(hwnd, uia["caches"][_TREE_ELEMENT]), True


def read_snapshot(app: AppHandle, max_nodes: int = 600, max_visits: int = 3000,
                  budget_s: float = 3.0) -> Snapshot:
    """Walk the app's front window and any open menu, listing what can be seen or acted on."""
    snap = Snapshot()
    hwnd = app.window()
    if not hwnd:
        return snap
    uia = _uia()
    snap.window_title = clip(_window_text(hwnd), 120)
    snap.window_frame = _frame(hwnd)
    deadline = time.monotonic() + budget_s
    for handle, bounds in [(hwnd, snap.window_frame)] + [(p, None) for p in app.popups()]:
        left = deadline - time.monotonic()
        if left <= 0:
            snap.truncated = True
            break
        try:
            root, lazy = _root(uia, handle)
        except uia["error"]:
            continue
        collect(snap, [(root, bounds)], _reader(uia, lazy), max_nodes, max_visits, left, clip_role=None)
    return snap


_PRESS_WAYS = {
    "AXCheckBox": ("toggle", "invoke", "legacy"),
    "AXRadioButton": ("select", "invoke", "legacy"),
    "AXTab": ("select", "invoke", "legacy"),
    "AXPopUpButton": ("expand", "invoke", "legacy"),
    "AXMenuBarItem": ("expand", "invoke", "legacy"),
    "AXMenuButton": ("invoke", "expand", "legacy"),
    "AXMenuItem": ("invoke", "expand", "legacy"),
}
_PATTERNS = {"invoke": _INVOKE, "toggle": _TOGGLE, "select": _SELECTION_ITEM, "expand": _EXPAND,
             "legacy": _LEGACY}


def _press_once(element, ways) -> bool:
    uia = _uia()
    module = uia["module"]
    interfaces = {"invoke": module.IUIAutomationInvokePattern, "toggle": module.IUIAutomationTogglePattern,
                  "select": module.IUIAutomationSelectionItemPattern,
                  "expand": module.IUIAutomationExpandCollapsePattern,
                  "legacy": module.IUIAutomationLegacyIAccessiblePattern}
    for way in ways:
        try:
            pattern = element.GetCurrentPattern(_PATTERNS[way])
            if not pattern:
                continue
            pattern = pattern.QueryInterface(interfaces[way])
            if way == "invoke":
                pattern.Invoke()
            elif way == "toggle":
                pattern.Toggle()
            elif way == "select":
                pattern.Select()
            elif way == "expand":
                # 0: collapsed.
                if pattern.CurrentExpandCollapseState == 0:
                    pattern.Expand()
                else:
                    pattern.Collapse()
            else:
                pattern.DoDefaultAction()
            return True
        except (uia["error"], OSError, ValueError):
            continue
    return False


def press(node) -> bool:
    """Press a control through UI Automation, without the pointer; False when it has no way to."""
    if node.role not in PRESSABLE:
        return False
    ways = _PRESS_WAYS.get(node.role, ("invoke", "toggle", "legacy"))
    outcome: Dict[str, bool] = {}

    def run():
        _co_init()
        outcome["done"] = _press_once(node.ref, ways)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(_PRESS_WAIT_S)
    if worker.is_alive():
        return True
    return outcome.get("done", False)


def focus(element) -> bool:
    try:
        _uia()
        element.SetFocus()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------

def press_keys(vk: int, flags: int = 0):
    held = [key for bit, key in _MODIFIER_KEYS if flags & bit]
    events = [_key(k, False) for k in held] + [_key(vk, False), _key(vk, True)]
    events += [_key(k, True) for k in reversed(held)]
    _send(events)
    time.sleep(0.01)


def type_text(text: str):
    """Type ``text`` as the keyboard would, one character at a time; a newline is shift+enter so
    chat boxes take it as a line break rather than sending."""
    for char in text:
        if char == "\r":
            continue
        if char == "\n":
            press_keys(0x0D, SHIFT)
        elif char == "\t":
            press_keys(0x09)
        else:
            units = char.encode("utf-16-le")
            events = []
            for i in range(0, len(units), 2):
                unit = int.from_bytes(units[i:i + 2], "little")
                for up in (False, True):
                    event = _INPUT(type=1)
                    event.u.ki = _KEYBDINPUT(wVk=0, wScan=unit, dwFlags=0x4 | (0x2 if up else 0))
                    events.append(event)
            _send(events)
        _key_taken()


_KEY_WAIT_MS = 200


def _key_taken():
    """Wait until the window taking the keys has handled the last one. An app that falls behind
    reads every typed character still queued as the latest, so "0123" would come out "3333"."""
    info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    hwnd = info.hwndFocus if user32.GetGUIThreadInfo(0, byref(info)) else None
    hwnd = hwnd or user32.GetForegroundWindow()
    if not hwnd:
        time.sleep(0.01)
        return
    # The first answer comes once the app is back at its message loop, with the key possibly
    # still queued behind it; the second, once it has taken that key too.
    result = ULONG_PTR()
    for _ in range(2):
        user32.SendMessageTimeoutW(hwnd, 0, 0, 0, 0x2, _KEY_WAIT_MS, byref(result))


def _mouse(flags: int, data: int = 0) -> "_INPUT":
    event = _INPUT(type=0)
    event.u.mi = _MOUSEINPUT(dwFlags=flags, mouseData=ctypes.c_ulong(data).value)
    return event


def click_at(x: float, y: float, double: bool = False):
    user32.SetCursorPos(int(round(x)), int(round(y)))
    time.sleep(0.03)
    for _ in range(2 if double else 1):
        _send([_mouse(0x2), _mouse(0x4)])
        time.sleep(0.04)


def scroll_at(x: float, y: float, pixels: int):
    """Scroll the view under (x, y); positive ``pixels`` move the content up, as scrolling down does.
    A wheel notch scrolls about three lines, taken here as 100 pixels."""
    user32.SetCursorPos(int(round(x)), int(round(y)))
    time.sleep(0.03)
    for _ in range(max(1, int(round(abs(pixels) / 100)))):
        _send([_mouse(0x800, -120 if pixels > 0 else 120)])
        time.sleep(0.015)


def capture_region(path: str, frame: Tuple[float, float, float, float]) -> bool:
    x, y, w, h = (int(round(v)) for v in frame)
    try:
        from PIL import ImageGrab
        ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True).save(path)
    except Exception:
        return False
    return os.path.exists(path)
