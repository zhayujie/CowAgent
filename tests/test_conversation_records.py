# encoding:utf-8
"""Conversation records: timing kept with the messages, a stored conversation
read back as turns with their trace, the cross-Agent queries behind the
records view and the dashboard, and guest conversations in the same shape."""

import os
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from agent.memory.conversation_store import ConversationStore
from agent.memory.records import guest_turns, session_turns
from agent.protocol.agent_stream import AgentStreamExecutor
from agent.protocol.step_writer import StepWriter


def _user(text, extras=None):
    msg = {"role": "user", "content": [{"type": "text", "text": text}]}
    if extras:
        msg["extras"] = extras
    return msg


def _assistant(text="", tools=(), extras=None):
    content = [{"type": "text", "text": text}] if text else []
    content += [{"type": "tool_use", "id": tid, "name": name, "input": {"q": tid}} for tid, name in tools]
    msg = {"role": "assistant", "content": content}
    if extras:
        msg["extras"] = extras
    return msg


def _results(results, extras=None):
    msg = {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": out, "is_error": err} for tid, out, err in results
    ]}
    if extras:
        msg["extras"] = extras
    return msg


# ---------------------------------------------------------------- timing kept


def _executor():
    return AgentStreamExecutor(
        agent=SimpleNamespace(), model=SimpleNamespace(model="m-1"), system_prompt="",
        tools=[], max_turns=4, messages=[],
    )


