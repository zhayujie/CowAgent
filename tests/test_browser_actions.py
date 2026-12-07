"""Argument handling for upload, click by position, wait for text and screenshots.

The page side is covered against a real browser in test_browser_actions_native.py.
"""

from unittest.mock import patch

import pytest

from agent.permission.policy import _check_read_only
from agent.tools.browser.browser_tool import BrowserTool
from agent.tools.utils.credentials import DENIED_MESSAGE


class _StubService:
    def __init__(self):
        self.calls = []

    def take_notices(self):
        return []

    def upload(self, files, ref=None, selector=None, timeout=10000):
        self.calls.append(("upload", files, ref, selector))
        return {"uploaded": [f.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for f in files]}

    def click_at(self, x, y):
        self.calls.append(("click_at", x, y))
        return {"clicked": True, "tag": "button", "text": "Send"}

    def wait(self, selector=None, timeout=5000, state="visible", text=None):
        self.calls.append(("wait", selector, text))
        return {"waited": True, "text": text, "url": "https://example.com/done", "title": "Done"}

    def screenshot(self, full_page=False, cwd=""):
        return {"path": "/tmp/shot.png", "width": 1280, "height": 720, "dpr": 1.25, "scrollX": 0, "scrollY": 300}


@pytest.fixture
def tool(tmp_path):
    instance = BrowserTool({"cwd": str(tmp_path)})
    stub = _StubService()
    instance._service = stub
    with patch.object(BrowserTool, "_check_engine_ready", return_value=None), \
            patch.object(BrowserTool, "_check_memory_budget", return_value=None):
        yield instance, stub


def test_upload_resolves_relative_paths_against_the_working_directory(tool, tmp_path):
    instance, stub = tool
    (tmp_path / "photo.png").write_bytes(b"x")
    result = instance.execute({"action": "upload", "files": "photo.png", "ref": 3})
    assert result.status == "success", result.result
    assert stub.calls == [("upload", [str(tmp_path / "photo.png")], 3, None)]


@pytest.mark.parametrize("files", [None, [], [""], [3], "  "])
def test_upload_needs_file_paths(tool, files):
    instance, stub = tool
    result = instance.execute({"action": "upload", "files": files})
    assert result.status == "error" and "files" in result.result
    assert stub.calls == []


def test_upload_never_sends_directories_or_credentials(tool, tmp_path, monkeypatch):
    instance, stub = tool
    assert instance.execute({"action": "upload", "files": [str(tmp_path)]}).status == "error"

    monkeypatch.setattr("agent.tools.browser.browser_tool.is_credential_path", lambda p: p.endswith(".env"))
    (tmp_path / ".env").write_text("KEY=1", encoding="utf-8")
    denied = instance.execute({"action": "upload", "files": [".env"]})
    assert denied.result == DENIED_MESSAGE
    assert stub.calls == []


def test_click_uses_position_only_without_ref_or_selector(tool):
    instance, stub = tool
    result = instance.execute({"action": "click", "x": "640", "y": 360.5})
    assert result.status == "success"
    assert 'on <button> "Send"' in result.result
    assert stub.calls == [("click_at", 640.0, 360.5)]


@pytest.mark.parametrize("x, y", [(True, 3), ("left", 3), (5, None), (float("nan"), 1)])
def test_click_by_position_rejects_non_numbers(tool, x, y):
    instance, stub = tool
    result = instance.execute({"action": "click", "x": x, "y": y})
    assert result.status == "error"
    assert stub.calls == []


def test_wait_for_text_reports_the_page(tool):
    instance, stub = tool
    result = instance.execute({"action": "wait", "text": " Order placed "})
    assert result.result == 'Text "Order placed" appeared. Page: Done (https://example.com/done)'
    assert stub.calls == [("wait", None, "Order placed")]


def test_screenshot_explains_its_coordinates(tool):
    instance, _ = tool
    viewport = instance.execute({"action": "screenshot"}).result
    assert "1280x720 CSS px (devicePixelRatio 1.25)" in viewport
    assert "read straight off the image" in viewport
    full = instance.execute({"action": "screenshot", "full_page": True}).result
    assert "click y = image y - 300" in full


def test_screenshot_left_at_device_pixels_says_how_to_convert(tool, monkeypatch):
    instance, stub = tool
    monkeypatch.setattr(stub, "screenshot", lambda *a, **k: {
        "path": "/tmp/shot.png", "width": 1280, "height": 720, "dpr": 1.25,
        "scrollX": 0, "scrollY": 300, "image_width": 1600, "image_height": 900})
    result = instance.execute({"action": "screenshot"}).result
    assert "1600x900 device px" in result and "divide image coordinates by 1.25" in result
    assert "image pixels are CSS pixels" not in result


@pytest.mark.parametrize("css_width, dpr, expected", [
    (400, 2, (400, 300)),    # device pixels: shrunk
    (800, 2, (800, 600)),    # already CSS pixels: kept
    (800, 1, (800, 600)),
])
def test_device_pixel_screenshots_are_shrunk_to_css_pixels(tmp_path, css_width, dpr, expected):
    Image = pytest.importorskip("PIL.Image")
    from agent.tools.browser.browser_service import _to_css_pixels

    path = str(tmp_path / "shot.png")
    Image.new("RGB", (800, 600)).save(path)
    assert _to_css_pixels(path, css_width, dpr) == {"image_width": expected[0], "image_height": expected[1]}
    with Image.open(path) as img:
        assert img.size == expected


def test_upload_is_a_page_changing_action():
    assert not _check_read_only("browser", {"action": "upload"}, None).allowed
    assert _check_read_only("browser", {"action": "wait"}, None).allowed
