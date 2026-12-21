"""Offline paired comparisons of two versions of a single SKILL.md."""
import hashlib
import json
import re

SIDES = ("current", "candidate")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "Duplicate JSON key")
    return obj


def canonical(value):
    # Python equality treats 1, True and 1.0 as equal.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def read(path):
    require(path.is_file() and not path.is_symlink(), f"Expected regular file: {path}")
    limit = 8 * 1024 * 1024
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"File exceeds 8 MiB: {path}")
    return data


def review(current, candidate, recording, cap):
    """Grade saved observations. Never run code from the skill or recording."""
    raw = read(recording)
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    canonical(data)  # Reject non-finite numbers anywhere in the evidence.
    hashes = dict(zip(SIDES, (digest(read(current)), digest(read(candidate)))))
    require(isinstance(data, dict) and data.get("sha256") == hashes,
            "Recording does not match these two SKILL.md files in this order")
    require(hashes["current"] != hashes["candidate"], "Identical skill files")
    report = compare(data.get("cases"), data.get("unit"), cap)
    report.update(sha256=hashes, recording_sha256=digest(raw))
    return report


def compare(cases, unit, cap):
    require(isinstance(cases, list) and 1 <= len(cases) <= 10000, "Expected 1 to 10000 cases")
    require(isinstance(unit, str) and unit.strip() and len(unit) <= 80, "Missing or invalid work unit")
    require(type(cap) is int and 0 <= cap <= 1000000, "Invalid growth limit")
    seen, rows = set(), []
    passed = dict.fromkeys(SIDES, 0)
    totals = dict.fromkeys(SIDES, 0)
    regressions, improvements, unresolved, incomplete = [], [], [], []
    for case in cases:
        require(isinstance(case, dict) and "input" in case and "expect" in case, "Missing input or expect")
        name = case.get("id")
        require(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", name)
                and name not in seen, f"Invalid or duplicate id: {name!r}")
        seen.add(name)
        critical = case.get("critical", False)
        require(type(critical) is bool, f"{name}: critical must be boolean")
        grades = {}
        for side in SIDES:
            obs = case.get(side)
            if not isinstance(obs, dict) or "error" in obs or "output" not in obs:
                grades[side] = None
                totals[side] = None
                continue
            grades[side] = canonical(obs["output"]) == canonical(case["expect"])
            work = obs.get("units")
            if type(work) is not int or not 0 <= work <= 10**15:
                totals[side] = None
            elif totals[side] is not None:
                totals[side] += work
        if None in grades.values():
            incomplete.append(name)
        else:
            for side in SIDES:
                passed[side] += int(grades[side])
            if not grades["candidate"]:
                (regressions if grades["current"] else unresolved).append(name)
            elif not grades["current"]:
                improvements.append(name)
        rows.append(dict(case, passed=grades))

    if None in totals.values() or incomplete:
        budget = "unknown"
    else:
        budget = "over" if totals["candidate"] * 100 > totals["current"] * (100 + cap) else "within"
    if incomplete:
        decision = "REVIEW"
    elif regressions or budget == "over":
        decision = "KEEP_CURRENT"
    elif unresolved or budget == "unknown":
        decision = "REVIEW"
    else:
        decision = "TRIAL_ELIGIBLE" if improvements else "KEEP_CURRENT"
    return dict(decision=decision, valid_pairs=len(rows) - len(incomplete), passed=passed,
                regressions=regressions, improvements=improvements, unresolved=unresolved,
                critical_regressions=[r["id"] for r in rows if r.get("critical") and
                                      r["passed"] == {"current": True, "candidate": False}],
                incomplete=incomplete, unit=unit, work=totals, max_growth_pct=cap,
                budget=budget, cases=rows)
