"""CLI output must not fail on consoles that cannot encode the status glyphs."""

import os
import subprocess
import sys
from pathlib import Path

CHECKOUT = Path(__file__).resolve().parents[1]


def test_status_glyph_falls_back_on_a_non_utf8_console():
    script = "import cli; print('\u2713 CowAgent started')"
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=CHECKOUT,
        env={**os.environ, "PYTHONIOENCODING": "gbk", "PYTHONPATH": str(CHECKOUT)},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "? CowAgent started"
