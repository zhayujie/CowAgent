"""Opt-in real browser checks for what the snapshot sees and how click, fill and
scroll behave on awkward pages: shadow DOM, iframes, lazy images, read-only
fields, overlays and inner scroll containers.

Run with COW_BROWSER_NATIVE_TEST=1 and an installed system Chrome/Edge plus
Playwright (or COW_TEST_BROWSER_ENGINE=chromium for a downloaded Chromium).
"""

import os
import re
import time

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("COW_BROWSER_NATIVE_TEST") != "1", reason="opt-in installed browser test")


@pytest.fixture
def tool(tmp_path, monkeypatch):
    pytest.importorskip("playwright.sync_api")
    from agent.tools.browser import browser_settings
    from agent.tools.browser.browser_env import detect_system_chrome
    from agent.tools.browser.browser_tool import BrowserTool

    engine = os.environ.get("COW_TEST_BROWSER_ENGINE", "system-chrome")
    if engine == "system-chrome" and detect_system_chrome() is None:
        pytest.skip("no installed system Chrome/Edge")
    monkeypatch.setattr(browser_settings, "live_config", lambda: {})
    previous = BrowserTool._shared_service
    BrowserTool._shared_service = None
    instance = BrowserTool({"cwd": str(tmp_path), "user_data_dir": str(tmp_path / "profile"), "headless": True,
                            "idle_timeout": 0, "startup_timeout": 20, "engine": engine})
    yield instance
    if instance._service is not None:
        instance._service.close()
    BrowserTool._shared_service = previous


def _open(tool, tmp_path, name, body):
    path = tmp_path / f"{name}.html"
    path.write_text(f"<html><head><title>{name}</title></head><body>{body}</body></html>", encoding="utf-8")
    result = tool.execute({"action": "navigate", "url": path.as_uri()})
    assert result.status == "success", result.result
    return tool.execute({"action": "snapshot"}).result


def _title(tool):
    return tool.execute({"action": "evaluate", "script": "document.title"}).result


def _ref(snapshot, pattern):
    match = re.search(r"\[(\d+)\] " + pattern, snapshot)
    assert match, snapshot
    return int(match.group(1))


def test_snapshot_reaches_into_open_shadow_roots(tool, tmp_path):
    snapshot = _open(tool, tmp_path, "shadow", """
        <cow-card><span slot="title">Slotted heading</span></cow-card>
        <script>
        customElements.define("cow-card", class extends HTMLElement {
            constructor() {
                super();
                this.attachShadow({mode: "open"}).innerHTML =
                    '<h2><slot name="title"></slot></h2>' +
                    '<input id="q" placeholder="Search inside">' +
                    '<button onclick="document.title = this.getRootNode().getElementById(\\'q\\').value">Go</button>';
            }
        });
        </script>""")
    assert "Slotted heading" in snapshot
    field = _ref(snapshot, r'input type="text" placeholder="Search inside"')
    button = _ref(snapshot, r"button: Go")

    assert tool.execute({"action": "fill", "ref": field, "text": "shadow"}).status == "success"
    assert tool.execute({"action": "click", "ref": button}).status == "success"
    assert _title(tool) == "shadow"


def test_snapshot_reaches_into_same_origin_frames(tool, tmp_path):
    snapshot = _open(tool, tmp_path, "frames", """
        <iframe srcdoc="<button onclick=&quot;parent.document.title='from frame'&quot;>Inside</button>"></iframe>
        <iframe src="data:text/html,<p>elsewhere</p>"></iframe>""")
    assert "cross-origin frame" in snapshot
    button = _ref(snapshot, r"button: Inside")

    clicked = tool.execute({"action": "click", "ref": button})
    assert clicked.status == "success", clicked.result
    assert _title(tool) == "from frame"


