"""
Browser service - Playwright wrapper managing browser lifecycle and page operations.

All Playwright calls run on a dedicated background thread so that callers from
any worker thread can safely use the service.  An idle-timeout mechanism
automatically shuts down the browser (and its thread) after a configurable
period of inactivity to free resources.
"""

import os
import re
import sys
import json
import uuid
import queue
import signal
import threading
import time
from contextlib import contextmanager
from typing import Optional, Dict, Any, List, Callable

from agent.tools.browser import browser_settings
from common.log import logger
from common.runtime_identity import current_identity
from common.utils import expand_path, is_cloud_deployment, memory_headroom_mb


_DEFAULT_USER_DATA_DIR = "~/.cow/browser_profile"

# Bounds for the renderer's JS heap cap. The floor is what even simple pages need
# to run at all; the ceiling is where constraining it stops being useful. The
# fraction leaves the rest of the available memory for the renderer's non-JS
# allocations and for the browser / driver processes.
_V8_HEAP_MIN_MB = 128
_V8_HEAP_MAX_MB = 512
_V8_HEAP_DEFAULT_MB = 256
_V8_HEAP_FRACTION = 0.4

try:
    from playwright.sync_api import sync_playwright, Browser, BrowserContext, Page, Playwright
    _HAS_PLAYWRIGHT = True
except ImportError:
    _HAS_PLAYWRIGHT = False


# ---------------------------------------------------------------------------
# Snapshot DOM helpers
# ---------------------------------------------------------------------------

# Tags that typically carry useful content for an agent
_INTERACTIVE_TAGS = {
    "a", "button", "input", "textarea", "select", "option",
    "label", "details", "summary",
}
_SEMANTIC_TAGS = {
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "li", "td", "th", "caption", "figcaption", "blockquote", "pre", "code",
    "nav", "main", "article", "section", "header", "footer", "form", "table",
    "img", "video", "audio",
}
_KEEP_TAGS = _INTERACTIVE_TAGS | _SEMANTIC_TAGS

_SNAPSHOT_JS = """
(selector) => {
    const KEEP = new Set(%s);
    const INTERACTIVE = new Set(%s);
    const SKIP = new Set(["script","style","noscript","svg","path","meta","link","br","hr"]);
    const CLICKABLE_ROLES = new Set([
        "button","link","tab","menuitem","menuitemcheckbox","menuitemradio",
        "option","switch","checkbox","radio","combobox","searchbox","slider",
        "spinbutton","textbox","treeitem"
    ]);
    let refCounter = 0;
    const refMap = {};

    // Nodes inside an iframe belong to that frame's window, so a plain
    // instanceof against this window's HTMLElement would miss them.
    function isHTML(el) {
        const view = el.ownerDocument && el.ownerDocument.defaultView;
        return !!view && el instanceof view.HTMLElement;
    }

    function styleOf(el) {
        return el.ownerDocument.defaultView.getComputedStyle(el);
    }

    // What actually renders under a node: an open shadow root replaces the
    // light children, which only show up through the slots they are assigned to.
    function renderedChildren(node) {
        if (node.shadowRoot) return node.shadowRoot.childNodes;
        if (node.tagName === "SLOT") {
            const assigned = node.assignedNodes({flatten: true});
            return assigned.length ? assigned : node.childNodes;
        }
        return node.childNodes;
    }

    function visible(el) {
        if (!isHTML(el)) return true;
        const st = styleOf(el);
        if (st.display === "none" || st.visibility === "hidden") return false;
        if (parseFloat(st.opacity) === 0) return false;
        return true;
    }

    // Strong signals: these attributes alone are enough to mark as interactive
    function hasStrongInteractiveSignal(el) {
        const role = el.getAttribute("role");
        if (role && CLICKABLE_ROLES.has(role)) return true;
        if (el.hasAttribute("onclick") || el.hasAttribute("tabindex")) return true;
        if (el.hasAttribute("data-click") || el.hasAttribute("data-action")) return true;
        if (el.getAttribute("contenteditable") === "true") return true;
        return false;
    }

    // Check if cursor:pointer is set directly (not just inherited from parent)
    function hasOwnPointerCursor(el) {
        try {
            const st = styleOf(el);
            if (st.cursor !== "pointer") return false;
            const parent = el.parentElement;
            if (parent) {
                const pst = styleOf(parent);
                if (pst.cursor === "pointer") return false;
            }
            return true;
        } catch(e) {}
        return false;
    }

    function hasTextOrContent(el) {
        const t = el.textContent || "";
        if (t.trim().length > 0) return true;
        if (el.querySelector("img,video,audio,canvas")) return true;
        const ariaLabel = el.getAttribute("aria-label");
        if (ariaLabel && ariaLabel.trim()) return true;
        const title = el.getAttribute("title");
        if (title && title.trim()) return true;
        return false;
    }

    function isImplicitInteractive(el) {
        if (hasStrongInteractiveSignal(el)) return true;
        if (hasOwnPointerCursor(el) && hasTextOrContent(el)) return true;
        return false;
    }

    function getTextContent(el) {
        let text = "";
        for (const ch of el.childNodes) {
            if (ch.nodeType === Node.TEXT_NODE) {
                text += ch.textContent;
            }
        }
        return text.trim();
    }

    function walk(node) {
        if (node.nodeType === Node.TEXT_NODE) {
            const t = node.textContent.trim();
            return t ? t : null;
        }
        if (node.nodeType !== Node.ELEMENT_NODE) return null;
        const tag = node.tagName.toLowerCase();
        if (SKIP.has(tag)) return null;
        if (!visible(node)) return null;

        if (tag === "iframe" || tag === "frame") {
            let doc = null;
            try { doc = node.contentDocument; } catch (e) {}
            const frame = { tag: "iframe" };
            const src = node.getAttribute("src");
            if (src) frame.src = src;
            if (doc && doc.body) {
                const inner = walk(doc.body);
                if (inner !== null) frame.children = Array.isArray(inner) ? inner : [inner];
            } else {
                frame.text = "(cross-origin frame: contents not readable here)";
            }
            return frame;
        }

        const children = [];
        for (const ch of renderedChildren(node)) {
            const r = walk(ch);
            if (r !== null) children.push(r);
        }

        const nativeInteractive = INTERACTIVE.has(tag);
        const implicitInteractive = !nativeInteractive && isHTML(node) && isImplicitInteractive(node);
        const keep = KEEP.has(tag) || implicitInteractive;

        if (!keep) {
            if (children.length === 0) return null;
            if (children.length === 1) return children[0];
            return children;
        }

        const obj = { tag };
        if (nativeInteractive || implicitInteractive) {
            refCounter++;
            obj.ref = refCounter;
            refMap[refCounter] = node;
        }

        if (implicitInteractive) {
            const role = node.getAttribute("role");
            if (role) obj.role = role;
            const directText = getTextContent(node);
            if (!directText && children.length === 0) {
                const ariaLabel = node.getAttribute("aria-label");
                const title = node.getAttribute("title");
                if (ariaLabel) obj.ariaLabel = ariaLabel;
                else if (title) obj.ariaLabel = title;
            }
        }

        // Attributes
        if (tag === "a" && node.href) obj.href = node.getAttribute("href");
        if (tag === "img") {
            obj.alt = node.alt || "";
            // Lazy loaders keep the real address in a data attribute until the
            // image scrolls into view, leaving src a placeholder.
            const lazy = node.getAttribute("data-src") || node.getAttribute("data-original")
                || node.getAttribute("data-lazy-src");
            const src = node.getAttribute("src") || "";
            // Icons are most of the images on a page and their addresses only
            // crowd out content, so leave out anything drawn small.
            const box = node.getBoundingClientRect();
            const icon = box.width > 0 && box.height > 0 && (box.width < 48 || box.height < 48);
            if (!icon) obj.src = (lazy && (!src || src.startsWith("data:"))) ? lazy : (node.currentSrc || src);
        }
        if (tag === "input" || tag === "textarea" || tag === "select") {
            obj.type = node.type || "text";
            obj.name = node.name || undefined;
            obj.value = node.value || undefined;
            obj.placeholder = node.placeholder || undefined;
            if (node.disabled) obj.disabled = true;
            if (node.readOnly) obj.readonly = true;
            if (tag === "input" && node.type === "checkbox") obj.checked = node.checked;
        }
        if (tag === "button") {
            if (node.disabled) obj.disabled = true;
        }
        if (tag === "option") {
            obj.value = node.value;
            if (node.selected) obj.selected = true;
        }
        if (tag === "label" && node.htmlFor) obj.for = node.htmlFor;

        // Role / aria-label for native interactive & semantic elements
        if (!implicitInteractive) {
            const role = node.getAttribute("role");
            if (role) obj.role = role;
            const ariaLabel = node.getAttribute("aria-label");
            if (ariaLabel) obj.ariaLabel = ariaLabel;
        }

        // Children
        if (children.length === 1 && typeof children[0] === "string") {
            obj.text = children[0];
        } else if (children.length > 0) {
            obj.children = children;
        }

        return obj;
    }

    const root = selector ? document.querySelector(selector) : document.body;
    if (!root) throw new Error("Snapshot selector not found: " + selector);
    const result = walk(root);
    window.__cowRefMap = refMap;
    return { tree: result, refCount: refCounter };
}
""" % (
    str(list(_KEEP_TAGS)),
    str(list(_INTERACTIVE_TAGS)),
)

# Returning the snapshot as ONE JSON string instead of a nested object is a big
# win in the frozen desktop build: Playwright serializes a nested return value
# node-by-node over many driver<->python protocol round trips, and each round
# trip carries fixed overhead that is dramatically amplified in the frozen
# bundle (a ~300-node tree can take 20s+). JSON.stringify in-page collapses it
# to a single string transfer; Python then json.loads it. Behaviour identical.
_SNAPSHOT_JS_STR = "selector => JSON.stringify((%s)(selector))" % _SNAPSHOT_JS.strip()

