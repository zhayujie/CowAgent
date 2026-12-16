import threading
import time
from types import SimpleNamespace

import pytest

from agent.tools.phone import bridge as bridge_module
from agent.tools.phone.bridge import PhoneBridge
from agent.tools.phone.phone_calendar import PhoneCalendar
from agent.tools.phone.phone_contacts import PhoneContacts
from agent.tools.phone.phone_health import PhoneHealth
from agent.tools.phone.phone_location import PhoneLocation
from agent.tools.phone.phone_open import PhoneOpen
from agent.tools.phone.phone_photos import PhonePhotos
from agent.tools.phone.phone_share import PhoneShare


@pytest.fixture
def phone(monkeypatch):
    fresh = PhoneBridge()
    monkeypatch.setattr(bridge_module, "bridge", fresh)
    monkeypatch.setattr("agent.tools.phone.base.bridge", fresh)
    return fresh


def _app(phone, handle, rounds=1):
    """An app that polls and answers each request with ``handle(request)``."""
    def run():
        for _ in range(rounds):
            requests, _ = phone.poll(
                ["phone_open", "phone_location", "phone_calendar", "phone_photos", "phone_share", "phone_health"], 2,
            )
            for r in requests:
                phone.answer(r["id"], handle(r))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    time.sleep(0.05)
    return t


def _tool(cls, channel="web", workspace=None):
    tool = cls()
    tool.model = SimpleNamespace(channel_type=channel)
    tool.context = SimpleNamespace(workspace_dir=workspace)
    tool.cwd = workspace
    return tool


def test_offered_only_after_app_polls_and_in_app_chats(phone):
    assert not _tool(PhoneLocation).is_available()
    phone.poll(["phone_location"], 0)
    assert _tool(PhoneLocation).is_available()
    assert not _tool(PhoneOpen).is_available()
    assert not _tool(PhoneLocation, channel="feishu").is_available()


def test_round_trip(phone):
    seen = []

    def handle(r):
        seen.append(r)
        return {"ok": True, "result": {"latitude": 1.0}}

    _app(phone, handle)
    result = _tool(PhoneOpen).execute({"action": "call", "target": "10086"})
    assert result.status == "success"
    assert seen[0]["tool"] == "phone_open"
    assert seen[0]["args"] == {"action": "call", "target": "10086"}


def test_app_not_polling_gives_up_after_delivery_wait(phone, monkeypatch):
    monkeypatch.setattr(bridge_module, "DELIVERY_WAIT", 0.3)
    phone.poll(["phone_location"], 0)
    result = _tool(PhoneLocation).execute({})
    assert result.status == "error"
    assert "not open" in result.result
    assert phone.poll(["phone_location"], 0) == ([], [])


def test_request_waits_for_a_late_poll(phone, monkeypatch):
    monkeypatch.setattr(bridge_module, "DELIVERY_WAIT", 2)
    phone.poll(["phone_location"], 0)

    def late_app():
        time.sleep(0.5)
        requests, _ = phone.poll(["phone_location"], 1)
        phone.answer(requests[0]["id"], {"ok": True, "result": {"latitude": 1}})

    threading.Thread(target=late_app, daemon=True).start()
    assert _tool(PhoneLocation).execute({}).status == "success"


def test_app_error_codes_reach_the_model(phone):
    _app(phone, lambda r: {"ok": False, "error": "permission_denied"})
    result = _tool(PhoneLocation).execute({})
    assert result.status == "error"
    assert "did not grant" in result.result


def test_cancel_tells_the_app(phone):
    phone.poll(["phone_location"], 0)
    cancel = threading.Event()
    tool = _tool(PhoneLocation)
    tool.cancel_event = cancel
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", tool.execute({})))
    t.start()
    requests, _ = phone.poll(["phone_location"], 2)
    assert len(requests) == 1
    cancel.set()
    t.join(2)
    assert out["r"].status == "error"
    _, cancelled = phone.poll(["phone_location"], 2)
    assert cancelled == [requests[0]["id"]]
    assert phone.answer(requests[0]["id"], {"ok": True}) is False


