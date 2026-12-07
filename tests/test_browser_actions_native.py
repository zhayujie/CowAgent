"""Opt-in real browser checks for upload, click by position, wait for text and
CSS-scale screenshots.

Run with COW_BROWSER_NATIVE_TEST=1 and an installed system Chrome/Edge plus
Playwright (or COW_TEST_BROWSER_ENGINE=chromium for a downloaded Chromium).
"""

import os
import re
import struct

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


def _eval(tool, script):
    result = tool.execute({"action": "evaluate", "script": script})
    assert result.status == "success", result.result
    return result.result


def _ref(result, pattern):
    match = re.search(r"\[(\d+)\] " + pattern, result)
    assert match, result
    return int(match.group(1))


UPLOAD_PAGE = """
<input type="file" id="picker" multiple style="display:none"
       onchange="document.title = [...this.files].map(f => f.name).join(',')">
<button onclick="document.getElementById('picker').click()">Choose files</button>
"""


def test_upload_through_hidden_input_and_picker_button(tool, tmp_path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("a", encoding="utf-8")
    second.write_text("b", encoding="utf-8")
    _open(tool, tmp_path, "upload", UPLOAD_PAGE)

    # No target: the page's only file input, even though it is hidden.
    done = tool.execute({"action": "upload", "files": ["a.txt"]})
    assert done.status == "success", done.result
    assert _eval(tool, "document.title") == "a.txt"

    # Through the button that opens the file picker, by ref.
    button = _ref(tool.execute({"action": "snapshot"}).result, r"button: Choose files")
    done = tool.execute({"action": "upload", "ref": button, "files": [str(first), str(second)]})
    assert done.status == "success", done.result
    assert _eval(tool, "document.title") == "a.txt,b.txt"


def test_upload_refuses_missing_and_credential_files(tool, tmp_path, monkeypatch):
    from agent.tools.utils.credentials import DENIED_MESSAGE

    _open(tool, tmp_path, "upload", UPLOAD_PAGE)
    missing = tool.execute({"action": "upload", "files": ["nope.txt"]})
    assert missing.status == "error" and "not found" in missing.result

    home = tmp_path / "home"
    (home / ".cow").mkdir(parents=True)
    (home / ".cow" / ".env").write_text("OPENAI_API_KEY=secret", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    denied = tool.execute({"action": "upload", "files": ["~/.cow/.env"]})
    assert denied.status == "error" and denied.result == DENIED_MESSAGE
    assert _eval(tool, "document.getElementById('picker').files.length") == "0"


def test_upload_needs_a_target_when_the_page_has_several_inputs(tool, tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    _open(tool, tmp_path, "two", '<input type="file" id="one"><input type="file" id="two">')
    ambiguous = tool.execute({"action": "upload", "files": ["a.txt"]})
    assert ambiguous.status == "error" and "2 file inputs" in ambiguous.result

    done = tool.execute({"action": "upload", "selector": "#two", "files": ["a.txt"]})
    assert done.status == "success", done.result
    assert _eval(tool, "document.getElementById('two').files[0].name") == "a.txt"


def test_click_by_position_hits_what_the_screenshot_shows(tool, tmp_path, monkeypatch):
    from agent.tools.browser.browser_service import BrowserService

    # A high-DPI display, where device pixels and CSS pixels differ. (A CDP
    # metrics override does not work here: Playwright resets it to screenshot.)
    plain = BrowserService._viewport_kwargs
    monkeypatch.setattr(BrowserService, "_viewport_kwargs",
                        staticmethod(lambda viewport: {**plain(viewport), "device_scale_factor": 2}))
    _open(tool, tmp_path, "canvas", """
        <style>body{margin:0}</style>
        <div style="position:absolute;left:300px;top:200px;width:80px;height:40px"
             onclick="document.title='hit'">Target</div>""")
    assert _eval(tool, "devicePixelRatio") == "2"

    shot = tool.execute({"action": "screenshot"})
    assert shot.status == "success", shot.result
    assert "devicePixelRatio 2" in shot.result
    path = re.search(r"Screenshot saved to: (.+)", shot.result).group(1).strip()
    with open(path, "rb") as f:
        width, height = struct.unpack(">II", f.read(24)[16:24])
    assert (width, height) == (1280, 720)

    clicked = tool.execute({"action": "click", "x": 340, "y": 220})
    assert clicked.status == "success", clicked.result
    assert "Target" in clicked.result
    assert _eval(tool, "document.title") == "hit"

    outside = tool.execute({"action": "click", "x": 5000, "y": 10})
    assert outside.status == "error" and "outside" in outside.result


@pytest.fixture
def cdp_tool(tool, tmp_path):
    """The tool attached to a high-DPI Chrome over CDP, where scale="css" has no effect."""
    from agent.tools.browser.browser_env import detect_system_chrome
    from agent.tools.browser.browser_tool import BrowserTool
    from agent.tools.browser.chrome_launcher import ChromeLauncher
    from playwright.sync_api import sync_playwright

    if tool.config["engine"] == "chromium":
        with sync_playwright() as p:
            executable = p.chromium.executable_path
    else:
        executable = detect_system_chrome()["path"]
    launcher = ChromeLauncher(executable, str(tmp_path / "cdp-profile"), headless=True,
                              extra_args=["--force-device-scale-factor=2"])
    endpoint = launcher.launch()
    instance = BrowserTool({**tool.config, "cdp_endpoint": endpoint})
    yield instance
    if instance._service is not None:
        instance._service.close()
    launcher.close()


def test_screenshot_is_css_scale_on_a_chrome_attached_over_cdp(cdp_tool, tmp_path):
    Image = pytest.importorskip("PIL.Image")
    tool = cdp_tool
    _open(tool, tmp_path, "canvas", """
        <style>body{margin:0}</style>
        <div style="position:absolute;left:100px;top:60px;width:80px;height:40px;background:#f00"
             onclick="document.title='hit'"></div>""")
    assert _eval(tool, "devicePixelRatio") == "2"
    viewport = _eval(tool, "innerWidth + 'x' + innerHeight")

    shot = tool.execute({"action": "screenshot"})
    assert shot.status == "success", shot.result
    assert "image pixels are CSS pixels" in shot.result
    path = re.search(r"Screenshot saved to: (.+)", shot.result).group(1).strip()
    with Image.open(path) as img:
        assert f"{img.width}x{img.height}" == viewport
        assert img.convert("RGB").getpixel((140, 80)) == (255, 0, 0)
        assert img.convert("RGB").getpixel((60, 80)) != (255, 0, 0)

    clicked = tool.execute({"action": "click", "x": 140, "y": 80})
    assert clicked.status == "success", clicked.result
    assert _eval(tool, "document.title") == "hit"


def test_upload_explains_a_single_file_input(tool, tmp_path):
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    _open(tool, tmp_path, "single", '<input type="file" id="one">')
    refused = tool.execute({"action": "upload", "files": ["a.txt", "b.txt"]})
    assert refused.status == "error" and "takes one file" in refused.result
    assert _eval(tool, "document.getElementById('one').files.length") == "0"


def test_wait_for_text_reports_where_the_page_is(tool, tmp_path):
    _open(tool, tmp_path, "slow", """
        <script>setTimeout(() => {
            const p = document.createElement('p'); p.textContent = 'Order placed';
            document.body.appendChild(p);
        }, 400)</script>""")

    appeared = tool.execute({"action": "wait", "text": "Order placed", "timeout": 5000})
    assert appeared.status == "success", appeared.result
    assert "slow" in appeared.result and "file:" in appeared.result

    missed = tool.execute({"action": "wait", "text": "Never shown", "timeout": 500})
    assert missed.status == "error"
    assert "Page: slow" in missed.result
