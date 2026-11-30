"""Stopping the Chrome that holds our profile has to be verified on Windows too.

`_terminate_pid` runs before `launch()` clears the profile's singleton locks, and
`_clear_stale_singleton_locks` states the requirement:

    Only call this once the owner is known to be gone. Deleting a live lock puts
    two Chromes on one profile, which corrupts it ...

The POSIX branch signalled, waited, and escalated to SIGKILL. The Windows branch
ran one `taskkill` and returned without reading its exit status, so "Access is
denied" (a Chrome started by another user, or an elevated one) was
indistinguishable from a successful kill, and the spawn that followed failed the
readiness wait. Windows has no `Singleton*` files - it uses `lockfile` - so the
gain there is waiting for the kill to land, not protecting the locks.
"""
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

from agent.tools.browser.chrome_launcher import ChromeLauncher

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PROFILE = r"C:\Users\someone/.cow/browser_profile"
MODULE = "agent.tools.browser.chrome_launcher"


class _Clock:
    """A clock that jumps past any deadline on the first read."""

    def __init__(self):
        self.now = 0.0

    def time(self):
        self.now += 10.0
        return self.now


def _launcher():
    return ChromeLauncher(CHROME, PROFILE)


def test_a_chrome_taskkill_cannot_stop_is_reported_as_still_running():
    launcher = _launcher()
    with patch(f"{MODULE}.sys") as fake_sys, \
            patch.object(launcher, "_pid_alive", return_value=True), \
            patch(f"{MODULE}.time", SimpleNamespace(time=_Clock().time, sleep=lambda _s: None)), \
            patch(f"{MODULE}.subprocess.run",
                  return_value=subprocess.CompletedProcess(args=[], returncode=1)) as run:
        fake_sys.platform = "win32"

        assert launcher._terminate_pid(4242) is False

    assert run.call_args.args[0][:2] == ["taskkill", "/F"], "taskkill was not even attempted"


def test_a_chrome_that_does_go_away_is_reported_as_stopped():
    launcher = _launcher()
    gone = {"value": False}

    def probe(_pid):
        return gone["value"]

    with patch(f"{MODULE}.sys") as fake_sys, \
            patch.object(launcher, "_pid_alive", side_effect=probe), \
            patch(f"{MODULE}.time",
                  SimpleNamespace(time=_Clock().time, sleep=lambda _s: gone.update(value=True))), \
            patch(f"{MODULE}.subprocess.run",
                  return_value=subprocess.CompletedProcess(args=[], returncode=0)):
        fake_sys.platform = "win32"

        assert launcher._terminate_pid(4242) is True


def test_a_pid_we_may_not_signal_counts_as_alive():
    """EPERM means the process exists and is not ours: nothing went away."""
    launcher = _launcher()
    with patch(f"{MODULE}.sys") as fake_sys, \
            patch(f"{MODULE}.os.kill",
                  side_effect=PermissionError(1, "Operation not permitted")):
        fake_sys.platform = "linux"

        assert launcher._pid_alive(8848) is True


def test_a_pid_we_may_not_signal_is_never_reported_as_stopped():
    """`_terminate_pid(1)` on macOS used to answer True without signalling."""
    launcher = _launcher()
    # signal.SIGKILL does not exist on Windows, and the test host can be either.
    fake_signal = SimpleNamespace(SIGTERM=15, SIGKILL=9)
    with patch(f"{MODULE}.sys") as fake_sys, \
            patch.dict(sys.modules, {"signal": fake_signal}), \
            patch(f"{MODULE}.os.kill",
                  side_effect=PermissionError(1, "Operation not permitted")) as kill:
        fake_sys.platform = "darwin"

        assert launcher._terminate_pid(1) is False

    # The refused signal is followed by another probe, not by a claim that the
    # pid is gone.
    assert kill.call_args.args == (1, 0)


def test_launch_leaves_the_locks_alone_when_the_owner_survived():
    """Two Chromes on one profile corrupts it; the spawn can fail on its own."""
    launcher = _launcher()
    with patch.object(launcher, "_profile_chrome_processes",
                      return_value=[(45200, None)]), \
            patch.object(launcher, "_singleton_owner_pid", return_value=None), \
            patch.object(launcher, "_terminate_pid", return_value=False), \
            patch.object(launcher, "_clear_stale_singleton_locks") as clear, \
            patch.object(launcher, "_spawn_and_wait") as spawn, \
            patch(f"{MODULE}.os.makedirs"):
        launcher.launch()

    clear.assert_not_called()
    spawn.assert_called_once()


def test_launch_clears_the_locks_once_the_owner_is_gone():
    launcher = _launcher()
    with patch.object(launcher, "_profile_chrome_processes",
                      return_value=[(45200, None)]), \
            patch.object(launcher, "_singleton_owner_pid", return_value=None), \
            patch.object(launcher, "_terminate_pid", return_value=True), \
            patch.object(launcher, "_clear_stale_singleton_locks") as clear, \
            patch.object(launcher, "_spawn_and_wait") as spawn, \
            patch(f"{MODULE}.os.makedirs"):
        launcher.launch()

    clear.assert_called_once_with()
    spawn.assert_called_once()


def test_launch_still_clears_the_locks_when_the_profile_was_free():
    launcher = _launcher()
    with patch.object(launcher, "_profile_chrome_processes", return_value=[]), \
            patch.object(launcher, "_singleton_owner_pid", return_value=None), \
            patch.object(launcher, "_clear_stale_singleton_locks") as clear, \
            patch.object(launcher, "_spawn_and_wait") as spawn, \
            patch(f"{MODULE}.os.makedirs"):
        launcher.launch()

    clear.assert_called_once_with()
    spawn.assert_called_once()
