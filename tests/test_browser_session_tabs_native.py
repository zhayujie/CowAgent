"""Opt-in real browser proof that conversations get tabs of their own.

Run with COW_BROWSER_NATIVE_TEST=1 and an installed system Chrome/Edge plus
Playwright. This never installs a browser or opens the user's existing profile.
"""

import functools
import http.server
import os
import re
import threading
import time

import pytest

from common.runtime_identity import RuntimeIdentity, use_identity

pytestmark = pytest.mark.skipif(os.environ.get("COW_BROWSER_NATIVE_TEST") != "1", reason="opt-in installed browser test")


@pytest.fixture
def make_tool(tmp_path, monkeypatch):
    pytest.importorskip("playwright.sync_api")
    from agent.tools.browser import browser_settings
    from agent.tools.browser.browser_env import detect_system_chrome
    from agent.tools.browser.browser_tool import BrowserTool

    engine = os.environ.get("COW_TEST_BROWSER_ENGINE", "system-chrome")
    if engine == "system-chrome" and detect_system_chrome() is None:
        pytest.skip("no installed system Chrome/Edge")
    monkeypatch.setattr(browser_settings, "live_config", lambda: {})
    previous = BrowserTool._shared_service
    tools = []

    def build(**extra):
        BrowserTool._shared_service = None
        config = {"cwd": str(tmp_path), "user_data_dir": str(tmp_path / "profile"), "headless": True,
                  "idle_timeout": 0, "startup_timeout": 20, "engine": engine, **extra}
        tool = BrowserTool(config)
        tools.append(tool)
        return tool

    yield build
    for tool in tools:
        if tool._service is not None:
            tool._service.close()
    BrowserTool._shared_service = previous


def _page(tmp_path, name, body):
    path = tmp_path / f"{name}.html"
    path.write_text(f"<html><head><title>{name}</title></head><body>{body}</body></html>", encoding="utf-8")
    return path.as_uri()


def _as(session, tool, args):
    with use_identity(RuntimeIdentity(session_id=session)):
        return tool.execute(args)


def _ref(result, pattern):
    match = re.search(r"\[(\d+)\] " + pattern, result)
    assert match, result
    return int(match.group(1))


def test_conversations_keep_their_own_tabs(tmp_path, make_tool):
    tool = make_tool(max_tabs=5)
    first = _page(tmp_path, "first", '<input id="draft" value="">')
    second = _page(tmp_path, "second", "<p>other</p>")

    opened = _as("a", tool, {"action": "navigate", "url": first})
    assert opened.status == "success", opened.result
    filled = _as("a", tool, {"action": "fill", "selector": "#draft", "text": "half written"})
    assert filled.status == "success", filled.result

    assert _as("b", tool, {"action": "navigate", "url": second}).status == "success"

    # a's page survived b's navigation, draft included.
    value = _as("a", tool, {"action": "evaluate", "script": "document.querySelector('#draft').value"})
    assert value.result == "half written"
    listing = _as("a", tool, {"action": "tabs"}).result
    assert "first" in listing and "yours, current" in listing
    assert "second" not in listing and "another conversation" in listing

    b_tab = int(re.search(r"\[(\d+)\] second", _as("b", tool, {"action": "tabs"}).result).group(1))
    refused = _as("a", tool, {"action": "switch_tab", "tab_id": b_tab})
    assert refused.status == "error" and "another conversation" in refused.result
    refused = _as("a", tool, {"action": "close_tab", "tab_id": b_tab})
    assert refused.status == "error" and "not yours" in refused.result


def test_new_tab_keeps_the_page_you_were_on(tmp_path, make_tool):
    tool = make_tool(max_tabs=5)
    form = _page(tmp_path, "form", '<input id="draft" value="">')
    lookup = _page(tmp_path, "lookup", "<p>lookup</p>")

    _as("a", tool, {"action": "navigate", "url": form})
    _as("a", tool, {"action": "fill", "selector": "#draft", "text": "keep me"})
    other = _as("a", tool, {"action": "navigate", "url": lookup, "new_tab": True})
    assert other.status == "success" and "Opened new tab" in other.result

    listing = _as("a", tool, {"action": "tabs"}).result
    form_tab = int(re.search(r"\[(\d+)\] form", listing).group(1))
    assert _as("a", tool, {"action": "switch_tab", "tab_id": form_tab}).status == "success"
    value = _as("a", tool, {"action": "evaluate", "script": "document.querySelector('#draft').value"})
    assert value.result == "keep me"


def test_a_popup_becomes_the_openers_current_tab(tmp_path, make_tool):
    tool = make_tool(max_tabs=5)
    target = _page(tmp_path, "target", "<p>popup content</p>")
    opener = _page(tmp_path, "opener", f'<a href="{target}" target="_blank">open it</a>')

    navigation = _as("a", tool, {"action": "navigate", "url": opener})
    clicked = _as("a", tool, {"action": "click", "ref": _ref(navigation.result, "a"), "timeout": 5000})
    assert clicked.status == "success", clicked.result

    snapshot = _as("a", tool, {"action": "snapshot"})
    assert "popup content" in snapshot.result
    assert "opened a new tab" in clicked.result + snapshot.result