def test_model_calls_and_tools_are_timed_beside_the_messages():
    executor = _executor()
    reply = _assistant(tools=[("c1", "read")])
    started = time.time() - 2
    executor._note_llm_call(reply, started, started + 0.5,
                            {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    executor._tool_started["c1"] = time.time() - 1
    timing = executor._tool_timing("c1", {"status": "error", "execution_time": 0.25})

    llm = executor.meta_for(reply)["llm"]
    assert llm["model"] == "m-1"
    assert llm["ttft_ms"] == 500
    assert llm["ms"] >= 2000
    assert llm["usage"] == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    assert timing["ms"] == 250 and "start" in timing
    assert executor.run_stats == {"llm_calls": 1, "tool_calls": 1, "tool_errors": 1}
    assert executor.llm_timings() == [llm]
    # Never on the message itself: every key of it goes to the model.
    assert "extras" not in reply
    # Only for that very message, not an equal one.
    assert executor.meta_for(_assistant(tools=[("c1", "read")])) is None


def test_writer_stores_the_timing_on_a_copy():
    executor = _executor()
    reply = _assistant("done")
    executor._note_llm_call(reply, time.time(), None, None)
    executor.messages.append(reply)
    chunks = []
    writer = StepWriter(chunks.append)
    writer.bind(executor)
    writer.finish([reply])

    stored = chunks[-1][-1]
    assert stored["extras"]["llm"]["model"] == "m-1"
    assert stored is not reply and "extras" not in reply


def test_run_summary_carries_usage_counts_and_channel():
    from bridge.agent_bridge import AgentBridge

    executor = SimpleNamespace(run_usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "calls": 2},
                               run_stats={"llm_calls": 2, "tool_calls": 1})
    context = {"channel_type": "feishu"}
    summary = AgentBridge._run_summary(executor, context)
    assert summary["channel_type"] == "feishu"
    assert summary["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert summary["llm_calls"] == 2 and summary["tool_calls"] == 1


# ---------------------------------------------------------------- turns


def _rows(store, session_id):
    return store.session_rows(session_id)


def test_a_stored_conversation_reads_back_as_turns_with_spans(tmp_path):
    store = ConversationStore(Path(tmp_path) / "index.db")
    t0 = 1_700_000_000_000
    store.append_messages("s1", [
        _user("weather?"),
        _assistant("let me check", tools=[("c1", "search"), ("c2", "read")], extras={"llm": {
            "start": t0, "ms": 800, "ttft_ms": 300, "model": "m-1",
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}}}),
        _results([("c1", "sunny", False), ("c2", "boom", True)], extras={"tools": {
            "c1": {"start": t0 + 800, "ms": 400}, "c2": {"start": t0 + 800, "ms": 100}}}),
        _assistant("It is sunny.", extras={"llm": {
            "start": t0 + 1300, "ms": 700, "model": "m-1",
            "usage": {"prompt_tokens": 70, "completion_tokens": 5, "total_tokens": 75}},
            "usage": {"prompt_tokens": 120, "completion_tokens": 15, "total_tokens": 135}}),
    ], channel_type="web", run_id="r1")

    (turn,) = session_turns(_rows(store, "s1"), {"r1": {"status": "done"}})
    assert turn["query"] == "weather?" and turn["answer"] == "It is sunny."
    assert [s["type"] for s in turn["spans"]] == ["llm", "tool", "tool", "llm"]
    llm, search, read, final = turn["spans"]
    assert llm["ttft_ms"] == 300 and llm["text"] == "let me check" and llm["model"] == "m-1"
    assert search["result"] == "sunny" and search["ms"] == 400 and not search["is_error"]
    assert read["is_error"] and read["args"] == {"q": "c2"}
    assert turn["start"] == t0 and turn["ms"] == 2000
    # The run's own total wins over adding up the calls.
    assert turn["usage"]["total_tokens"] == 135
    assert turn["tool_calls"] == 2 and turn["tool_errors"] == 1
    assert turn["llm_ms"] == 1500 and turn["tool_ms"] == 500
    assert turn["status"] == "done" and turn["seq"] == 0


def test_older_conversations_keep_their_steps_without_timing(tmp_path):
    store = ConversationStore(Path(tmp_path) / "index.db")
    store.append_messages("s1", [
        _user("hi"), _assistant(tools=[("c1", "bash")]), _results([("c1", "ok", False)]), _assistant("hello"),
        _user("again"), _assistant("sure"),
    ], channel_type="feishu", run_id="r1")

    first, second = session_turns(_rows(store, "s1"), {"r1": {"status": "failed", "error": "x",
                                                              "started_at": 100, "ended_at": 103}})
    assert all("start" not in s for s in first["spans"])
    assert first["spans"][1]["result"] == "ok"
    # Duration falls back to the run's start and end.
    assert first["ms"] == 3000 and first["status"] == "failed"
    assert second["query"] == "again" and second["answer"] == "sure"


def test_guest_transcripts_read_back_in_the_same_shape():
    records = [
        {"role": "user", "content": "q1", "ts": 10, "attachments": ["/work/a.txt"]},
        {"role": "assistant", "content": "a1", "ts": 12, "tokens": 30, "status": "done",
         "llm": [{"start": 1000, "ms": 200, "model": "m"}, {"start": 1500, "ms": 100}],
         "steps": [{"type": "content", "content": "thinking aloud"},
                   {"type": "tool", "name": "read", "arguments": {}, "result": "x", "is_error": False,
                    "execution_time": 0.3, "start": 1200}]},
        {"role": "event", "event": "clear", "ts": 20},
        {"role": "user", "content": "q2", "ts": 30},
        {"role": "assistant", "content": "a2", "ts": 31, "status": "failed", "error": "bad",
         "steps": [{"type": "content", "content": "step text"},
                   {"type": "tool", "name": "web", "arguments": {}, "result": "", "is_error": True,
                    "execution_time": 1.5}]},
    ]
    first, event, second = guest_turns(records)
    assert [s["type"] for s in first["spans"]] == ["llm", "tool", "llm"]
    assert first["start"] == 1000 and first["ms"] == 600
    assert first["usage"] == {"total_tokens": 30} and first["attachments"] == ["/work/a.txt"]
    assert event["event"] == "clear"
    # No model timing: content steps stand in for the model calls.
    assert [s["type"] for s in second["spans"]] == ["llm", "tool"]
    assert second["spans"][1]["ms"] == 1500 and "start" not in second
    assert second["status"] == "failed" and second["error"] == "bad"


# ---------------------------------------------------------------- store queries


def test_records_queries_see_every_agent(tmp_path):
    db = Path(tmp_path) / "index.db"
    default, sales = ConversationStore(db), ConversationStore(db, agent_id="sales")
    default.append_messages("session_a", [_user("console chat")], channel_type="web")
    default.append_messages("ou_1", [_user("im chat")], channel_type="feishu")
    sales.append_messages("ou_2", [_user("sales chat")], channel_type="feishu")

    everything = default.list_all_sessions()
    assert everything["total"] == 3
    assert {(s["agent_id"], s["session_id"]) for s in everything["sessions"]} == {
        ("", "session_a"), ("", "ou_1"), ("sales", "ou_2")}
    assert default.list_all_sessions(channel_types=["feishu"])["total"] == 2
    assert [s["session_id"] for s in default.list_all_sessions(agent_id="sales")["sessions"]] == ["ou_2"]
    assert default.list_all_sessions(query="sales")["total"] == 1
    # A contact's sessions match a query on the contact's name.
    assert default.list_all_sessions(query="alice", session_ids=["ou_1"])["total"] == 1
    assert default.list_all_sessions(query="100%")["total"] == 0
    assert default.list_all_sessions(limit=1)["sessions"][0]["session_id"] in {"session_a", "ou_1", "ou_2"}
    assert default.all_channel_types() == ["feishu", "web"]


def test_inactive_sessions_leave_pinned_ones_alone(tmp_path):
    store = ConversationStore(Path(tmp_path) / "index.db")
    store.append_messages("old", [_user("a")], channel_type="web")
    store.append_messages("pinned", [_user("b")], channel_type="web")
    store.set_pinned("pinned", True)
    later = int(time.time()) + 10
    assert store.inactive_sessions(later) == [("", "old", "web")]
    assert store.inactive_sessions(int(time.time()) - 100) == []


def test_runs_between_reports_top_level_runs_with_their_channel(tmp_path):
    store = ConversationStore(Path(tmp_path) / "index.db")
    store.append_messages("ou_1", [_user("a")], channel_type="feishu")
    now = time.time()
    store.create_run("r1", session_id="ou_1", started_at=now)
    store.finish_run("r1", extras={"usage": {"total_tokens": 9}, "tool_calls": 2})
    store.create_run("r2", agent_id="sales", session_id="gone", started_at=now)
    store.finish_run("r2", extras={"channel_type": "wecom"})
    store.create_run("child", session_id="ou_1", parent_run_id="r1", started_at=now)
    store.create_run("old", session_id="ou_1", started_at=now - 10_000)

    runs = {r["session_id"]: r for r in store.runs_between(int(now) - 100, int(now) + 100)}
    assert set(runs) == {"ou_1", "gone"}
    assert runs["ou_1"]["channel_type"] == "feishu"
    assert runs["ou_1"]["extras"]["usage"]["total_tokens"] == 9
    # A deleted session still counts, by the channel the run recorded.
    assert runs["gone"]["channel_type"] == "wecom"


# ---------------------------------------------------------------- guest store


@pytest.fixture
def guest_data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("COW_DATA_DIR", str(data))
    from agent.guest.profile import guests_root
    root = guests_root()
    try:
        yield
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_guest_conversations_across_profiles(guest_data):
    from agent.guest import store

    store.append_message("page", "s1", {"role": "user", "content": "hello page"}, visitor_id="v1")
    store.append_message("page", "s1", {"role": "assistant", "content": "hi", "tokens": 7,
                                        "steps": [{"type": "tool", "is_error": True}]}, visitor_id="v1")
    store.append_message("@feishu_1", "s2", {"role": "user", "content": "hello chat"}, visitor_id="v2")

    assert store.all_sessions()["total"] == 2
    assert [s["slug"] for s in store.all_sessions(exclude_prefix="@")["sessions"]] == ["page"]
    assert [s["slug"] for s in store.all_sessions(slugs=["@feishu_1"])["sessions"]] == ["@feishu_1"]
    assert store.all_sessions(slugs=[])["total"] == 0
    assert store.all_sessions(query="bob", visitor_ids=["v2"])["sessions"][0]["session_id"] == "s2"

    (reply,) = store.replies_between(0, time.time() + 10)
    assert reply["tokens"] == 7 and reply["tool_calls"] == 1 and reply["tool_errors"] == 1
    assert len(store.inactive_sessions(time.time() + 10)) == 2

    work = Path(store.sessions_dir("page")) / "s1"
    work.mkdir(parents=True)
    store.purge_session("page", "s1")
    assert not work.exists()
    assert store.read_messages("page", "s1") == []
    assert store.all_sessions()["total"] == 1


def test_contacts_are_found_by_their_conversation(guest_data):
    from agent.guest import contacts, store

    store.touch_contact("feishu", "feishu_1", external_id="ou_1", name="Alice", session_id="ou_1")
    store.touch_contact("web", "page", external_id="v1", name="")
    index = contacts.conversation_index()
    assert index["sessions"]["ou_1"]["name"] == "Alice"
    assert index["visitors"]["v1"]["channel_type"] == "web"
    # Someone a channel answers as a guest is filed under their guest id.
    assert index["visitors"][contacts._guest_id("feishu_1", "ou_1")]["name"] == "Alice"


def test_an_agent_filter_names_the_rows_it_selects(monkeypatch):
    """The console always sends agent_id (its fetch wrapper fills in the
    selected Agent otherwise), so an empty one has to mean every Agent."""
    from agent import registry
    from channel.web.api import records

    monkeypatch.setattr(registry, "get_agent_registry", lambda: SimpleNamespace(default_agent_id="default"))
    assert records._agent_scope("") is None
    assert records._agent_scope("default") == ""
    assert records._agent_scope("sales") == "sales"


# ---------------------------------------------------------------- dashboard


def test_stats_compare_the_period_with_the_one_before(tmp_path, monkeypatch, guest_data):
    from channel.web.api import records

    store = ConversationStore(Path(tmp_path) / "index.db")
    monkeypatch.setattr(records, "_main_store", lambda agent_id=None: store)
    monkeypatch.setattr(records, "_instances", lambda: {})
    now = time.time()
    store.append_messages("session_a", [_user("a")], channel_type="web")
    store.create_run("r1", session_id="session_a", started_at=now - 60)
    store.finish_run("r1", extras={"usage": {"total_tokens": 100}, "tool_calls": 4, "tool_errors": 1})
    store.create_run("r2", session_id="session_a", started_at=now - 120)
    store.finish_run("r2", status="failed")
    store.create_run("r3", session_id="session_a", started_at=now - 8 * 86400)
    from agent.guest import store as guest_store
    guest_store.append_message("page", "g1", {"role": "user", "content": "q"}, visitor_id="v")
    guest_store.append_message("page", "g1", {"role": "assistant", "content": "a", "tokens": 50}, visitor_id="v")

    data = records.stats("7d", now=now)
    assert data["current"]["turns"] == 3
    assert data["current"]["sessions"] == 2
    assert data["current"]["tokens"] == 150
    assert data["current"]["tool_calls"] == 4 and data["current"]["tool_errors"] == 1
    assert data["current"]["failed"] == 1
    assert data["previous"]["turns"] == 1
    assert len(data["trend"]) == 7 and sum(b["turns"] for b in data["trend"]) == 3
    assert {s["source"]: s["turns"] for s in data["sources"]} == {"console": 2, "guest": 1}
    assert len(records.stats("today", now=now)["trend"]) == 24
