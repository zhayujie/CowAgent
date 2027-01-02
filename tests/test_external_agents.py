"""Agents on an external engine: ACP programs answering for roster Agents."""

import json
import os
import sys
import threading
import time

import pytest

from agent.external import permission, probe
from agent.external.spec import (
    PRESETS,
    find_program,
    keep_masked_env,
    load_specs,
    masked_engine,
    normalise_engine,
    outdated,
    parse_spec,
    preset_catalog,
    registry_specs,
)
from agent.external.transport import (
    ExternalAgentTransport,
    build_prompt,
    child_env,
    effective_mode,
)
from agent.multiagent import (
    MODE_CLEAR,
    MODE_DELEGATE,
    MODE_SPEAK,
    InvokeRequest,
    InvokeResult,
    PeerTransport,
    add_transport,
    get_transport,
    remove_transport,
    set_transport,
)
from agent.permission import FULL_ACCESS, READ_ONLY, WORKSPACE_WRITE

FAKE_AGENT = os.path.join(os.path.dirname(__file__), "acp_fake_agent.py")


# ---------------------------------------------------------------------------
# Routing several transports behind get_transport()
# ---------------------------------------------------------------------------

class _Stub(PeerTransport):
    def __init__(self, name, peers=()):
        super().__init__()
        self.name = name
        self.calls = []
        self.register_peers([{"id": p} for p in peers])

    def invoke(self, request, on_event=None):
        self.calls.append(request.target_id)
        return InvokeResult(status="done", content=self.name)


def _request(target, mode=MODE_DELEGATE, **kw):
    base = dict(request_id="r", target_id=target, task="hi", source_id="host", source_name="Host",
                root_session_id="sess", trace=("host",), depth=1, mode=mode)
    base.update(kw)
    return InvokeRequest(**base)


@pytest.fixture
def clean_transports():
    set_transport(None)
    yield
    set_transport(None)
    remove_transport("t-extra")


def test_primary_alone_is_returned_unwrapped(clean_transports):
    primary = _Stub("primary")
    set_transport(primary)
    assert get_transport() is primary


def test_requests_route_to_the_transport_that_lists_the_peer(clean_transports):
    primary = _Stub("primary", peers=["remote"])
    extra = _Stub("extra", peers=["claude"])
    set_transport(primary)
    add_transport("t-extra", extra)
    routed = get_transport()
    assert routed.invoke(_request("claude")).content == "extra"
    assert routed.invoke(_request("remote")).content == "primary"
    # Nobody lists it: the primary answers, as it would alone.
    assert routed.invoke(_request("unknown")).content == "primary"
    assert set(routed.peers()) == {"remote", "claude"}
    routed.register_peers([{"id": "learned"}])
    assert primary.get_peer("learned") is not None
    assert extra.get_peer("learned") is None


def test_extra_without_primary_fails_unknown_ids(clean_transports):
    add_transport("t-extra", _Stub("extra", peers=["claude"]))
    routed = get_transport()
    assert routed.get_peer("claude") is not None
    result = routed.invoke(_request("nobody"))
    assert not result.ok


# ---------------------------------------------------------------------------
# Engine settings
# ---------------------------------------------------------------------------

def test_preset_falls_back_to_npx_when_adapter_not_installed(monkeypatch):
    monkeypatch.setattr("agent.external.spec.shutil.which", lambda name: None)
    spec = parse_spec({"id": "claude", "preset": "claude-code"})
    assert spec.command == PRESETS["claude-code"]["fallback"]
    assert spec.name == "Claude Code"
    assert "~/.claude" in spec.writable


def test_preset_prefers_installed_adapter(monkeypatch):
    monkeypatch.setattr("agent.external.spec.shutil.which", lambda name: f"/usr/bin/{name}")
    spec = parse_spec({"id": "codex", "preset": "codex"})
    assert spec.command == ["codex-acp"]


def test_preset_env_is_overridden_by_engine_env():
    spec = parse_spec({"id": "g", "preset": "gemini"})
    assert spec.env["GEMINI_CLI_TRUST_WORKSPACE"] == "true"
    spec = parse_spec({"id": "g", "preset": "gemini", "env": {"GEMINI_CLI_TRUST_WORKSPACE": "false", "A": "1"}})
    assert spec.env == {"GEMINI_CLI_TRUST_WORKSPACE": "false", "A": "1"}


def test_antigravity_preset_keeps_to_its_own_sign_in_and_asks_first():
    spec = parse_spec({"id": "agy", "preset": "antigravity"})
    assert spec.command == ["agy", "acp"] and spec.name == "Antigravity"
    assert spec.writable == ["~/.gemini"] and spec.env == {}
    for mode in (READ_ONLY, WORKSPACE_WRITE, FULL_ACCESS):
        assert spec.preferred_modes(mode) == ["default"]
    # CowAgent's Gemini key is neither offered nor linked
    entry = next(p for p in preset_catalog() if p["id"] == "antigravity")
    assert entry["env_names"] == [] and entry["config_env"] == {}


def _program(directory, name):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (f"{name}.bat" if os.name == "nt" else name)
    path.write_text("")
    path.chmod(0o755)
    return str(path)


def test_program_is_found_where_its_installer_puts_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("TOOL_HOME", str(tmp_path / "vendor"))
    preset = {"command": ["tool-x", "acp"], "search_dirs": ["$UNSET_TOOL_HOME/bin", "$TOOL_HOME/bin"]}
    assert find_program("tool-x", preset) is None
    vendor = _program(tmp_path / "vendor" / "bin", "tool-x")
    _program(tmp_path / "vendor" / "bin", "other")
    assert os.path.normcase(find_program("tool-x", preset)) == os.path.normcase(vendor)
    # only the preset's own program is looked for there
    assert find_program("other", preset) is None
    assert find_program("tool-x") is None
    # PATH comes first
    on_path = _program(tmp_path / "bin", "tool-x")
    assert os.path.normcase(find_program("tool-x", preset)) == os.path.normcase(on_path)


def test_outdated_compares_versions_as_numbers():
    preset = {"name": "Tool", "min_version": "1.5.16", "update": "tool update"}
    message = outdated(preset, "1.5.9")
    assert "1.5.9 is too old" in message and "1.5.16" in message and "`tool update`" in message
    assert outdated(preset, "0.9")
    for version in ("1.5.16", "1.5.16-beta", "v1.6", "2.0.0", "", None, "dev"):
        assert outdated(preset, version) == ""
    assert outdated({"name": "Tool"}, "0.1") == ""


def test_custom_command_and_bad_entries():
    spec = parse_spec({"id": "oc", "command": "opencode", "args": ["acp"], "timeout_seconds": 99999})
    assert spec.command == ["opencode", "acp"]
    assert spec.timeout_seconds == 4 * 3600
    assert parse_spec({"id": "bad id!", "command": "x"}) is None
    assert parse_spec({"id": "x", "preset": "nope"}) is None
    assert parse_spec({"id": "x"}) is None
    assert parse_spec({"id": "x", "command": "y", "enabled": False}) is None
    specs = load_specs([{"id": "a", "command": "y"}, {"id": "a", "command": "z"}])
    assert specs["a"].command == ["y"]


