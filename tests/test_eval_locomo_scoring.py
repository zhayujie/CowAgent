"""LoCoMo benchmark: an outage is not a wrong answer."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bridge.reply import Reply, ReplyType

LOCOMO = Path(__file__).resolve().parents[1] / "eval" / "locomo"


def _load(name, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # the scripts add eval/ to it
    spec = importlib.util.spec_from_file_location(f"locomo_{name}", LOCOMO / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeJudge:
    """Replies by predicted answer. An exception is raised, as the client does."""

    def __init__(self, replies):
        self.replies = replies
        self.calls = 0
        self.chat = SimpleNamespace(completions=self)

    def create(self, messages, **kwargs):
        self.calls += 1
        prompt = messages[1]["content"]
        reply = next(r for answer, r in self.replies.items() if f"Generated answer: {answer}\n" in prompt)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply))])


@pytest.fixture
def score(tmp_path, monkeypatch):
    """Score rows of (idx, answer, ok) with the judge replies given; returns the summary."""
    judge = _load("judge", monkeypatch)
    monkeypatch.setattr(judge.common, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(judge, "time", SimpleNamespace(sleep=lambda seconds: None))
    monkeypatch.setattr(sys, "argv", ["judge.py", "t", "--parallel", "1"])
    conv = tmp_path / "locomo" / "t" / "conv0"
    conv.mkdir(parents=True)

    def run(rows, replies):
        (conv / "qa.jsonl").write_text("".join(
            json.dumps({"idx": i, "question": f"q{i}", "ground_truth": "g", "category": 1,
                        "predicted": answer, "ok": ok}) + "\n" for i, answer, ok in rows))
        client = FakeJudge(replies)
        monkeypatch.setattr(judge.common, "openai_client", lambda: client)
        judge.main()
        summary = json.loads((conv.parent / "score-repo.json").read_text())
        return SimpleNamespace(calls=client.calls, **summary)

    return run


GOOD = '{"label": "CORRECT"}'
BAD = '{"label": "wrong"}'


def test_an_outage_of_the_judge_is_not_a_wrong_answer(score):
    s = score([(0, "a", True), (1, "b", True), (2, "c", True)],
              {"a": GOOD, "b": BAD, "c": ConnectionError("down")})
    assert (s.n, s.accuracy, s.failed, s.unjudged) == (2, 0.5, 0, 1)
    assert s.by_category == {"multi-hop": 0.5}


@pytest.mark.parametrize("reply", ['{"verdict": "CORRECT"}', '{"label": "CORRECT or WRONG"}', "CORRECT", ""])
def test_an_unreadable_label_is_judged_again_next_time(score, reply):
    rows = [(0, "a", True)]
    s = score(rows, {"a": reply})
    assert (s.n, s.accuracy, s.unjudged, s.by_category) == (0, None, 1, {})
    s = score(rows, {"a": GOOD})
    assert (s.n, s.accuracy, s.unjudged, s.calls) == (1, 1.0, 0, 1)
    assert score(rows, {"a": BAD}).calls == 0  # a readable label is cached


def test_a_failed_question_is_not_judged_and_its_retry_counts(score):
    rows = [(0, "a", True), (1, "[ERROR] model down", False)]
    s = score(rows, {"a": GOOD})
    assert (s.n, s.accuracy, s.failed, s.unjudged, s.calls) == (1, 1.0, 1, 0, 1)
    s = score(rows + [(1, "b", True)], {"a": GOOD, "b": BAD})
    assert (s.n, s.accuracy, s.failed) == (2, 0.5, 0)


def test_only_questions_without_an_answer_are_asked_again(tmp_path, monkeypatch):
    run = _load("run", monkeypatch)
    qa = tmp_path / "qa.jsonl"
    assert run.answered(qa) == set()
    qa.write_text("".join(json.dumps(r) + "\n" for r in (
        {"idx": 0, "ok": True}, {"idx": 1, "ok": False}, {"idx": 2, "ok": False}, {"idx": 2, "ok": True})))
    assert run.answered(qa) == {0, 2}


@pytest.mark.parametrize("kind", [ReplyType.TEXT, ReplyType.ERROR])
def test_a_model_outage_is_no_answer(monkeypatch, kind):
    worker = _load("worker", monkeypatch)
    agent = SimpleNamespace(tools=[], messages=[])
    bridge = SimpleNamespace(get_agent=lambda session_id: agent,
                             agent_reply=lambda *args, **kwargs: Reply(kind, "text of the reply"))
    request = {"session": "q-0", "message": "When?"}
    if kind == ReplyType.TEXT:
        assert worker.ask(bridge, request) == ("text of the reply", [])
    else:
        with pytest.raises(RuntimeError, match="text of the reply"):
            worker.ask(bridge, request)