def test_phone_tools_load_on_mobile_only(monkeypatch):
    from agent.tools.tool_manager import _available_here

    from agent.tools.bash.bash import Bash

    monkeypatch.delenv("COW_DEPLOYMENT", raising=False)
    assert not _available_here("phone_open", PhoneOpen)
    assert _available_here("bash", Bash)
    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    assert _available_here("phone_location", PhoneLocation)
    assert not _available_here("bash", Bash)


def test_calendar_passes_times_on(phone):
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": []}, rounds=2)
    assert _tool(PhoneCalendar).execute({"action": "list", "start": "2026-11-25"}).status == "success"
    created = _tool(PhoneCalendar).execute(
        {"action": "create", "title": "Dentist", "start": "2026-11-25 15:00", "reminder_minutes": "30"}
    )
    assert created.status == "success"
    assert seen[1]["args"] == {
        "action": "create", "start": "2026-11-25T15:00", "title": "Dentist", "reminder_minutes": 30,
    }


def test_calendar_refuses_bad_times_before_reaching_the_phone(phone):
    phone.poll(["phone_calendar"], 0)
    result = _tool(PhoneCalendar).execute({"action": "create", "title": "x", "start": "tomorrow 3pm"})
    assert result.status == "error"
    assert phone.poll(["phone_calendar"], 0) == ([], [])


def test_read_only_session_cannot_add_events():
    from agent.permission.policy import check_tool_call

    assert not check_tool_call("read-only", "phone_calendar", {"action": "create"}).allowed
    assert check_tool_call("read-only", "phone_calendar", {"action": "list"}).allowed
    assert check_tool_call("read-only", "phone_contacts", {"query": "Ann"}).allowed


def test_health_passes_types_and_days_on(phone):
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": {}}, rounds=2)
    assert _tool(PhoneHealth).execute({}).status == "success"
    assert seen[0]["args"] == {"types": ["steps", "sleep", "heart_rate", "oxygen", "exercise"]}
    result = _tool(PhoneHealth).execute({"types": "sleep, steps", "start": "2026-11-01", "end": "2026-11-30"})
    assert result.status == "success"
    assert seen[1]["args"] == {"types": ["sleep", "steps"], "start": "2026-11-01", "end": "2026-11-30"}


def test_health_refuses_bad_requests_before_reaching_the_phone(phone):
    phone.poll(["phone_health"], 0)
    for args in (
        {"types": ["weight"]},
        {"start": "2026-11-25T08:00"},
        {"start": "2026-02-30"},
        {"start": "2026-11-25", "end": "2026-11-24"},
        {"start": "2026-10-01", "end": "2026-11-01"},
    ):
        assert _tool(PhoneHealth).execute(args).status == "error", args
    assert phone.poll(["phone_health"], 0) == ([], [])


def test_health_is_read_only():
    from agent.permission.policy import check_tool_call

    assert check_tool_call("read-only", "phone_health", {"types": ["sleep"]}).allowed


def test_picked_photos_land_in_the_workspace(phone, tmp_path):
    picked = tmp_path / "cache" / "rn_image_picker_lib_temp_1.jpg"
    picked.parent.mkdir()
    picked.write_bytes(b"jpeg")
    _app(phone, lambda r: {"ok": True, "result": {"photos": [
        {"path": f"file://{picked}"}, {"path": "/etc/passwd"},
    ]}})
    result = _tool(PhonePhotos, workspace=str(tmp_path / "ws")).execute({"max_count": 3})
    assert result.status == "success"
    [saved] = result.result["photos"]
    assert saved.startswith(str(tmp_path / "ws" / "tmp"))
    assert open(saved, "rb").read() == b"jpeg"


def test_phone_offers_no_full_access(monkeypatch):
    from agent.permission.policy import available_modes, normalize_mode

    monkeypatch.delenv("COW_DEPLOYMENT", raising=False)
    assert "full-access" in available_modes()
    assert normalize_mode("full-access") == "full-access"
    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    assert available_modes() == ("read-only", "workspace-write")
    assert normalize_mode("full-access") == "workspace-write"
    assert normalize_mode(None) == "workspace-write"
    assert normalize_mode("read-only") == "read-only"


def test_contacts_search_needs_a_name(phone):
    phone.poll(["phone_contacts"], 0)
    for query in (".", "*", "  "):
        assert _tool(PhoneContacts).execute({"query": query}).status == "error"
    assert phone.poll(["phone_contacts"], 0) == ([], [])