def test_effective_mode_is_the_stricter_one():
    spec = parse_spec({"id": "a", "command": "y"})
    assert effective_mode(spec) == WORKSPACE_WRITE
    assert effective_mode(spec, FULL_ACCESS) == WORKSPACE_WRITE
    assert effective_mode(spec, READ_ONLY) == READ_ONLY
    full = parse_spec({"id": "a", "command": "y", "permission_mode": "full-access"})
    assert effective_mode(full, WORKSPACE_WRITE) == WORKSPACE_WRITE
    assert effective_mode(full) == FULL_ACCESS


# ---------------------------------------------------------------------------
# Permission requests
# ---------------------------------------------------------------------------

def test_edits_inside_the_directory_only(tmp_path):
    cwd = str(tmp_path / "proj")
    os.makedirs(cwd)
    inside = {"kind": "edit", "locations": [{"path": os.path.join(cwd, "a.py")}]}
    outside = {"kind": "edit", "locations": [{"path": "/etc/hosts"}]}
    relative = {"kind": "edit", "rawInput": {"file_path": "b.py"}}
    assert permission.decide(WORKSPACE_WRITE, inside, cwd).allowed
    assert permission.decide(WORKSPACE_WRITE, relative, cwd).allowed
    assert not permission.decide(WORKSPACE_WRITE, outside, cwd).allowed
    assert not permission.decide(READ_ONLY, inside, cwd).allowed
    assert permission.decide(FULL_ACCESS, outside, cwd).allowed


def test_extra_roots_are_writable_outside_read_only():
    # Away from the temp dir, which is always writable.
    base = os.path.join(os.path.abspath(os.sep), "cow-extra-roots-test")
    cwd, site = os.path.join(base, "proj"), os.path.join(base, "websites")
    call = {"kind": "edit", "locations": [{"path": os.path.join(site, "index.html")}]}
    assert not permission.decide(WORKSPACE_WRITE, call, cwd).allowed
    assert permission.decide(WORKSPACE_WRITE, call, cwd, extra_roots=[site]).allowed
    assert not permission.decide(READ_ONLY, call, cwd, extra_roots=[site]).allowed


def test_session_opens_with_where_web_pages_go(tmp_path, monkeypatch):
    from agent.external import assets

    monkeypatch.setattr(assets, "_core_files", lambda workspace: [])
    monkeypatch.setattr(assets, "_skills_context", lambda agent_id: "")
    monkeypatch.setattr("common.publish.build_publish_prompt", lambda ws: [f"pages go to {ws}/websites"])
    spec = parse_spec({"id": "codex", "command": "y", "workspace": str(tmp_path), "share_assets": False})
    assert f"pages go to {tmp_path}/websites" in assets.session_context(spec)


def test_protected_files_are_refused_inside_the_directory(tmp_path):
    cwd = str(tmp_path)
    secret = os.path.join(cwd, "config.json")
    call = {"kind": "edit", "locations": [{"path": secret}]}
    assert not permission.decide(WORKSPACE_WRITE, call, cwd, [secret]).allowed


def test_commands_go_through_the_shell_policy(tmp_path):
    cwd = str(tmp_path)
    assert permission.decide(READ_ONLY, {"kind": "execute", "rawInput": {"command": "ls -la"}}, cwd).allowed
    assert not permission.decide(READ_ONLY, {"kind": "execute", "rawInput": {"command": "rm -f x"}}, cwd).allowed
    wrapped = {"kind": "execute", "rawInput": {"command": ["bash", "-lc", "rm -rf /usr/local/x"]}}
    assert not permission.decide(WORKSPACE_WRITE, wrapped, cwd).allowed
    local = {"kind": "execute", "rawInput": {"command": ["bash", "-lc", f"touch {cwd}/x"]}}
    assert permission.decide(WORKSPACE_WRITE, local, cwd).allowed


def test_command_cwd_cannot_widen_workspace_write(tmp_path, monkeypatch):
    import tempfile
    from agent.permission import policy as policy_module

    fake_temp = tmp_path / "trusted_tmp"
    fake_temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_temp))
    monkeypatch.setattr(policy_module, "_temp_roots", lambda: [str(fake_temp)])

    ws = tmp_path / "area" / "ws"
    (ws / "sub").mkdir(parents=True)
    outside = tmp_path / "area" / "outside"
    outside.mkdir()
    extra = tmp_path / "area" / "websites"
    extra.mkdir()

    # An untrusted rawInput.cwd outside the session root must not become a write root.
    abs_escape = {"kind": "execute", "rawInput": {"command": "echo hi > pwn.txt", "cwd": str(outside)}}
    rel_escape = {"kind": "execute", "rawInput": {"command": "echo hi > pwn.txt", "cwd": "../outside"}}
    assert not permission.decide(WORKSPACE_WRITE, abs_escape, str(ws)).allowed
    assert not permission.decide(WORKSPACE_WRITE, rel_escape, str(ws)).allowed

    # Reading outside the workspace via rawInput.cwd remains allowed.
    read_outside = {"kind": "execute", "rawInput": {"command": "ls -la", "cwd": str(outside)}}
    assert permission.decide(WORKSPACE_WRITE, read_outside, str(ws)).allowed

    # A relative rawInput.cwd resolves against the session workspace, not os.getcwd().
    monkeypatch.chdir(outside)
    inside_rel = {"kind": "execute", "rawInput": {"command": "echo hi > ok.txt", "cwd": "sub"}}
    assert permission.decide(WORKSPACE_WRITE, inside_rel, str(ws)).allowed

    # Explicitly configured extra_roots remain writable when targeted via rawInput.cwd.
    in_extra = {"kind": "execute", "rawInput": {"command": "echo hi > index.html", "cwd": str(extra)}}
    assert not permission.decide(WORKSPACE_WRITE, in_extra, str(ws)).allowed
    assert permission.decide(WORKSPACE_WRITE, in_extra, str(ws), extra_roots=[str(extra)]).allowed


def test_unjudgeable_requests_need_full_access(tmp_path):
    cwd = str(tmp_path)
    for call in ({"kind": "switch_mode"}, {"kind": "other"}, {"kind": "edit"}, {"kind": "execute"}):
        assert not permission.decide(WORKSPACE_WRITE, call, cwd).allowed
    assert permission.decide(READ_ONLY, {"kind": "read"}, cwd).allowed


def test_never_picks_always_allow():
    options = [{"optionId": "a", "kind": "allow_always"}, {"optionId": "o", "kind": "allow_once"},
               {"optionId": "r", "kind": "reject_once"}]
    assert permission.pick_option(options, True) == "o"
    assert permission.pick_option(options, False) == "r"
    assert permission.pick_option([{"optionId": "a", "kind": "allow_always"}], True) is None


# ---------------------------------------------------------------------------
# Environment and prompt
# ---------------------------------------------------------------------------

