"""
Browser tool - Control a Chromium browser for web navigation and interaction.

Uses Playwright under the hood. Browser instance is lazily started on first
use, reused across tool calls within the same session, and cleaned up via
close().

Launch modes (configured under `tools.browser` in config.json):
  - persistent (default): Chromium runs with a persistent user_data_dir
    (default `~/.cow/browser_profile`), so cookies and login state survive
    across runs. The user only needs to log in once.
  - cdp: When `cdp_endpoint` is set, attach to an externally launched Chrome
    via the Chrome DevTools Protocol. Lets the agent reuse the user's real
    browser (with all logins / extensions / true fingerprints).
  - fresh: Set `persistent` to false to fall back to a clean context every run.
"""

import ipaddress
import json
import os
import socket
from typing import Dict, Any, Optional
from urllib.parse import urlparse
from urllib.request import url2pathname

from agent.tools.base_tool import BaseTool, ToolResult, _as_int
from agent.tools.browser.browser_service import BrowserService, BrowserTabError
from agent.tools.utils.credentials import DENIED_MESSAGE, is_credential_path
from common.log import logger
from common.utils import expand_path, is_cloud_deployment, memory_headroom_mb


# Cloud-metadata endpoints worth blocking even though they are not link-local.
# (169.254.169.254 — AWS/GCP/Azure IMDS — is already covered by is_link_local;
# fd00:ec2::254 is the AWS IPv6 IMDS address.)
_CLOUD_METADATA_IPS = frozenset({ipaddress.ip_address("fd00:ec2::254")})

# Memory a browser engine needs to start and render a real page: the engine's
# own processes plus the driver that supervises them. Launching below this leaves
# the whole runtime without room, and since page cache then gets evicted and
# faulted back in continuously, every unrelated operation slows to a crawl too.
_MIN_LAUNCH_HEADROOM_MB = 300