def test_snapshot_shows_image_addresses(tool, tmp_path):
    pixel = "data:image/gif;base64,R0lGODlhAQABAAAAACw="
    snapshot = _open(tool, tmp_path, "images", f"""
        <style>img{{width:120px;height:90px}} img.icon{{width:16px;height:16px}}</style>
        <img alt="plain" src="pic.png">
        <img alt="lazy" src="{pixel}" data-src="https://cdn.example.com/real.jpg">
        <img alt="inline" src="{pixel}">
        <img alt="menu" class="icon" src="menu.svg">""")
    assert re.search(r'img src="file:///[^"]*pic\.png" alt="plain"', snapshot), snapshot
    assert 'img src="https://cdn.example.com/real.jpg" alt="lazy"' in snapshot
    assert 'img src="data:image/gif;base64,..." alt="inline"' in snapshot
    assert 'img alt="menu"' in snapshot and "menu.svg" not in snapshot


def test_fill_says_why_a_field_cannot_take_text(tool, tmp_path):
    snapshot = _open(tool, tmp_path, "fields", """
        <input id="off" disabled placeholder="off">
        <input id="date" readonly placeholder="pick a date">
        <div id="box" tabindex="0">not a field</div>""")
    assert re.search(r'placeholder="pick a date"[^\n]* readonly', snapshot), snapshot

    for selector, reason in (("#off", "is disabled"), ("#date", "is read-only"), ("#box", "not a text field")):
        started = time.monotonic()
        result = tool.execute({"action": "fill", "selector": selector, "text": "x", "timeout": 5000})
        assert result.status == "error" and reason in result.result, result.result
        # Explained straight away instead of after waiting out the timeout.
        assert time.monotonic() - started < 3


def test_click_through_an_overlay_names_what_was_in_the_way(tool, tmp_path):
    snapshot = _open(tool, tmp_path, "overlay", """
        <button onclick="document.title='clicked'">Buy</button>
        <div class="mask" style="position:fixed;inset:0;background:transparent"></div>""")
    button = _ref(snapshot, r"button: Buy")

    result = tool.execute({"action": "click", "ref": button, "timeout": 1500})
    assert result.status == "success", result.result
    assert "mask" in result.result and "Escape" in result.result
    assert _title(tool) == "clicked"


def test_click_through_an_overlay_inside_a_frame_names_the_frame_element(tool, tmp_path):
    frame = ("<button onclick=&quot;parent.document.title='clicked'&quot;>Buy</button>"
             "<div class=&quot;frame-header&quot; style=&quot;position:fixed;inset:0&quot;></div>")
    snapshot = _open(tool, tmp_path, "frame-overlay", f'<iframe srcdoc="{frame}"></iframe>')
    button = _ref(snapshot, r"button: Buy")

    result = tool.execute({"action": "click", "ref": button, "timeout": 1500})
    assert result.status == "success", result.result
    assert "frame-header" in result.result, result.result
    assert _title(tool) == "clicked"


SCROLL_PAGE = """
    <style>body{margin:0}</style>
    <header style="position:fixed;top:0;left:0;right:0;height:60px;background:#eee">Header</header>
    <div id="list" style="margin:200px auto 0;width:400px;height:300px;overflow:auto">
        <div style="height:3000px">long list</div>
    </div>
    <div style="height:2000px"></div>"""


def test_scroll_moves_and_reports_the_list_under_the_pointer(tool, tmp_path):
    _open(tool, tmp_path, "scroll", SCROLL_PAGE)
    result = tool.execute({"action": "scroll", "direction": "down", "amount": 400})
    assert result.status == "success", result.result
    assert "<div#list>: now at 400/2700 px" in result.result
    assert tool.execute({"action": "evaluate", "script": "document.getElementById('list').scrollTop"}).result == "400"
    assert tool.execute({"action": "evaluate", "script": "scrollY"}).result == "0"


def test_scroll_reports_the_page_and_its_end(tool, tmp_path):
    _open(tool, tmp_path, "page", '<style>body{margin:0}</style><div style="height:1500px">tall</div>')
    down = tool.execute({"action": "scroll", "direction": "down", "amount": 5000})
    assert "in the page" in down.result and "Reached the end." in down.result, down.result
    again = tool.execute({"action": "scroll", "direction": "down"})
    assert "Nothing scrolled" in again.result and "already at the end" in again.result, again.result