def test_the_tab_limit_counts_agent_tabs(tmp_path, make_tool):
    tool = make_tool(max_tabs=2)
    page = _page(tmp_path, "p", "<p>x</p>")
    assert _as("a", tool, {"action": "navigate", "url": page}).status == "success"
    assert _as("b", tool, {"action": "navigate", "url": page}).status == "success"
    refused = _as("c", tool, {"action": "navigate", "url": page})
    assert refused.status == "error" and "Tab limit reached" in refused.result

    assert _as("b", tool, {"action": "close_tab"}).status == "success"
    assert _as("c", tool, {"action": "navigate", "url": page}).status == "success"


def test_closing_the_last_tab_closes_the_browser(tmp_path, make_tool):
    tool = make_tool(max_tabs=5)
    page = _page(tmp_path, "p", "<p>x</p>")
    _as("a", tool, {"action": "navigate", "url": page})
    _as("b", tool, {"action": "navigate", "url": page})

    first = _as("a", tool, {"action": "close_tab"})
    assert first.status == "success" and "browser was closed" not in first.result
    assert tool._service.is_running()
    last = _as("b", tool, {"action": "close_tab"})
    assert "browser was closed" in last.result, last.result
    assert not tool._service.is_running()


def test_input_on_any_tab_is_visible_to_the_idle_check(tmp_path, make_tool):
    import time
    tool = make_tool(max_tabs=5)
    page = _page(tmp_path, "p", "<p>x</p>")
    _as("a", tool, {"action": "navigate", "url": page})
    _as("b", tool, {"action": "navigate", "url": page})
    service = tool._service
    assert service._submit(service._do_read_human_input) == 0

    before = time.time() - 1
    with use_identity(RuntimeIdentity(session_id="a")):
        service._submit(lambda: service._current_page().mouse.click(5, 5))
    assert service._submit(service._do_read_human_input) >= before


def test_single_tab_mode_refuses_refs_from_another_conversation(tmp_path, make_tool):
    tool = make_tool(max_tabs=1)
    mine = _page(tmp_path, "mine", "<button>Mine</button>")
    theirs = _page(tmp_path, "theirs", "<button>Theirs</button>")

    navigation = _as("a", tool, {"action": "navigate", "url": mine})
    ref = _ref(navigation.result, "button")
    _as("b", tool, {"action": "navigate", "url": theirs})

    stale = _as("a", tool, {"action": "click", "ref": ref})
    assert stale.status == "error"
    assert "Another conversation used the browser" in stale.result
    refused = _as("a", tool, {"action": "new_tab"})
    assert refused.status == "error" and "single browser tab" in refused.result

    _as("b", tool, {"action": "snapshot"})
    shared = _as("a", tool, {"action": "close_tab"})
    assert "another conversation is using it" in shared.result
    assert tool._service.is_running()
    closed = _as("b", tool, {"action": "close_tab"})
    assert "browser was closed" in closed.result, closed.result


BUSY_PAGE = """<html><body><script>
localStorage.removeItem('popup');
const churn = setInterval(() => {
  for (let i = 0; i < 20; i++) {
    const f = document.createElement('iframe'); f.src = 'about:blank#' + Math.random();
    document.body.appendChild(f); f.remove();
  }
}, 10);
setTimeout(() => {
  const opened = Date.now();
  const w = window.open('/child.html');
  const poll = setInterval(() => {
    try {
      if (w.document.body.innerText.includes('child')) {
        localStorage.setItem('popup', String(Date.now() - opened)); clearInterval(poll);
      }
    } catch (e) {}
  }, 20);
}, 3000);
setTimeout(() => clearInterval(churn), 8000);
</script></body></html>"""


def test_a_busy_page_does_not_stall_new_tabs_between_actions(tmp_path, make_tool):
    # Someone working in the window between agent actions: the page keeps the
    # driver busy, then opens a tab. It must load without waiting for the agent.
    (tmp_path / "busy.html").write_text(BUSY_PAGE, encoding="utf-8")
    (tmp_path / "child.html").write_text("<html><body>child</body></html>", encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        tool = make_tool(max_tabs=5)
        opened = tool.execute({"action": "navigate", "url": f"http://127.0.0.1:{server.server_port}/busy.html"})
        assert opened.status == "success", opened.result
        time.sleep(9)
        # The new tab became the current one, so read what both tabs share.
        log = tool.execute({"action": "evaluate", "script": "localStorage.getItem('popup')"}).result
        loaded = re.search(r"^(\d+)$", log, re.M)
        assert loaded, log
        assert int(loaded.group(1)) < 3000, log
    finally:
        server.shutdown()