class BrowserTool(BaseTool):
    """Single tool exposing all browser actions via an 'action' parameter."""

    name: str = "browser"
    external_content: bool = True
    description: str = (
        "Control a browser to navigate web pages, interact with elements, and extract content. "
        "Actions: navigate, snapshot, click, fill, select, scroll, screenshot, wait, back, forward, "
        "get_text, press, evaluate, upload, tabs, new_tab, switch_tab, close_tab.\n\n"
        "Workflow: navigate (auto-includes snapshot with element refs) → click/fill/select by ref → snapshot to verify.\n\n"
        "Use snapshot as the primary way to read pages. Use screenshot + send to show key results to the user. "
        "For login/CAPTCHA/authorization etc., screenshot and ask the user for help. "
        "A control missing from the snapshot can be clicked by x/y from a screenshot, which is "
        "in the same CSS pixels; check results in the page (snapshot / get_text / evaluate) "
        "rather than trusting what an image description says. "
        "Login state is persisted across sessions (cookies / localStorage are kept in a "
        "user profile directory), so once the user logs in to a site, the agent can keep "
        "using it without logging in again.\n\n"
        "Tabs: each conversation works in its own tab(s). navigate replaces the current page, so "
        "to keep a page you still need (e.g. a half-filled form), open the next one with "
        "new_tab or navigate with new_tab=true. When the task is done and the user does not "
        "need the page, close_tab; leave it open when the user has to take over (log in, "
        "review, confirm) and say so."
    )

    params: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": (
                    "The browser action to perform. One of: "
                    "navigate, snapshot, click, fill, select, scroll, "
                    "screenshot, wait, back, forward, get_text, press, evaluate, upload, "
                    "tabs, new_tab, switch_tab, close_tab"
                ),
                "enum": [
                    "navigate", "snapshot", "click", "fill", "select", "scroll",
                    "screenshot", "wait", "back", "forward", "get_text", "press",
                    "evaluate", "upload", "tabs", "new_tab", "switch_tab", "close_tab"
                ]
            },
            "url": {
                "type": "string",
                "description": "URL to navigate to (for 'navigate', optional for 'new_tab')"
            },
            "new_tab": {
                "type": "boolean",
                "description": "Open the URL in a new tab instead of replacing the current page (for 'navigate')"
            },
            "tab_id": {
                "type": "integer",
                "description": "Tab id from the 'tabs' action (for 'switch_tab'; optional for 'close_tab', default: current tab)"
            },
            "ref": {
                "type": "integer",
                "description": "Element ref number from snapshot (for click/fill/select)"
            },
            "selector": {
                "type": "string",
                "description": "CSS selector as fallback when ref is unavailable (for click/fill/select/wait/get_text), or to scope a snapshot to one region"
            },
            "text": {
                "type": "string",
                "description": "Text to type (for 'fill'), or text to wait for on the page (for 'wait')"
            },
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Local file paths to upload (for 'upload'). Target a file input or the "
                    "button that opens the file picker by ref/selector; with neither, the "
                    "page's only file input is used"
                )
            },
            "x": {
                "type": "number",
                "description": "Viewport x in CSS pixels, as in a screenshot (for 'click' without ref/selector)"
            },
            "y": {
                "type": "number",
                "description": "Viewport y in CSS pixels, as in a screenshot (for 'click' without ref/selector)"
            },
            "value": {
                "type": "string",
                "description": "Option value (for 'select' action)"
            },
            "key": {
                "type": "string",
                "description": "Key to press, e.g. Enter, Tab, Escape (for 'press' action)"
            },
            "direction": {
                "type": "string",
                "description": (
                    "Scroll direction: up, down, left, right (for 'scroll' action, default: down). "
                    "Scrolls what is mid-screen; pass ref/selector to scroll a specific list or panel"
                )
            },
            "amount": {
                "type": "integer",
                "description": "Scroll distance in pixels (for 'scroll' action, default: 500)"
            },
            "script": {
                "type": "string",
                "description": "JavaScript code to execute (for 'evaluate' action)"
            },
            "full_page": {
                "type": "boolean",
                "description": "Capture full page screenshot (for 'screenshot' action, default: false)"
            },
            "timeout": {
                "type": "integer",
                "description": "Timeout in milliseconds (optional, default varies by action)"
            }
        },
        "required": ["action"]
    }

    _shared_service: Optional[BrowserService] = None

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())
        self._service: Optional[BrowserService] = None

    def _get_service(self) -> BrowserService:
        """Get or create the browser service, sharing across copies."""
        if self._service is not None:
            return self._service

        # Reuse shared service across tool copies within the same session
        if BrowserTool._shared_service is not None:
            self._service = BrowserTool._shared_service
            return self._service

        self._service = BrowserService(self.config)
        BrowserTool._shared_service = self._service
        return self._service

    def _allow_private_targets(self) -> bool:
        """Whether the link-local / cloud-metadata guard is disabled.

        Defaults to False (guard active). Loopback and RFC1918/LAN targets are
        always reachable so local dev servers work out of the box; this opt-out
        only lifts the remaining block on link-local / cloud-metadata targets,
        for an operator who deliberately needs them, by setting
        ``allow_private_targets: true`` under ``tools.browser`` in config.json.
        """
        return bool(self.config.get("allow_private_targets", False))

    @staticmethod
    def _is_credential_file_url(url: str) -> bool:
        """Whether a file:// URL opens a credential file, which the other file
        tools refuse as well. Other local files stay viewable."""
        parsed = urlparse(url)
        if parsed.scheme.lower() != "file":
            return False
        try:
            path = url2pathname(parsed.path)
            return is_credential_path(os.path.abspath(os.path.expanduser(path)))
        except Exception:
            return True

    @staticmethod
    def _validate_url_safe(url: str) -> None:
        """Reject URLs that target link-local / cloud-metadata addresses (SSRF guard).

        Resolves the hostname to its IP address(es) and blocks any that are
        link-local (169.254.0.0/16 — which includes the 169.254.169.254
        cloud-metadata endpoint — and IPv6 fe80::/10) or a known IPv6
        cloud-metadata address. Also rejects URLs with no host, non-HTTP(S)
        schemes, or hosts that fail DNS resolution.

        Loopback and RFC1918/LAN targets are intentionally left reachable:
        unlike the vision/web_fetch tools, the browser legitimately opens local
        pages (a dev server on ``localhost`` / ``127.0.0.1`` / a LAN IP), so a
        blanket "block all internal" policy would break that core workflow.

        Raises:
            ValueError: if the URL targets a disallowed address.
        """
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"Unsupported URL scheme: {parsed.scheme}")

        hostname = parsed.hostname
        if not hostname:
            raise ValueError("URL has no hostname")

        try:
            # Resolve all addresses for the hostname.
            addr_infos = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except socket.gaierror:
            raise ValueError(f"Cannot resolve hostname: {hostname}")

        for family, _, _, _, sockaddr in addr_infos:
            ip_str = sockaddr[0]
            ip = ipaddress.ip_address(ip_str)
            # Block only the high-risk targets — link-local (incl. the
            # 169.254.169.254 cloud-metadata endpoint) and the IPv6 metadata
            # address. Loopback and RFC1918/LAN stay reachable for local dev.
            if ip.is_link_local or ip in _CLOUD_METADATA_IPS:
                raise ValueError(
                    f"URL resolves to a link-local / cloud-metadata address "
                    f"({ip_str}), request blocked for security"
                )

    def _check_memory_budget(self) -> Optional[ToolResult]:
        """Refuse to launch when there is not enough memory left to do it safely.

        Only applies where the runtime enforces a memory limit small enough that a
        browser cannot fit; installs that manage their own resources are left
        untouched. Skipped once a browser is already running, so an in-progress
        session is never interrupted mid-task, and skipped in CDP mode where the
        browser is an external process we merely attach to.

        The threshold is configurable via ``min_memory_mb`` under
        ``tools.browser`` (0 disables the check).
        """
        if not is_cloud_deployment():
            return None
        if self.config.get("cdp_endpoint"):
            return None
        running = BrowserTool._shared_service
        if running is not None and running.is_running():
            return None

        threshold = self.config.get("min_memory_mb", _MIN_LAUNCH_HEADROOM_MB)
        try:
            threshold = float(threshold)
        except (TypeError, ValueError):
            threshold = _MIN_LAUNCH_HEADROOM_MB
        if threshold <= 0:
            return None

        headroom = memory_headroom_mb()
        if headroom is None or headroom >= threshold:
            return None

        logger.warning(
            f"[Browser] Not enough memory to launch: {headroom:.0f}MB free, "
            f"{threshold:.0f}MB required"
        )
        return ToolResult.fail(
            "Browser unavailable: this deployment does not have enough memory to "
            f"run one ({headroom:.0f}MB free, {threshold:.0f}MB needed). "
            "Use web_search to gather the information instead, and tell the user "
            "the browser needs a larger memory allocation. Do not retry this tool."
        )

    def _check_engine_ready(self) -> Optional[ToolResult]:
        """Return an actionable onboarding message if no browser engine is ready.

        Returns None when a system Chrome/Edge or a downloaded Chromium is
        available (so the tool can proceed). Otherwise returns a ToolResult with
        clear guidance so the agent asks the user to enable the browser instead
        of surfacing a raw Playwright launch error. CDP mode is exempt (the
        endpoint is external and validated at connect time).
        """
        if self.config.get("cdp_endpoint"):
            return None
        try:
            from agent.tools.browser.browser_env import capability_summary
            summary = capability_summary(self.config)
        except Exception as e:
            logger.debug(f"[Browser] capability probe failed: {e}")
            return None

        if summary.get("ready"):
            return None

        # Desktop clients (dev or packaged) have no `cow` CLI — onboard via the
        # in-chat `/install-browser` command. Source / web / server installs use
        # the `cow install-browser` terminal command.
        install_hint = (
            "reply `/install-browser`" if summary.get("is_desktop")
            else "run `cow install-browser` in a terminal"
        )
        return ToolResult.fail(
            f"Browser tool not ready. Ask the user to {install_hint} (installs a browser engine; "
            "skipped automatically if Google Chrome is already installed). "
            "Do not retry until the user confirms."
        )

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        action = (args.get("action") or "").strip().lower()
        if not action:
            return ToolResult.fail("Error: 'action' parameter is required")

        handler = self._ACTION_MAP.get(action)
        if not handler:
            valid = ", ".join(sorted(self._ACTION_MAP.keys()))
            return ToolResult.fail(f"Unknown action '{action}'. Valid actions: {valid}")

        # Preflight: on desktop the playwright package is bundled but the browser
        # binary may be missing; return actionable onboarding instead of a cryptic
        # launch failure.
        if action != "close_tab":
            not_ready = self._check_engine_ready()
            if not_ready is not None:
                return not_ready

            # An engine being installed is not enough: launching it without room to
            # spare degrades everything else in the runtime, so check that too.
            no_budget = self._check_memory_budget()
            if no_budget is not None:
                return no_budget

        try:
            result = handler(self, args)
        except BrowserTabError as e:
            result = ToolResult.fail(f"Error: {e}")
        except Exception as e:
            logger.error(f"[Browser] Action '{action}' error: {e}")
            result = ToolResult.fail(f"Browser error ({action}): {e}")
        return self._with_notices(result)

    def _with_notices(self, result: ToolResult) -> ToolResult:
        """Prefix what happened to this conversation's tabs since its last action."""
        service = self._service
        notices = service.take_notices() if service is not None else []
        if notices and isinstance(result.result, str):
            result.result = "\n".join(f"Note: {n}" for n in notices) + "\n\n" + result.result
        return result

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------

    def _do_navigate(self, args: Dict[str, Any]) -> ToolResult:
        url = (args.get("url") or "").strip()
        if not url:
            return ToolResult.fail("Error: 'url' is required for navigate action")
        # Only auto-prepend https:// for bare hosts; preserve file://, about:, data:, etc.
        if "://" not in url and not url.startswith(("about:", "data:")):
            url = "https://" + url
        # SSRF guard: for http(s) targets, reject hosts that resolve to
        # link-local / cloud-metadata addresses before the browser navigates
        # (and then auto-snapshots the page back to the model). Loopback and
        # RFC1918/LAN are allowed so local dev servers work. Non-HTTP schemes
        # (about:/data:/file:/chrome:) are not network-egress targets here.
        if url.split(":", 1)[0].lower() in ("http", "https") and not self._allow_private_targets():
            try:
                self._validate_url_safe(url)
            except ValueError as e:
                return ToolResult.fail(f"Error: {e}")
        if self._is_credential_file_url(url):
            return ToolResult.fail(DENIED_MESSAGE)
        timeout = args.get("timeout", 30000)
        service = self._get_service()
        opened = ""
        if args.get("new_tab") is True:
            opened = f"Opened new tab [{service.new_tab()['tab_id']}].\n"
        result = service.navigate(url, timeout=timeout)
        if "error" in result:
            return ToolResult.fail(opened + result["error"])
        # page.goto follows redirects, so the page it landed on is checked too.
        # On a refusal the browser leaves it, or the next snapshot would read it.
        final_url = result.get("url") or ""
        if (
            final_url
            and final_url != url
            and final_url.split(":", 1)[0].lower() in ("http", "https")
            and not self._allow_private_targets()
        ):
            try:
                self._validate_url_safe(final_url)
            except ValueError as e:
                try:
                    service.navigate("about:blank")
                except Exception:
                    pass
                return ToolResult.fail(f"Error: {e}")
        # Auto-snapshot after navigation so the agent gets page content in one call
        snapshot_text = service.snapshot()
        return ToolResult.success(
            f"{opened}Navigated to: {result['url']}\nTitle: {result['title']}\nStatus: {result['status']}\n\n"
            f"--- Page Snapshot ---\n{snapshot_text}"
        )

    def _do_snapshot(self, args: Dict[str, Any]) -> ToolResult:
        selector = args.get("selector")
        text = self._get_service().snapshot(selector=selector)
        return ToolResult.success(text)

    @staticmethod
    def _missing_target(ref, selector) -> Optional[ToolResult]:
        # Checked before _get_service() so a malformed call never starts a browser.
        if ref is None and not selector:
            return ToolResult.fail("Error: Provide either ref (from snapshot) or selector")
        return None

    def _do_click(self, args: Dict[str, Any]) -> ToolResult:
        ref = args.get("ref")
        selector = args.get("selector")
        timeout = args.get("timeout", 5000)
        if ref is None and not selector and (args.get("x") is not None or args.get("y") is not None):
            return self._click_at(args.get("x"), args.get("y"))
        missing = self._missing_target(ref, selector)
        if missing is not None:
            return missing
        result = self._get_service().click(ref=ref, selector=selector, timeout=timeout)
        if "error" in result:
            return ToolResult.fail(result["error"])
        if result.get("covered_by"):
            return ToolResult.success(
                f"Clicked via script: {result['covered_by']} was covering the element. If it is a "
                "dialog or mask, deal with it first (close it, or press Escape). Use 'snapshot' "
                "to check the page reacted."
            )
        return ToolResult.success("Clicked successfully. Use 'snapshot' to see updated page.")

    def _click_at(self, x, y) -> ToolResult:
        coords = []
        for value in (x, y):
            if isinstance(value, str):
                try:
                    value = float(value)
                except ValueError:
                    value = None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
                return ToolResult.fail("Error: click by position needs numeric 'x' and 'y'")
            coords.append(value)
        result = self._get_service().click_at(*coords)
        if "error" in result:
            return ToolResult.fail(result["error"])
        hit = result.get("tag")
        if hit:
            text = result.get("text")
            hit = f" on <{hit}>" + (f" \"{text}\"" if text else "")
        return ToolResult.success(
            f"Clicked at ({coords[0]:g}, {coords[1]:g}){hit or ''}. Use 'snapshot' to see updated page."
        )

    def _resolve_upload_path(self, path: str) -> str:
        path = expand_path(path)
        if os.path.isabs(path):
            return path
        return os.path.abspath(os.path.join(self.cwd or os.getcwd(), path))

    def _do_upload(self, args: Dict[str, Any]) -> ToolResult:
        files = args.get("files")
        if isinstance(files, str):
            files = [files]
        if not isinstance(files, list) or not files or not all(
            isinstance(f, str) and f.strip() for f in files
        ):
            return ToolResult.fail("Error: 'files' (a list of local file paths) is required for upload")
        resolved = []
        for raw in files:
            path = self._resolve_upload_path(raw.strip())
            # The file goes to a website, so the same guard as send applies.
            if is_credential_path(path):
                return ToolResult.fail(DENIED_MESSAGE)
            if not os.path.isfile(path):
                return ToolResult.fail(f"Error: File not found: {raw}")
            resolved.append(path)
        result = self._get_service().upload(
            resolved, ref=args.get("ref"), selector=args.get("selector"),
            timeout=args.get("timeout", 10000),
        )
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(
            f"Uploaded {', '.join(result['uploaded'])}. Use 'snapshot' to confirm the page accepted it."
        )

    def _do_fill(self, args: Dict[str, Any]) -> ToolResult:
        text = args.get("text")
        ref = args.get("ref")
        selector = args.get("selector")
        timeout = args.get("timeout", 5000)
        if not isinstance(text, str):
            return ToolResult.fail("Error: 'text' is required for fill action")
        missing = self._missing_target(ref, selector)
        if missing is not None:
            return missing
        result = self._get_service().fill(text, ref=ref, selector=selector, timeout=timeout)
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success("Filled text into element. Use 'snapshot' to verify.")

    def _do_select(self, args: Dict[str, Any]) -> ToolResult:
        value = args.get("value")
        ref = args.get("ref")
        selector = args.get("selector")
        timeout = args.get("timeout", 5000)
        if not isinstance(value, str):
            return ToolResult.fail("Error: 'value' is required for select action")
        missing = self._missing_target(ref, selector)
        if missing is not None:
            return missing
        result = self._get_service().select(value, ref=ref, selector=selector, timeout=timeout)
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(f"Selected option '{value}'.")

    def _do_scroll(self, args: Dict[str, Any]) -> ToolResult:
        # Explicit JSON null leaves the key present so dict.get()'s default never applies.
        raw_direction = args.get("direction")
        direction = (raw_direction.strip().lower() if isinstance(raw_direction, str) else "") or "down"
        amount = args.get("amount")
        if amount is None:
            amount = 500
        result = self._get_service().scroll(
            direction=direction, amount=amount, ref=args.get("ref"), selector=args.get("selector"),
        )
        if "error" in result:
            return ToolResult.fail(result["error"])
        if "position" not in result:
            pos = f"scrollY={result.get('scrollY', '?')}/{result.get('scrollHeight', '?')}"
            return ToolResult.success(f"Scrolled {direction}. Position: {pos}")
        target = result.get("target") or "page"
        where = "the page" if target == "page" else target
        position, limit = result["position"], result["max"]
        forward = direction in ("down", "right")
        if not result.get("moved"):
            if limit == 0:
                return ToolResult.success(
                    f"Nothing scrolled: {where} has nothing to scroll {direction}. If a list "
                    "scrolls on its own, pass its ref or selector."
                )
            return ToolResult.success(
                f"Nothing scrolled: {where} is already at the {'end' if forward else 'start'} "
                f"({position}/{limit} px)."
            )
        edge = ""
        if forward and position >= limit - 2:
            edge = " Reached the end."
        elif not forward and position <= 0:
            edge = " Reached the start."
        return ToolResult.success(f"Scrolled {direction} in {where}: now at {position}/{limit} px.{edge}")

    def _do_screenshot(self, args: Dict[str, Any]) -> ToolResult:
        full_page = args.get("full_page", False)
        shot = self._get_service().screenshot(full_page=full_page, cwd=self.cwd)
        message = f"Screenshot saved to: {shot['path']}"
        if shot.get("width"):
            dpr = shot.get("dpr") or 1
            image_width = shot.get("image_width")
            message += (
                f"\nViewport {shot['width']}x{shot['height']} CSS px (devicePixelRatio {dpr:g})"
            )
            if image_width and dpr > 1.01 and (
                    abs(image_width - shot["width"] * dpr) < abs(image_width - shot["width"])):
                message += (
                    f"; the image is {image_width}x{shot.get('image_height')} device px, so "
                    f"divide image coordinates by {dpr:g} to get click x/y."
                )
                if full_page:
                    message += f" Then subtract the scroll offset y={shot.get('scrollY', 0):g}."
                return ToolResult.success(message)
            message += "; image pixels are CSS pixels."
            if full_page:
                message += (
                    f" The image starts at the page top; the viewport is scrolled to "
                    f"y={shot.get('scrollY', 0):g}, so click y = image y - {shot.get('scrollY', 0):g}."
                )
            else:
                message += " Click x/y can be read straight off the image."
        return ToolResult.success(message)

    def _do_wait(self, args: Dict[str, Any]) -> ToolResult:
        selector = args.get("selector")
        text = args.get("text")
        text = text.strip() if isinstance(text, str) else None
        timeout = args.get("timeout", 5000)
        result = self._get_service().wait(selector=selector, timeout=timeout, text=text or None)
        page = ""
        if result.get("url"):
            page = f" Page: {result.get('title') or '(untitled)'} ({result['url']})"
        if "error" in result:
            return ToolResult.fail(result["error"] + page)
        if text:
            return ToolResult.success(f"Text \"{text}\" appeared.{page}")
        if selector:
            return ToolResult.success(f"Element {selector} is visible.{page}")
        return ToolResult.success(f"Waited {result.get('timeout_ms')} ms.{page}")

    def _do_back(self, args: Dict[str, Any]) -> ToolResult:
        result = self._get_service().go_back()
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(f"Navigated back to: {result['url']}")

    def _do_forward(self, args: Dict[str, Any]) -> ToolResult:
        result = self._get_service().go_forward()
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(f"Navigated forward to: {result['url']}")

    def _do_get_text(self, args: Dict[str, Any]) -> ToolResult:
        selector = (args.get("selector") or "").strip()
        if not selector:
            return ToolResult.fail("Error: 'selector' is required for get_text action")
        result = self._get_service().get_text(selector)
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(result["text"])

    def _do_press(self, args: Dict[str, Any]) -> ToolResult:
        key = (args.get("key") or "").strip()
        if not key:
            return ToolResult.fail("Error: 'key' is required for press action")
        result = self._get_service().press(key)
        if "error" in result:
            return ToolResult.fail(result["error"])
        return ToolResult.success(f"Pressed key: {key}")

    def _do_evaluate(self, args: Dict[str, Any]) -> ToolResult:
        script = (args.get("script") or "").strip()
        if not script:
            return ToolResult.fail("Error: 'script' is required for evaluate action")
        result = self._get_service().evaluate(script)
        if "error" in result:
            return ToolResult.fail(result["error"])
        val = result.get("result")
        if isinstance(val, (dict, list)):
            return ToolResult.success(json.dumps(val, ensure_ascii=False, indent=2))
        return ToolResult.success(str(val) if val is not None else "(no return value)")

    def _do_tabs(self, args: Dict[str, Any]) -> ToolResult:
        return ToolResult.success(self._get_service().list_tabs())

    def _do_new_tab(self, args: Dict[str, Any]) -> ToolResult:
        if (args.get("url") or "").strip():
            return self._do_navigate({**args, "new_tab": True})
        tab_id = self._get_service().new_tab()["tab_id"]
        return ToolResult.success(f"Opened new tab [{tab_id}]; it is now your current tab.")

    def _do_switch_tab(self, args: Dict[str, Any]) -> ToolResult:
        tab_id = _as_int(args.get("tab_id"))
        if tab_id is None:
            return ToolResult.fail("Error: 'tab_id' is required for switch_tab (see the tabs action)")
        result = self._get_service().switch_tab(tab_id)
        return ToolResult.success(
            f"Switched to tab [{tab_id}]: {result['title']} ({result['url']}). "
            "Take a snapshot before using element refs."
        )

    def _do_close_tab(self, args: Dict[str, Any]) -> ToolResult:
        tab_id = None
        if args.get("tab_id") not in (None, ""):
            tab_id = _as_int(args.get("tab_id"))
            if tab_id is None:
                return ToolResult.fail("Error: 'tab_id' must be an integer")
        service = self._service or BrowserTool._shared_service
        if service is None:
            return ToolResult.success("No browser is open.")
        self._service = service
        result = service.close_tab(tab_id)
        if result.get("shared"):
            return ToolResult.success(
                "Left the tab open: another conversation is using it as well."
            )
        if result.get("closed") is None:
            return ToolResult.success("You have no open tab." if not result.get("last") else "No browser is open.")
        if result.get("last"):
            return ToolResult.success(f"Closed tab [{result['closed']}]; it was the last tab, so the browser was closed.")
        return ToolResult.success(f"Closed tab [{result['closed']}].")

    # Action dispatch table
    _ACTION_MAP = {
        "navigate": _do_navigate,
        "snapshot": _do_snapshot,
        "click": _do_click,
        "fill": _do_fill,
        "select": _do_select,
        "scroll": _do_scroll,
        "screenshot": _do_screenshot,
        "wait": _do_wait,
        "back": _do_back,
        "forward": _do_forward,
        "get_text": _do_get_text,
        "press": _do_press,
        "evaluate": _do_evaluate,
        "upload": _do_upload,
        "tabs": _do_tabs,
        "new_tab": _do_new_tab,
        "switch_tab": _do_switch_tab,
        "close_tab": _do_close_tab,
    }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def copy(self):
        """Share browser instance across tool copies (avoids re-launching)."""
        new_tool = BrowserTool(self.config)
        new_tool.model = self.model
        new_tool.context = getattr(self, "context", None)
        new_tool.cwd = self.cwd
        new_tool._service = self._service
        return new_tool

    def close(self):
        """Release browser resources."""
        if self._service:
            self._service.close()
            self._service = None
        BrowserTool._shared_service = None
        logger.info("[Browser] BrowserTool closed")
