import os
import subprocess
import sys
import time
from agent.tools.browser.browser_service import _kill_browser_descendants, _process_table

_HOLD = """
import subprocess, sys, time
from pathlib import Path

pidfile = sys.argv[1]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "chrome.exe"])
Path(pidfile).write_text(f"{child.pid}")
time.sleep(60)
"""


def _wait_until(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return False


def test_a_wedged_browser_subtree_is_killed(tmp_path):
    pidfile = tmp_path / "child.pid"
    root = subprocess.Popen([sys.executable, "-c", _HOLD, str(pidfile), "ms-playwright"])
    try:
        assert _wait_until(lambda: pidfile.exists() and pidfile.read_text().strip()), "child did not start"
        child_pid = int(pidfile.read_text())
        assert root.pid in _process_table()
        assert child_pid in _process_table()

        killed = _kill_browser_descendants(os.getpid())

        assert killed >= 2
        assert _wait_until(lambda: child_pid not in _process_table()), "grandchild survived"
        root.wait(timeout=10)
        assert root.pid not in _process_table()
    finally:
        if root.poll() is None:
            root.kill()
            root.wait(timeout=10)
