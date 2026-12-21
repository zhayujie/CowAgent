# Preview a skill change offline

Run from the source checkout with Python 3.11+. No API key or model is needed.
The report goes to stdout. It includes inputs, expected values and both outputs,
so keep it local when examples contain private data.

## Review two recorded versions

Use the two SKILL.md files from one skill and a JSON recording from your own
trusted evaluation. This mode uses the standard library, reads only those three
files (up to 8 MiB each), and never imports skill code.

```bash
python -B -m eval.skill_preview old/SKILL.md new/SKILL.md pairs.json --max-growth-pct 25
```

For example, when collecting results, put the SHA-256 of each exact file
(`sha256sum old/SKILL.md new/SKILL.md`) in the recording. Run both versions on
the same input and measure work in the same unit. Use unique case IDs.

```json
{
  "sha256": {"current": "<old file digest>", "candidate": "<new file digest>"},
  "unit": "tool calls",
  "cases": [{
    "id": "duplicate", "critical": true,
    "input": ["A", "A"], "expect": 1,
    "current": {"output": 2, "units": 2},
    "candidate": {"output": 1, "units": 2}
  }]
}
```

A digest mismatch stops the comparison. These hashes identify only the two
files. They cannot authenticate the recording, verify a runner, or account for
changes to scripts or dependencies. Use this for single-document changes only.
The grader compares exact JSON values, ignoring object key order. A timeout
can be recorded as `{"error":"timeout"}` in place of an observation.

- Exit 0, `TRIAL_ELIGIBLE` — a gain with all candidate cases passing within budget.
  This is a recommendation. No approval or installation occurs.
- Exit 2, `KEEP_CURRENT` — a regression, excess work or no gain. Any regression
  blocks a trial. Critical losses are also listed separately.
- Exit 3, `REVIEW` — invalid or incomplete evidence, missing work or remaining
  failures. Incomplete pairs are excluded from both pass counts. Confirmed
  regressions and budget overruns still block even if other cases need review.
- Exit 130 — interrupted. Run again with the original inputs.

The cap applies to total work. With a zero baseline only zero is within budget.

## Reproduce the shift example

Install the normal CowAgent requirements. A scripted model drives the host
self-evolution loop and guarded write in a temporary workspace. The skill
manager loads each version. A fixed local interpreter counts incident records
for six shifts. The example checks the native evolution log and restores the
demo backup before any interactive prompt. Host logs go to stderr.

```bash
python -B -m eval.skill_preview --demo inclusive --max-growth-pct 100
python -B -m eval.skill_preview --demo expensive
python -B -m eval.skill_preview --demo fixed --try-once
```

The first candidate goes from 4/6 to 5/6 but includes a 16:00 handoff in the
wrong shift. The second gets 6/6 at 21 visits versus 12. The third gets 6/6
at 12 visits. Only an eligible demo with `--try-once` asks for a one-time phrase
to run one extra example against the in-memory rule. Enter alone declines.
The model, conversation and input data are synthetic. No IM, scheduling,
publishing or user-supplied executable is involved.
