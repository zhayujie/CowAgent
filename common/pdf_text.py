"""PDF page text shared by the read and web_fetch tools.

pypdf's ``extract_text()`` covers what is drawn on the page itself. What someone
typed, picked or ticked in a fillable form is stored apart from it, in the
page's widget annotations, and is added here.
"""

from common.log import logger

# Annotation flags (/F): fields that are not shown on screen.
_HIDDEN = 1 << 1
_NO_VIEW = 1 << 5
# Field flags (/Ff).
_PASSWORD = 1 << 13
_RADIO = 1 << 15
_PUSH_BUTTON = 1 << 16

# A field's settings can come from its parents; damaged files can loop here.
_MAX_PARENTS = 32


def pdf_page_text(page) -> str:
    """Text of a pypdf page, followed by its filled-in form fields."""
    text = page.extract_text() or ""
    try:
        fields = _form_field_lines(page)
    except Exception as e:
        # A broken form must not cost the text of the page.
        logger.debug(f"[pdf_text] Could not read form fields: {e}")
        fields = []
    if not fields:
        return text
    form = "[Form fields]\n" + "\n".join(fields)
    return f"{text.rstrip()}\n\n{form}" if text.strip() else form


def _form_field_lines(page) -> list:
    """One ``label: value`` entry per filled field, in the page's annotation order."""
    lines = []
    seen = set()
    for widget in _resolve(page.get("/Annots")) or []:
        widget = _resolve(widget)
        if not hasattr(widget, "get") or widget.get("/Subtype") != "/Widget":
            continue
        if _flags(widget.get("/F")) & (_HIDDEN | _NO_VIEW):
            continue
        value = _field_value(widget)
        if not value:
            continue
        # A field shown in several places has a widget for each, with the name only on their parent.
        field = next((node for node in _with_parents(widget) if "/T" in node), widget)
        if (id(field), value) in seen:
            continue
        seen.add((id(field), value))
        lines.append(f"{_field_label(field)}: {value}")
    return lines


def _field_value(widget) -> str:
    kind = _inherited(widget, "/FT")
    flags = _flags(_inherited(widget, "/Ff"))
    if kind == "/Btn" and not flags & _PUSH_BUTTON:
        return _button_value(widget, flags)
    if kind == "/Ch":
        return _choice_value(widget)
    if kind == "/Tx" and not flags & _PASSWORD:
        return _to_text(_inherited(widget, "/V"))
    return ""


def _button_value(widget, flags) -> str:
    # /AS is the state this box is drawn in. Without it, the field's value decides.
    state = _to_text(widget.get("/AS") or _inherited(widget, "/V")).lstrip("/")
    if state in ("", "Off"):
        return ""
    # Some writers number the states and keep their real names in /Opt.
    options = _inherited(widget, "/Opt") or []
    if state.isdecimal() and int(state) < len(options):
        state = _to_text(options[int(state)]) or state
    return state if flags & _RADIO else f"checked ({state})"


def _choice_value(widget) -> str:
    # An option is its text, or a pair of the stored value and the text on screen.
    shown = {}
    for option in _inherited(widget, "/Opt") or []:
        option = _resolve(option)
        if isinstance(option, list) and len(option) == 2:
            shown[_to_text(option[0])] = _to_text(option[1])
    value = _inherited(widget, "/V")
    picked = [_to_text(item) for item in (value if isinstance(value, list) else [value])]
    return ", ".join(shown.get(item) or item for item in picked if item)


def _field_label(field) -> str:
    """The field's description for users, or else its full name."""
    label = _to_text(field.get("/TU"))
    if not label:
        names = [_to_text(node.get("/T")) for node in _with_parents(field)]
        label = ".".join(name for name in reversed(names) if name)
    return " ".join(label.split()) or "Unnamed field"


def _with_parents(node):
    for _ in range(_MAX_PARENTS):
        if not hasattr(node, "get"):
            return
        yield node
        node = _resolve(node.get("/Parent"))


def _inherited(widget, key):
    for node in _with_parents(widget):
        if key in node:
            return _resolve(node.get(key))
    return None


def _resolve(value):
    """Follow an indirect reference."""
    return value.get_object() if hasattr(value, "get_object") else value


def _flags(value) -> int:
    value = _resolve(value)
    return int(value) if isinstance(value, (int, float)) else 0


def _to_text(value) -> str:
    value = _resolve(value)
    if value is None:
        return ""
    if hasattr(value, "get_data"):
        # Long text can be kept in a stream.
        value = value.get_data()
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