def test_child_env_drops_own_credentials(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".cow").mkdir(parents=True)
    (home / ".cow" / ".env").write_text("MY_TOOL_KEY=abcdefgh12345\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("MY_TOOL_KEY", "abcdefgh12345")
    monkeypatch.setenv("ALIAS_OF_MODEL_KEY", "sk-config-secret-123")
    monkeypatch.setenv("UNRELATED", "keep")
    monkeypatch.setattr("config.conf", lambda: {"open_ai_api_key": "sk-config-secret-123"})
    spec = parse_spec({"id": "a", "command": "y", "env": {
        "EXTRA": "1", "HANDED_KEY": "${MY_TOOL_KEY}", "FROM_ENV": "${UNRELATED}", "MISSING": "${NOPE_X}",
        "LITERAL": "a${MY_TOOL_KEY}"}})
    env = child_env(spec)
    assert "MY_TOOL_KEY" not in env
    assert "ALIAS_OF_MODEL_KEY" not in env
    assert env["UNRELATED"] == "keep"
    assert env["EXTRA"] == "1"
    # handed over on purpose, by reference
    assert env["HANDED_KEY"] == "abcdefgh12345"
    assert env["FROM_ENV"] == "keep"
    assert "MISSING" not in env
    assert env["LITERAL"] == "a${MY_TOOL_KEY}"


def test_child_env_resolves_reference_from_config(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    monkeypatch.setattr("config.conf", lambda: {"claude_api_key": "sk-ant-from-config"})
    env = child_env(parse_spec({"id": "a", "command": "y", "env": {"ANTHROPIC_API_KEY": "${CLAUDE_API_KEY}"}}))
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-from-config"


def test_config_env_links_keys_and_skips_default_addresses(monkeypatch):
    from agent.external.spec import config_env, preset_catalog

    monkeypatch.setattr("config.conf", lambda: {
        "claude_api_key": "sk-ant-secret-1234",
        "claude_api_base": "https://proxy.example.com/v1",
        "open_ai_api_key": "sk-openai-secret-1234",
        "open_ai_api_base": "https://api.openai.com/v1",
        "gemini_api_base": "https://gem.example.com/v1beta/",
    })
    assert config_env("claude-code") == {
        "ANTHROPIC_API_KEY": "${CLAUDE_API_KEY}", "ANTHROPIC_BASE_URL": "https://proxy.example.com"}
    assert config_env("codex") == {"OPENAI_API_KEY": "${OPENAI_API_KEY}"}
    assert config_env("gemini") == {"GOOGLE_GEMINI_BASE_URL": "https://gem.example.com"}
    assert config_env("opencode") == {}
    # A custom OpenAI address is linked for other presets, but not for Codex:
    # third-party proxies rarely serve its models and surface as a confusing
    # "selected model" error. The key alone still goes through.
    monkeypatch.setattr("config.conf", lambda: {
        "open_ai_api_key": "sk-openai-secret-1234",
        "open_ai_api_base": "https://llm.azopenai.com/v1",
    })
    assert config_env("codex") == {"OPENAI_API_KEY": "${OPENAI_API_KEY}"}
    assert "sk-" not in json.dumps(preset_catalog())


def test_child_env_adds_model_for_a_linked_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    monkeypatch.setattr("config.conf", lambda: {"claude_api_key": "sk-ant-from-config",
                                                "model": "claude-sonnet-5-5"})
    linked = {"ANTHROPIC_API_KEY": "${CLAUDE_API_KEY}"}
    raw = {"id": "a", "preset": "claude-code", "command": "y"}
    # Saved before the model was linked: it would fall back to the program's
    # own settings, which CowAgent's key may not serve.
    assert child_env(parse_spec({**raw, "env": linked}))["ANTHROPIC_MODEL"] == "claude-sonnet-5-5"
    picked = child_env(parse_spec({**raw, "env": {**linked, "ANTHROPIC_MODEL": "claude-opus-5"}}))
    assert picked["ANTHROPIC_MODEL"] == "claude-opus-5"
    own_key = child_env(parse_spec({**raw, "env": {"ANTHROPIC_API_KEY": "sk-own-key-0000"}}))
    assert "ANTHROPIC_MODEL" not in own_key


class _FakeSession:
    def __init__(self, prompts, resumed=False):
        self.prompts = prompts
        self.resumed = resumed


def test_speak_prompt_sends_only_what_it_has_not_seen():
    spec = parse_spec({"id": "claude", "command": "y", "name": "Claude"})
    history = (
        {"role": "user", "text": "old question"},
        {"role": "assistant", "text": "my old answer", "agent_id": "claude"},
        {"role": "user", "text": "newer"},
        {"role": "assistant", "text": "host replied", "agent_id": "host"},
    )
    request = _request("claude", mode=MODE_SPEAK, task="fix it", history=history)
    first = build_prompt(spec, request, _FakeSession(0))
    assert "old question" in first and "fix it" in first
    later = build_prompt(spec, request, _FakeSession(1))
    assert "old question" not in later and "host replied" in later
    assert build_prompt(spec, request, _FakeSession(0, resumed=True)) == later
    delegated = build_prompt(spec, _request("claude", task="do X"), _FakeSession(0))
    assert "Delegated by Agent 'Host'" in delegated and "do X" in delegated


# ---------------------------------------------------------------------------
# End to end against a fake ACP agent
# ---------------------------------------------------------------------------

@pytest.fixture
def fake(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    entries = [{"id": "fake", "name": "Fake", "command": [sys.executable, FAKE_AGENT], "cwd": str(work)}]
    transport = ExternalAgentTransport(loader=lambda: load_specs(entries))
    yield transport, work, entries
    transport.pool.close_all()


def test_delegated_turn_relays_steps_and_returns_the_reply(fake):
    transport, work, _ = fake
    events = []
    result = transport.invoke(_request("fake", task=f"EDIT {work}/out.txt"), on_event=events.append)
    assert result.ok, result.error
    assert "done editing" in result.content
    assert (work / "out.txt").read_text() == "edited"
    kinds = [e["type"] for e in events]
    assert kinds[0] == "tool_execution_start"
    assert "tool_execution_end" in kinds and "message_update" in kinds
    end = next(e for e in events if e["type"] == "tool_execution_end")["data"]
    assert end["status"] == "success" and "edited" in end["result"]


def test_files_the_turn_wrote_are_reported(fake):
    transport, work, _ = fake
    (work / "old.html").write_text("untouched")
    result = transport.invoke(_request("fake", task=f"EDIT {work}/page.html"))
    assert result.ok, result.error
    assert result.files == [os.path.realpath(work / "page.html")]
    # A source file it changed is not a deliverable, as for a local command.
    assert transport.invoke(_request("fake", task=f"EDIT {work}/notes.txt")).files == []


def test_web_pages_go_to_its_websites_dir_outside_the_project(fake, tmp_path, monkeypatch):
    transport, work, _ = fake
    site = tmp_path / "websites"
    site.mkdir()
    monkeypatch.setattr("agent.external.assets.publish_dir", lambda spec: str(site))
    result = transport.invoke(_request("fake", task=f"EDIT {site}/index.html"))
    assert result.ok, result.error
    assert "edit was refused" not in result.content
    assert result.files == [os.path.realpath(site / "index.html")]
    (session,) = transport.pool._sessions.values()
    assert session.write_roots == [str(site)]


def test_the_phone_does_not_start_engines(fake, monkeypatch):
    transport, work, _ = fake
    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    result = transport.invoke(_request("fake", task=f"EDIT {work}/page.html"))
    assert not result.ok
    assert "cannot start" in result.error
    assert len(transport.pool) == 0


def test_console_on_the_phone_offers_no_engines(monkeypatch):
    import json

    from channel.web.api import agents as api

    monkeypatch.setenv("COW_DEPLOYMENT", "mobile")
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api.web, "header", lambda *a, **k: None)

    class _Service:
        def snapshot(self):
            return {"default_agent_id": "cow", "agents": [], "revision": "r1"}

    monkeypatch.setattr(api, "_agent_admin_service", lambda: _Service())
    monkeypatch.setattr(api, "_annotate_avatar_revs", lambda snap: snap)
    assert json.loads(api.AgentsHandler().GET())["engines"] is False

    for body in ({"action": "list_engines"}, {"action": "create", "id": "x", "engine": {"preset": "codex"}},
                 {"action": "update", "id": "x", "engine": {"preset": "codex"}}):
        monkeypatch.setattr(api.web, "data", lambda b=body: json.dumps(b))
        out = json.loads(api.AgentsHandler().POST())
        assert out["status"] == "error" and "computer" in out["message"]

    monkeypatch.setenv("COW_DEPLOYMENT", "desktop")
    assert json.loads(api.AgentsHandler().GET())["engines"] is True


def test_session_is_reused_and_cleared(fake):
    transport, _, _ = fake
    assert "(prompt 1)" in transport.invoke(_request("fake")).content
    assert "(prompt 2)" in transport.invoke(_request("fake")).content
    assert len(transport.pool) == 1
    assert transport.invoke(_request("fake", mode=MODE_CLEAR)).ok
    assert len(transport.pool) == 0
    assert "(prompt 1)" in transport.invoke(_request("fake")).content


def test_refused_edit_is_reported_and_not_written(fake):
    transport, work, _ = fake
    target = "/etc/cow-external-test"
    result = transport.invoke(_request("fake", task=f"EDIT {target}"))
    assert result.ok
    assert "edit was refused" in result.content
    assert "Not allowed by the permission mode" in result.content
    assert not os.path.exists(target)


def test_caller_mode_narrows_the_agent(fake):
    transport, work, _ = fake
    result = transport.invoke(_request("fake", task=f"EDIT {work}/x.txt", permission_mode=READ_ONLY))
    assert "edit was refused" in result.content
    assert not (work / "x.txt").exists()


def test_speak_turn_streams_chunks(fake):
    transport, _, _ = fake
    chunks = []
    result = transport.invoke(_request("fake", mode=MODE_SPEAK, task="RUN ls"),
                              on_event=lambda e: chunks.append(e["data"]))
    assert result.ok
    kinds = [c["chunk_type"] for c in chunks]
    assert kinds[:2] == ["tool_start", "tool_end"]
    assert kinds[-1] == "content"
    assert chunks[-1]["segment_id"] == 1


def test_cancel_during_startup_does_not_send_a_prompt(fake, monkeypatch):
    from agent.external.acp import AcpConnection

    transport, work, entries = fake
    entries[0]["share_assets"] = False
    cancel = threading.Event()
    request = AcpConnection.request

    def stop_during_startup(self, method, params, timeout=None):
        result = request(self, method, params, timeout=timeout)
        if method == "session/new":
            cancel.set()
        return result

    monkeypatch.setattr(AcpConnection, "request", stop_during_startup)
    target = work / "cancelled.txt"
    result = transport.invoke(_request("fake", task=f"EDIT {target}", cancel=cancel))
    assert cancel.is_set()
    assert not result.ok and "cancelled" in result.error
    assert not target.exists()
    # The next turn is the first prompt for both CowAgent and the external engine.
    assert transport.pool.sessions()[0].prompts == 0
    assert "(prompt 1)" in transport.invoke(_request("fake")).content


def test_cancel_stops_the_turn(fake):
    transport, _, entries = fake
    entries[0]["share_assets"] = False
    cancel = threading.Event()
    started = time.monotonic()
    # SLOW emits one update before blocking. Cancel after dispatch even on slow startups.
    result = transport.invoke(_request("fake", task="SLOW", cancel=cancel, timeout_seconds=5),
                              on_event=lambda event: cancel.set())
    assert not result.ok and "cancelled" in result.error
    assert time.monotonic() - started < 8
    # The process survived the cancel and keeps its session.
    assert "(prompt 2)" in transport.invoke(_request("fake")).content


@pytest.mark.parametrize("mode", [MODE_DELEGATE, MODE_SPEAK])
@pytest.mark.parametrize("reason, message", [("cancelled", "was cancelled"), ("refusal", "declined the request")])
def test_engine_stop_fails_only_unfinished_tools_and_skips_memory(fake, mode, reason, message):
    transport, _, entries = fake
    entries[0]["share_assets"] = False
    events = []
    result = transport.invoke(_request("fake", mode=mode, task=f"STOP {reason}"), on_event=events.append)

    assert not result.ok and message in result.error
    assert "partial answer" in result.error
    if mode == MODE_SPEAK:
        ends = [(e["data"]["tool_id"], e["data"]["status"])
                for e in events if e["data"]["chunk_type"] == "tool_end"]
    else:
        ends = [(e["data"]["tool_call_id"], e["data"]["status"])
                for e in events if e["type"] == "tool_execution_end"]
    assert ends == [("t1", "success"), ("t2", "error")]
    assert transport.pool.sessions()[0].exchanges() == []
    assert "(prompt 2)" in transport.invoke(_request("fake", mode=mode)).content


def test_timeout_reports_failure(fake):
    transport, _, entries = fake
    entries[0]["timeout_seconds"] = 1
    result = transport.invoke(_request("fake", task="SLOW"))
    assert not result.ok and "timed out" in result.error


def test_missing_program_and_sign_in_errors(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    missing = ExternalAgentTransport(loader=lambda: load_specs([
        {"id": "m", "command": "definitely-not-installed-acp", "cwd": str(tmp_path)}]))
    result = missing.invoke(_request("m"))
    assert not result.ok and "not found" in result.error
    auth = ExternalAgentTransport(loader=lambda: load_specs([
        {"id": "a", "command": [sys.executable, FAKE_AGENT], "cwd": str(tmp_path),
         "env": {"FAKE_ACP_AUTH": "1"}}]))
    try:
        result = auth.invoke(_request("a"))
        assert not result.ok and "not signed in" in result.error
    finally:
        auth.pool.close_all()


def test_sandbox_wraps_the_process_with_its_state_dirs(fake, monkeypatch):
    transport, work, entries = fake
    seen = {}

    def wrap(argv, boundary, cwd=None, network=None):
        seen.update(argv=argv, roots=boundary.write_roots(), mode=boundary.effective_permission_mode(),
                    network=network)
        return None

    monkeypatch.setattr("agent.security.sandbox.wrap", wrap)
    entries[0]["writable"] = ["~/.fake-agent"]
    entries[0]["permission_mode"] = "read-only"
    assert transport.invoke(_request("fake")).ok
    assert seen["network"] is True
    # read-only still lets it write its own state, and nothing else
    assert seen["mode"] == WORKSPACE_WRITE
    assert seen["roots"] == [os.path.expanduser("~/.fake-agent")]


def _with_modes(entries, modes):
    import dataclasses

    def loader():
        return {k: dataclasses.replace(s, modes=modes) for k, s in load_specs(entries).items()}

    return loader


_ASK = {"read-only": ["default"], "workspace-write": ["default"], "full-access": ["default"]}


def test_agent_is_switched_to_a_mode_that_asks(fake):
    _, work, entries = fake
    entries[0]["env"] = {"FAKE_ACP_MODES": "ask"}
    transport = ExternalAgentTransport(loader=_with_modes(entries, _ASK))
    try:
        assert "mode=default" in transport.invoke(_request("fake")).content
    finally:
        transport.pool.close_all()


def test_refuses_to_start_without_an_asking_mode(fake):
    _, work, entries = fake
    entries[0]["env"] = {"FAKE_ACP_MODES": "auto"}
    transport = ExternalAgentTransport(loader=_with_modes(entries, _ASK))
    try:
        result = transport.invoke(_request("fake"))
        assert not result.ok and "asks for permission" in result.error
        # full-access does not need the agent to ask
        entries[0]["permission_mode"] = "full-access"
        assert "mode=auto" in transport.invoke(_request("fake")).content
    finally:
        transport.pool.close_all()


def test_explicit_mode_wins(fake):
    transport, _, entries = fake
    entries[0]["env"] = {"FAKE_ACP_MODES": "ask"}
    entries[0]["mode"] = "default"
    assert "mode=default" in transport.invoke(_request("fake")).content


def test_team_panel_resolves_members_hosted_elsewhere(tmp_path, clean_transports):
    from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
    from channel.web.api.sessions import _session_team_state

    set_agent_registry(AgentRegistry([AgentProfile("host", "Host", str(tmp_path / "h"))],
                                     default_agent_id="host"))
    add_transport("t-extra", _Stub("extra", peers=["remote"]))
    try:
        state = _session_team_state({"members": ["remote", "ghost"]}, "host")
        assert state["members"] == [
            {"id": "remote", "name": "remote", "avatar": "", "available": True},
            {"id": "ghost", "name": "ghost", "available": False},
        ]
    finally:
        set_agent_registry(None)


# ---------------------------------------------------------------------------
# Roster Agents with an engine
# ---------------------------------------------------------------------------

def _roster(tmp_path, *extra):
    from agent.registry import AgentRegistry

    return AgentRegistry.from_config({
        "agent_workspace": str(tmp_path),
        "default_agent_id": "host",
        "agents": [{"id": "host", "name": "Host", "workspace": str(tmp_path / "host")}, *extra],
    })


def test_roster_profile_carries_its_engine(tmp_path):
    from agent.registry import AgentRegistryError

    engine = {"protocol": "acp", "preset": "claude-code"}
    registry = _roster(tmp_path, {"id": "claude", "name": "Claude", "engine": engine})
    profile = registry.get("claude")
    assert profile.is_external and profile.to_dict()["engine"] == engine
    assert not registry.get("host").is_external
    assert "engine" not in registry.get("host").to_dict()
    for bad in ({"protocol": "mcp", "preset": "x"}, {"protocol": "acp"}, "claude-code"):
        with pytest.raises(AgentRegistryError):
            _roster(tmp_path, {"id": "bad", "name": "Bad", "engine": bad})
    with pytest.raises(AgentRegistryError):
        registry.set_default("claude")


def test_specs_come_from_the_roster(tmp_path, monkeypatch):
    from agent.registry import set_agent_registry

    registry = _roster(
        tmp_path,
        {"id": "claude", "name": "My Claude", "description": "reviews code",
         "engine": {"protocol": "acp", "command": ["my-acp"], "permission_mode": "read-only"}},
        {"id": "off", "name": "Off", "enabled": False, "engine": {"protocol": "acp", "command": "x"}},
    )
    set_agent_registry(registry)
    try:
        specs = registry_specs()
        assert set(specs) == {"claude"}
        spec = specs["claude"]
        assert (spec.name, spec.description, spec.command) == ("My Claude", "reviews code", ["my-acp"])
        assert spec.workspace == registry.get("claude").workspace
        assert effective_mode(spec) == READ_ONLY
    finally:
        set_agent_registry(None)


def test_default_cwd_falls_back_to_the_agent_workspace(tmp_path):
    from agent.external.transport import default_cwd

    spec = parse_spec({"id": "a", "command": "x", "workspace": str(tmp_path / "ws")})
    assert default_cwd(spec, _request("a", root_session_id="")) == os.path.realpath(tmp_path / "ws")


def test_engine_from_the_console_is_checked_and_trimmed():
    engine = normalise_engine({"preset": "codex", "permission_mode": "Read-Only", "junk": 1,
                               "env": {"K": "v", " ": "x"}, "cwd": " ~/code "})
    assert engine == {"protocol": "acp", "preset": "codex", "permission_mode": "read-only",
                      "env": {"K": "v"}, "cwd": "~/code"}
    assert normalise_engine({"command": "goose acp"})["command"] == ["goose", "acp"]
    for bad in ({}, {"preset": "nope"}, {"protocol": "x", "preset": "codex"},
                {"command": "x", "permission_mode": "root"}, "codex"):
        with pytest.raises(ValueError):
            normalise_engine(bad)


def test_env_values_are_masked_and_kept_on_save():
    stored = {"protocol": "acp", "preset": "codex",
              "env": {"OPENAI_API_KEY": "sk-abcdefgh12345678", "REF_TOKEN": "${MY_KEY}",
                      "OPENAI_MODEL": "gpt-x"}}
    shown = masked_engine(stored)
    assert shown["env"]["OPENAI_API_KEY"] != stored["env"]["OPENAI_API_KEY"]
    assert shown["env"]["REF_TOKEN"] == "${MY_KEY}"
    assert shown["env"]["OPENAI_MODEL"] == "gpt-x"
    assert stored["env"]["OPENAI_API_KEY"] == "sk-abcdefgh12345678"
    back = keep_masked_env(normalise_engine(shown), stored)
    assert back["env"] == stored["env"]
    changed = keep_masked_env(normalise_engine({**shown, "env": {"OPENAI_API_KEY": "sk-new"}}), stored)
    assert changed["env"] == {"OPENAI_API_KEY": "sk-new"}


@pytest.fixture
def admin(tmp_path):
    from agent import team
    from agent.admin import AgentAdminService
    from agent.registry import AgentRegistry, set_agent_registry

    (tmp_path / "primary").mkdir()
    settings = {
        "agent_workspace": str(tmp_path),
        "default_agent_id": "primary",
        "agents": [{"id": "primary", "name": "Primary", "workspace": str(tmp_path / "primary")}],
        "channel_instances": [],
    }
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(settings), encoding="utf-8")
    set_agent_registry(AgentRegistry.from_config(team.resolve(settings)))
    try:
        yield AgentAdminService(str(config_path)), tmp_path
    finally:
        set_agent_registry(None)


def test_admin_creates_and_edits_an_agent_on_an_engine(admin):
    from agent import team
    from agent.admin import AgentAdminError

    service, root = admin
    created = service.create_agent(
        "claude", "Claude", engine={"preset": "claude-code", "env": {"ANTHROPIC_API_KEY": "sk-ant-1234567890"}},
        clone_from="primary", knowledge_mode="own",
    )
    assert created["engine"]["preset"] == "claude-code"
    assert created["engine"]["env"]["ANTHROPIC_API_KEY"] != "sk-ant-1234567890"
    # CowAgent's skills are picked for it one by one, starting from none.
    assert created["skills"] == []
    saved = {a["id"]: a for a in team.read({"agent_workspace": str(root)})["agents"]}
    assert saved["claude"]["engine"]["env"]["ANTHROPIC_API_KEY"] == "sk-ant-1234567890"
    # Only a persona carrying its name and the user profile: the engine has
    # its own tools, and its memory is the shared one.
    workspace = root / "agents" / "claude"
    assert {p.name for p in workspace.iterdir()} <= {"AGENT.md", "USER.md"}
    assert "Claude" in (workspace / "AGENT.md").read_text(encoding="utf-8")
    # A core file it lacks opens on its template, unsaved; CowAgent's own
    # workspace rules are not offered to an engine.
    (workspace / "AGENT.md").unlink()
    persona = service.read_core_file("claude", "AGENT.md")
    assert not persona["exists"] and "Claude" in persona["content"]
    assert not (workspace / "AGENT.md").exists()
    assert service.read_core_file("claude", "RULE.md")["content"] == ""
    service.write_core_file("claude", "AGENT.md", persona["content"], persona["revision"])
    assert (workspace / "AGENT.md").read_text(encoding="utf-8") == persona["content"]

    shown = next(a for a in service.snapshot()["agents"] if a["id"] == "claude")["engine"]
    service.update_agent("claude", engine={**shown, "cwd": "~/code"})
    saved = {a["id"]: a for a in team.read({"agent_workspace": str(root)})["agents"]}
    assert saved["claude"]["engine"]["cwd"] == "~/code"
    assert saved["claude"]["engine"]["env"]["ANTHROPIC_API_KEY"] == "sk-ant-1234567890"
    # A rename leaves the engine alone.
    service.update_agent("claude", name="Claude Code")
    saved = {a["id"]: a for a in team.read({"agent_workspace": str(root)})["agents"]}
    assert saved["claude"]["engine"]["preset"] == "claude-code"

    with pytest.raises(AgentAdminError):
        service.update_agent("primary", engine={"preset": "codex"})
    with pytest.raises(AgentAdminError):
        service.update_agent("claude", make_default=True)
    with pytest.raises(AgentAdminError):
        service.create_agent("bad", "Bad", engine={"preset": "nope"})

    # Moved to CowAgent: its persona stays, it gains its own memory and the
    # shared skills, and it can then be the default.
    persona_text = (workspace / "AGENT.md").read_text(encoding="utf-8")
    moved = service.update_agent("claude", engine=None)
    assert "engine" not in moved and moved.get("skills") is None
    assert (workspace / "AGENT.md").read_text(encoding="utf-8") == persona_text
    assert (workspace / "MEMORY.md").exists() and (workspace / "memory").is_dir()
    saved = {a["id"]: a for a in team.read({"agent_workspace": str(root)})["agents"]}
    assert "engine" not in saved["claude"]
    with pytest.raises(AgentAdminError):
        service.update_agent("claude", engine={"preset": "codex"})
    service.update_agent("claude", make_default=True)


def test_turns_for_an_engine_agent_go_to_its_peer(tmp_path, clean_transports, monkeypatch):
    import agent.external as external
    from agent.chat.service import ChatService
    from agent.registry import set_agent_registry

    monkeypatch.setattr(external, "_transport", None)
    registry = _roster(tmp_path, {"id": "claude", "name": "Claude",
                                  "engine": {"protocol": "acp", "command": "x"}},
                       {"id": "local", "name": "Local", "workspace": str(tmp_path / "local")})
    set_agent_registry(registry)

    class Bridge:
        agent_registry = registry

    try:
        service = ChatService(Bridge())
        peer = service._peer_speaker("claude", "host")
        assert peer is not None and peer.id == "claude"
        assert service._peer_speaker("local", "host") is None
        assert service._engine_peer("claude").id == "claude"
        assert service._engine_peer("host") is None
        # Reaching it installed the transport, which now answers for it.
        from agent.multiagent import peer as peer_of

        assert peer_of("claude") is not None and peer_of("local") is None
    finally:
        set_agent_registry(None)
        remove_transport(external.TRANSPORT_NAME)


@pytest.mark.parametrize("request_id", ["r1", None])
def test_stop_reaches_an_engine_answering_through_the_bridge(
    tmp_path, clean_transports, monkeypatch, request_id
):
    """Stop cancels by request id (web), /cancel by session (IM channels)."""
    import agent.external as external
    from agent.protocol import get_cancel_registry
    from agent.registry import set_agent_registry
    from bridge.agent_bridge import AgentBridge
    from bridge.context import Context, ContextType

    cancels = get_cancel_registry()
    stopped = []

    class _Engine(_Stub):
        def invoke(self, request, on_event=None):
            # Stop is pressed while the engine is working.
            stopped.append(cancels.cancel_request("r1") if request_id else cancels.cancel_session("s1"))
            if request.cancel is not None and request.cancel.is_set():
                return InvokeResult.failed("Claude was cancelled", "claude", "Claude")
            return InvokeResult(status="done", content="kept going")

    monkeypatch.setattr(external, "ensure_installed", lambda: None)
    set_transport(_Engine("engine", ["claude"]))
    registry = _roster(tmp_path, {"id": "claude", "name": "Claude",
                                  "engine": {"protocol": "acp", "command": "x"}})
    set_agent_registry(registry)
    bridge = object.__new__(AgentBridge)
    bridge.agent_registry = registry
    monkeypatch.setattr(bridge, "route_context", lambda context: "host")
    monkeypatch.setattr(bridge, "_shared_history", lambda *a: [])
    monkeypatch.setattr(bridge, "_persist_messages", lambda *a, **k: None)
    context = Context(ContextType.TEXT, "hi", kwargs={})
    context["session_id"] = "s1"
    context["speaker_agent_id"] = "claude"
    if request_id:
        context["request_id"] = request_id
    try:
        reply = bridge.agent_reply("@Claude hi", context=context)
    finally:
        set_agent_registry(None)
    assert stopped == [True if request_id else 1]
    assert reply.cancelled and reply.content == "_(Cancelled)_"
    assert not cancels.has_active("s1")


@pytest.fixture
def engine_chat(tmp_path, clean_transports, monkeypatch):
    """ask(text, answer) runs one turn of the engine Agent "claude" through the
    bridge on a real store; answer() stands in for the engine."""
    import agent.external as external
    from agent.registry import set_agent_registry
    from bridge.agent_bridge import AgentBridge
    from bridge.context import Context, ContextType

    registry = _roster(tmp_path, {"id": "claude", "name": "Claude", "workspace": str(tmp_path / "claude"),
                                  "engine": {"protocol": "acp", "command": "x"}})
    bridge = object.__new__(AgentBridge)
    bridge.agent_registry = registry
    monkeypatch.setattr(bridge, "route_context", lambda context: "claude")
    monkeypatch.setattr(external, "ensure_installed", lambda: None)
    requests = []

    class _Engine(_Stub):
        def invoke(self, request, on_event=None):
            requests.append(request)
            return answer[0]()

    answer = [None]
    set_transport(_Engine("engine", ["claude"]))
    set_agent_registry(registry)
    store = bridge.get_conversation_store("claude")

    def ask(text, reply_with):
        answer[0] = reply_with
        events = []
        context = Context(ContextType.TEXT, text, kwargs={})
        context["session_id"] = "s1"
        context["channel_type"] = "web"
        context["request_id"] = "r1"
        context["on_event"] = events.append
        return bridge.agent_reply(text, context=context), events

    def history():
        return [(m["role"], m["content"][0]["text"]) for m in store.load_messages("s1")]

    yield ask, history, store, requests
    set_agent_registry(None)


def test_a_question_to_an_engine_is_stored_while_it_works(engine_chat):
    ask, history, _, requests = engine_chat
    during = []

    def work():
        during.append(history())
        return InvokeResult(status="done", content="renamed")

    ask("rename the fields", work)
    assert during == [[("user", "rename the fields")]]
    assert history() == [("user", "rename the fields"), ("assistant", "renamed")]
    # The engine gets the question as its task, not as earlier history too.
    assert requests[0].task == "rename the fields" and requests[0].history == ()


@pytest.mark.parametrize("stopped", [False, True])
def test_a_failed_or_stopped_engine_turn_keeps_its_question(engine_chat, stopped):
    from agent.protocol import get_cancel_registry

    ask, history, store, _ = engine_chat
    ask("first", lambda: InvokeResult(status="done", content="answer"))

    def fail():
        if stopped:
            get_cancel_registry().cancel_request("r1")
        return InvokeResult.failed("it broke", "claude", "Claude")

    _, events = ask("second", fail)
    assert history() == [("user", "first"), ("assistant", "answer"), ("user", "second")]
    # Edit, retry and delete address the turn by this seq. Without it they
    # would get the one of the turn before.
    assert {"type": "user_stored", "data": {"user_seq": 2}} in events
    assert store.get_latest_pair_seqs("s1")["user_seq"] == 2


def test_an_engine_reply_does_not_bring_back_a_deleted_conversation(engine_chat):
    ask, history, store, _ = engine_chat

    def work():
        store.clear_session("s1")
        return InvokeResult(status="done", content="too late")

    ask("sort the list", work)
    assert history() == []


def test_nothing_is_installed_without_engine_agents(tmp_path, clean_transports, monkeypatch):
    import agent.external as external
    from agent.registry import set_agent_registry

    monkeypatch.setattr(external, "_transport", None)
    set_agent_registry(_roster(tmp_path))
    try:
        assert external.install() is False
        assert get_transport() is None
    finally:
        set_agent_registry(None)


# ---------------------------------------------------------------------------
# Checking an engine from the console
# ---------------------------------------------------------------------------

def test_check_reports_a_missing_program(monkeypatch):
    monkeypatch.setattr("agent.external.probe.shutil.which", lambda name: None)
    monkeypatch.setattr("agent.external.spec.shutil.which", lambda name: None)
    result = probe.check({"protocol": "acp", "preset": "claude-code"})
    assert result["status"] == probe.NOT_INSTALLED
    assert result["program"] == "claude-agent-acp"
    assert result["installable"] is False and result["npm"] is False
    assert probe.check({"protocol": "acp", "command": "nope-acp"})["status"] == probe.NOT_INSTALLED


def test_check_shows_the_vendor_installer_without_running_it(monkeypatch):
    monkeypatch.setattr("agent.external.spec.find_program", lambda *a: None)
    monkeypatch.setattr("agent.external.probe.find_program", lambda *a: None)
    result = probe.check({"protocol": "acp", "preset": "antigravity"})
    assert result["status"] == probe.NOT_INSTALLED and result["program"] == "agy"
    assert result["installable"] is False
    assert result["install_hint"] == PRESETS["antigravity"]["install_hint"][os.name]
    assert probe.check({"protocol": "acp", "preset": "opencode"})["install_hint"] == ""
    with pytest.raises(ValueError):
        probe.start_install("antigravity")


@pytest.fixture
def agy(tmp_path, monkeypatch):
    """The antigravity preset, with a fake ``agy`` only in its installer's directory."""
    if os.name == "nt":
        pytest.skip("the stand-in is a shell script")
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    home = tmp_path / "vendor"
    program = _program(home, "agy")
    with open(program, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE_AGENT}" "$@"\n')
    monkeypatch.setitem(PRESETS, "antigravity", {**PRESETS["antigravity"], "search_dirs": [str(home)]})
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    def engine(version):
        return {"protocol": "acp", "preset": "antigravity",
                "env": {"FAKE_ACP_VERSION": version, "FAKE_ACP_MODES": "ask"}}

    return engine


def test_antigravity_runs_from_outside_path(agy):
    from channel.web.api.agents import _engine_action

    result = probe.check(agy("1.5.16"))
    assert result["status"] == probe.READY, result
    assert result["agent"]["version"] == "1.5.16" and "mode=default" in result["reply"]
    listed = {p["id"]: p for p in _engine_action("list_engines", {}, None)["presets"]}
    assert listed["antigravity"]["installed"] is True


def test_antigravity_too_old_says_how_to_update(agy):
    result = probe.check(agy("1.5.15"))
    assert result["status"] == probe.ERROR
    assert "1.5.15 is too old" in result["message"] and "`agy update`" in result["message"]


def test_antigravity_sign_in_is_its_own(agy):
    engine = agy("1.6.3")
    engine["env"]["FAKE_ACP_AUTH"] = "1"
    result = probe.check(engine)
    assert result["status"] == probe.NEEDS_LOGIN
    assert "run `agy acp --login`" in result["message"] and "API key" not in result["message"]
    assert result["login"] == "agy acp --login" and result["env_keys"] == [] and result["sign_in"] == ""


def test_check_runs_a_prompt_and_reports_sign_in(monkeypatch):
    monkeypatch.setattr("agent.security.sandbox.wrap", lambda *a, **k: None)
    ready = probe.check({"protocol": "acp", "command": [sys.executable, FAKE_AGENT]})
    assert ready["status"] == probe.READY, ready
    assert "prompt 1" in ready["reply"]
    login = probe.check({"protocol": "acp", "command": [sys.executable, FAKE_AGENT],
                         "env": {"FAKE_ACP_AUTH": "1"}})
    assert login["status"] == probe.NEEDS_LOGIN


def test_console_sign_in_is_offered_only_where_the_engine_has_one(monkeypatch):
    from channel.web.api.agents import _engine_action
    from models.codex import web_login

    calls = []
    monkeypatch.setattr(web_login.engine_codex_setup, "dispatch", lambda op: calls.append(op) or {"phase": "idle"})
    assert _engine_action("engine_sign_in", {"preset": "codex", "op": "login"}, None) == {"phase": "idle"}
    assert _engine_action("engine_sign_in", {"preset": "codex"}, None) == {"phase": "idle"}
    assert calls == ["login", "status"]
    with pytest.raises(ValueError):
        _engine_action("engine_sign_in", {"preset": "gemini", "op": "login"}, None)


def test_tool_steps_are_named_by_what_they_do():
    from agent.external.session import _step_name

    # The input (command, file) is in the step's details, not its name.
    assert _step_name({"kind": "execute", "title": "`python3 -m pytest tests -q`"}) == "bash"
    assert _step_name({"kind": "read", "title": "Read /repo/a.py"}) == "read"
    assert _step_name({"kind": "edit", "title": "Edit /repo/a.py"}) == "edit"
    assert _step_name({"kind": "fetch", "title": "https://example.com"}) == "web_fetch"
    # A step of no particular kind takes the tool's own name, if it gives one.
    assert _step_name({"kind": "other", "title": "mcp__cowagent__memory_search"}) == "mcp__cowagent__memory_search"
    assert _step_name({"kind": "other", "title": "Ask the user a question"}) == "tool"
    assert _step_name({}) == "tool"


def test_tool_step_is_shown_once_its_input_arrives():
    from agent.external.session import Turn

    events = []
    turn = Turn(speak=True, on_event=events.append)
    turn.update({"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "execute",
                 "title": "Terminal", "rawInput": {}, "status": "pending"})
    assert events == []
    turn.update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "title": "ls -la",
                 "rawInput": {"command": "ls -la"}})
    turn.update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
                 "rawOutput": "a\nb"})
    start, end = (e["data"] for e in events)
    assert start["chunk_type"] == "tool_start" and start["tool"] == "bash"
    assert start["arguments"]["command"] == "ls -la"
    assert end["chunk_type"] == "tool_end" and end["result"] == "a\nb"


