"""Print a read-only comparison or run the isolated shift-report example."""
import argparse
import contextlib
import json
import os
import sys
import tempfile
from pathlib import Path

from . import review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path, metavar="FILE",
                        help="current SKILL.md, candidate SKILL.md and recording JSON, in order")
    parser.add_argument("--demo", choices=("inclusive", "expensive", "fixed"))
    parser.add_argument("--try-once", action="store_true", help="Ask before one isolated demo trial")
    parser.add_argument("--max-growth-pct", type=int, default=25)
    args = parser.parse_args()
    if args.demo and args.files or not args.demo and (len(args.files) != 3 or args.try_once):
        parser.error("Supply three files or use --demo POLICY [--try-once]")
    try:
        if args.demo:
            # Isolate the host logger and runtime before importing CowAgent.
            with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(sys.stderr):
                os.environ.update(HOME=tmp, USERPROFILE=tmp, COW_DATA_DIR=tmp)
                from .demo import run
                result = run(Path(tmp), args.demo, args.max_growth_pct, args.try_once)
        else:
            result = review(*args.files, args.max_growth_pct)
        print(json.dumps(result, indent=2))
        return {"TRIAL_ELIGIBLE": 0, "KEEP_CURRENT": 2, "REVIEW": 3}[result["decision"]]
    except (ValueError, OSError, RuntimeError, RecursionError) as exc:
        print(f"REVIEW: {exc}", file=sys.stderr)
        return 3
    except (KeyboardInterrupt, EOFError):
        return 130


if __name__ == "__main__":
    sys.exit(main())