def test_share_hands_the_app_a_workspace_file(phone, tmp_path):
    (tmp_path / "report.pdf").write_bytes(b"%PDF")
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": {"shared": True}})
    assert _tool(PhoneShare, workspace=str(tmp_path)).execute({"path": "report.pdf"}).status == "success"
    assert seen[0]["args"] == {
        "path": str((tmp_path / "report.pdf").resolve()), "name": "report.pdf", "mime": "application/pdf",
    }


def test_share_refuses_what_is_not_a_file_here(phone, tmp_path):
    phone.poll(["phone_share"], 0)
    tool = _tool(PhoneShare, workspace=str(tmp_path))
    for path in ("missing.txt", "https://example.com/a.png", ""):
        assert tool.execute({"path": path}).status == "error"
    assert phone.poll(["phone_share"], 0) == ([], [])


def test_upcoming_occurrences():
    from datetime import datetime

    from agent.tools.scheduler.time_utils import upcoming_occurrences

    until = datetime(2026, 11, 25, 12, 0)
    daily = {"enabled": True, "next_run_at": "2026-11-23T08:00:00",
             "schedule": {"type": "cron", "expression": "0 8 * * *"}}
    assert upcoming_occurrences(daily, until, 10) == [
        datetime(2026, 11, d, 8, 0).timestamp() for d in (23, 24, 25)
    ]
    assert len(upcoming_occurrences(daily, until, 2)) == 2
    hourly = {"enabled": True, "next_run_at": "2026-11-25T10:30:00", "schedule": {"type": "interval", "seconds": 3600}}
    assert upcoming_occurrences(hourly, until, 10) == [
        datetime(2026, 11, 25, 10, 30).timestamp(), datetime(2026, 11, 25, 11, 30).timestamp(),
    ]
    once = {"enabled": True, "next_run_at": "2026-11-24T20:00:00", "schedule": {"type": "once"}}
    assert upcoming_occurrences(once, until, 10) == [datetime(2026, 11, 24, 20, 0).timestamp()]
    assert upcoming_occurrences({**once, "enabled": False}, until, 10) == []
    zoned = {"enabled": True, "next_run_at": "2026-11-24T12:00:00+00:00",
             "schedule": {"type": "once", "timezone": "Asia/Shanghai"}}
    assert upcoming_occurrences(zoned, until, 10) == [1795521600.0]


def test_upcoming_occurrences_skip_a_stale_next_run():
    from datetime import datetime

    from agent.tools.scheduler.time_utils import upcoming_occurrences

    now = datetime(2026, 11, 25, 10, 2)
    until = datetime(2026, 11, 25, 10, 30)
    every_5m = {"enabled": True, "next_run_at": "2026-11-24T10:00:00", "schedule": {"type": "interval", "seconds": 300}}
    assert upcoming_occurrences(every_5m, until, 2, now=now) == [
        datetime(2026, 11, 25, 10, 5).timestamp(), datetime(2026, 11, 25, 10, 10).timestamp(),
    ]
    daily = {"enabled": True, "next_run_at": "2026-11-20T08:00:00",
             "schedule": {"type": "cron", "expression": "0 8 * * *"}}
    assert upcoming_occurrences(daily, datetime(2026, 11, 26, 9, 0), 5, now=now) == [
        datetime(2026, 11, 26, 8, 0).timestamp()
    ]


def test_runs_wait_until_the_list_changes(monkeypatch):
    import json

    import agent.memory
    from channel.web.api import scheduler as api

    ledger = [[{"run_id": "r1", "status": "running", "extras": {}}]] * 3 + [
        [{"run_id": "r1", "status": "done", "extras": {"output_preview": "ok"}}]
    ]
    reads = []

    class Store:
        def list_runs(self, **_):
            reads.append(1)
            return [dict(r) for r in ledger[min(len(reads), len(ledger)) - 1]]

    monkeypatch.setattr(agent.memory, "get_conversation_store", lambda: Store())
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api.web, "header", lambda *a, **k: None)
    monkeypatch.setattr(api, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))

    def get(**query):
        defaults = dict(agent_id="", task_id="", limit="100", since="", offset="0", wait="0", etag="")
        monkeypatch.setattr(api.web, "input", lambda **_: SimpleNamespace(**{**defaults, **query}))
        return json.loads(api.SchedulerRunsHandler().GET())

    first = get()
    assert first["runs"][0]["status"] == "running" and len(reads) == 1
    changed = get(wait="25", etag=first["etag"])
    assert changed["runs"][0]["status"] == "done" and changed["etag"] != first["etag"]
    assert len(reads) == 4


