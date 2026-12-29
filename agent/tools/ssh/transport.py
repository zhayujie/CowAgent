"""Running one script on a remote host through the system's OpenSSH client.

The client brings the user's own ``~/.ssh/config``, keys, agent and known
hosts, so no credential passes through CowAgent, and it is never allowed to
ask: a host whose key was not accepted before, or that wants a password, fails.
"""

from __future__ import annotations

import os
import secrets
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from agent.tools.bash.decode import decode_output

CONNECT_TIMEOUT = 10
OUTPUT_LIMIT = 1024 * 1024
_PROGRESS_INTERVAL = 0.5
_PROGRESS_BYTES = 4 * 1024
_CHUNK = 64 * 1024

_OPTIONS = (
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    f"ConnectTimeout={CONNECT_TIMEOUT}",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=3",
    # Nothing of this machine is opened to the remote one.
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    # Set in the user's config, these would replace or wrap our command.
    "RemoteCommand=none",
    "PermitLocalCommand=no",
    # A master started here would outlive the call and hold its pipes open. One
    # that the user already runs is still used.
    "ControlMaster=no",
    "LogLevel=ERROR",
)


class Cancelled(Exception):
    """The user stopped the run while the script was running."""


class TimedOut(Exception):
    def __init__(self, partial: "Outcome"):
        super().__init__("timed out")
        self.partial = partial


@dataclass
class Outcome:
    returncode: int
    stdout: bytes
    stderr: bytes
    # Whether the remote shell got as far as our script.
    started: bool
    # Bytes dropped from the start of stdout.
    dropped: int = 0


class _Tail:
    """The last ``limit`` bytes of a stream, after the line that marks our start.

    A login shell may print before it runs the script (an echo in ``.bashrc``),
    and that text must not end up in a file that is read and written back.
    """

    def __init__(self, limit: int, marker: bytes = b""):
        self._limit = limit
        self._marker = marker
        self._data = bytearray()
        self._lock = threading.Lock()
        self.started = not marker
        self.dropped = 0

    def append(self, chunk: bytes) -> None:
        with self._lock:
            self._data.extend(chunk)
            if not self.started:
                at = self._data.find(self._marker)
                if at >= 0:
                    del self._data[:at + len(self._marker)]
                    self.started = True
            extra = len(self._data) - self._limit
            if extra > 0:
                del self._data[:extra]
                if self.started:
                    self.dropped += extra

    def last(self, count: Optional[int] = None) -> bytes:
        with self._lock:
            return bytes(self._data if count is None else self._data[-count:])


def _argv(target: str, script: str, args: Sequence[str]) -> list:
    argv = ["ssh", "-T"]
    for option in _OPTIONS:
        argv += ["-o", option]
    # sh runs the script whatever the login shell is, and the arguments travel
    # as arguments, so nothing in them is read as shell syntax.
    remote = " ".join(["exec", "sh", "-c", shlex.quote(script), "sh"] + [shlex.quote(a) for a in args])
    return argv + ["--", target, remote]


def _kill(process: subprocess.Popen) -> None:
    try:
        if hasattr(os, "killpg"):
            # A ProxyCommand or ProxyJump runs in processes of its own.
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except OSError:
        pass


def run(
    target: str,
    script: str,
    args: Sequence[str] = (),
    stdin: Optional[bytes] = None,
    timeout: float = 60,
    is_cancelled: Callable[[], bool] = lambda: False,
    on_progress: Optional[Callable[[str], None]] = None,
) -> Outcome:
    """Run ``script`` with ``sh`` on ``target``; ``args`` are its ``$1``, ``$2``...

    Raises :class:`Cancelled` or :class:`TimedOut` after stopping the client,
    and OSError when it cannot be started.
    """
    marker = f"cowagent-{secrets.token_hex(8)}"
    process = subprocess.Popen(
        _argv(target, f"echo {marker}; {script}", args),
        stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=os.name == "posix",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    stdout = _Tail(OUTPUT_LIMIT, marker.encode() + b"\n")
    stderr = _Tail(OUTPUT_LIMIT)

    def drain(stream, tail: _Tail) -> None:
        while True:
            chunk = os.read(stream.fileno(), _CHUNK)
            if not chunk:
                return
            tail.append(chunk)

    def feed() -> None:
        try:
            process.stdin.write(stdin)
            process.stdin.close()
        except (OSError, ValueError):
            pass  # The other end stopped reading; its exit code says why.

    threads = [
        threading.Thread(target=drain, args=(process.stdout, stdout), daemon=True),
        threading.Thread(target=drain, args=(process.stderr, stderr), daemon=True),
    ]
    if stdin is not None:
        threads.append(threading.Thread(target=feed, daemon=True))
    for thread in threads:
        thread.start()

    def outcome() -> Outcome:
        return Outcome(process.returncode, stdout.last(), stderr.last(), stdout.started, stdout.dropped)

    deadline = time.monotonic() + timeout
    next_report = time.monotonic() + _PROGRESS_INTERVAL
    reported = b""
    timed_out = False
    try:
        while True:
            try:
                process.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                pass
            if is_cancelled():
                raise Cancelled()
            now = time.monotonic()
            if now >= deadline:
                timed_out = True
                break
            if on_progress and stdout.started and now >= next_report:
                recent = stdout.last(_PROGRESS_BYTES)
                if recent and recent != reported:
                    on_progress(decode_output(recent, cut=True))
                    reported = recent
                next_report = now + _PROGRESS_INTERVAL
    finally:
        if process.poll() is None:
            _kill(process)
            process.wait()
        for thread in threads:
            thread.join(timeout=5)
    if timed_out:
        raise TimedOut(outcome())
    return outcome()