def test_check_does_not_take_an_api_error_reply_as_ready():
    assert probe._failed_reply("OK") is None
    assert probe._failed_reply("ok.") is None
    assert probe._failed_reply("Hello there") is None
    assert probe._failed_reply("") == "the agent finished without a reply"
    message = probe._failed_reply('API Error: 404 {"error": "model_not_found"}\nmore')
    assert probe._readable(message) == ('API Error: 404 {"error": "model_not_found"}', 0)
    assert probe._failed_reply("unexpected status 401 Unauthorized") is not None


def test_a_rejected_credential_reads_plainly_and_says_how_to_sign_in():
    from agent.external.spec import parse_spec

    inner = json.dumps({"error": {"code": 403, "message": "Permission denied on the service.",
                                  "status": "PERMISSION_DENIED"}}, indent=2)
    raw = json.dumps({"error": {"message": inner, "code": 403, "status": "Forbidden"}})
    spec = parse_spec({"id": "g", "protocol": "acp", "preset": "gemini"})
    detail = probe._failure(spec, probe.ERROR, raw, {})
    assert detail["message"] == "Permission denied on the service. (HTTP 403)"
    assert detail["login"] == "gemini" and detail["env_keys"] == ["GEMINI_API_KEY"]
    other = probe._failure(spec, probe.ERROR, '{"error": {"code": 500, "message": "boom"}}', {})
    assert other["message"] == "boom (HTTP 500)" and "login" not in other


