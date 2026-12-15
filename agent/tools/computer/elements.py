"""What the computer tool reads from a window, on every platform.

A platform module turns its own accessibility tree into the roles macOS uses
(``AXButton``, ``AXTextField`` ...), and ``collect`` lists what can be seen or
acted on the same way for both.
"""

import time
from typing import Any, Callable, List, NamedTuple, Optional, Tuple

LABEL_LIMIT = 80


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


class Snapshot:
    """The elements of an app's front window, numbered from 1, with references held."""

    def __init__(self, free: Optional[Callable[[Any], None]] = None):
        self.nodes: List[Node] = []
        self.window_title = ""
        self.window_frame: Optional[Tuple[float, float, float, float]] = None
        self.truncated = False
        self._refs: List[Any] = []
        self._free = free

    def release(self):
        if self._free is not None:
            for ref in self._refs:
                self._free(ref)
        self._refs = []
        self.nodes = []

    def keep(self, ref):
        self._refs.append(ref)
        return ref


class Element(NamedTuple):
    """One element as a platform reads it."""
    role: str
    subrole: str
    title: str
    description: str
    value: Any
    placeholder: str
    frame: Optional[Tuple[float, float, float, float]]
    enabled: bool
    children: List[Any]
    focused: bool = False


# Controls a person acts on: listed with whatever text they carry, and they absorb the
# text inside them so it is not listed a second time.
CONTROLS = {
    "AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXComboBox",
    "AXTextField", "AXTextArea", "AXSlider", "AXIncrementor", "AXLink", "AXDisclosureTriangle",
    "AXMenuItem", "AXMenuBarItem", "AXColorWell", "AXDateField", "AXRow", "AXTab",
    "AXSegmentedControl", "AXSearchField", "AXSwitch", "AXToggle",
}
TEXT_ROLES = {"AXStaticText", "AXHeading"}
ROW_PARTS = {"AXCell", "AXTextField", "AXTextArea", "AXImage", "AXGroup"}
SKIP_ROLES = {"AXScrollBar", "AXValueIndicator", "AXGrowArea", "AXRuler", "AXUnknown"}
FIELD_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
VALUE_ROLES = FIELD_ROLES | {"AXCheckBox", "AXRadioButton", "AXSlider", "AXSwitch", "AXToggle", "AXPopUpButton",
                             "AXIncrementor"}
# Controls that do what a click would when pressed through accessibility, without the pointer.
PRESSABLE = {"AXButton", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXMenuButton", "AXLink",
             "AXDisclosureTriangle", "AXMenuItem", "AXMenuBarItem", "AXTab", "AXSwitch", "AXToggle"}


def clip(text: Any, limit: int = LABEL_LIMIT) -> str:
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


def collect(snap: Snapshot, roots: List[Tuple[Any, Any]], read: Callable[[Any], Optional[Element]],
            max_nodes: int = 600, max_visits: int = 3000, budget_s: float = 3.0, clip_role: str = "AXScrollArea"):
    """Walk each (element, bounds) root, listing what can be seen or acted on into ``snap``."""
    deadline = time.monotonic() + budget_s
    visits = 0

    def walk(element, depth: int, bounds, inside_control: bool, in_row: bool) -> List[str]:
        """Visit ``element``; return the texts it holds that no listed control claimed."""
        nonlocal visits
        if visits >= max_visits or time.monotonic() > deadline:
            snap.truncated = True
            return []
        visits += 1
        info = read(element)
        if info is None or info.role in SKIP_ROLES:
            return []
        role, subrole, frame = info.role, info.subrole or "", info.frame
        own = clip(info.title) or clip(info.description)
        # Inside a row (a file, a chat, a message) the cells, names and icons are what the
        # row says, not things to act on one by one.
        as_text = role in TEXT_ROLES or (in_row and role in ROW_PARTS) or (
            inside_control and role in ("AXImage", "AXGroup"))
        is_control = not as_text and (
            role in CONTROLS or (role in ("AXImage", "AXGroup") and bool(own)))
        clip_bounds = frame if role == clip_role and frame else bounds
        index = None
        if is_control and _visible(frame, bounds) and len(snap.nodes) < max_nodes:
            index = len(snap.nodes)
            node = Node(element, role, subrole, "", None, frame, info.enabled is not False, depth)
            node.focused = bool(info.focused)
            snap.nodes.append(node)
        texts: List[str] = []
        for child in info.children:
            texts.extend(walk(child, depth + 1, clip_bounds, inside_control or index is not None,
                              in_row or role == "AXRow"))
        if as_text:
            text = own or (clip(info.value) if role != "AXImage" else "")
            if text:
                texts.insert(0, text)
            if not texts or not _visible(frame, bounds):
                return []
            if inside_control:
                return texts
            if len(snap.nodes) < max_nodes:
                snap.nodes.append(Node(element, role, subrole, clip(" ".join(texts)), None, frame, True, depth))
            return []
        if index is not None:
            node = snap.nodes[index]
            node.label = own or clip(" ".join(texts)) or clip(info.placeholder)
            if role in VALUE_ROLES:
                node.value = info.value if subrole != "AXSecureTextField" else None
                if role in FIELD_ROLES and not own and info.placeholder:
                    node.label = clip(info.placeholder)
            return []
        return texts

    for root, bounds in roots:
        walk(root, 0, bounds, False, False)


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


def describe(node: Node) -> str:
    # The Windows 7 build runs Python 3.8, which has no str.removeprefix.
    role = node.role[2:] if node.role.startswith("AX") else node.role
    kind = _SUBROLE_NAMES.get(node.subrole) or _ROLE_NAMES.get(node.role) or role.lower()
    parts = [kind]
    if node.label:
        parts.append(f'"{node.label}"')
    value = node.value
    if node.role in ("AXCheckBox", "AXSwitch", "AXToggle") or (node.role == "AXRadioButton"):
        if isinstance(value, (int, float, bool)):
            parts.append("on" if value else "off")
    elif isinstance(value, str) and value.strip() and value.strip() != node.label:
        parts.append(f'value="{clip(value)}"')
    elif isinstance(value, float) and node.role in ("AXSlider", "AXIncrementor"):
        parts.append(f"value={value:g}")
    if node.focused:
        parts.append("(focused)")
    if not node.enabled:
        parts.append("(disabled)")
    return " ".join(parts)