def test_await_run_wakes_the_scheduler_and_tells_how_the_run_ended(monkeypatch):
    import agent.memory
    from agent.tools.scheduler import integration

    ledger = [[]] + [[{"run_id": "r1", "status": "running", "extras": {}}]] * 2 + [
        [{"run_id": "r1", "status": "done", "error": None, "extras": {"output_preview": "rain"}}]
    ]
    queries = []

    class Store:
        def list_runs(self, **query):
            queries.append(query)
            return ledger[min(len(queries), len(ledger)) - 1]

    woken = []
    monkeypatch.setattr(agent.memory, "get_conversation_store", lambda: Store())
    monkeypatch.setattr(integration, "_scheduler_service", SimpleNamespace(wake=lambda: woken.append(1)))
    monkeypatch.setattr(integration, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))

    run = integration.await_run("t1", 100, 30)
    assert woken == [1]
    assert run == {"run_id": "r1", "status": "done", "error": "", "output_preview": "rain"}
    assert queries[0] == {"task_source": "scheduler", "task_id": "t1", "since": 100, "limit": 1}

    queries.clear()
    ledger[:] = [[{"run_id": "r2", "status": "running", "extras": {}}]]
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr(integration, "time", SimpleNamespace(sleep=lambda s: None, monotonic=lambda: next(clock)))
    assert integration.await_run("t1", 100, 30) == {}
    assert len(queries) == 3


def test_a_woken_scheduler_checks_at_once():
    from agent.tools.scheduler.scheduler_service import SchedulerService

    checked = threading.Event()
    service = SchedulerService(SimpleNamespace(list_tasks=lambda **_: []), lambda task: True)
    ticks = []

    def check():
        ticks.append(1)
        if len(ticks) == 2:
            checked.set()

    service._check_and_execute_tasks = check
    service.start()
    try:
        time.sleep(0.2)
        service.wake()
        assert checked.wait(2)
    finally:
        service.stop()


@pytest.mark.parametrize("mobile, loopback, authed, expected", [
    (False, True, True, "notfound"),
    (True, False, True, "notfound"),
    (True, True, False, "unauthorized"),
    (True, True, True, None),
])
def test_phone_routes_answer_the_app_alone(monkeypatch, mobile, loopback, authed, expected):
    from channel.web.api import phone as api

    class Refused(Exception):
        pass

    def require_auth():
        if not authed:
            raise Refused("unauthorized")

    monkeypatch.setattr(api, "is_mobile", lambda: mobile)
    monkeypatch.setattr(api, "_is_loopback_request", lambda: loopback)
    monkeypatch.setattr(api, "_require_auth", require_auth)
    monkeypatch.setattr(api.web, "notfound", lambda: Refused("notfound"))
    monkeypatch.setattr(api.web, "data", lambda: b"{}")
    if expected is None:
        assert api._guard() == {}
    else:
        with pytest.raises(Refused, match=expected):
            api._guard()


class _Control:
    """Stands in for the Android app's AppControl."""

    def __init__(self, ready=True, answers=None, active=False):
        self._ready = ready
        self._active = active
        self.calls = []
        self.answers = answers or {}
        self.summaries = []

    def ready(self):
        return self._ready

    def active(self):
        return self._active

    def done(self, summary):
        self.summaries.append(summary)

    def call(self, action, args):
        import json
        self.calls.append((action, json.loads(args)))
        return json.dumps(self.answers.get(action, {"ok": True}))


def _ui(monkeypatch, control):
    from agent.tools.phone import phone_ui
    monkeypatch.setattr(phone_ui, "_control", lambda: control)
    return _tool(phone_ui.PhoneUi)


