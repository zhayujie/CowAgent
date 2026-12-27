# Preview a skill edit offline

Run these commands from the repository root with CowAgent's Python dependencies installed.

```sh
python -m eval.shift_preview inclusive --max-growth-pct 100
python -m eval.shift_preview rescan
python -m eval.shift_preview single-pass --trial
```

The demo uses a scripted review agent and the real evolution write guard. It copies the disposable workspace and restores the original skill there with CowAgent's backup. A fixed evaluator models four known shift-report rules. It never executes the skill or calls a model.

| Edit | Cases passed | Record visits | Decision |
| --- | --- | --- | --- |
| Include 16:00 | 4 to 5 of 6 | 12 to 12 | Reject because the handoff case fails |
| Scan twice | 4 to 6 of 6 | 12 to 21 | Reject because the default limit is 15 visits |
| Count in one pass | 4 to 6 of 6 | 12 to 12 | Allow one trial after confirmation |

Type `yes` at the prompt to check a seventh example. Both workspaces are removed when the command exits. The command never installs an edit or changes unattended evolution.

## Check another custom skill

Use two disposable copies of one skill and a trusted local evaluator. For example, to reuse the shift rules with your own cases, save the original and proposed instructions from `eval.shift_preview` in separate files and run the following code.

```python
from pathlib import Path
from eval.shift_preview import measure
from eval.skill_preview import compare

cases = {
    "repeated alert": (((9, "a"), (11, "a")), 1),
    "next shift": (((16, "a"),), 0),
}
preview = compare(Path("before/SKILL.md"), Path("after/SKILL.md"), cases, measure)
print(preview.pairs, preview.verdict)
```

For a different task, replace `measure` with a function that accepts file bytes and one immutable example. Return `Measurement(passed, work)` with a boolean result and a nonnegative integer in the same unit for both versions. The function runs as ordinary Python in your process. Keep it offline and treat skill contents as data.

An empty set, an exception or an invalid measurement requires review. A candidate must gain a case, keep every previous pass and stay within the total work limit (default 25% growth). Call `preview.trial(extra_example, confirm)` with a callback that returns `True` only after explicit approval. The preview rechecks both files and evaluates the captured candidate once. A missing result means no successful measurement was available. Create a new preview after an edit or replacement.
