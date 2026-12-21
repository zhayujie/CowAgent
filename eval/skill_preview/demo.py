"""Drive the real self-evolution loop with a scripted, offline model."""
import json
import re
import secrets
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from agent.evolution.backup import restore_backup_report
from agent.evolution.executor import run_evolution_for_session
from agent.memory.config import MemoryConfig
from agent.protocol.agent import Agent
from agent.skills.frontmatter import strip_frontmatter
from agent.skills.manager import SkillManager
from agent.tools.write import Write

from . import compare, digest, require

NAME = "shift-report"
REL = Path("skills", NAME, "SKILL.md")
HEADER = f"---\nname: {NAME}\ndescription: Count shift incidents by team.\n---\n"


def seed(root):
    (root / REL).parent.mkdir(parents=True)
    (root / REL).write_text(HEADER + "arrivals\n", encoding="utf-8")


def manager(root):
    return SkillManager(builtin_dir=str(root / "empty"), custom_dir=str(root / "skills"))


class ScriptedModel:
    model = "offline-shift"

    def __init__(self, policy):
        self.policy = policy
        self.calls = 0

    def call_stream(self, request):
        self.calls += 1
        if self.calls == 1:
            args = {"path": REL.as_posix(), "content": HEADER + self.policy + "\n"}
            delta = {"tool_calls": [{"index": 0, "id": "write-shift", "type": "function",
                                     "function": {"name": "write", "arguments": json.dumps(args)}}]}
            reason = "tool_calls"
        else:
            summary = f"Proposed {self.policy} for shift-report in the isolated workspace."
            delta = {"content": summary}
            reason = "stop"
        yield {"choices": [{"delta": delta, "finish_reason": reason}]}


class OfflineBridge:
    def __init__(self, root, policy):
        cfg = MemoryConfig(workspace_root=str(root))
        if cfg.get_skills_dir() != root / "skills":
            raise RuntimeError("Expected private skills")
        self.default_agent = Agent(
            "", model=ScriptedModel(policy), workspace_dir=str(root),
            tools=[Write({"cwd": str(root), "restrict_to_workspace": True})],
            memory_manager=SimpleNamespace(config=cfg), skill_manager=manager(root),
        )
        self.default_agent.messages = [
            {"role": "user", "content": "Count duplicate alerts only once per shift."},
            {"role": "assistant", "content": "I will update the shift report."},
        ]
        self.agents = {}
        self.note = ""

    def create_agent(self, **kwargs):
        return Agent(**kwargs)

    def remember_scheduled_output(self, **kwargs):
        self.note = kwargs["content"]


def evolve(root, policy):
    bridge = OfflineBridge(root, policy)
    if not run_evolution_for_session(bridge, "offline-review"):
        raise RuntimeError("Review did not commit")
    match = re.search(r"backup_id: ([0-9-]+);", bridge.note)
    if not match or bridge.default_agent.model.calls != 2:
        raise RuntimeError("Missing review or backup evidence")
    backup_id = match.group(1)
    log, = (root / "memory/evolution").glob("*.md")
    if f"_backup_id: {backup_id}_" not in log.read_text(encoding="utf-8"):
        raise RuntimeError("Daily record does not match injected note")
    if (root / REL).read_text(encoding="utf-8") != HEADER + policy + "\n":
        raise RuntimeError("Unexpected review output")
    return backup_id


def score(policy, task):
    unique, inclusive, two_pass = {
        "arrivals": (False, False, False),
        "inclusive": (True, True, True),
        "fixed": (True, False, False),
        "expensive": (True, False, True),
    }[policy]
    start, end = map(datetime.fromisoformat, (task["start"], task["end"]))
    counts, seen = Counter(), set()
    records = task["events"]
    visits = len(records)

    def in_shift(event):
        at = datetime.fromisoformat(event["at"])
        return start <= at < end or (inclusive and at == end)

    matching = filter(in_shift, records)
    if two_pass:
        matching = list(matching)
        visits += len(matching)
    for event in matching:
        if not unique or event["id"] not in seen:
            counts[event["team"]] += 1
            seen.add(event["id"])
    return {"output": dict(counts), "units": visits}


def policy_at(root):
    skill = manager(root).get_skill(NAME).skill
    return strip_frontmatter(skill.content).strip()


def run(root, policy, cap, try_once):
    seed(root)
    path = root / REL
    original = path.read_bytes()
    before = policy_at(root)
    backup_id = evolve(root, policy)
    candidate = path.read_bytes()
    after = policy_at(root)
    cases = []
    for line in Path(__file__).with_name("shifts.jsonl").read_text(encoding="utf-8").splitlines():
        case = json.loads(line)
        case["current"] = score(before, case["input"])
        case["candidate"] = score(after, case["input"])
        cases.append(case)
    report = compare(cases, "record visits", cap)
    report["sha256"] = {"current": digest(original), "candidate": digest(candidate)}
    report["trial"] = "not run"
    # Only the generated workspace is eligible for native undo.
    ok, skipped = restore_backup_report(root, backup_id)
    require(ok and not skipped and path.read_bytes() == original, "Demo restore failed")
    report["demo_restored"] = True
    # The trial uses the immutable, evaluated rule. Nothing gets installed.
    if try_once and report["decision"] == "TRIAL_ELIGIBLE":
        phrase = "trial " + secrets.token_hex(6)
        print(json.dumps(report, indent=2))
        if input(f"Enter '{phrase}' for one disposable example, or Enter to decline: ") == phrase:
            event = {"at": "2026-03-02T08:10:00Z", "id": "new", "team": "api"}
            task = {"start": "2026-03-02T08:00:00Z", "end": "2026-03-02T16:00:00Z",
                    "events": [event, event]}
            report["trial"] = {"input": task, "output": score(after, task)["output"]}
    return report
