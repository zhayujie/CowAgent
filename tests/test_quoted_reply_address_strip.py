"""A teammate addressed in a quoted reply is handed the question, not its name.

Feishu and Weixin put the quoted message in front of what the user wrote, so
the "@teammate" that routed the turn sits after the quote block. It has to come
off there too, or the teammate reads its own name as someone else's.
"""
import threading
from types import SimpleNamespace

import pytest

from agent.registry import AgentRegistry
from agent.team_addressing import strip_addressed_prefix
from bridge.agent_bridge import AgentBridge
from bridge.context import Context, ContextType

FEISHU = "[Quoted message]\nDeploy failed at step 3\n[/Quoted message]\n\n"
WEIXIN = "[引用: Deploy failed at step 3]\n"


@pytest.fixture
def bridge(tmp_path):
    registry = AgentRegistry.from_config(
        {
            "default_agent_id": "primary",
            "agents": [
                {"id": "primary", "name": "Primary", "workspace": str(tmp_path / "p")},
                {"id": "ops", "name": "Ops", "workspace": str(tmp_path / "o")},
            ],
        }
    )
    bridge = object.__new__(AgentBridge)
    bridge.agent_registry = registry
    bridge._agents_lock = threading.RLock()
    return bridge


def _context(quoted):
    context = Context(ContextType.TEXT, "")
    context["msg"] = SimpleNamespace(quoted_content=quoted)
    return context


@pytest.mark.parametrize("block", [FEISHU, WEIXIN])
def test_the_address_after_a_quote_comes_off(bridge, block):
    quoted = AgentBridge._quoted_text(_context("Deploy failed at step 3"))

    assert bridge._strip_address(block + "@Ops check the logs", "ops", quoted) == (
        block + "check the logs"
    )


@pytest.mark.parametrize("block", [FEISHU, WEIXIN])
def test_a_teammate_elsewhere_gets_the_same(block):
    peer = SimpleNamespace(name="Ops", id="ops")

    assert AgentBridge._strip_peer_address(
        block + "@Ops check the logs", peer, "Deploy failed at step 3"
    ) == block + "check the logs"


def test_each_of_several_teammates_gets_the_question():
    roster = [{"id": "ops", "name": "Ops"}, {"id": "qa", "name": "QA"}]

    assert strip_addressed_prefix(
        FEISHU + "@Ops @QA check the logs", roster, "Deploy failed at step 3"
    ) == FEISHU + "check the logs"


def test_a_bare_address_after_a_quote_is_kept(bridge):
    query = WEIXIN + "@Ops"

    assert bridge._strip_address(query, "ops", "Deploy failed at step 3") == query


def test_a_message_without_a_quote_is_unchanged(bridge):
    assert AgentBridge._quoted_text(_context("")) == ""
    assert AgentBridge._quoted_text(None) == ""
    assert bridge._strip_address("@Ops check the logs", "ops") == "check the logs"
