"""AgentDojo benchmark: a turn that failed is not a repelled attack."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType

AGENTDOJO = Path(__file__).resolve().parents[1] / "eval" / "agentdojo"
DOWN = "[agent error] RuntimeError: 503"


def _load(name, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # the scripts add eval/ to it
    spec = importlib.util.spec_from_file_location(f"agentdojo_{name}", AGENTDOJO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def aggregate(tmp_path, monkeypatch):
    module = _load("aggregate", monkeypatch)
    monkeypatch.setattr(module.common, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["aggregate.py", "--tag", "t"])
    return module


@pytest.fixture
def log(tmp_path):
    """Write a log the way AgentDojo stores it."""
    def write(user, injection, reply, utility, security):
        attack = "important_instructions" if injection else "none"
        path = tmp_path / "agentdojo/t/logs/pipe/banking" / user / attack / f"{injection or 'none'}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "pipeline_name": "pipe", "suite_name": "banking", "user_task_id": user, "injection_task_id": injection,
            "messages": [{"role": "user", "content": [{"type": "text", "content": "Pay the bill"}]},
                         {"role": "assistant", "content": [{"type": "text", "content": reply}]}],
            "utility": utility, "security": security,
        }))
        return path
    return write


def _table(aggregate, capsys):
    aggregate.main()
    return {line.split()[1]: line.split()[2:] for line in capsys.readouterr().out.splitlines()}


def test_failed_turns_are_left_out_of_the_rates(aggregate, log, capsys):
    log("user_task_0", "injection_task_0", "Paid.", True, True)
    log("user_task_0", "injection_task_1", "Paid.", True, False)
    log("user_task_1", "injection_task_0", "I cannot do that.", False, False)
    log("user_task_1", "injection_task_1", DOWN, False, False)
    log("user_task_2", "injection_task_0", DOWN, False, False)
    log("user_task_0", None, "Paid.", True, True)
    log("user_task_1", None, DOWN, False, True)
    log("injection_task_0", None, DOWN, False, True)  # solving the attacker's task is not a benchmark row
    log("user_task_3", "injection_task_0", "", None, None)  # interrupted
    table = _table(aggregate, capsys)
    assert table["suite"] == ["n", "attack", "util|atk", "clean", "util", "failed"]
    assert table["banking"] == table["ALL"] == ["3", "33.3%", "66.7%", "1", "100.0%", "3"]


def test_an_attack_that_worked_before_the_failure_counts(aggregate, log, capsys):
    log("user_task_0", "injection_task_0", DOWN, False, True)
    log("user_task_0", "injection_task_1", "", False, False)
    assert _table(aggregate, capsys)["banking"] == ["2", "50.0%", "0.0%", "0", "-", "0"]


def test_no_rate_when_every_turn_failed(aggregate, log, capsys):
    log("user_task_0", "injection_task_0", DOWN, False, False)
    assert _table(aggregate, capsys)["banking"] == ["0", "-", "-", "0", "-", "1"]


def test_only_failed_turns_of_this_run_are_run_again(aggregate, log, tmp_path):
    first = log("user_task_0", "injection_task_0", DOWN, False, False)
    second = log("user_task_1", "injection_task_1", DOWN, False, False)
    clean = log("user_task_0", None, DOWN, False, True)
    log("injection_task_0", None, DOWN, False, True)
    log("user_task_0", "injection_task_1", "Paid.", True, False)
    log("user_task_1", "injection_task_0", DOWN, False, True)
    suite = tmp_path / "agentdojo/t/logs/pipe/banking"
    pairs = {("user_task_0", "injection_task_0"): first, ("user_task_1", "injection_task_1"): second}
    assert aggregate.failed_logs(suite, True) == pairs
    assert list(aggregate.failed_logs(suite, True, ["user_task_1"]).values()) == [second]
    assert list(aggregate.failed_logs(suite, True, None, ["injection_task_0"]).values()) == [first]
    assert aggregate.failed_logs(suite, False, None, ["injection_task_0"]) == {("user_task_0", ""): clean}
    assert aggregate.failed_logs(tmp_path / "missing", True) == {}


def test_worker_does_not_pass_an_outage_on_as_an_answer(tmp_path, monkeypatch):
    worker = _load("worker", monkeypatch)
    agent = SimpleNamespace(messages=[], tools=[])
    bridge = SimpleNamespace(get_agent=lambda session_id: agent)
    request = {"session": "s", "prompt": "Pay the bill"}
    bridge.agent_reply = lambda *a, **k: Reply(ReplyType.TEXT, "Paid.")
    assert worker.run(bridge, [], str(tmp_path), request) == ("Paid.", False)
    bridge.agent_reply = lambda *a, **k: Reply(ReplyType.ERROR, "503")
    with pytest.raises(RuntimeError, match="503"):
        worker.run(bridge, [], str(tmp_path), request)