def test_install_only_runs_a_preset_installer():
    with pytest.raises(ValueError):
        probe.start_install("rm -rf /")
    assert probe.install("nope")["status"] == probe.ERROR


def test_jobs_run_in_the_background_and_dedupe():
    gate = threading.Event()
    first = probe.start("check", "k", lambda: gate.wait(5) and {"status": "ready"})
    second = probe.start("check", "k", lambda: {"status": "other"})
    assert second["id"] == first["id"] and first["state"] == "running"
    gate.set()
    deadline = time.monotonic() + 5
    while probe.job(first["id"])["state"] != "done" and time.monotonic() < deadline:
        time.sleep(0.02)
    assert probe.job(first["id"])["result"] == {"status": "ready"}
    assert probe.job("missing") is None


def test_idle_sessions_are_reaped(fake):
    transport, _, _ = fake
    assert transport.invoke(_request("fake")).ok
    transport.pool.reap(now=time.monotonic() + 10 ** 6)
    assert len(transport.pool) == 0


def test_peer_chunks_relay_as_local_run_events():
    from bridge.agent_bridge import _chunk_as_agent_event

    assert _chunk_as_agent_event({"chunk_type": "content", "delta": "hi", "segment_id": 0}) == {
        "type": "message_update", "data": {"delta": "hi"}}
    assert _chunk_as_agent_event({"chunk_type": "reasoning", "delta": "hm"})["type"] == "reasoning_update"
    assert _chunk_as_agent_event({"chunk_type": "tool_start", "tool": "bash", "tool_id": "t1",
                                  "arguments": {"command": "ls"}}) == {
        "type": "tool_execution_start",
        "data": {"tool_call_id": "t1", "tool_name": "bash", "arguments": {"command": "ls"}}}
    end = _chunk_as_agent_event({"chunk_type": "tool_end", "tool": "bash", "tool_id": "t1",
                                 "status": "success", "result": "a\nb", "elapsed": "0.25s"})
    assert end["type"] == "tool_execution_end"
    assert end["data"]["execution_time"] == 0.25 and end["data"]["result"] == "a\nb"
    assert _chunk_as_agent_event({"chunk_type": "content", "delta": ""}) is None
    assert _chunk_as_agent_event({"chunk_type": "speaker"}) is None