def test_ui_starts_through_the_app_then_steps_go_to_the_controller(phone, monkeypatch):
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": {"app": "Settings"}})
    control = _Control(answers={"screen": {"app": "Settings", "elements": [{"n": 1, "text": "Storage"}]}})
    tool = _ui(monkeypatch, control)

    started = tool.execute({"action": "start", "app": "Settings"})
    assert started.status == "success" and started.result == {"app": "Settings"}
    assert seen[0]["tool"] == "phone_ui" and seen[0]["args"] == {"app": "Settings"}

    assert tool.execute({"action": "screen"}).result == 'App: Settings\n[1] text "Storage"'
    assert tool.execute({"action": "tap", "element": "1"}).status == "success"
    assert tool.execute({"action": "scroll", "direction": "UP"}).status == "success"
    assert control.calls == [("screen", {}), ("tap", {"element": 1}), ("scroll", {"direction": "up"})]


def test_ui_lists_the_screen_one_line_per_element(phone, monkeypatch):
    screen = {
        "app": "Shop", "scrollable": True, "next": "Element 9 is no longer on the screen. This is the screen now.",
        "elements": [
            {"n": 1, "role": "input", "text": "milk tea", "hint": "Search", "focused": True},
            {"n": 2, "role": "button", "id": "cart_btn", "at": "bottom-right"},
            {"n": 3, "role": "button", "text": "Large\n¥18", "selected": True},
            {"n": 4, "role": "checkbox", "text": "Less ice", "checked": False},
            {"n": 5, "role": "input", "password": True},
            {"n": 6, "role": "button", "text": "Pay", "disabled": True},
        ],
    }
    shown = _ui(monkeypatch, _Control(answers={"screen": screen})).execute({"action": "screen"}).result
    assert shown.splitlines() == [
        "Element 9 is no longer on the screen. This is the screen now.",
        "App: Shop",
        '[1] input "milk tea" hint="Search" (focused)',
        "[2] button id=cart_btn at bottom-right",
        '[3] button "Large\\n¥18" (selected)',
        '[4] checkbox "Less ice" off',
        "[5] input (password)",
        '[6] button "Pay" (disabled)',
        "The screen scrolls.",
    ]

    empty = _ui(monkeypatch, _Control(answers={"screen": {"app": "Shop", "elements": []}})).execute({"action": "screen"})
    assert empty.result == "App: Shop\nNothing on the screen can be read yet."
    finished = _ui(monkeypatch, _Control(answers={"finish": {"ok": True, "steps": 3}})).execute({"action": "finish"})
    assert finished.result == {"ok": True, "steps": 3}


def test_ui_types_into_the_field_in_focus_unless_one_is_named(phone, monkeypatch):
    control = _Control()
    tool = _ui(monkeypatch, control)
    assert tool.execute({"action": "type", "text": "milk tea"}).status == "success"
    assert tool.execute({"action": "type", "element": "2", "text": "hi"}).status == "success"
    assert tool.execute({"action": "type", "element": "x", "text": "hi"}).status == "error"
    assert control.calls == [("type", {"text": "milk tea"}), ("type", {"element": 2, "text": "hi"})]


def test_ui_asks_once_per_conversation_until_the_user_takes_over(phone, monkeypatch):
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": {"app": "Settings"}})
    control = _Control(answers={"start": {"app": "Maps"}})
    tool = _ui(monkeypatch, control)
    tool.model.session_id = "s-once"

    assert tool.execute({"action": "start", "app": "Settings"}).status == "success"
    # Asked already: the controller opens the next app itself, with the chat out of sight.
    again = tool.execute({"action": "start", "app": "Maps"})
    assert again.status == "success" and again.result == {"app": "Maps"}
    assert len(seen) == 1 and control.calls == [("start", {"app": "Maps"})]

    other = _ui(monkeypatch, control)
    other.model.session_id = "s-other"
    _app(phone, lambda r: seen.append(r) or {"ok": True, "result": {"app": "Maps"}})
    assert other.execute({"action": "start", "app": "Maps"}).status == "success"
    assert len(seen) == 2

    control.answers["start"] = {"error": "taken_over"}
    _app(phone, lambda r: seen.append(r) or {"ok": False, "error": "declined"})
    taken = tool.execute({"action": "start", "app": "Maps"})
    assert taken.status == "error" and "declined" in taken.result and len(seen) == 3


