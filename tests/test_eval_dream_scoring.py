"""Deep Dream benchmark: an outage is not a memory error."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

DREAM = Path(__file__).resolve().parents[1] / "eval" / "dream"
OUTAGE = RuntimeError("503 service unavailable")
ANSWERS = {"dream": "[MEMORY]\n- The user lives in Oslo\n\n[DREAM]\nA quiet night.",
           "append": "- The user lives in Oslo", "judge": "NEW_ONLY"}


class FakeModel:
    """Gives the step's answer, or the reply set for (step, text in the prompt). A list is used up in order;
    an exception is raised."""

    def __init__(self, replies):
        self.replies = replies
        self.chat = SimpleNamespace(completions=self)

    def reply(self, step, prompt):
        for (wanted, marker), reply in self.replies.items():
            if wanted == step and marker in prompt:
                if not isinstance(reply, list):
                    return reply
                if reply:
                    return reply.pop(0)
        return ANSWERS[step]

    def create(self, messages, **kwargs):
        prompt = messages[-1]["content"]
        step = "judge" if "Classify the memory file" in prompt else "append" if "Output bullets only" in prompt else "dream"
        text = self.reply(step, prompt)
        if isinstance(text, Exception):
            raise text
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason="stop")])


def question(name):
    """Two nights: the first note has the old city, the second the new one."""
    return {"question_id": name, "question_type": "knowledge-update", "question": f"{name}: where do I live?",
            "answer": "Oslo", "answer_session_ids": ["a", "b"], "haystack_session_ids": ["a", "b"],
            "haystack_dates": ["2023/05/01 (Mon) 10:00", "2023/06/01 (Thu) 10:00"],
            "haystack_sessions": [[{"role": "user", "content": f"{name} night 1: I live in Rome"}],
                                  [{"role": "user", "content": f"{name} night 2: I moved to Oslo"}]]}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Run conflict.py on questions q0 and q1 with the replies given; returns its output file."""
    monkeypatch.setattr(sys, "path", [str(DREAM), str(DREAM.parent), *sys.path])
    for name in ("dream_common", "eval_common"):
        monkeypatch.delitem(sys.modules, name, raising=False)

    def go(replies):
        import eval_common
        monkeypatch.setattr(eval_common, "openai_client", lambda: FakeModel(replies))
        monkeypatch.setattr(eval_common, "DATA_DIR", tmp_path)
        monkeypatch.setattr(eval_common, "OUTPUT_DIR", tmp_path)
        monkeypatch.setattr("time.sleep", lambda seconds: None)
        spec = importlib.util.spec_from_file_location("dream_conflict", DREAM / "conflict.py")
        conflict = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(conflict)
        monkeypatch.setattr(sys, "argv", ["conflict.py", "--tag", "t", "--workers", "1"])
        (tmp_path / "longmemeval_s_cleaned.json").write_text(json.dumps([question("q0"), question("q1")]))
        conflict.main()
        return json.loads((tmp_path / "dream" / "conflict-t.json").read_text())

    yield go
    for name in ("dream_common", "eval_common"):
        sys.modules.pop(name, None)


def test_all_questions_scored(run):
    summary = run({})["summary"]
    assert (summary["n"], summary["failed"]) == (2, 0)
    assert summary["dream"]["NEW_ONLY"] == summary["append"]["NEW_ONLY"] == 1.0


@pytest.mark.parametrize("replies", [
    {("dream", "q1 night 2"): OUTAGE},   # memory would still say Rome
    {("append", "q1 night 2"): OUTAGE},
    {("judge", "q1:"): OUTAGE},
    {("judge", "q1:"): "I cannot decide."},
    {("judge", "q1:"): ""},
])
def test_a_failed_question_is_left_out_of_both_strategies(run, replies):
    out = run(replies)
    assert (out["summary"]["n"], out["summary"]["failed"]) == (1, 1)
    assert out["summary"]["dream"] == out["summary"]["append"] == {
        "NEW_ONLY": 1.0, "BOTH": 0.0, "OLD_ONLY": 0.0, "MISSING": 0.0}
    assert "error" not in out["rows"][0]
    assert out["rows"][1]["error"]


@pytest.mark.parametrize("failures", [1, 6])  # after six, Deep Dream itself makes a new attempt
def test_a_call_that_succeeds_on_retry_is_no_failure(run, failures):
    assert run({("dream", "q1 night 2"): [OUTAGE] * failures})["summary"]["failed"] == 0


def test_a_night_answered_without_a_memory_section_still_counts(run):
    out = run({("dream", "q1 night"): "Nothing to add.", ("judge", "(empty)"): "MISSING"})
    assert (out["summary"]["n"], out["summary"]["failed"]) == (2, 0)
    assert out["summary"]["dream"]["MISSING"] == 0.5


def test_no_percentages_when_every_question_failed(run):
    summary = run({("judge", "where do I live"): OUTAGE})["summary"]
    assert (summary["n"], summary["failed"]) == (0, 2)
    assert summary["dream"] is None and summary["append"] is None