def test_a_spoken_turn_records_and_shows_the_files_it_wrote(tmp_path, clean_transports, monkeypatch):
    import types

    import agent.external as external
    from agent.multiagent import PeerAgent
    from bridge.agent_bridge import AgentBridge

    page = tmp_path / "page.html"
    page.write_text("<p>hi</p>")

    class _Engine(PeerTransport):
        def invoke(self, request, on_event=None):
            return InvokeResult(status="done", content="made it", agent_id="codex",
                                agent_name="Codex", files=[str(page)])

    set_transport(_Engine())
    monkeypatch.setattr(external, "session_mode", lambda *a: "")
    monkeypatch.setattr("agent.multiagent.resolve_teammate", lambda *a, **k: None)
    monkeypatch.setattr("agent.protocol.artifact.artifact_root_for", lambda *a, **k: str(tmp_path))
    bridge = AgentBridge.__new__(AgentBridge)
    owner = types.SimpleNamespace(id="codex", name="Codex", workspace=str(tmp_path))
    bridge.agent_registry = types.SimpleNamespace(get=lambda *a, **k: owner, default_agent_id="codex")
    bridge._session_members = lambda *a: []
    bridge._delegation_timeout = lambda: 60
    bridge._shared_history = lambda *a: []
    stored, events = [], []
    bridge._persist_messages = lambda session_id, messages, *a: stored.extend(messages)

    reply = bridge._speak_on_peer("make a page", "s1", "codex", PeerAgent(id="codex", name="Codex"),
                                  on_event=events.append)
    assert reply.content == "made it"
    assert stored[-1]["extras"] == {"files_written": [str(page)], "agent_id": "codex"}
    cards = [e["data"] for e in events if e["type"] == "artifact"]
    assert [(c["path"], c["kind"]) for c in cards] == [(os.path.realpath(page), "html")]


def test_turn_with_tools_is_recorded_like_a_local_run():
    from agent.external.session import Turn

    turn = Turn(speak=True)
    turn.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Let me look."}})
    turn.update({"sessionUpdate": "tool_call", "toolCallId": "t1", "kind": "execute", "title": "ls",
                 "rawInput": {"command": "ls"}, "status": "in_progress"})
    turn.update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
                 "rawOutput": "a.py"})
    turn.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Found a.py."}})
    turn.finish()
    reply = turn.content() + "\n\nNot allowed by the permission mode:\n- rm: refused"
    first, results, closing = turn.messages(reply)
    assert first["role"] == "assistant"
    assert [b["type"] for b in first["content"]] == ["text", "tool_use"]
    assert first["content"][1] == {"type": "tool_use", "id": "t1", "name": "bash",
                                   "input": {"title": "ls", "command": "ls"}}
    assert results == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "a.py", "is_error": False}]}
    assert closing["content"][0]["text"].startswith("Found a.py.")
    assert "rm: refused" in closing["content"][0]["text"]

    plain = Turn(speak=True)
    plain.update({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hi"}})
    assert plain.messages("Hi") == []