# Records when a person last touched the page, so the idle timer does not close
# a window someone is working in. Agent input counts too, which is harmless: the
# agent's own actions already keep the timer alive.
_INPUT_TRACKER_JS = """
(() => {
    if (window.__cowInputTracker) return;
    window.__cowInputTracker = true;
    const mark = (e) => {
        if (!e.isTrusted) return;
        const now = Date.now();
        if (e.type === "mousemove" && now - (window.__cowLastInput || 0) < 5000) return;
        window.__cowLastInput = now;
    };
    for (const type of ["pointerdown", "keydown", "wheel", "input", "touchstart", "mousemove"]) {
        window.addEventListener(type, mark, {capture: true, passive: true});
    }
})();
"""

_FIELD_STATE_JS = """el => ({
    tag: el.tagName.toLowerCase(),
    type: (el.type || "").toLowerCase(),
    disabled: !!el.disabled || el.getAttribute("aria-disabled") === "true",
    readonly: !!el.readOnly || el.getAttribute("aria-readonly") === "true",
    editable: el.isContentEditable || ["input", "textarea", "select"].includes(el.tagName.toLowerCase()),
})"""

# Click el without hit testing and describe what sits on top of it, looked up
# in el's own document or shadow root (Playwright's error may name an
# element of an outer frame instead).
_DOM_CLICK_JS = """el => {
    const r = el.getBoundingClientRect();
    const root = el.getRootNode().elementFromPoint ? el.getRootNode() : el.ownerDocument;
    const top = root.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    const doc = el.ownerDocument;
    let cover = null;
    if (top && top !== el && !el.contains(top) && top !== doc.documentElement && top !== doc.body) {
        cover = "<" + top.tagName.toLowerCase();
        for (const name of ["id", "class", "role", "aria-label"]) {
            const value = top.getAttribute(name);
            if (value) cover += ` ${name}="${value.slice(0, 60)}"`;
        }
        cover += ">";
    }
    el.click();
    return cover;
}"""

# Scroll position of the page and of the innermost container under (x, y) that
# can scroll along the axis, so a scroll reports what actually moved.
_SCROLL_STATE_JS = """([x, y, vertical]) => {
    const root = document.scrollingElement || document.documentElement;
    const state = el => vertical
        ? {pos: Math.round(el.scrollTop), max: Math.max(0, el.scrollHeight - el.clientHeight)}
        : {pos: Math.round(el.scrollLeft), max: Math.max(0, el.scrollWidth - el.clientWidth)};
    const scrolls = el => {
        const overflow = getComputedStyle(el)[vertical ? "overflowY" : "overflowX"];
        return /auto|scroll|overlay/.test(overflow) && state(el).max > 0;
    };
    let el = document.elementFromPoint(x, y);
    while (el && el !== root && el !== document.body && !scrolls(el)) {
        el = el.parentElement || (el.getRootNode() && el.getRootNode().host) || null;
    }
    let box = null;
    if (el && el !== root && el !== document.body) {
        const cls = (typeof el.className === "string" && el.className.trim().split(/\\s+/)[0]) || "";
        const name = "<" + el.tagName.toLowerCase() + (el.id ? "#" + el.id : cls ? "." + cls : "") + ">";
        box = {name, ...state(el)};
    }
    return {
        page: {...state(root), x: Math.round(scrollX), y: Math.round(scrollY), height: root.scrollHeight},
        box,
    };
}"""

_DEFAULT_SESSION = "default"


def _session_key() -> str:
    """Which conversation the calling thread is working for."""
    identity = current_identity()
    if not identity.session_id:
        return _DEFAULT_SESSION
    return f"{identity.agent_id or ''}:{identity.session_id}"


def _page_closed(page) -> bool:
    is_closed = getattr(page, "is_closed", None)
    if not callable(is_closed):
        return False
    try:
        return bool(is_closed())
    except Exception:
        return True


class BrowserTabError(RuntimeError):
    """A tab request the agent can fix itself, reported as-is."""


_BROWSER_DEAD_HINTS = (
    "has been closed",
    "browser has disconnected",
    "target closed",
    "browser closed",
    "context or browser has been closed",
    "connection closed while reading from the driver",
)


def _is_browser_dead_error(err: Exception) -> bool:
    """Return True if *err* indicates the browser / page died out from under us."""
    msg = str(err).lower()
    return any(h in msg for h in _BROWSER_DEAD_HINTS)


def _should_use_headless() -> bool:
    """Decide headless mode: headless on Linux servers without display, headed elsewhere."""
    if sys.platform in ("win32", "darwin"):
        return False
    # Linux: check for display
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return False
    return True


# Command-line markers identifying the processes a launch spawns (the engine
# itself plus the driver supervising it). Only descendants of our own process are
# ever considered, so matching on these is enough to leave unrelated children —
# e.g. anything started by the bash tool — alone.
_BROWSER_PROCESS_MARKERS = (
    "ms-playwright",
    "playwright/driver",
    "headless_shell",
    "chrome-linux",
    "chrome.exe",
    "chromium",
    "Google Chrome",
    "Microsoft Edge",
)


