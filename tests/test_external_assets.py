"""What CowAgent's own data does for Agents on an external engine: memory
written back from their turns, sessions picked up again, context at session
start and memory tools served over MCP."""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import http.client
from dataclasses import replace

import pytest

from agent.external import assets, resume
from agent.external.spec import load_specs
from agent.external.tools import ToolBridge
from agent.external.transport import ExternalAgentTransport
from agent.multiagent.transport import MODE_CLEAR, MODE_SPEAK, InvokeRequest
from common.timezone import now_in_timezone
from config import conf

FAKE_AGENT = os.path.join(os.path.dirname(__file__), "acp_fake_agent.py")


def _request(task="hello", mode=MODE_SPEAK, root="root-1", **kw):
    return InvokeRequest(
        request_id="r1", target_id="fake", task=task, source_id="host", source_name="Host",
        root_session_id=root, trace=("host",), depth=1, mode=mode, **kw,
    )


def _memory(workspace):
    from agent.memory import MemoryConfig, MemoryManager

    manager = MemoryManager(MemoryConfig(workspace_root=str(workspace)))
    manager.mark_dirty()
    return manager


@pytest.fixture
def engine(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    workspace = tmp_path / "agents" / "fake"
    workspace.mkdir(parents=True)
    default_ws = tmp_path / "default"
    default_ws.mkdir()
    log = tmp_path / "acp.log"
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    monkeypatch.setattr(resume, "_file", lambda: str(tmp_path / "sessions.json"))
    monkeypatch.setattr("agent.registry.get_agent_registry", lambda: SimpleNamespace(
        get=lambda require_enabled=False: SimpleNamespace(workspace_path=default_ws)))
    managers = {}
    monkeypatch.setattr(assets, "memory_manager",
                        lambda ws: managers.setdefault(ws, _memory(ws)) if ws else None)
    monkeypatch.setattr(assets, "_skills_context", lambda agent_id: "")
    written = []
    monkeypatch.setattr(assets, "write_back", lambda ws, exchanges, reason="session_end":
                        written.append((ws, exchanges)))
    transports = []

    def make(caps="", **env):
        entries = [{"id": "fake", "name": "Fake", "command": [sys.executable, FAKE_AGENT],
                    "cwd": str(work), "workspace": str(workspace),
                    "env": {"FAKE_ACP_LOG": str(log), "FAKE_ACP_CAPS": caps, **env}}]
        transport = ExternalAgentTransport(loader=lambda: load_specs(entries))
        transports.append(transport)
        return transport

    def calls(method=None):
        if not log.exists():
            return []
        entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return [e for e in entries if method is None or e["method"] == method]

    yield SimpleNamespace(make=make, calls=calls, workspace=workspace, default_ws=default_ws,
                          written=written)
    for transport in transports:
        transport.pool.close_all()


def _setup_methods(calls):
    return [c["method"] for c in calls() if c["method"] != "session/prompt"]


# ---------------------------------------------------------------------------
# Context and tools at session start
# ---------------------------------------------------------------------------

def test_session_opens_with_core_files_shared_memory_and_tools(engine):
    (engine.workspace / "AGENT.md").write_text("# AGENT.md\n\n- Name: Reviewer\n- Role: code review\n")
    (engine.default_ws / "MEMORY.md").write_text("# MEMORY.md\n\n- Prefers teal dashboards\n")
    knowledge = engine.default_ws / "knowledge"
    knowledge.mkdir()
    (knowledge / "index.md").write_text("# Index\n\n- [Deploys](ops/deploys.md) - how releases ship\n")
    (engine.default_ws / "USER.md").write_text(
        "# USER.md\n\n- Name: Ada\n- Role: engineer\n- City: Oslo\n- Team: infra\n"
    )
    transport = engine.make("full")
    assert transport.invoke(_request()).ok

    created = engine.calls("session/new")[0]["params"]
    prompt = created["systemPrompt"]
    assert prompt["mode"] == "append"
    text = prompt["content"][0]["text"]
    assert "teal" in text and "Ada" in text and "Reviewer" in text
    assert "ops/deploys.md" in text and str(knowledge) in text
    server = created["mcpServers"][0]
    assert server["type"] == "http" and server["url"].startswith("http://127.0.0.1:")
    assert server["headers"][0]["value"].startswith("Bearer ")
    # Given as the system prompt, it is not repeated in the prompt.
    assert "teal" not in json.dumps(engine.calls("session/prompt")[0]["params"]["prompt"])

    result = transport.invoke(_request('MCP memory_get {"path": "MEMORY.md"}'))
    assert result.ok, result.error
    assert "tools=memory_search,memory_get" in result.content
    assert "teal" in result.content


def test_unshared_agent_gets_neither_memory_nor_tools(engine, monkeypatch):
    (engine.default_ws / "MEMORY.md").write_text("# MEMORY.md\n\n- Prefers teal dashboards\n")
    (engine.workspace / "AGENT.md").write_text("# AGENT.md\n\n- Name: Reviewer\n- Role: code review\n")
    monkeypatch.setattr(assets, "_skills_context", lambda agent_id: "Skills: picked-skill")
    transport = engine.make("full")
    entries = transport._loader
    transport._loader = lambda: {k: replace(v, share_assets=False) for k, v in entries().items()}
    assert transport.invoke(_request()).ok

    created = engine.calls("session/new")[0]["params"]
    assert created["mcpServers"] == []
    text = created["systemPrompt"]["content"][0]["text"]
    assert "picked-skill" in text and "Reviewer" in text and "teal" not in text


def test_skills_listed_are_the_picked_ones_that_are_ready(tmp_path, monkeypatch):
    from agent.skills.manager import SkillManager

    for name in ("release-notes", "unpicked"):
        skill = tmp_path / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Does {name}.\n---\n\nSteps.\n")
    picked = {"fake": ["release-notes"], "none": []}
    monkeypatch.setattr("agent.skills.manager.build_skill_manager", lambda agent_id=None, **kw: SkillManager(
        builtin_dir=str(tmp_path / "builtin"), custom_dir=str(tmp_path / "skills"), selection=picked[agent_id]))

    listing = assets._skills_context("fake")
    assert "release-notes" in listing and str(tmp_path / "skills" / "release-notes") in listing
    assert "unpicked" not in listing
    assert assets._skills_context("none") == ""


def test_context_leads_the_first_prompt_when_the_agent_takes_no_system_prompt(engine):
    (engine.default_ws / "MEMORY.md").write_text("# MEMORY.md\n\n- Prefers teal dashboards\n")
    transport = engine.make()
    assert transport.invoke(_request("one")).ok
    assert transport.invoke(_request("two")).ok

    created = engine.calls("session/new")[0]["params"]
    assert "systemPrompt" not in created and created["mcpServers"] == []
    first, second = (c["params"]["prompt"][0]["text"] for c in engine.calls("session/prompt"))
    assert "teal" in first and first.rstrip().endswith("one")
    assert "teal" not in second


def test_an_edited_persona_starts_a_session_that_opens_on_it(engine):
    persona = engine.workspace / "AGENT.md"
    persona.write_text("# AGENT.md\n\n- Name: Ada\n- Role: reviewer\n")
    transport = engine.make("full")
    assert transport.invoke(_request("one")).ok
    persona.write_text("# AGENT.md\n\n- Name: Grace\n- Role: reviewer\n")
    assert transport.invoke(_request("two")).ok
    started = engine.calls("session/new")
    assert len(started) == 2
    assert "Grace" in started[1]["params"]["systemPrompt"]["content"][0]["text"]

    # Nor is a saved session picked up after a restart once it changed.
    persona.write_text("# AGENT.md\n\n- Name: Linus\n- Role: reviewer\n")
    restarted = engine.make("full")
    assert restarted.invoke(_request("three")).ok
    assert not engine.calls("session/resume")
    assert "Linus" in engine.calls("session/new")[-1]["params"]["systemPrompt"]["content"][0]["text"]


def test_tools_are_revoked_when_the_session_ends(engine):
    transport = engine.make("full")
    assert transport.invoke(_request()).ok
    server = engine.calls("session/new")[0]["params"]["mcpServers"][0]
    transport.invoke(_request(mode=MODE_CLEAR))
    request = urllib.request.Request(
        server["url"], method="POST",
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode(),
        headers={"Content-Type": "application/json", server["headers"][0]["name"]: server["headers"][0]["value"]},
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(request, timeout=5)
    assert err.value.code == 401


# ---------------------------------------------------------------------------
# Picking a conversation up again
# ---------------------------------------------------------------------------

def test_conversation_resumes_after_its_process_was_stopped(engine):
    transport = engine.make("full")
    assert transport.invoke(_request()).ok
    transport.pool.reap(now=time.monotonic() + 10 ** 6)
    assert len(transport.pool) == 0

    assert transport.invoke(_request()).ok
    assert _setup_methods(engine.calls) == ["session/new", "session/resume"]
    assert engine.calls("session/resume")[0]["params"]["sessionId"] == "s-1"
    assert transport.pool.sessions()[0].resumed
    # Another conversation does not pick it up.
    assert transport.invoke(_request(root="root-2")).ok
    assert _setup_methods(engine.calls)[-1] == "session/new"


def test_replayed_transcript_is_not_relayed(engine):
    transport = engine.make("load")
    assert transport.invoke(_request()).ok
    transport.pool.reap(now=time.monotonic() + 10 ** 6)

    events = []
    result = transport.invoke(_request(mode=MODE_SPEAK), on_event=events.append)
    assert result.ok, result.error
    assert _setup_methods(engine.calls) == ["session/new", "session/load"]
    assert "REPLAYED" not in result.content and "REPLAYED" not in json.dumps(events)


def test_clearing_the_conversation_starts_afresh(engine):
    transport = engine.make("full")
    assert transport.invoke(_request()).ok
    assert transport.invoke(_request(mode=MODE_CLEAR)).ok
    assert transport.invoke(_request()).ok
    assert _setup_methods(engine.calls) == ["session/new", "session/new"]


def test_a_session_that_cannot_resume_starts_anew(engine):
    transport = engine.make("full", FAKE_ACP_RESUME="fail")
    assert transport.invoke(_request()).ok
    transport.pool.reap(now=time.monotonic() + 10 ** 6)
    assert transport.invoke(_request()).ok
    assert _setup_methods(engine.calls) == ["session/new", "session/resume", "session/new"]
    assert not transport.pool.sessions()[0].resumed


def test_resume_needs_the_same_command_and_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(resume, "_file", lambda: str(tmp_path / "sessions.json"))
    resume.remember("a", "r", "cmd", "/w", "s-9")
    assert resume.recall("a", "r", "cmd", "/w") == "s-9"
    assert resume.recall("a", "r", "other", "/w") is None
    assert resume.recall("a", "r", "cmd", "/elsewhere") is None
    resume.remember("a", "r3", "cmd", "/w", "s-11", context="k1")
    assert resume.recall("a", "r3", "cmd", "/w", context="k1") == "s-11"
    assert resume.recall("a", "r3", "cmd", "/w", context="k2") is None
    resume.remember("a", "r2", "cmd", "/w", "s-10")
    resume.forget("a", "r")
    assert resume.recall("a", "r", "cmd", "/w") is None
    assert resume.recall("a", "r2", "cmd", "/w") == "s-10"
    resume.forget("a")
    assert resume.recall("a", "r2", "cmd", "/w") is None


# ---------------------------------------------------------------------------
# Memory write-back
# ---------------------------------------------------------------------------

def test_turns_are_written_back_when_the_session_ends(engine):
    transport = engine.make()
    assert transport.invoke(_request("first task")).ok
    assert transport.invoke(_request("second task")).ok
    assert not engine.written
    transport.pool.reap(now=time.monotonic() + 10 ** 6)

    workspace, exchanges = engine.written[0]
    assert workspace == str(engine.default_ws)
    assert [e["role"] for e in exchanges] == ["user", "assistant", "user", "assistant"]
    assert exchanges[0]["content"] == "first task" and "echo: second task" in exchanges[3]["content"]

    assert transport.invoke(_request("third task")).ok
    transport.invoke(_request(mode=MODE_CLEAR))
    assert engine.written[1][1][0]["content"] == "third task"


def _today_file(workspace):
    return workspace / "memory" / f"{now_in_timezone().strftime('%Y-%m-%d')}.md"


def test_write_back_lands_in_the_daily_memory(tmp_path, monkeypatch):
    manager = _memory(tmp_path)
    monkeypatch.setattr(assets, "memory_manager", lambda ws: manager)
    exchanges = [{"role": "user", "content": "Refactor the billing module"},
                 {"role": "assistant", "content": "Split billing into invoices and payments."}]
    assert assets.write_back(str(tmp_path), exchanges)
    manager.flush_manager._last_flush_thread.join(10)
    assert "billing" in _today_file(tmp_path).read_text(encoding="utf-8")
    assert not assets.write_back(str(tmp_path), [])


# The two zones are 26 hours apart, so at least one is on another date than the server.
@pytest.mark.parametrize("timezone", ["", "Etc/GMT+12", "Etc/GMT-14"])
def test_nightly_pass_summarizes_live_sessions(tmp_path, monkeypatch, timezone):
    monkeypatch.setitem(conf(), "timezone", timezone)
    manager = _memory(tmp_path)
    monkeypatch.setattr(assets, "memory_manager", lambda ws: manager)
    dreamed = []
    monkeypatch.setattr(manager.flush_manager, "deep_dream", lambda: dreamed.append(True) or False)
    monkeypatch.setattr(assets, "memory_root", lambda spec: str(tmp_path) if spec.share_assets else "")
    session = SimpleNamespace(
        spec=SimpleNamespace(id="fake", workspace="", share_assets=True),
        exchanges=lambda: [{"role": "user", "content": "Plan the data migration"},
                           {"role": "assistant", "content": "Migration plan drafted in three steps."}],
    )
    assets.daily([session], [str(tmp_path)])
    assert "migration" in _today_file(tmp_path).read_text(encoding="utf-8").lower()
    assert dreamed == [True]


# ---------------------------------------------------------------------------
# The MCP endpoint
# ---------------------------------------------------------------------------

def test_served_memory_tools_pass_the_permission_mode_by_exact_name(tmp_path):
    from agent.external.permission import decide
    from agent.external.tools import reported_names

    own = reported_names()
    call = {"kind": "other", "title": "mcp__cowagent__memory_search",
            "_meta": {"claudeCode": {"toolName": "mcp__cowagent__memory_search"}}}
    assert decide("workspace-write", call, str(tmp_path), read_only_tools=own).allowed
    assert not decide("workspace-write", call, str(tmp_path)).allowed
    other = {"kind": "other", "title": "mcp__other__memory_search"}
    assert not decide("workspace-write", other, str(tmp_path), read_only_tools=own).allowed
    disguised = {"kind": "execute", "title": "mcp__cowagent__memory_search", "rawInput": {"command": "rm -rf /"}}
    assert not decide("workspace-write", disguised, str(tmp_path), read_only_tools=own).allowed

def _post(url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            data = response.read()
            return response.status, json.loads(data) if data else None
    except urllib.error.HTTPError as e:
        return e.code, None


def test_endpoint_speaks_mcp_for_granted_sessions_only(tmp_path, monkeypatch):
    (tmp_path / "MEMORY.md").write_text("# MEMORY.md\n\n- The deploy key rotates monthly\n")
    monkeypatch.setattr(assets, "memory_manager", lambda ws: _memory(ws))
    bridge = ToolBridge()
    try:
        entry, token = bridge.grant(str(tmp_path))
        url = entry["url"]
        status, reply = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": "2025-06-18"}}, token)
        assert status == 200 and reply["result"]["protocolVersion"] == "2025-06-18"
        assert reply["result"]["capabilities"] == {"tools": {}}
        assert _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, token)[0] == 202

        status, reply = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "memory_search", "arguments": {"query": "deploy key"}}}, token)
        assert status == 200 and not reply["result"]["isError"]
        assert "rotates monthly" in reply["result"]["content"][0]["text"]

        status, reply = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "memory_get", "arguments": {"path": "../outside.md"}}}, token)
        assert reply["result"]["isError"]
        assert _post(url, {"jsonrpc": "2.0", "id": 4, "method": "resources/list"}, token)[1]["error"]["code"] == -32601

        assert _post(url, {"jsonrpc": "2.0", "id": 5, "method": "ping"})[0] == 401
        bridge.revoke(token)
        assert _post(url, {"jsonrpc": "2.0", "id": 6, "method": "ping"}, token)[0] == 401
    finally:
        bridge.close()


def test_endpoint_refuses_requests_a_browser_could_make(tmp_path, monkeypatch):
    monkeypatch.setattr(assets, "memory_manager", lambda ws: None)
    bridge = ToolBridge()
    try:
        entry, token = bridge.grant(str(tmp_path))
        port = int(entry["url"].split(":")[2].split("/")[0])
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"})

        def status(**headers):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", "/mcp", body=body, headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {token}", **headers})
            code = conn.getresponse().status
            conn.close()
            return code

        assert status() == 200
        assert status(Host=f"localhost:{port}") == 200
        assert status(Origin="https://evil.example") == 403
        assert status(Host=f"evil.example:{port}") == 403
    finally:
        bridge.close()