def test_ui_submit_presses_enter_in_the_last_field_or_the_one_named(phone, monkeypatch):
    control = _Control()
    tool = _ui(monkeypatch, control)
    assert tool.execute({"action": "submit"}).status == "success"
    assert tool.execute({"action": "submit", "element": "3"}).status == "success"
    assert tool.execute({"action": "submit", "element": "x"}).status == "error"
    assert control.calls == [("submit", {}), ("submit", {"element": 3})]


def test_ui_start_with_control_off_lets_the_app_send_the_user_to_settings(phone, monkeypatch):
    seen = []
    _app(phone, lambda r: seen.append(r) or {"ok": False, "error": "control_off", "message": "control_off"})
    started = _ui(monkeypatch, _Control(ready=False)).execute({"action": "start", "app": "Amap"})
    assert seen and seen[0]["tool"] == "phone_ui"
    assert started.status == "error" and "Accessibility" in started.result

    _app(phone, lambda r: {"ok": False, "error": "declined"})
    declined = _ui(monkeypatch, _Control(ready=False)).execute({"action": "start", "app": "Amap"})
    assert declined.status == "error" and "declined" in declined.result

    _app(phone, lambda r: {"ok": False, "error": "no_app", "message": "no_app"})
    missing = _ui(monkeypatch, _Control()).execute({"action": "start", "app": "Nope"})
    assert missing.status == "error" and "No app with that name" in missing.result


def test_ui_reports_why_a_step_did_not_run(phone, monkeypatch):
    off = _ui(monkeypatch, _Control(ready=False)).execute({"action": "screen"})
    assert off.status == "error" and "Call start again" in off.result

    tool = _ui(monkeypatch, _Control(answers={"tap": {"error": "taken_over"}}))
    taken = tool.execute({"action": "tap", "element": 2})
    assert taken.status == "error" and "took over" in taken.result
    assert tool.execute({"action": "tap"}).status == "error"
    assert tool.execute({"action": "swipe"}).status == "error"

    assert _ui(monkeypatch, None).execute({"action": "screen"}).status == "error"


def test_ui_waits_while_the_user_looks_in_on_the_chat(phone, monkeypatch):
    from agent.tools.phone import phone_ui
    monkeypatch.setattr(phone_ui, "PAUSE_POLL_S", 0.01)
    control = _Control(answers={"tap": {"error": "in_chat"}})
    tool = _ui(monkeypatch, control)
    original = control.call

    def back_after_three(action, args):
        if len(control.calls) == 3:
            control.answers["tap"] = {"app": "Maps", "elements": []}
        return original(action, args)

    control.call = back_after_three
    done = tool.execute({"action": "tap", "element": 1})
    assert done.status == "success" and len(control.calls) == 4

    monkeypatch.setattr(phone_ui, "PAUSE_WAIT_S", 0.05)
    control.answers["tap"] = {"error": "in_chat"}
    still = tool.execute({"action": "tap", "element": 1})
    assert still.status == "error" and "still in the chat" in still.result

    import threading
    tool.cancel_event = threading.Event()
    tool.cancel_event.set()
    assert "Stopped" in tool.execute({"action": "tap", "element": 1}).result


def test_ui_hands_back_with_the_reply_once_the_turn_ends(phone, monkeypatch):
    control = _Control(active=True)
    tool = _ui(monkeypatch, control)
    tool.run_end("\n## **Storage**: 41 GB of [128 GB](https://x) used\nDetails follow.", False)
    assert control.summaries == ["Storage: 41 GB of 128 GB used"]

    tool.run_end("x" * 100, False)
    assert len(control.summaries[-1]) == 60 and control.summaries[-1].endswith("…")

    idle = _Control(active=False)
    _ui(monkeypatch, idle).run_end("Done.", False)
    assert idle.summaries == []
    _ui(monkeypatch, None).run_end("Done.", False)


def test_ui_only_reads_in_read_only_mode():
    from agent.permission.policy import READ_ONLY, check_tool_call

    assert check_tool_call(READ_ONLY, "phone_ui", {"action": "screen"}).allowed
    assert not check_tool_call(READ_ONLY, "phone_ui", {"action": "tap", "element": 1}).allowed
    assert not check_tool_call(READ_ONLY, "phone_ui", {"action": "submit"}).allowed
