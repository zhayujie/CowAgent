import sys
import threading
import time
from types import SimpleNamespace

import pytest

from agent.tools.computer import computer_tool
from agent.tools.computer.activity import Activity
from agent.tools.computer.computer_tool import Computer


class _Node:
    def __init__(self, role, label="", subrole="", value=None, frame=(100, 100, 40, 20)):
        self.ref = object()
        self.role = role
        self.subrole = subrole
        self.label = label
        self.value = value
        self.frame = frame
        self.enabled = True
        self.focused = False

    @property
    def center(self):
        x, y, w, h = self.frame
        return x + w / 2, y + h / 2


class _Snapshot:
    def __init__(self, nodes):
        self.nodes = nodes
        self.window_title = "Notes"
        self.window_frame = (0, 0, 800, 600)
        self.truncated = False

    def release(self):
        pass


class _App:
    def __init__(self, pid, mac=None):
        self.pid = pid
        self.mac = mac
        self.front = False

    def activate(self):
        if self.mac is not None and not self.mac.can_activate:
            return False
        self.front = True
        if self.mac is not None:
            self.mac.front = (self.pid, "Notes")
        return True

    def is_front(self):
        return self.front

    def close(self):
        pass


class _Mac:
    """Stands in for the macOS module: records what the tool asked of the system."""

    def __init__(self, nodes=None, granted=True):
        self.nodes = nodes if nodes is not None else [_Node("AXButton", "New"), _Node("AXRow", "Shopping list")]
        self.granted = granted
        self.prompts = 0
        self.calls = []
        self.front = (42, "Notes")
        self.can_activate = True
        self.prompt_pids = set()

    def accessibility_granted(self, prompt=False):
        if prompt:
            self.prompts += 1
        return self.granted

    def AppHandle(self, pid):
        return _App(pid, self)

    def front_app(self):
        return self.front

    def is_system_prompt(self, pid):
        return pid in self.prompt_pids

    def process_path(self, pid):
        return "/System/Applications/Notes.app/Contents/MacOS/Notes"

    def other_apps(self, pid):
        return ["Safari"]

    def read_snapshot(self, app):
        return _Snapshot(list(self.nodes))

    def describe(self, node):
        return f'{node.role} "{node.label}"'

    def actions_of(self, ref):
        return ["AXPress"]

    def perform(self, ref, action):
        self.calls.append(("perform", action))
        return True

    def click_at(self, x, y, double=False):
        self.calls.append(("click_at", x, y, double))

    def focus(self, ref):
        self.calls.append(("focus",))
        return True

    def parse_keys(self, combo):
        from_names = {"cmd+a": (0, 1 << 20), "enter": (36, 0), "escape": (53, 0), "esc": (53, 0)}
        return from_names.get(combo.lower())

    def press_keys(self, code, flags=0):
        self.calls.append(("keys", code, flags))

    def type_text(self, text):
        self.calls.append(("type", text))

    def scroll_at(self, x, y, pixels):
        self.calls.append(("scroll", pixels))


@pytest.fixture
def mac(monkeypatch):
    fake = _Mac()
    monkeypatch.setattr(computer_tool, "_mac", lambda: fake)
    monkeypatch.setattr(computer_tool, "_state", computer_tool._State())
    monkeypatch.setattr(computer_tool, "activity", Activity())
    clock = SimpleNamespace(now=1000.0)

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(computer_tool, "time", SimpleNamespace(
        sleep=sleep, monotonic=lambda: clock.now, time=time.time))
    fake.clock = clock
    monkeypatch.setattr(sys, "platform", "darwin")
    return fake


def _tool(channel="web", session="s1", from_desktop_app=True):
    tool = Computer()
    tool.model = SimpleNamespace(channel_type=channel, session_id=session)
    tool.context = SimpleNamespace(_current_context={"from_desktop_app": from_desktop_app})
    tool.cancel_event = threading.Event()
    return tool


