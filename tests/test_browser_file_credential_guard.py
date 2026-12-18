# encoding:utf-8
"""browser navigate must not open the credential file through file://.

read/send/vision already refuse ~/.cow/.env; a file:// page would hand the same
bytes back through the auto-snapshot. Other local files stay viewable.
HOME is redirected so the real credential file is never touched.
"""
import os
from unittest.mock import patch

import pytest

from agent.tools.browser.browser_tool import BrowserTool

_SECRET = "sk-SECRET-canary-value"


class _StubService:
    def __init__(self):
        self.navigated = []

    def navigate(self, url, timeout=30000):
        self.navigated.append(url)
        return {"url": url, "title": "page", "status": 200}

    def snapshot(self, selector=None):
        return "Page: page\nInteractive elements: 0\n---\ncontent"


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    cow = tmp_path / ".cow"
    cow.mkdir()
    (cow / ".env").write_text(f"OPENAI_API_KEY={_SECRET}\n")
    (tmp_path / "page.html").write_text("<p>hello</p>")
    return tmp_path


@pytest.fixture
def tool():
    t = BrowserTool()
    stub = _StubService()
    with patch.object(BrowserTool, "_get_service", return_value=stub), \
            patch.object(BrowserTool, "_check_engine_ready", return_value=None):
        yield t, stub


def _navigate(t, url):
    return t.execute({"action": "navigate", "url": url})


def test_credential_file_is_refused(home, tool):
    t, stub = tool
    result = _navigate(t, (home / ".cow" / ".env").as_uri())
    assert result.status == "error"
    assert "Access denied" in str(result.result)
    assert stub.navigated == []


def test_symlink_and_encoded_paths_are_refused(home, tool):
    t, stub = tool
    link = home / "innocent.txt"
    try:
        os.symlink(home / ".cow" / ".env", link)
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    assert _navigate(t, link.as_uri()).status == "error"
    encoded = (home / ".cow").as_uri() + "/%2Eenv"
    assert _navigate(t, encoded).status == "error"
    assert stub.navigated == []


def test_other_local_files_still_open(home, tool):
    t, stub = tool
    url = (home / "page.html").as_uri()
    assert _navigate(t, url).status == "success"
    assert stub.navigated == [url]
