# encoding:utf-8
"""Approval points a task stops at, the tool it stops with, and where it reports."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agent.task import checkpoints as cp
from agent.task import store as st


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _tool_for(task):
    from agent.tools.task.request_approval import RequestApprovalTool

    tool = RequestApprovalTool()
    tool.context = SimpleNamespace(_current_session_id=task["session_id"], _current_agent_id="a1",
                                   _current_context={"is_task": True, "task_id": str(task["id"])})
    return tool


# --- checkpoints ------------------------------------------------------------------

def test_checkpoints_are_trimmed_deduped_and_capped():
    assert cp.normalize_checkpoints(" ask  me\nbefore merge \n\nask me") == ["ask me", "before merge"]
    assert cp.normalize_checkpoints(["a" * 500])[0] == "a" * cp.CHECKPOINT_LIMIT
    assert len(cp.normalize_checkpoints([str(i) for i in range(30)])) == cp.MAX_CHECKPOINTS
    assert cp.normalize_checkpoints(None) == []


def test_checkpoints_are_stored_and_reach_the_brief(store):
    from agent.task.runner import _build_prompt

    task = store.create_task("t", "do it", checkpoints=["Show me the PR list first"])
    assert store.get_task(task["id"])["checkpoints"] == ["Show me the PR list first"]
    prompt = _build_prompt(task)
    assert "Show me the PR list first" in prompt and "request_approval" in prompt
    store.update_task(task["id"], checkpoints=[])
    assert store.get_task(task["id"])["checkpoints"] == []
    assert "Show me the PR list first" not in _build_prompt(store.get_task(task["id"]))


def test_scheduled_runs_ask_through_request_approval(store):
    from agent.task.runner import _build_prompt

    task = store.create_task("t", "搜索前先问我", source=st.SOURCE_SCHEDULE)
    prompt = _build_prompt(task)
    assert "定时任务" in prompt and "request_approval" in prompt


def test_first_round_asks_once_to_keep_lessons_from_feedback():
    from agent.task.runner import _build_prompt, _learning_note

    for source in ("chat", st.SOURCE_SCHEDULE):
        task = {"id": 1, "source": source, "prompt": "do it"}
        assert _build_prompt(task).count(_learning_note()) == 1
        assert _build_prompt({**task, "run_count": 2, "pending_input": "and this"}) == "and this"


# --- request_approval -------------------------------------------------------------

def test_request_approval_parks_once_and_replays_the_decision(store):
    task = store.create_task("t", "p", origin={"channel_type": "feishu", "receiver": "u1"})
    tool = _tool_for(task)
    args = {"title": "Merge these 3 PRs?", "details": "- #1\n- #2\n- #3"}
    with patch("config.conf", return_value={"task": {"enabled": True}}), \
            patch("agent.task.notify.notify_approval_pending") as notify:
        first = tool.execute(args)
        again = tool.execute(args)
    assert first.status == "success" and notify.call_count == 1
    pending = store.list_approvals(task_id=task["id"])
    assert len(pending) == 1
    appr = pending[0]
    assert appr["label"] == "Merge these 3 PRs?"
    assert appr["summary"].startswith("- #1") and appr["origin"]["receiver"] == "u1"
    assert ("#%d" % appr["id"]) in again.result

    store.decide_approval(appr["id"], st.REJECTED, note="only #1")
    replay = tool.execute(args)
    assert "only #1" in replay.result


def test_request_approval_needs_a_task():
    from agent.tools.task.request_approval import RequestApprovalTool

    tool = RequestApprovalTool()
    tool.context = SimpleNamespace(_current_session_id="chat_1", _current_agent_id="a1", _current_context=None)
    assert tool.execute({"title": "x", "details": "y"}).status == "error"


@pytest.mark.parametrize("decision,expect,display", [
    ("approve", "继续", "已通过 #"),
    ("reject", "only #1", "已驳回 #"),
])
def test_deciding_a_checkpoint_resumes_the_task(store, decision, expect, display):
    from agent.task.approval import decide

    task = store.create_task("t", "p")
    store.claim_next(1)
    store.update_task(task["id"], status=st.WAITING)
    appr = store.create_approval(task["id"], "Merge?", "d", session_id=task["session_id"])
    with patch("agent.task.runner.wake_runner"), \
            patch("common.i18n.get_language", return_value="zh"):
        decide(appr["id"], decision, note="only #1" if decision == "reject" else "", background=False)
    task = store.get_task(task["id"])
    assert task["status"] == st.QUEUED and expect in task["pending_input"]
    assert task["pending_display"].startswith(display) and "Merge?" in task["pending_display"]


# --- where a task reports ------------------------------------------------------------

def _inst(instance_id, channel_type, name=""):
    return SimpleNamespace(instance_id=instance_id, channel_type=channel_type, name=name, credentials={})


def test_bots_are_running_chat_bots_with_their_chats(monkeypatch):
    from agent.task import targets

    instances = [_inst("feishu", "feishu", "Gray"), _inst("feishu-2", "feishu"),
                 _inst("dingtalk", "dingtalk"), _inst("openai_api", "openai_api")]
    running = {"feishu": object(), "openai_api": object()}
    entries = [
        {"channel_type": "feishu", "instance_id": "feishu", "receiver": "ou_a", "is_group": False,
         "name": "Alice", "last_seen_at": "2026-01-01T10:00:00"},
        {"channel_type": "feishu", "instance_id": "feishu", "receiver": "oc_g", "is_group": True,
         "name": "群聊", "last_seen_at": "2026-01-02T10:00:00"},
        {"channel_type": "dingtalk", "instance_id": "dingtalk", "receiver": "d1", "is_group": False,
         "name": "Bob", "last_seen_at": "2026-01-03T10:00:00"},
    ]
    monkeypatch.setattr(targets, "_instances", lambda: instances)
    monkeypatch.setattr(targets, "_live_channel", lambda iid: running.get(iid))
    monkeypatch.setattr(targets, "_entries", lambda: entries)
    monkeypatch.setattr(targets, "_looked_up_name", lambda entry: "")
    monkeypatch.setattr(targets, "_bot_names", {})

    bots = targets.list_bots()
    assert [b["instance_id"] for b in bots] == ["feishu"]
    bot = bots[0]
    assert bot["name"] == "Gray" and "Gray" in bot["label"]
    assert [c["receiver"] for c in bot["chats"]] == ["oc_g", "ou_a"]
    assert bot["chats"][0]["name"] == "" and bot["chats"][1]["name"] == "Alice"
    assert [t["receiver"] for t in targets.list_targets()] == ["oc_g", "ou_a"]


def test_chat_avatars_come_from_the_contact_directory(monkeypatch):
    from agent.guest import store as guest_store
    from agent.task import targets

    rows = [  # most recently seen first
        {"instance_id": "feishu", "receiver": "ou_a", "avatar": "https://a/new.png", "alias_avatar": ""},
        {"instance_id": "feishu", "receiver": "ou_a", "avatar": "https://a/old.png", "alias_avatar": ""},
        {"instance_id": "weixin", "receiver": "yj", "avatar": "https://b.png", "alias_avatar": "data:image/png;base64,x"},
        {"instance_id": "feishu", "receiver": "oc_g", "avatar": "", "alias_avatar": ""},
    ]
    monkeypatch.setattr(guest_store, "list_contacts", lambda **kw: rows if kw.get("reachable") else [])
    assert targets.chat_avatars() == {
        "feishu\nou_a": "https://a/new.png",
        "weixin\nyj": "data:image/png;base64,x",
    }


def test_request_approval_takes_options_and_a_note_hint(store):
    task = store.create_task("t", "p")
    tool = _tool_for(task)
    with patch("config.conf", return_value={"task": {"enabled": True}}), \
            patch("agent.task.notify.notify_approval_pending"):
        one = tool.execute({"title": "Q?", "details": "d", "options": ["Only"]})
        ok = tool.execute({"title": "PR #7?", "details": "d", "note_hint": "  Wording? ",
                           "options": ["Merge", "Merge", "", "Comment", "Close", "Wait", "Later"]})
    assert one.status == "error"
    assert ok.status == "success"
    appr = store.list_approvals(task_id=task["id"])[0]
    assert appr["options"] == ["Merge", "Comment", "Close", "Wait"]
    assert appr["note_hint"] == "Wording?"