def test_offered_only_in_the_desktop_apps_own_chats(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(computer_tool, "is_desktop", lambda: True)
    assert _tool().is_available()
    assert not _tool(channel="feishu").is_available()
    monkeypatch.setattr(computer_tool, "is_desktop", lambda: False)
    assert not _tool().is_available()
    monkeypatch.setattr(computer_tool, "is_desktop", lambda: True)
    monkeypatch.setattr(sys, "platform", "linux")
    assert not _tool().is_available()


def test_a_browser_reaching_the_console_over_the_network_cannot_operate_apps(mac, monkeypatch):
    monkeypatch.setattr(computer_tool, "is_desktop", lambda: True)
    remote = _tool(from_desktop_app=False)
    assert not remote.is_available()
    refused = remote.execute({"action": "screen"})
    assert refused.status == "error" and "desktop app" in refused.result
    assert mac.calls == [] and mac.prompts == 0


def test_without_access_asks_macos_once_and_says_where_to_allow_it(mac):
    mac.granted = False
    tool = _tool()
    first = tool.execute({"action": "screen"})
    second = tool.execute({"action": "screen"})
    assert first.status == "error" and "Accessibility" in first.result
    assert second.status == "error"
    assert mac.prompts == 1


def test_screen_lists_the_front_apps_elements_by_number(mac):
    result = _tool().execute({"action": "screen"})
    assert result.status == "success"
    assert "App: Notes" in result.result
    assert '[1] AXButton "New"' in result.result
    assert '[2] AXRow "Shopping list"' in result.result
    assert "Other open apps: Safari" in result.result


def test_click_presses_buttons_without_the_pointer_and_clicks_rows(mac):
    tool = _tool()
    tool.execute({"action": "screen"})
    assert tool.execute({"action": "click", "element": 1}).status == "success"
    assert mac.calls[-1] == ("perform", "AXPress")
    tool.execute({"action": "click", "element": 2})
    assert mac.calls[-1] == ("click_at", 120, 110, False)
    missing = tool.execute({"action": "click", "element": 9})
    assert missing.status == "error" and "no such element" in missing.result


def test_type_replaces_a_fields_text_and_refuses_passwords(mac):
    mac.nodes = [_Node("AXTextField", "Search", value="old"), _Node("AXTextField", "Password",
                                                                     subrole="AXSecureTextField")]
    tool = _tool()
    tool.execute({"action": "screen"})
    assert tool.execute({"action": "type", "element": 1, "text": "milk"}).status == "success"
    assert mac.calls[-3:] == [("focus",), ("keys", 0, 1 << 20), ("type", "milk")]
    refused = tool.execute({"action": "type", "element": 2, "text": "secret"})
    assert refused.status == "error" and "password" in refused.result
    assert ("type", "secret") not in mac.calls


def test_escape_is_left_to_the_user(mac):
    tool = _tool()
    tool.execute({"action": "screen"})
    refused = tool.execute({"action": "key", "keys": "escape"})
    assert refused.status == "error" and "stops you" in refused.result
    assert tool.execute({"action": "key", "keys": "enter"}).status == "success"
    assert mac.calls[-1] == ("keys", 36, 0)
    assert tool.execute({"action": "key", "keys": "cmd+nope"}).status == "error"


def test_another_app_coming_to_the_front_is_named_not_taken_over(mac):
    tool = _tool()
    tool.execute({"action": "screen"})

    def close_window(ref, action):
        mac.front = (7, "Code Editor")
        return True

    mac.perform = close_window
    result = tool.execute({"action": "click", "element": 1})
    assert "Code Editor is now in front" in result.result
    assert "App: Notes" in result.result


def test_nothing_is_sent_while_the_app_cannot_come_to_the_front(mac):
    tool = _tool()
    tool.execute({"action": "screen"})
    mac.front, mac.can_activate = (7, "Code Editor"), False
    result = tool.execute({"action": "type", "text": "hello"})
    assert result.status == "error" and "brought to the front" in result.result
    assert ("type", "hello") not in mac.calls


def test_system_permission_prompts_are_left_to_the_user(mac):
    mac.front, mac.prompt_pids = (9, "universalAccessAuthWarn"), {9}
    result = _tool().execute({"action": "screen"})
    assert result.status == "error" and "permission or password prompt" in result.result


def test_a_window_with_only_its_title_bar_buttons_asks_for_a_screenshot(mac):
    mac.nodes = [_Node("AXButton", subrole="AXCloseButton"), _Node("AXButton", subrole="AXMinimizeButton")]
    result = _tool().execute({"action": "screen"})
    assert "Take a screenshot" in result.result


def test_a_screenshot_goes_to_the_model_and_its_pixels_map_back_to_the_screen(mac, tmp_path, monkeypatch):
    from PIL import Image

    mac.screen_capture_granted = lambda prompt=False: True
    mac.get_attribute = lambda ref, name: (100, 50) if name == "AXPosition" else (2800, 1400)
    mac.CFRelease = lambda ref: None
    mac.capture_region = lambda path, frame: Image.new("RGB", (5600, 2800)).save(path) or True
    tool = _tool()
    tool.cwd = str(tmp_path)
    tool.execute({"action": "screen"})
    computer_tool._state.app.window = lambda: object()

    shot = tool.execute({"action": "screenshot"})

    assert shot.image and "1400x700 pixels" in shot.result
    with Image.open(shot.image) as img:
        assert img.size == (1400, 700)
    tool.execute({"action": "click", "x": 700, "y": 350})
    assert mac.calls[-1] == ("click_at", 1500, 750, False)


def _settle_after_click(mac, reads):
    """Click once, the window reading as each list of labels in turn (the last one from then on);
    before the click it reads as the first."""
    mac.nodes = [_Node("AXButton", label) for label in reads[0]]
    tool = _tool()
    tool.execute({"action": "screen"})
    computer_tool._state.app.front = True
    frames = iter(reads)
    last = {}

    def read_snapshot(app):
        last["labels"] = next(frames, last.get("labels"))
        return _Snapshot([_Node("AXButton", label) for label in last["labels"]])

    mac.read_snapshot = read_snapshot
    start = mac.clock.now
    result = tool.execute({"action": "click", "element": 1})
    return result, mac.clock.now - start


def test_a_step_that_changes_nothing_returns_soon(mac):
    result, waited = _settle_after_click(mac, [["New", "Shopping list", "Milk"]])
    assert result.status == "success"
    assert waited == pytest.approx(computer_tool.REACT_S, abs=computer_tool.POLL_S)


def test_a_step_returns_once_the_window_has_changed_and_holds_still(mac):
    before, after = ["New", "List", "Milk"], ["New", "Note", "Body"]
    result, waited = _settle_after_click(mac, [before, before, after])
    assert '"Body"' in result.result
    assert waited == pytest.approx(4 * computer_tool.POLL_S)


def test_a_window_that_keeps_moving_is_read_at_the_cap(mac):
    reads = [[f"Frame {i}"] * 3 for i in range(100)]
    _, waited = _settle_after_click(mac, reads)
    assert waited == pytest.approx(computer_tool.SETTLE_CAP_S, abs=computer_tool.POLL_S)


def test_old_screenshots_are_cleared(tmp_path):
    old, new = tmp_path / "screen_old.png", tmp_path / "screen_new.png"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    keep = tmp_path / "notes.png"
    keep.write_bytes(b"x")
    past = time.time() - computer_tool.SHOT_KEEP_S - 60
    import os
    os.utime(old, (past, past))
    os.utime(keep, (past, past))
    computer_tool._drop_old_shots(str(tmp_path))
    assert not old.exists() and new.exists() and keep.exists()


def test_a_stopped_run_does_nothing_more(mac):
    tool = _tool()
    tool.cancel_event.set()
    result = tool.execute({"action": "click", "element": 1})
    assert result.status == "error" and "Stopped" in result.result
    assert mac.calls == []


def test_steps_show_on_the_overlay_until_the_run_ends(mac):
    tool = _tool()
    tool.execute({"action": "screen"})
    tool.execute({"action": "click", "element": 1})
    state = computer_tool.activity.wait(-1, 0)
    assert state["active"] and state["app"] == "Notes" and state["action"] == "look"
    _tool(session="other").run_end("", False)
    assert computer_tool.activity.wait(-1, 0)["active"]
    tool.run_end("Done.", False)
    assert not computer_tool.activity.wait(-1, 0)["active"]


def test_stop_cancels_the_run_operating_the_computer():
    hub = Activity()
    assert not hub.stop()
    cancel = threading.Event()
    hub.step("s1", cancel, "Notes", "click", "New", (10.4, 20.6), (0, 0, 100, 100))
    state = hub.wait(-1, 0)
    assert state["point"] == [10, 21] and state["frame"] == [0, 0, 100, 100]
    assert hub.stop() and cancel.is_set()
    assert not hub.wait(-1, 0)["active"]


def test_wait_returns_once_the_state_moves():
    hub = Activity()
    seq = hub.wait(-1, 0)["seq"]
    threading.Timer(0.1, lambda: hub.step("s1", None, "Notes", "look")).start()
    started = time.monotonic()
    state = hub.wait(seq, 5)
    assert state["active"] and time.monotonic() - started < 2
    # A client that saw a sequence from before a restart is answered at once.
    assert hub.wait(seq + 50, 5)["seq"] == state["seq"]


def test_only_reads_in_read_only_mode():
    from agent.permission.policy import READ_ONLY, check_tool_call

    assert check_tool_call(READ_ONLY, "computer", {"action": "screen"}).allowed
    assert check_tool_call(READ_ONLY, "computer", {"action": "screenshot"}).allowed
    for action in ("open", "click", "type", "key", "scroll"):
        assert not check_tool_call(READ_ONLY, "computer", {"action": action}).allowed


def test_activity_routes_need_the_desktop_token(monkeypatch):
    import web
    from channel.web.api import computer as api

    monkeypatch.setattr(web.ctx, "headers", [], raising=False)
    monkeypatch.setattr(web.ctx, "status", "200 OK", raising=False)
    monkeypatch.setattr(api, "_is_loopback_request", lambda: True)
    monkeypatch.setattr(api, "_desktop_token_matches", lambda: False)
    with pytest.raises(web.HTTPError):
        api.ComputerStopHandler().POST()
    monkeypatch.setattr(api, "_desktop_token_matches", lambda: True)
    monkeypatch.setattr(api, "activity", Activity())
    assert '"stopped": false' in api.ComputerStopHandler().POST()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS accessibility")
def test_macos_names_keys_and_finds_system_apps():
    from agent.tools.computer import macos

    assert macos.parse_keys("cmd+shift+t") == (17, (1 << 20) | (1 << 17))
    assert macos.parse_keys("Enter") == (36, 0)
    assert macos.parse_keys("cmd+nope") is None
    assert macos.find_app_bundle("Finder").endswith("Finder.app")
    assert macos.bundle_of("/Applications/A.app/Contents/MacOS/A") == "/Applications/A.app"