def _process_table() -> Dict[int, tuple]:
    """Map pid -> (ppid, cmdline) for every visible process.

    Reads /proc directly where available, so this keeps working on minimal images
    that ship no process utilities, falls back to `ps` elsewhere, and uses the
    CIM process list on Windows where neither exists.
    """
    table: Dict[int, tuple] = {}
    if sys.platform == "win32":
        try:
            import subprocess
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-CimInstance Win32_Process | "
                 "Select-Object ProcessId,ParentProcessId,CommandLine | "
                 "ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=15,
            ).stdout
            rows = json.loads(out) if out.strip() else []
            if isinstance(rows, dict):
                rows = [rows]
            for row in rows:
                try:
                    table[int(row["ProcessId"])] = (int(row["ParentProcessId"]), row.get("CommandLine") or "")
                except (KeyError, TypeError, ValueError):
                    continue
        except Exception as e:
            logger.debug(f"[Browser] process listing unavailable: {e}")
        return table
    if os.path.isdir("/proc"):
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            try:
                with open(f"/proc/{pid}/stat", "rb") as f:
                    stat = f.read().decode("utf-8", "replace")
                # comm is parenthesised and may itself contain spaces, so parse
                # the numeric fields from after the last closing parenthesis;
                # ppid is the second of them.
                ppid = int(stat[stat.rfind(")") + 1:].split()[1])
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    cmdline = f.read().decode("utf-8", "replace").replace("\0", " ")
            except (OSError, ValueError, IndexError):
                continue
            table[pid] = (ppid, cmdline)
        return table

    try:
        import subprocess
        out = subprocess.run(
            ["ps", "-eo", "pid=,ppid=,command="],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception as e:
        logger.debug(f"[Browser] process listing unavailable: {e}")
        return table
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 2:
            continue
        try:
            table[int(parts[0])] = (int(parts[1]), parts[2] if len(parts) > 2 else "")
        except ValueError:
            continue
    return table


def _kill_browser_descendants(root_pid: int) -> int:
    """Force-kill every browser process descended from *root_pid*.

    Returns how many were killed. Used when the launch thread is wedged and will
    never run its own teardown, in which case these processes would otherwise
    hold their memory for the remaining lifetime of the parent process.
    """
    table = _process_table()
    children: Dict[int, List[int]] = {}
    for pid, (ppid, _cmdline) in table.items():
        children.setdefault(ppid, []).append(pid)

    ordered: List[int] = []
    pending = list(children.get(root_pid, []))
    while pending:
        pid = pending.pop(0)
        ordered.append(pid)
        pending.extend(children.get(pid, []))

    sig = getattr(signal, "SIGKILL", signal.SIGTERM)
    killed = 0
    # Deepest first, so a supervisor cannot spawn replacements while we work.
    for pid in reversed(ordered):
        cmdline = table.get(pid, (0, ""))[1]
        if not any(marker in cmdline for marker in _BROWSER_PROCESS_MARKERS):
            continue
        try:
            os.kill(pid, sig)
            killed += 1
        except OSError:
            pass
    return killed


def _flatten_tree(node, indent=0) -> List[str]:
    """Convert snapshot tree to compact text lines for LLM consumption."""
    if node is None:
        return []
    if isinstance(node, str):
        return [" " * indent + node]
    if isinstance(node, list):
        lines = []
        for child in node:
            lines.extend(_flatten_tree(child, indent))
        return lines
    if not isinstance(node, dict):
        return []

    tag = node.get("tag", "?")
    ref = node.get("ref")
    parts = [tag]
    if ref:
        parts[0] = f"[{ref}] {tag}"

    # Inline attributes
    for attr in ("type", "name", "href", "src", "alt", "role", "ariaLabel", "placeholder", "value"):
        val = node.get(attr)
        if val:
            # Truncate long values
            s = str(val)
            if s.startswith("data:"):
                s = s[:s.find(",") + 1] + "..." if "," in s[:60] else s[:20] + "..."
            elif attr == "src" and len(s) > 80:
                # The file name at the end tells images apart; keep both ends.
                s = s[:40] + "..." + s[-37:]
            elif len(s) > 80:
                s = s[:77] + "..."
            parts.append(f'{attr}="{s}"')

    for flag in ("disabled", "readonly", "checked", "selected"):
        if node.get(flag):
            parts.append(flag)

    prefix = " " * indent
    header = prefix + " ".join(parts)

    text = node.get("text")
    if text:
        # Truncate long text
        if len(text) > 120:
            text = text[:117] + "..."
        header += f": {text}"

    lines = [header]
    children = node.get("children", [])
    for child in children:
        lines.extend(_flatten_tree(child, indent + 2))
    return lines


# How often the idle browser thread lets Playwright read driver events (see
# _pump_events); each turn is one cheap round trip to the driver.
_IDLE_PUMP_S = 0.2

# How long _submit() waits for one action. Model-supplied timeouts stay a bit
# below it so Playwright gives up before the caller does; to Playwright,
# timeout=0 means "no timeout".
_BROWSER_OP_BUDGET_S = 120
_MODEL_TIMEOUT_CEILING_MS = (_BROWSER_OP_BUDGET_S - 5) * 1000


def _clamp_timeout(timeout, default: int) -> int:
    """Keep a model-supplied timeout within the budget _submit() waits for."""
    try:
        value = int(timeout)
    except (TypeError, ValueError):
        return default
    if value <= 0:
        return _MODEL_TIMEOUT_CEILING_MS
    return min(value, _MODEL_TIMEOUT_CEILING_MS)


def _to_css_pixels(path: str, css_width, dpr: float) -> Dict[str, Any]:
    """Shrink a device-pixel screenshot to CSS pixels and report the image size.

    scale="css" divides by the context's deviceScaleFactor, which is unset on
    contexts reached through connect_over_cdp, so on a high-DPI display those
    screenshots come back at device pixels.
    """
    try:
        from PIL import Image
        with Image.open(path) as img:
            width, height = img.size
            if css_width and dpr > 1.01 and abs(width - css_width * dpr) < abs(width - css_width):
                size = (max(1, round(width / dpr)), max(1, round(height / dpr)))
                img.resize(size, Image.LANCZOS).save(path)
                width, height = size
        return {"image_width": width, "image_height": height}
    except Exception as e:
        logger.debug(f"[Browser] Screenshot size check failed: {e}")
        return {}


def _single_file_error(count: int) -> str:
    return (
        f"Upload failed: this file input takes one file, but {count} were given. "
        "Upload them one at a time, or look for an input that accepts multiple files."
    )


class BrowserService:
    """Manages a Playwright browser on a dedicated background thread.

    All Playwright operations are dispatched to a single long-lived thread via
    a task queue.  Callers from *any* worker thread can use the public API
    safely.  An idle timer shuts the browser down once neither the agent nor a
    person has used it for ``idle_timeout`` seconds.

    With ``max_tabs`` above 1 every conversation gets tabs of its own in the
    shared window; at 1, all conversations share one tab as before.
    """

    # Generous enough for a cold start on a loaded machine, while still bounding
    # how long a launch that will never finish can hold a caller.
    _STARTUP_TIMEOUT_DEFAULT = 60  # seconds

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self._config = config or {}
        self._headless: Optional[bool] = None
        self._screenshot_dir: Optional[str] = None

        # Background thread state
        self._thread: Optional[threading.Thread] = None
        self._task_queue: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._alive = False
        self._ready = threading.Event()

        # Playwright objects (only accessed on the background thread)
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

        # When we drive a system Chrome/Edge, we spawn it ourselves with a
        # debugging port and attach over CDP (see chrome_launcher). This avoids
        # the macOS Automation prompt + multi-second stall that
        # chromium.launch(channel=...) incurs. Holds the child process owner.
        self._chrome_launcher = None
        # Path to the system browser executable when using system-chrome mode.
        self._system_exe: Optional[str] = None

        # Launch mode: one of "fresh" | "persistent" | "cdp".
        # - cdp: connect to an externally launched Chrome via CDP endpoint.
        # - persistent: launch with launch_persistent_context using a user_data_dir
        #   so cookies / login state survive across runs (default).
        # - fresh: classic launch + new_context, clean state every run.
        #
        # Within persistent/fresh, the actual Chromium binary is resolved by
        # browser_env.resolve_engine(): a system Chrome/Edge (channel-based, zero
        # download) is preferred, falling back to Playwright's own downloaded
        # Chromium. `self._channel` is the Playwright channel ("chrome"/"msedge")
        # when driving a system browser, else None (bundled Chromium).
        cdp_endpoint = self._config.get("cdp_endpoint") or ""
        persistent_flag = self._config.get("persistent", True)
        user_data_dir_cfg = self._config.get("user_data_dir")
        if user_data_dir_cfg is None:
            user_data_dir_cfg = _DEFAULT_USER_DATA_DIR

        self._channel: Optional[str] = None
        self._cdp_endpoint: str = cdp_endpoint.strip() if isinstance(cdp_endpoint, str) else ""
        if self._cdp_endpoint:
            self._launch_mode = "cdp"
            self._user_data_dir: str = ""
        elif persistent_flag and user_data_dir_cfg:
            self._launch_mode = "persistent"
            self._user_data_dir = expand_path(str(user_data_dir_cfg))
        else:
            self._launch_mode = "fresh"
            self._user_data_dir = ""

        # Resolve which browser engine to drive (system Chrome vs downloaded
        # Chromium). Deferred detection failures are surfaced at launch time.
        #
        # For a system Chrome/Edge we DON'T use chromium.launch(channel=...):
        # that "takes over" another app and triggers the macOS Automation
        # prompt + a long stall. Instead we spawn the browser ourselves with a
        # debugging port and attach over CDP (self._launch_mode = "system-cdp").
        # `self._system_exe` is the browser executable; the persistent
        # user_data_dir keeps login state across sessions.
        if self._launch_mode != "cdp":
            try:
                from agent.tools.browser.browser_env import resolve_engine
                engine = resolve_engine(self._config)
                if engine["mode"] == "system-chrome":
                    self._channel = engine["channel"]
                    self._system_exe = engine.get("path")
                    # Only switch to spawn+CDP when we actually know the exe
                    # path (macOS/Windows/Linux detection returns it). Persist
                    # login state in a dedicated profile dir.
                    if self._system_exe:
                        self._launch_mode = "system-cdp"
                        if not self._user_data_dir:
                            self._user_data_dir = expand_path(_DEFAULT_USER_DATA_DIR)
                    logger.info(f"[Browser] Engine resolved: {engine['reason']} "
                                f"(spawn+CDP={bool(self._system_exe)})")
                elif engine["mode"] == "playwright-chromium":
                    logger.info(f"[Browser] Engine resolved: {engine['reason']}")
                else:
                    logger.info(f"[Browser] No ready engine yet: {engine['reason']}")
            except Exception as e:
                logger.debug(f"[Browser] Engine resolution skipped: {e}")

        # Idle auto-release
        self._idle_timeout: float = browser_settings.idle_timeout(self._config)
        self._idle_timer: Optional[threading.Timer] = None
        self._last_agent_activity = time.time()

        # Tab bookkeeping, touched only on the background thread. Pages are
        # keyed by object; tab ids are what the agent sees.
        self._viewport: Optional[Dict[str, int]] = None
        self._tab_owner: Dict[Any, str] = {}
        self._active_tab: Dict[str, Any] = {}
        self._tab_ids: Dict[Any, int] = {}
        self._tab_seq = 0
        self._tab_last_used: Dict[Any, float] = {}
        self._tracked_pages: set = set()
        self._agent_closed: set = set()
        self._ref_owner: Dict[Any, str] = {}
        self._last_user: Dict[Any, str] = {}
        self._previous_shared_page = None
        self._task_session: Optional[str] = None
        self._notices: Dict[str, List[str]] = {}
        self._notices_lock = threading.Lock()

        startup_cfg = self._config.get("startup_timeout")
        self._startup_timeout: float = (
            float(startup_cfg) if startup_cfg is not None else self._STARTUP_TIMEOUT_DEFAULT
        )

        # Set when the browser / page is detected to have died externally
        # (e.g. user manually closed the window). The next _submit() will then
        # tear down the stale thread and relaunch.
        self._needs_restart = False

    # ------------------------------------------------------------------
    # Background-thread lifecycle
    # ------------------------------------------------------------------

    def _start_thread(self):
        """Start the dedicated Playwright thread, blocking until it is usable.

        Raises if the browser does not become ready in time.
        """
        with self._lock:
            if self._alive and self._thread and self._thread.is_alive():
                return
            # Wait for old thread to fully exit before creating a new one
            old = self._thread
            if old and old.is_alive():
                old.join(timeout=5)
            # Fresh queue to avoid stale sentinels from a previous close()
            self._task_queue = queue.Queue()
            self._alive = True
            self._ready = threading.Event()
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="BrowserThread")
            self._thread.start()
            ready = self._ready

        # Wait outside the lock: a launch that never finishes has to be torn down
        # from here, and close() needs the same lock.
        if not ready.wait(timeout=self._startup_timeout):
            # A launch that hangs (rather than raising) leaves _alive set, so
            # without this the caller would queue work onto a thread that never
            # consumes it and then wait out a second, longer timeout on top.
            self.close()
            raise RuntimeError(
                f"Browser failed to start within {self._startup_timeout:.0f}s — "
                "not enough memory or CPU available for it. Use web_search instead "
                "and do not retry this tool."
            )

    def _run_loop(self):
        """Event loop running on the dedicated thread. Processes tasks until stopped."""
        logger.info("[Browser] Background thread started")
        me = threading.current_thread()
        task_queue = self._task_queue
        try:
            self._launch_browser()
        except Exception as e:
            logger.error(f"[Browser] Failed to launch browser: {e}")
            self._alive = False
            # The driver and Chrome may already be running; a leftover Chrome
            # holds the profile lock and makes the next launch fail too.
            try:
                self._shutdown_browser()
            except Exception as cleanup_error:
                logger.warning(f"[Browser] Cleanup after failed launch: {cleanup_error}")
            self._ready.set()
            self._drain_queue(RuntimeError(f"Browser launch failed: {e}"), task_queue)
            return
        self._ready.set()

        # Checking ownership as well as _alive keeps a thread that close() gave
        # up on from resuming once a replacement thread sets _alive again.
        while self._alive and self._thread is me:
            try:
                task = task_queue.get(timeout=_IDLE_PUMP_S)
            except queue.Empty:
                self._pump_events()
                continue
            if task is None:
                break
            self._run_task(task)

        if self._thread is me or self._thread is None:
            self._shutdown_browser()
        else:
            # The handles on self now belong to the replacement thread, and
            # close() already reclaimed the processes this one started.
            logger.info("[Browser] Abandoned thread skipped browser shutdown")
        self._drain_queue(RuntimeError("Browser thread stopped"), task_queue)
        logger.info("[Browser] Background thread exited")

    def _pump_events(self) -> None:
        """Let Playwright read what the driver has queued while no action runs.

        The sync API reads the driver's pipe only inside a call. A busy page that
        someone is using fills the pipe between actions, the driver then blocks
        writing to it, and every new tab hangs blank (it waits for the driver
        before it may run) until the agent's next action.
        """
        if getattr(self, "_needs_restart", False):
            return
        page = getattr(self, "_page", None)
        if page is None or _page_closed(page):
            context = getattr(self, "_context", None)
            try:
                page = next((p for p in context.pages if not _page_closed(p)), None) if context else None
            except Exception:
                page = None
        if page is None:
            return
        try:
            page.wait_for_timeout(0)
        except Exception as e:
            if _is_browser_dead_error(e):
                self._needs_restart = True

    def _run_task(self, task) -> None:
        """Run one queued task and publish its outcome on the caller's slot."""
        fn, args, kwargs, result_slot = task
        if result_slot.get("abandoned"):
            # The caller already hit its budget and was told the action failed.
            # These calls are not idempotent — running a click or a form submit
            # now would perform it a second time once the model retries.
            logger.warning(
                "[Browser] Dropping a task whose caller timed out before it started"
            )
            return
        # Keep consuming instead of exiting, so no caller is left waiting on
        # a queue nobody reads; close() on the next request does the teardown.
        if self._driver_connection_lost():
            result_slot["error"] = RuntimeError(
                "Browser connection lost; it will be relaunched on the next request."
            )
            result_slot["event"].set()
            self._needs_restart = True
            return
        self._task_session = result_slot.get("session")
        try:
            result_slot["value"] = fn(*args, **kwargs)
        except Exception as e:
            result_slot["error"] = e
            if _is_browser_dead_error(e):
                self._needs_restart = True
                logger.warning(
                    f"[Browser] Detected closed page/context ({e}); "
                    "will relaunch on next request."
                )
        finally:
            self._task_session = None
            result_slot["event"].set()
        if self._driver_connection_lost():
            self._needs_restart = True
            logger.warning("[Browser] Driver connection lost; will relaunch on next request.")

    def _driver_connection_lost(self) -> bool:
        """True once the connection to the Playwright driver has dropped.

        From then on any sync API call on this thread never returns and keeps a
        core busy, so no Playwright call may be made after this turns True.
        """
        pw = self._playwright
        if pw is None:
            return False
        try:
            return pw._impl_obj._connection._transport.on_error_future.done()
        except Exception:
            return False

    def _drain_queue(self, error: Exception, task_queue: Optional[queue.Queue] = None):
        """Unblock all callers waiting on the queue with an error."""
        task_queue = task_queue or self._task_queue
        while True:
            try:
                task = task_queue.get_nowait()
            except queue.Empty:
                break
            if task is None:
                continue
            _, _, _, result_slot = task
            result_slot["error"] = error
            result_slot["event"].set()

    def _v8_heap_cap_mb(self) -> int:
        """Old-space cap for the renderer's JS heap, in MB.

        This bounds the blast radius of a runaway page: on hitting the cap the tab
        dies, which the agent can recover from, whereas letting it consume all
        remaining memory takes down everything else with it.

        Derived from the memory actually available rather than fixed, so a single
        setting behaves sensibly across allocation sizes. Override with
        ``v8_heap_mb`` under ``tools.browser``.
        """
        override = self._config.get("v8_heap_mb")
        if override:
            try:
                return max(_V8_HEAP_MIN_MB, int(override))
            except (TypeError, ValueError):
                logger.debug(f"[Browser] ignoring invalid v8_heap_mb: {override!r}")

        headroom = memory_headroom_mb()
        if headroom is None:
            return _V8_HEAP_DEFAULT_MB
        # The rest of the headroom has to cover the renderer's non-JS memory plus
        # the browser and driver processes, so the heap only gets a slice.
        return int(min(_V8_HEAP_MAX_MB, max(_V8_HEAP_MIN_MB, headroom * _V8_HEAP_FRACTION)))

    def _launch_browser(self):
        """Launch / connect Chromium on the background thread."""
        # Point Playwright at our pinned download dir before any launch so a
        # bundled-Chromium fallback finds the browser downloaded to ~/.cow.
        try:
            from agent.tools.browser.browser_env import apply_browsers_path_env
            apply_browsers_path_env()
        except Exception as e:
            logger.debug(f"[Browser] apply_browsers_path_env skipped: {e}")

        if self._headless is None:
            headless_cfg = self._config.get("headless")
            self._headless = headless_cfg if headless_cfg is not None else _should_use_headless()

        launch_args = [
            "--disable-dev-shm-usage",
            # Trim first-launch overhead: skip the first-run wizard, the default
            # browser prompt, and Chrome's background/component network chatter.
            # These have no effect on page interaction but noticeably speed up
            # cold starts and each navigation.
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-component-update",
        ]
        disabled_features = ["Translate", "OptimizationHints"]
        if self._headless:
            launch_args.append("--no-sandbox")

        if is_cloud_deployment():
            launch_args.extend([
                "--disable-gpu",
                "--disable-software-rasterizer",
                "--disable-extensions",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding",
                "--no-zygote",
                # The agent drives a single tab, so keep cross-origin frames from
                # adding renderers behind our back.
                "--renderer-process-limit=1",
                # A cached page holds a whole renderer's state alive. Re-fetching
                # on back navigation is the better trade when memory is scarce.
                "--disable-back-forward-cache",
                f"--js-flags=--max-old-space-size={self._v8_heap_cap_mb()}",
            ])
            disabled_features.extend(["site-per-process", "IsolateOrigins", "TranslateUI"])

        # Chromium honours only the LAST --disable-features it receives, so every
        # feature has to go into a single switch or earlier ones are dropped.
        launch_args.append("--disable-features=" + ",".join(disabled_features))

        extra_args = self._config.get("launch_args", [])
        if extra_args:
            launch_args.extend(extra_args)

        # A fixed viewport would leave the rest of a headed window blank, so headed
        # windows follow the window size unless a viewport is configured.
        viewport_w = self._config.get("viewport_width")
        viewport_h = self._config.get("viewport_height")
        viewport: Optional[Dict[str, int]] = None
        if self._headless or viewport_w or viewport_h:
            viewport = {"width": viewport_w or 1280, "height": viewport_h or 720}
        self._viewport = viewport
        if browser_settings.is_container_runtime() and self._max_tabs() > 1:
            logger.warning(
                f"[Browser] max_tabs={self._max_tabs()} in a container: every extra "
                "tab adds memory pressure and can get the container killed"
            )
        user_agent = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        )

        self._playwright = sync_playwright().start()

        if self._launch_mode == "cdp":
            self._connect_cdp(viewport)
        elif self._launch_mode == "system-cdp":
            self._launch_system_cdp(launch_args, viewport)
        elif self._launch_mode == "persistent":
            self._launch_persistent(launch_args, viewport, user_agent)
        else:
            self._launch_fresh(launch_args, viewport, user_agent)

        logger.info("[Browser] Browser ready")

    @staticmethod
    def _viewport_kwargs(viewport: Optional[Dict[str, int]]) -> Dict[str, Any]:
        """Context kwargs for a fixed viewport, or for following the window size."""
        if viewport:
            return {"viewport": viewport}
        return {"no_viewport": True}

    def _launch_fresh(self, launch_args: List[str], viewport: Optional[Dict[str, int]], user_agent: str):
        """Classic launch: brand new Chromium with an empty context.

        When `self._channel` is set (e.g. "chrome"/"msedge"), Playwright drives
        the user's installed system browser instead of its own Chromium.
        """
        engine_label = f"system:{self._channel}" if self._channel else "chromium"
        logger.info(f"[Browser] Launching {engine_label} (fresh, headless={self._headless})")
        launch_kwargs: Dict[str, Any] = {
            "headless": self._headless,
            "args": launch_args,
        }
        if self._channel:
            launch_kwargs["channel"] = self._channel
        self._browser = self._playwright.chromium.launch(**launch_kwargs)
        self._context = self._browser.new_context(
            user_agent=user_agent,
            **self._viewport_kwargs(viewport),
        )
        self._page = self._context.new_page()
        self._wire_close_listeners()

    def _launch_persistent(self, launch_args: List[str], viewport: Optional[Dict[str, int]], user_agent: str):
        """Launch Chromium with a persistent user_data_dir so login state survives."""
        os.makedirs(self._user_data_dir, exist_ok=True)
        engine_label = f"system:{self._channel}" if self._channel else "chromium"
        logger.info(
            f"[Browser] Launching {engine_label} (persistent, headless={self._headless}, "
            f"profile={self._user_data_dir})"
        )
        persistent_kwargs: Dict[str, Any] = {
            "user_data_dir": self._user_data_dir,
            "headless": self._headless,
            "args": launch_args,
            "user_agent": user_agent,
            **self._viewport_kwargs(viewport),
        }
        # When driving a system browser, let it use its real UA instead of the
        # spoofed Chromium one (avoids UA/engine mismatch on real Chrome/Edge).
        if self._channel:
            persistent_kwargs["channel"] = self._channel
            persistent_kwargs.pop("user_agent", None)
        try:
            self._context = self._playwright.chromium.launch_persistent_context(**persistent_kwargs)
        except Exception as e:
            # Profile is locked when another Chromium instance already holds it.
            msg = str(e).lower()
            if "singletonlock" in msg or "profile" in msg or "lock" in msg:
                raise RuntimeError(
                    f"Browser profile '{self._user_data_dir}' is in use by another process. "
                    "Close the other Chromium / cow instance, or set a different "
                    "tools.browser.user_data_dir."
                ) from e
            raise

        # Persistent context has no parent Browser handle; reuse the auto-created page.
        self._browser = None
        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        self._wire_close_listeners()

    def _launch_system_cdp(self, launch_args: List[str], viewport: Optional[Dict[str, int]]):
        """Spawn the user's system Chrome/Edge with a debugging port, attach via CDP.

        This is the default for system browsers. Unlike launch(channel=...), it
        does not "take over" the browser app, so it avoids the macOS Automation
        prompt / long stall. Login state persists in the isolated user_data_dir.
        """
        from agent.tools.browser.chrome_launcher import ChromeLauncher

        os.makedirs(self._user_data_dir, exist_ok=True)
        logger.info(
            f"[Browser] Launching system:{self._channel} via spawn+CDP "
            f"(headless={self._headless}, profile={self._user_data_dir})"
        )
        self._chrome_launcher = ChromeLauncher(
            executable=self._system_exe,
            user_data_dir=self._user_data_dir,
            extra_args=launch_args,
            headless=self._headless,
        )
        endpoint = self._chrome_launcher.launch()

        try:
            self._browser = self._playwright.chromium.connect_over_cdp(endpoint)
        except Exception as e:
            if not self._chrome_launcher.adopted:
                raise
            # We reused a browser from an earlier session and it turned out not
            # to be attachable. Retrying would adopt it again, so replace it.
            logger.warning(f"[Browser] cannot attach to the reused Chrome: {e}")
            endpoint = self._chrome_launcher.relaunch_fresh()
            self._browser = self._playwright.chromium.connect_over_cdp(endpoint)
        # The spawned Chrome opens its own default context (backed by
        # user_data_dir); reuse it so cookies / logins persist.
        contexts = self._browser.contexts
        self._context = (
            contexts[0] if contexts
            else self._browser.new_context(**self._viewport_kwargs(viewport))
        )
        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        if viewport:
            try:
                self._page.set_viewport_size(viewport)
            except Exception:
                pass
        self._wire_close_listeners()

    def _connect_cdp(self, viewport: Optional[Dict[str, int]]):
        """Attach to an existing Chrome started with --remote-debugging-port."""
        endpoint = self._cdp_endpoint
        logger.info(f"[Browser] Connecting to existing Chrome via CDP: {endpoint}")
        try:
            self._browser = self._playwright.chromium.connect_over_cdp(endpoint)
        except Exception as e:
            msg = str(e).lower()
            if "econnrefused" in msg or "connect" in msg or "refused" in msg:
                raise RuntimeError(
                    f"Cannot reach Chrome at {endpoint}. The CDP browser is not "
                    "running. Ask the user to launch Chrome with "
                    "--remote-debugging-port and --user-data-dir, then retry. "
                    "Do not retry this tool until the user confirms."
                ) from e
            raise

        contexts = self._browser.contexts
        if contexts:
            self._context = contexts[0]
        else:
            self._context = self._browser.new_context(**self._viewport_kwargs(viewport))

        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        self._wire_close_listeners()

    def _wire_close_listeners(self):
        """Track tabs, and mark needs_restart when the browser / context dies externally."""
        def _on_dead(_obj=None):
            self._needs_restart = True

        try:
            if self._browser:
                self._browser.on("disconnected", _on_dead)
            if self._context:
                self._context.on("close", _on_dead)
                self._context.on("page", self._track_page)
                try:
                    self._context.add_init_script(script=_INPUT_TRACKER_JS)
                except Exception as e:
                    logger.debug(f"[Browser] input tracker not installed: {e}")
                for page in list(self._context.pages):
                    self._track_page(page)
                    # Tabs that predate the init script never ran it.
                    try:
                        page.evaluate(_INPUT_TRACKER_JS)
                    except Exception:
                        pass
            if self._page:
                self._track_page(self._page)
        except Exception as e:
            logger.debug(f"[Browser] Failed to wire close listeners: {e}")

    # ------------------------------------------------------------------
    # Tabs  (background thread only)
    # ------------------------------------------------------------------

    def _max_tabs(self) -> int:
        return browser_settings.max_tabs(getattr(self, "_config", None))

    def _track_page(self, page) -> None:
        """Watch a tab for popups and closing; safe to call more than once."""
        tracked = self._tracked_pages
        if page in tracked:
            return
        tracked.add(page)
        self._tab_seq += 1
        self._tab_ids[page] = self._tab_seq
        try:
            page.on("close", self._on_page_closed)
            page.on("popup", lambda popup, opener=page: self._on_popup(opener, popup))
        except Exception as e:
            logger.debug(f"[Browser] Failed to watch tab: {e}")

    def _on_popup(self, opener, popup) -> None:
        """A tab opened by one of ours follows its opener's owner and becomes current."""
        self._track_page(popup)
        owner = self._tab_owner.get(opener)
        if self._context is None or self._max_tabs() <= 1:
            if opener is self._page:
                self._previous_shared_page = opener
                self._page = popup
                self._notify_all_users(
                    opener, f"The page opened a new tab [{self._tab_ids.get(popup)}]; "
                    "it is now the current tab."
                )
            return
        if owner is None:
            return
        self._tab_owner[popup] = owner
        self._active_tab[owner] = popup
        self._tab_last_used[popup] = time.time()
        self._add_notice(
            owner, f"Your page opened a new tab [{self._tab_ids.get(popup)}]; it is now your "
            "current tab. Use switch_tab to go back."
        )

    def _on_page_closed(self, page) -> None:
        owner = self._tab_owner.pop(page, None)
        tab_id = self._tab_ids.get(page)
        if owner is not None and self._active_tab.get(owner) is page:
            del self._active_tab[owner]
        if page in self._agent_closed:
            self._agent_closed.discard(page)
        elif owner is not None:
            self._add_notice(owner, f"Your tab [{tab_id}] was closed, probably by the user.")
        for table in (self._tab_last_used, self._ref_owner, self._last_user):
            table.pop(page, None)
        self._tracked_pages.discard(page)
        if page is self._page:
            previous = self._previous_shared_page
            self._previous_shared_page = None
            self._page = previous if previous is not None and not _page_closed(previous) else None
        context = self._context
        if context is not None:
            try:
                if not [p for p in context.pages if not _page_closed(p)]:
                    # Last tab gone: the window is gone too, so relaunch next time.
                    self._needs_restart = True
            except Exception:
                self._needs_restart = True

    def _add_notice(self, session: str, text: str) -> None:
        with self._notices_lock:
            self._notices.setdefault(session, []).append(text)

    def _notify_all_users(self, page, text: str) -> None:
        user = self._last_user.get(page)
        if user is not None:
            self._add_notice(user, text)

    def take_notices(self) -> List[str]:
        """Messages queued for the calling conversation since its last action."""
        lock = getattr(self, "_notices_lock", None)
        if lock is None:
            return []
        with lock:
            return self._notices.pop(_session_key(), [])

    def _owned_tabs(self, session: str) -> List[Any]:
        return [p for p, owner in self._tab_owner.items() if owner == session and not _page_closed(p)]

    def _last_touched(self, page) -> float:
        """When the agent or a person last used *page*, in epoch seconds."""
        touched = self._tab_last_used.get(page, 0.0)
        try:
            stamp = page.evaluate("() => window.__cowLastInput || 0")
            touched = max(touched, float(stamp or 0) / 1000.0)
        except Exception:
            pass
        return touched

    def _open_tab(self, session: str):
        """Open a tab for *session*, within the max_tabs budget for agent tabs.

        At the limit, the least recently used tab of another conversation is
        closed to make room, so conversations that went quiet never lock out new ones.
        """
        limit = self._max_tabs()
        owned = [p for p in self._tab_owner if not _page_closed(p)]
        reclaim = None
        if len(owned) >= limit:
            others = [p for p in owned if self._tab_owner.get(p) != session]
            if not others:
                raise BrowserTabError(
                    f"Tab limit reached ({limit} agent tabs open, all of them yours). "
                    "Close tabs you no longer need with close_tab, or reuse one with switch_tab."
                )
            reclaim = min(others, key=self._last_touched)
        page = self._context.new_page()
        self._track_page(page)
        if self._viewport:
            try:
                page.set_viewport_size(self._viewport)
            except Exception:
                pass
        self._tab_owner[page] = session
        self._active_tab[session] = page
        self._tab_last_used[page] = time.time()
        if reclaim is not None:
            # Closed only after the new tab exists, so the window never loses its last tab.
            self._add_notice(
                self._tab_owner.get(reclaim),
                f"Your tab [{self._tab_ids.get(reclaim)}] was closed to make room for another "
                f"conversation (max_tabs={limit}). Navigate again if you still need the page."
            )
            self._agent_closed.add(reclaim)
            try:
                reclaim.close()
            except Exception as e:
                logger.debug(f"[Browser] Failed to close reclaimed tab: {e}")
        return page

    def _claimable_initial_page(self):
        """The blank tab the browser starts with, if nobody has used it yet."""
        page = getattr(self, "_page", None)
        if page is None or _page_closed(page) or page in self._tab_owner:
            return None
        try:
            url = page.url or ""
        except Exception:
            return None
        if url in ("", "about:blank") or url.startswith(("chrome://newtab", "edge://newtab")):
            return page
        return None

    def _current_page(self):
        """The tab the calling conversation is working in, opening one when needed."""
        session = getattr(self, "_task_session", None) or _DEFAULT_SESSION
        context = getattr(self, "_context", None)
        if context is None:
            return self._page
        if self._max_tabs() <= 1:
            page = self._page
            if page is None or _page_closed(page):
                page = self._page = context.new_page()
                self._track_page(page)
            previous = self._last_user.get(page)
            if previous is not None and previous != session:
                self._add_notice(
                    session, "Another conversation used the browser since your last action, "
                    "so the page may have changed. Take a snapshot before using element refs."
                )
            self._last_user[page] = session
            return page

        page = self._active_tab.get(session)
        if page is None or _page_closed(page):
            mine = self._owned_tabs(session)
            if mine:
                page = max(mine, key=lambda p: self._tab_last_used.get(p, 0))
                self._active_tab[session] = page
            else:
                page = self._claimable_initial_page()
                if page is not None:
                    self._tab_owner[page] = session
                    self._active_tab[session] = page
                else:
                    page = self._open_tab(session)
        self._tab_last_used[page] = time.time()
        self._last_user[page] = session
        return page

    def _tab_line(self, page, session: str) -> str:
        tab_id = self._tab_ids.get(page, "?")
        owner = self._tab_owner.get(page)
        if owner is not None and owner != session:
            return f"  [{tab_id}] (in use by another conversation)"
        try:
            title = page.title()
        except Exception:
            title = ""
        try:
            url = page.url
        except Exception:
            url = ""
        if owner == session:
            marker = "* " if self._active_tab.get(session) is page else "  "
            label = "yours, current" if marker == "* " else "yours"
        else:
            marker, label = "  ", "not owned by a conversation, e.g. opened by the user"
        return f"{marker}[{tab_id}] {title or '(untitled)'} ({url}) — {label}"

    def _do_list_tabs(self) -> str:
        session = self._task_session or _DEFAULT_SESSION
        context = self._context
        pages = [p for p in (context.pages if context else [self._page]) if p and not _page_closed(p)]
        for page in pages:
            self._track_page(page)
        limit = self._max_tabs()
        if limit <= 1:
            page = self._current_page()
            return (
                f"Single-tab mode (max_tabs=1): all conversations share one tab and "
                f"navigate replaces it.\n* [{self._tab_ids.get(page, '?')}] "
                f"{page.title() or '(untitled)'} ({page.url})"
            )
        owned = len([p for p in pages if p in self._tab_owner])
        lines = [f"Tabs: {len(pages)} open, {owned}/{limit} agent tabs"]
        lines.extend(self._tab_line(p, session) for p in sorted(pages, key=lambda p: self._tab_ids.get(p, 0)))
        if session not in self._active_tab:
            lines.append("You have no tab yet; the next action opens one.")
        return "\n".join(lines)

    def _find_tab(self, tab_id: int):
        for page, known_id in self._tab_ids.items():
            if known_id == tab_id and not _page_closed(page):
                return page
        raise BrowserTabError(f"No open tab [{tab_id}]. Use the tabs action to list them.")

    def _require_multi_tab(self) -> None:
        if self._context is None or self._max_tabs() <= 1:
            raise BrowserTabError(
                "This deployment runs a single browser tab (max_tabs=1), so tabs cannot "
                "be opened or switched; navigate replaces the current page."
            )

    def _do_new_tab(self) -> Dict[str, Any]:
        self._require_multi_tab()
        session = self._task_session or _DEFAULT_SESSION
        page = self._open_tab(session)
        return {"tab_id": self._tab_ids.get(page)}

    def _do_switch_tab(self, tab_id: int) -> Dict[str, Any]:
        self._require_multi_tab()
        session = self._task_session or _DEFAULT_SESSION
        page = self._find_tab(tab_id)
        owner = self._tab_owner.get(page)
        if owner is not None and owner != session:
            raise BrowserTabError(f"Tab [{tab_id}] belongs to another conversation.")
        self._tab_owner[page] = session
        self._active_tab[session] = page
        self._tab_last_used[page] = time.time()
        try:
            page.bring_to_front()
        except Exception:
            pass
        return {"tab_id": tab_id, "url": page.url, "title": page.title()}

    def _do_close_tab(self, tab_id: Optional[int]) -> Dict[str, Any]:
        """Close one of the caller's tabs; report whether it was the last tab open."""
        session = self._task_session or _DEFAULT_SESSION
        context = self._context
        if context is None:
            return {"closed": None, "last": False}
        if self._max_tabs() <= 1:
            page = self._page
            if page is None or _page_closed(page):
                return {"closed": None, "last": True}
            if self._last_user.get(page) not in (None, session):
                return {"closed": None, "last": False, "shared": True}
            return {"closed": self._tab_ids.get(page), "last": True}
        if tab_id is None:
            page = self._active_tab.get(session)
            if page is None or _page_closed(page):
                return {"closed": None, "last": False}
        else:
            page = self._find_tab(tab_id)
            owner = self._tab_owner.get(page)
            if owner != session:
                raise BrowserTabError(
                    f"Tab [{tab_id}] is not yours; only tabs this conversation opened can be closed."
                )
        closed_id = self._tab_ids.get(page)
        remaining = [p for p in context.pages if p is not page and not _page_closed(p)]
        if not remaining:
            # Closing the last tab closes the window; let close() shut down cleanly.
            return {"closed": closed_id, "last": True}
        self._agent_closed.add(page)
        page.close()
        return {"closed": closed_id, "last": False}

    def list_tabs(self) -> str:
        return self._submit(self._do_list_tabs)

    def new_tab(self) -> Dict[str, Any]:
        return self._submit(self._do_new_tab)

    def switch_tab(self, tab_id: int) -> Dict[str, Any]:
        return self._submit(self._do_switch_tab, tab_id)

    def close_tab(self, tab_id: Optional[int] = None) -> Dict[str, Any]:
        """Close the caller's tab; closing the last tab shuts the browser down."""
        if not self.is_running():
            return {"closed": None, "last": True}
        result = self._submit(self._do_close_tab, tab_id)
        if result.get("last"):
            self.close()
        return result

    def _shutdown_browser(self):
        """Shut down Playwright resources on the background thread.

        Mode-specific behavior:
        - cdp: only disconnect the Playwright client; leave the user's Chrome
          and its tabs untouched (do NOT close the context).
        - persistent: close the persistent context (no separate browser handle).
        - fresh: close context, then browser.

        The connection is re-checked before every call: when the driver died
        while idle, the first close() is what surfaces it, and the next call
        would never return.
        """
        self._cancel_idle_timer()

        if self._launch_mode == "cdp":
            # For external CDP, browser.close() only detaches the Playwright
            # client; the user's Chrome process and its tabs stay alive.
            self._close_handle(self._browser, "cdp disconnect")
        elif self._launch_mode == "system-cdp":
            # We own the spawned Chrome: detach the CDP client, then kill the
            # process we started so it doesn't linger.
            self._close_handle(self._browser, "system-cdp disconnect")
            try:
                if self._chrome_launcher:
                    self._chrome_launcher.close()
            except Exception as e:
                logger.debug(f"[Browser] chrome launcher close error: {e}")
            self._chrome_launcher = None
        else:
            self._close_handle(self._context, "context")
            self._close_handle(self._browser, "browser")

        # stop() only tears down the local transport, so it is safe (and frees
        # the event loop) even after the connection has dropped.
        try:
            if self._playwright:
                self._playwright.stop()
        except Exception as e:
            logger.debug(f"[Browser] playwright stop error: {e}")
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        self._reset_tab_state()
        logger.info("[Browser] Browser closed")

    def _reset_tab_state(self) -> None:
        for name in ("_tab_owner", "_active_tab", "_tab_ids", "_tab_last_used", "_ref_owner",
                     "_last_user", "_tracked_pages", "_agent_closed"):
            table = getattr(self, name, None)
            if table is not None:
                table.clear()
        self._previous_shared_page = None

    def _close_handle(self, obj, label: str) -> None:
        if not obj:
            return
        if self._driver_connection_lost():
            logger.debug(f"[Browser] {label} skipped: driver connection lost")
            return
        try:
            obj.close()
        except Exception as e:
            logger.debug(f"[Browser] {label} close error: {e}")

    def _submit(self, fn: Callable, *args, **kwargs):
        """Submit *fn* to the background thread and block until it completes."""
        # If the browser died externally (e.g. user closed the window), tear
        # down the stale thread first so _start_thread() will relaunch fresh.
        if self._needs_restart:
            logger.info("[Browser] Restarting after detecting closed browser")
            self.close()
            self._needs_restart = False

        self._start_thread()

        if not self._alive:
            raise RuntimeError("Browser is not available")

        self._reset_idle_timer()

        result_slot: Dict[str, Any] = {"event": threading.Event(), "session": _session_key()}
        self._task_queue.put((fn, args, kwargs, result_slot))

        # Timeout prevents permanent hang if the background thread crashes
        completed = result_slot["event"].wait(timeout=_BROWSER_OP_BUDGET_S)
        if not completed:
            # The task may still be sitting in the queue. It has not run yet, so
            # let the worker skip it rather than performing an action we just
            # reported as failed — a retry would otherwise submit/click twice.
            result_slot["abandoned"] = True
            if self._driver_connection_lost():
                self._needs_restart = True
            raise TimeoutError(f"Browser operation timed out ({_BROWSER_OP_BUDGET_S}s)")

        if "error" in result_slot:
            raise result_slot["error"]
        return result_slot.get("value")

    # ------------------------------------------------------------------
    # Idle auto-release
    # ------------------------------------------------------------------

    def _idle_timeout_s(self) -> float:
        """Live value from the running config, else the one this service started with."""
        live = browser_settings.parse_idle_timeout(browser_settings.live_config().get("idle_timeout"))
        return live if live is not None else self._idle_timeout

    def _reset_idle_timer(self):
        self._last_agent_activity = time.time()
        self._arm_idle_timer(self._idle_timeout_s())

    def _arm_idle_timer(self, delay: float):
        self._cancel_idle_timer()
        if delay > 0:
            self._idle_timer = threading.Timer(delay, self._on_idle_timeout)
            self._idle_timer.daemon = True
            self._idle_timer.start()

    def _cancel_idle_timer(self):
        if self._idle_timer:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _on_idle_timeout(self):
        timeout = self._idle_timeout_s()
        if timeout <= 0:
            return
        last = max(self._last_agent_activity, self._last_human_input())
        remaining = last + timeout - time.time()
        if remaining > 1:
            self._arm_idle_timer(remaining)
            return
        logger.info(f"[Browser] Idle for {timeout:.0f}s, auto-releasing browser")
        self.close()

    def _last_human_input(self) -> float:
        """Epoch seconds of the latest input a person gave any tab, or 0.

        Asked on the background thread without counting as agent activity. A
        headless browser has nobody at it, so it is not asked at all.
        """
        if self._headless is not False:
            return 0.0
        with self._lock:
            alive = self._alive and self._thread is not None and self._thread.is_alive()
        if not alive or self._needs_restart:
            return 0.0
        slot: Dict[str, Any] = {"event": threading.Event(), "session": None}
        self._task_queue.put((self._do_read_human_input, (), {}, slot))
        if not slot["event"].wait(timeout=10):
            slot["abandoned"] = True
            return 0.0
        return float(slot.get("value") or 0.0)

    def _do_read_human_input(self) -> float:
        latest = 0.0
        context = self._context
        for page in (context.pages if context else []):
            try:
                stamp = page.evaluate("() => window.__cowLastInput || 0")
                latest = max(latest, float(stamp or 0) / 1000.0)
            except Exception:
                continue
        return latest

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    def is_running(self) -> bool:
        """True when a browser is currently up and serving requests.

        The service object itself outlives any individual browser, so this asks
        about the browser rather than about the service.
        """
        with self._lock:
            return bool(
                self._alive
                and not self._needs_restart
                and self._thread is not None
                and self._thread.is_alive()
            )

    def close(self):
        """Shut down browser and background thread (safe from any thread)."""
        self._cancel_idle_timer()
        with self._lock:
            if not self._alive:
                self._needs_restart = False
                return
            self._alive = False
            t = self._thread
        if self._task_queue is not None:
            self._task_queue.put(None)
        if t is not None and t.is_alive():
            t.join(timeout=10)
            if t.is_alive():
                # The thread is stuck inside the launch, so _shutdown_browser()
                # will never run and whatever it spawned would stay resident for
                # the rest of the process's life. Reclaim it directly.
                self._reap_spawned_processes()
        with self._lock:
            self._thread = None
            self._needs_restart = False

    def _reap_spawned_processes(self):
        """Force-kill browser processes left behind by a launch that never finished."""
        try:
            if self._chrome_launcher:
                self._chrome_launcher.close()
        except Exception as e:
            logger.debug(f"[Browser] launcher close error during reap: {e}")
        self._chrome_launcher = None

        # A wedged thread may still hold references to half-built objects, so drop
        # ours: the process kill below is what actually frees the resources.
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

        try:
            killed = _kill_browser_descendants(os.getpid())
        except Exception as e:
            logger.warning(f"[Browser] Failed to reclaim browser processes: {e}")
            return
        if killed:
            logger.warning(
                f"[Browser] Launch did not finish; force-killed {killed} leftover "
                "browser process(es)"
            )

    # ------------------------------------------------------------------
    # Actions  (each method is dispatched to the background thread)
    # ------------------------------------------------------------------

    def navigate(self, url: str, timeout: int = 30000) -> Dict[str, Any]:
        return self._submit(self._do_navigate, url, _clamp_timeout(timeout, 30000))

    def _do_navigate(self, url: str, timeout: int) -> Dict[str, Any]:
        page = self._current_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            status = resp.status if resp else None
        except Exception as e:
            return {"error": f"Navigation failed: {e}"}

        # SPAs keep long-lived connections (websockets, polling, analytics) and
        # rarely reach true "networkidle", so waiting the full timeout is wasted
        # time. domcontentloaded already gives a usable DOM; give the page a
        # short grace period for initial render/XHR, then proceed.
        try:
            page.wait_for_load_state("networkidle", timeout=1500)
        except Exception:
            pass
        page.wait_for_timeout(300)

        try:
            title = page.title()
        except Exception:
            title = ""
        try:
            current_url = page.url
        except Exception:
            current_url = url

        return {"url": current_url, "title": title, "status": status}

    def snapshot(self, selector: Optional[str] = None) -> str:
        return self._submit(self._do_snapshot, selector)

    def _do_snapshot(self, selector: Optional[str] = None) -> str:
        page = self._current_page()
        try:
            # Return a single JSON string (not a nested object) to avoid
            # Playwright's per-node serialization round trips, which are slow
            # in the frozen build. See _SNAPSHOT_JS_STR.
            raw = page.evaluate(_SNAPSHOT_JS_STR, selector)
            result = json.loads(raw) if isinstance(raw, str) else raw
        except Exception as e:
            return f"[Snapshot error: {e}]"
        ref_owner = getattr(self, "_ref_owner", None)
        if ref_owner is not None:
            ref_owner[page] = getattr(self, "_task_session", None) or _DEFAULT_SESSION

        tree = result.get("tree")
        ref_count = result.get("refCount", 0)
        lines = _flatten_tree(tree)

        try:
            title = page.title()
        except Exception:
            title = ""
        try:
            url = page.url
        except Exception:
            url = ""

        header = f"Page: {title}  ({url})\nInteractive elements: {ref_count}\n---"
        body = "\n".join(lines)

        max_chars = self._config.get("snapshot_max_chars", 30000)
        if len(body) > max_chars:
            body = body[:max_chars] + "\n... [snapshot truncated]"

        return f"{header}\n{body}"

    def screenshot(self, full_page: bool = False, cwd: str = "") -> Dict[str, Any]:
        return self._submit(self._do_screenshot, full_page, cwd)

    def _do_screenshot(self, full_page: bool = False, cwd: str = "") -> Dict[str, Any]:
        page = self._current_page()
        save_dir = self._get_screenshot_dir(cwd)
        filename = f"screenshot_{uuid.uuid4().hex[:8]}.png"
        filepath = os.path.join(save_dir, filename)
        # CSS-pixel scale: image pixels then match the coordinates click x/y takes,
        # whatever the display's device pixel ratio.
        page.screenshot(path=filepath, full_page=full_page, scale="css")
        logger.info(f"[Browser] Screenshot saved: {filepath}")
        try:
            metrics = page.evaluate(
                "() => ({width: innerWidth, height: innerHeight, dpr: devicePixelRatio, "
                "scrollX: scrollX, scrollY: scrollY, "
                "pageWidth: Math.max(innerWidth, document.documentElement.scrollWidth)})"
            )
        except Exception:
            metrics = {}
        css_width = metrics.pop("pageWidth", None) if full_page else metrics.get("width")
        metrics.pop("pageWidth", None)
        return {"path": filepath, **metrics,
                **_to_css_pixels(filepath, css_width, metrics.get("dpr") or 1)}

    def click(self, ref: Optional[int] = None, selector: Optional[str] = None,
              timeout: int = 5000) -> Dict[str, Any]:
        return self._submit(self._do_click, ref, selector, _clamp_timeout(timeout, 5000))

    def click_at(self, x: float, y: float) -> Dict[str, Any]:
        return self._submit(self._do_click_at, x, y)

    def _do_click_at(self, x: float, y: float) -> Dict[str, Any]:
        """Click viewport coordinates, for controls the snapshot cannot reach."""
        page = self._current_page()
        try:
            target = page.evaluate(
                """([x, y]) => {
                    if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) {
                        return {outside: true, width: innerWidth, height: innerHeight};
                    }
                    const el = document.elementFromPoint(x, y);
                    if (!el) return {};
                    const text = (el.innerText || el.getAttribute("aria-label") || "").trim();
                    return {tag: el.tagName.toLowerCase(), text: text.slice(0, 60)};
                }""",
                [x, y],
            )
            if target.get("outside"):
                return {"error": (
                    f"({x}, {y}) is outside the {target['width']}x{target['height']} viewport. "
                    "Coordinates are CSS pixels of the visible viewport, as in a screenshot."
                )}
            page.mouse.click(x, y)
            page.wait_for_timeout(500)
            return {"clicked": True, **target}
        except Exception as e:
            return {"error": f"Click failed: {e}"}

    def upload(self, files: List[str], ref: Optional[int] = None,
               selector: Optional[str] = None, timeout: int = 10000) -> Dict[str, Any]:
        return self._submit(self._do_upload, files, ref, selector, _clamp_timeout(timeout, 10000))

    @contextmanager
    def _upload_target(self, ref, selector, timeout):
        """The element to upload through: a ref, a selector, or the page's only file input."""
        page = self._current_page()
        if ref is not None:
            with self._ref_element(ref) as element:
                yield element
            return
        if not selector:
            count = page.locator("input[type=file]").count()
            if count != 1:
                raise ValueError(
                    f"the page has {count} file inputs; pass the ref of the upload button "
                    "or a selector for the input"
                )
            selector = "input[type=file]"
        # File inputs are usually hidden behind a styled button, so only
        # require the element to exist.
        element = page.wait_for_selector(selector, state="attached", timeout=timeout)
        try:
            yield element
        finally:
            element.dispose()

    def _do_upload(self, files, ref, selector, timeout) -> Dict[str, Any]:
        page = self._current_page()
        try:
            with self._upload_target(ref, selector, timeout) as element:
                field = element.evaluate(
                    "el => el.tagName === 'INPUT' && el.type === 'file' ? {multiple: el.multiple} : null"
                )
                if field is not None:
                    if len(files) > 1 and not field["multiple"]:
                        return {"error": _single_file_error(len(files))}
                    element.set_input_files(files, timeout=timeout)
                else:
                    # A button that opens the file picker: catch the picker it opens.
                    with page.expect_file_chooser(timeout=timeout) as chooser:
                        element.click(timeout=timeout)
                    if len(files) > 1 and not chooser.value.is_multiple():
                        return {"error": _single_file_error(len(files))}
                    chooser.value.set_files(files, timeout=timeout)
            page.wait_for_timeout(500)
            return {"uploaded": [os.path.basename(f) for f in files]}
        except Exception as e:
            return {"error": f"Upload failed: {e}"}

    @contextmanager
    def _ref_element(self, ref):
        page = self._current_page()
        snapshot_by = getattr(self, "_ref_owner", {}).get(page)
        session = getattr(self, "_task_session", None) or _DEFAULT_SESSION
        if snapshot_by is not None and snapshot_by != session:
            raise ValueError(
                f"ref {ref} is stale: another conversation took the latest snapshot of this "
                "page. Run snapshot again before using refs."
            )
        handle = page.evaluate_handle(
            "ref => (window.__cowRefMap && window.__cowRefMap[ref]) || null", ref
        )
        try:
            element = handle.as_element()
            if element is None:
                raise ValueError(f"ref {ref} not found. Run snapshot first.")
            yield element
        finally:
            handle.dispose()

    def _do_click(self, ref, selector, timeout) -> Dict[str, Any]:
        page = self._current_page()
        try:
            if ref is not None:
                with self._ref_element(ref) as element:
                    tag = element.evaluate("el => el.tagName.toLowerCase()")
                    outcome = self._click_through(element, timeout)
                page.wait_for_timeout(500)
                return {"clicked": True, "tag": tag, **outcome}
            elif selector:
                outcome = self._click_through(page.locator(selector).first, timeout)
                return {"clicked": True, "selector": selector, **outcome}
            else:
                return {"error": "Provide either ref (from snapshot) or selector"}
        except Exception as e:
            return {"error": f"Click failed: {e}"}

    @staticmethod
    def _click_through(target, timeout) -> Dict[str, Any]:
        """Click *target*, falling back to a DOM click when another element covers it.

        A real click goes to whatever is on top, so a leftover mask or banner
        makes Playwright retry until the timeout. el.click() skips hit testing;
        the caller is told what was in the way, since it may be a dialog that
        expects an answer first.
        """
        try:
            target.click(timeout=timeout)
            return {}
        except Exception as e:
            match = re.search(r"(<[^\n]*?>)[^\n]*? intercepts pointer events", str(e))
            if not match:
                raise
        # The element is known to exist by now. A short wait keeps the click
        # inside the budget _submit() waits for, which the attempt used up.
        if hasattr(target, "wait_for"):
            cover = target.evaluate(_DOM_CLICK_JS, timeout=2000)
        else:
            cover = target.evaluate(_DOM_CLICK_JS)
        return {"covered_by": (cover or match.group(1))[:120]}

    def fill(self, text: str, ref: Optional[int] = None,
             selector: Optional[str] = None, timeout: int = 5000) -> Dict[str, Any]:
        return self._submit(self._do_fill, text, ref, selector, _clamp_timeout(timeout, 5000))

    def _do_fill(self, text, ref, selector, timeout) -> Dict[str, Any]:
        page = self._current_page()
        try:
            if ref is not None:
                with self._ref_element(ref) as element:
                    self._fill_checked(element, text, timeout)
                return {"filled": True, "ref": ref, "text": text}
            elif selector:
                self._fill_checked(page.locator(selector).first, text, timeout)
                return {"filled": True, "selector": selector, "text": text}
            else:
                return {"error": "Provide either ref (from snapshot) or selector"}
        except Exception as e:
            return {"error": f"Fill failed: {e}"}

    @staticmethod
    def _fill_checked(target, text, timeout):
        """Fill *target*, saying up front why it cannot be filled.

        Playwright waits out the whole timeout on a disabled or read-only field
        and then reports only "not editable", which leaves the agent guessing.
        """
        # A locator waits for its element to appear; a ref's handle already has it.
        # Both waits share one timeout so the fill stays inside _submit()'s budget.
        deadline = time.monotonic() + timeout / 1000
        is_locator = hasattr(target, "wait_for")
        state = (target.evaluate(_FIELD_STATE_JS, timeout=timeout) if is_locator
                 else target.evaluate(_FIELD_STATE_JS))
        name = f"<{state['tag']}{' type=' + state['type'] if state['tag'] == 'input' else ''}>"
        if state["tag"] == "select":
            raise ValueError(f"{name} is a dropdown; use the select action")
        if state["tag"] == "input" and state["type"] in ("checkbox", "radio", "button", "submit"):
            raise ValueError(f"{name} is not a text field; use click")
        if state["tag"] == "input" and state["type"] == "file":
            raise ValueError(f"{name} takes files; use the upload action")
        if not state["editable"]:
            raise ValueError(
                f"{name} is not a text field. Take a snapshot and fill the input inside it, "
                "or click it first if it opens an editor"
            )
        if state["disabled"]:
            raise ValueError(
                f"{name} is disabled. Something else on the page usually has to happen first "
                "(another field, a checkbox, a login)"
            )
        if state["readonly"]:
            raise ValueError(
                f"{name} is read-only; it is probably set by a picker (date, region, ...). "
                "Click it and choose from what opens"
            )
        target.fill(text, timeout=max(1, round((deadline - time.monotonic()) * 1000)))

    def select(self, value: str, ref: Optional[int] = None,
               selector: Optional[str] = None, timeout: int = 5000) -> Dict[str, Any]:
        return self._submit(self._do_select, value, ref, selector, _clamp_timeout(timeout, 5000))

    def _do_select(self, value, ref, selector, timeout) -> Dict[str, Any]:
        page = self._current_page()
        try:
            if ref is not None:
                with self._ref_element(ref) as element:
                    element.select_option(value, timeout=timeout)
                    selected = element.evaluate("el => el.value")
                return {"selected": True, "value": selected}
            elif selector:
                page.select_option(selector, value, timeout=timeout)
                return {"selected": True, "selector": selector, "value": value}
            else:
                return {"error": "Provide either ref (from snapshot) or selector"}
        except Exception as e:
            return {"error": f"Select failed: {e}"}

    def scroll(self, direction: str = "down", amount: int = 500, ref: Optional[int] = None,
               selector: Optional[str] = None) -> Dict[str, Any]:
        return self._submit(self._do_scroll, direction, amount, ref, selector)

    def _scroll_point(self, page, ref, selector):
        """Where to turn the wheel: over the target, else mid-viewport.

        The wheel scrolls whatever is under the pointer, and the pointer starts
        in the top-left corner, often over a fixed header that scrolls nothing.
        """
        box = None
        if ref is not None:
            with self._ref_element(ref) as element:
                element.scroll_into_view_if_needed(timeout=5000)
                box = element.bounding_box()
        elif selector:
            target = page.locator(selector).first
            target.scroll_into_view_if_needed(timeout=5000)
            box = target.bounding_box()
        size = page.evaluate("() => [innerWidth, innerHeight]")
        if not box:
            return size[0] / 2, size[1] / 2
        # The middle of the part that is on screen.
        left, top = max(box["x"], 0), max(box["y"], 0)
        right = min(box["x"] + box["width"], size[0] - 1)
        bottom = min(box["y"] + box["height"], size[1] - 1)
        return (left + right) / 2, (top + bottom) / 2

    def _do_scroll(self, direction, amount, ref=None, selector=None) -> Dict[str, Any]:
        page = self._current_page()
        direction = (direction.strip().lower() if isinstance(direction, str) else "") or "down"
        if amount is None:
            amount = 500
        delta_map = {
            "down": (0, amount),
            "up": (0, -amount),
            "right": (amount, 0),
            "left": (-amount, 0),
        }
        dx, dy = delta_map.get(direction, (0, amount))
        vertical = dx == 0
        try:
            x, y = self._scroll_point(page, ref, selector)
            before = page.evaluate(_SCROLL_STATE_JS, [x, y, vertical])
            page.mouse.move(x, y)
            page.mouse.wheel(dx, dy)
            page.wait_for_timeout(300)
            after = page.evaluate(_SCROLL_STATE_JS, [x, y, vertical])
        except Exception as e:
            return {"error": f"Scroll failed: {e}"}

        inner = after.get("box")
        inner_moved = bool(inner and before.get("box") and inner["pos"] != before["box"]["pos"])
        page_moved = after["page"]["pos"] != before["page"]["pos"]
        moved = inner if inner_moved else after["page"] if page_moved else (inner or after["page"])
        return {
            "scrolled": direction,
            "amount": amount,
            "moved": inner_moved or page_moved,
            "target": moved.get("name", "page"),
            "position": moved["pos"],
            "max": moved["max"],
            "scrollX": after["page"]["x"],
            "scrollY": after["page"]["y"],
            "scrollHeight": after["page"]["height"],
        }

    def wait(self, selector: Optional[str] = None, timeout: int = 5000,
             state: str = "visible", text: Optional[str] = None) -> Dict[str, Any]:
        return self._submit(self._do_wait, selector, _clamp_timeout(timeout, 5000), state, text)

    def _do_wait(self, selector, timeout, state, text=None) -> Dict[str, Any]:
        page = self._current_page()
        try:
            if text:
                page.get_by_text(text).first.wait_for(state=state, timeout=timeout)
                outcome = {"waited": True, "text": text, "state": state}
            elif selector:
                page.wait_for_selector(selector, timeout=timeout, state=state)
                outcome = {"waited": True, "selector": selector, "state": state}
            else:
                page.wait_for_timeout(timeout)
                outcome = {"waited": True, "timeout_ms": timeout}
        except Exception as e:
            outcome = {"error": f"Wait failed: {e}"}
        # Where the page ended up is what the caller needs next, either way.
        try:
            outcome["url"], outcome["title"] = page.url, page.title()
        except Exception:
            pass
        return outcome

    def go_back(self) -> Dict[str, Any]:
        return self._submit(self._do_go_back)

    def _do_go_back(self) -> Dict[str, Any]:
        page = self._current_page()
        try:
            page.go_back(wait_until="domcontentloaded", timeout=10000)
            try:
                title = page.title()
            except Exception:
                title = ""
            try:
                url = page.url
            except Exception:
                url = ""
            return {"url": url, "title": title}
        except Exception as e:
            return {"error": f"Go back failed: {e}"}

    def go_forward(self) -> Dict[str, Any]:
        return self._submit(self._do_go_forward)

    def _do_go_forward(self) -> Dict[str, Any]:
        page = self._current_page()
        try:
            page.go_forward(wait_until="domcontentloaded", timeout=10000)
            try:
                title = page.title()
            except Exception:
                title = ""
            try:
                url = page.url
            except Exception:
                url = ""
            return {"url": url, "title": title}
        except Exception as e:
            return {"error": f"Go forward failed: {e}"}

    def get_text(self, selector: str) -> Dict[str, Any]:
        return self._submit(self._do_get_text, selector)

    def _do_get_text(self, selector) -> Dict[str, Any]:
        page = self._current_page()
        try:
            text = page.text_content(selector, timeout=5000)
            return {"text": text or ""}
        except Exception as e:
            return {"error": f"Get text failed: {e}"}

    def evaluate(self, script: str) -> Dict[str, Any]:
        return self._submit(self._do_evaluate, script)

    def _do_evaluate(self, script) -> Dict[str, Any]:
        page = self._current_page()
        try:
            result = page.evaluate(script)
            return {"result": result}
        except Exception as e:
            # page.evaluate takes an expression, so a script written as a
            # function body fails on its top-level return. Wrapping it is what
            # the caller would do on the next turn anyway.
            if "Illegal return statement" in str(e):
                try:
                    return {"result": page.evaluate("(() => {\n%s\n})()" % script)}
                except Exception as retry_error:
                    e = retry_error
            return {"error": f"Evaluate failed: {e}"}

    def press(self, key: str) -> Dict[str, Any]:
        return self._submit(self._do_press, key)

    def _do_press(self, key) -> Dict[str, Any]:
        page = self._current_page()
        try:
            page.keyboard.press(key)
            page.wait_for_timeout(300)
            return {"pressed": key}
        except Exception as e:
            return {"error": f"Press failed: {e}"}

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_screenshot_dir(self, cwd: str = "") -> str:
        base = cwd or os.getcwd()
        d = os.path.join(base, "tmp")
        os.makedirs(d, exist_ok=True)
        self._screenshot_dir = d
        return d
