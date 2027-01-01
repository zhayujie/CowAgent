"""The shell sandbox on Windows: Microsoft MXC (``wxc-exec.exe``).

Off unless ``agent_security.sandbox_mxc`` is on as well as ``sandbox``, because
official MXC builds send telemetry that cannot be turned off
(https://github.com/microsoft/mxc/blob/main/docs/telemetry.md).

The user chose MXC, so nothing here falls back to an unprotected command: when
MXC is missing, Windows is too old or the boundary cannot be enforced,
``SandboxRefused`` says why and the command does not run.
"""

from __future__ import annotations

import base64
import json
import os
import re
import string
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional, Sequence, Union

try:
    import _winapi
except ImportError:
    _winapi = None

DOCS = "https://docs.cowagent.ai/intro/architecture#security"

_CONFIG_ENV = "MXC_CONFIG_BASE64"
_COMMAND_ENV = "COW_SHELL_COMMAND"
# Keeps Windows from finding programs in the current folder first.
_LOOKUP_ENV = "NoDefaultCurrentDirectoryInExePath"
# Windows' limit for one environment variable.
_MAX_CONFIG = 32767
# The only tier that enforces read-only and hidden paths inside writable ones.
_TIER = "base-container"
_REFUSED_RE = re.compile(
    # PowerShell 7 wraps its message over several lines, which start with "|".
    r"Access is denied|Access[\s|]+to[\s|]+the[\s|]+path\b[\s\S]{1,600}?\bdenied\b|Permission denied|\bEPERM\b|\bEACCES\b")

_probe_lock = threading.Lock()
_probed: set = set()


class SandboxRefused(Exception):
    """The command must not run, because MXC cannot confine it."""

    def __init__(self, reason: str):
        super().__init__(f"The command did not run: agent_security.sandbox_mxc is on, but {reason}")


class _Argv(list):
    """An argv that keeps folders open, so that they cannot be renamed, until
    it is closed or freed. Popen holds on to its argv."""

    def __init__(self, argv: Sequence[str], folders: Sequence[str]):
        super().__init__(argv)
        self._handles: List[int] = []
        for folder in folders:
            # FILE_LIST_DIRECTORY, shared for reading and writing but not for
            # deleting or renaming; FILE_FLAG_BACKUP_SEMANTICS opens a folder.
            self._handles.append(_winapi.CreateFile(folder, 0x1, 0x3, 0, 3, 0x02000000, 0))

    def close(self) -> None:
        while self._handles:
            _winapi.CloseHandle(self._handles.pop())

    __del__ = close


def refused(text: str) -> bool:
    """Whether ``text`` holds what Windows programs print when access is denied."""
    if sys.platform != "win32":
        return False
    import ctypes

    # cmd.exe prints it in the language of Windows.
    local = ctypes.FormatError(5).strip()
    return bool(_REFUSED_RE.search(text)) or (bool(local) and local in text)


def _through_link_in(path: str, folders: Sequence[str]) -> bool:
    """Whether ``path`` goes through a link in one of ``folders``, which a command could replace."""
    from agent.security.sandbox import _inside, _real

    while os.path.dirname(path) != path:
        parent = os.path.dirname(path)
        try:
            target = os.readlink(path)
        except OSError:
            target = None
        if target is not None:
            folder = _real(parent)
            target = os.path.normpath(os.path.join(folder, target.replace("\\\\?\\", "", 1)))
            if any(_inside(folder, f) for f in folders) or _through_link_in(target, folders):
                return True
        path = parent
    return False


def _find(writable: Sequence[str]) -> Optional[str]:
    """``wxc-exec.exe`` in ``MXC_BIN_DIR`` or on PATH. Relative folders, links in
    writable folders and writable ones on PATH are skipped: a command could have
    put one there."""
    from agent.security.sandbox import _inside, _real

    machine = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE") or ""
    folders = []
    bin_dir = os.environ.get("MXC_BIN_DIR", "").strip()
    if bin_dir:
        folders.append(os.path.join(bin_dir, "arm64" if machine.upper() == "ARM64" else "x64"))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip('"')
        real = _real(folder)
        if real and not any(_inside(real, w) for w in writable):
            folders.append(folder)
    for folder in folders:
        exe = os.path.join(folder, "wxc-exec.exe")
        if os.path.isabs(folder) and os.path.isfile(exe) and not _through_link_in(exe, writable):
            return _real(exe)
    return None


def _check(exe: str) -> None:
    """Refuse unless this Windows can enforce the boundary."""
    with _probe_lock:
        if exe in _probed:
            return
        try:
            probe = subprocess.run(
                [exe, "--probe"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if probe.returncode != 0:
                raise ValueError(f"exit code {probe.returncode}")
            # MXC names no tier on a Windows that is too old.
            tier = json.loads(probe.stdout.decode("utf-8", errors="replace")).get("tier")
        except Exception as e:
            raise SandboxRefused(f"'{exe} --probe' failed ({e}).") from e
        if tier != _TIER:
            raise SandboxRefused(
                "this version of Windows cannot enforce the sandbox. It needs Windows 11 build 26100.9278, "
                "26200.9278, 26300.9550, 28000.2804 or later: install the latest Windows updates.")
        _probed.add(exe)


def request(command: Union[str, List[str]], cwd: str, env: Dict[str, str], writable: Sequence[str],
            protected: Sequence[str], hidden: Sequence[str], network: bool) -> dict:
    """What ``wxc-exec`` runs, and with which access. The rule nearest to a
    path decides, so drives are readable, ``writable`` opens parts of them, and
    ``protected`` and ``hidden`` close parts of those again."""
    ours = (_CONFIG_ENV.upper(), _LOOKUP_ENV.upper())
    env = {name: value for name, value in env.items() if name.upper() not in ours}
    if isinstance(command, str):
        # As shell=True does, but in a second cmd.exe: in MXC, chcp changes the
        # output of programs started after it, not of the cmd.exe that ran it.
        # Delayed expansion hands the command over without parsing it.
        shell = os.environ.get("COMSPEC") or r"C:\Windows\System32\cmd.exe"
        env[_COMMAND_ENV] = f'"{command}"'
        command = f'{shell} /v:on /c "chcp 65001 >nul 2>&1 & {shell} /v:off /c !{_COMMAND_ENV}!"'
    else:
        command = subprocess.list2cmdline(command)
    access = "allow" if network else "deny"
    return {
        "version": "1.0.0",
        "containment": "processcontainer",
        "process": {
            "commandLine": command,
            "cwd": cwd,
            "env": [f"{name}={value}" for name, value in env.items()],
        },
        "filesystem": {
            "readwritePaths": list(writable),
            # Drives that do not exist are ignored.
            "readonlyPaths": [*(f"{letter}:\\" for letter in string.ascii_uppercase), *protected],
            "deniedPaths": list(hidden),
        },
        "network": {
            "egress": {"default": access},
            "ingress": {"default": access, "hostLoopback": access},
        },
        # PowerShell and Python do not start with the UI disabled.
        "ui": {"disable": False, "clipboard": "none", "injection": False},
    }


def wrap(command: Union[str, List[str]], agent: Any, cwd: Optional[str], network: bool,
         env: Dict[str, str]) -> Optional[List[str]]:
    """The argv that runs ``command`` in MXC, or None in a full-access session.
    The request goes into ``env``, which the argv must be started with: it holds
    the command's API keys, which stay off the command line and out of files."""
    try:
        return _wrap(command, agent, cwd or os.getcwd(), network, env)
    except SandboxRefused:
        raise
    except Exception as e:
        raise SandboxRefused(f"the sandbox could not be prepared ({e}).") from e


def _wrap(command, agent, cwd, network, env):
    from agent.permission import FULL_ACCESS, global_mode
    from agent.security.sandbox import _inside, _parents_within, _unique, boundary, hidden_paths

    if agent is None:
        # Without a session, the global permission mode is the one in force.
        if global_mode() == FULL_ACCESS:
            return None
        raise SandboxRefused("this command belongs to no session whose permission mode could be enforced.")
    bounds = boundary(agent, strict=True)
    if bounds is None:
        return None
    if sys.version_info < (3, 8):
        raise SandboxRefused("it needs Python 3.8 or later, which resolves links in paths.")

    # A command could leave a taskkill.exe where CowAgent runs, which would then
    # start outside the sandbox.
    os.environ.setdefault(_LOOKUP_ENV, "1")
    roots = [w for w in bounds["writable"] if os.path.isdir(w)]
    exe = _find(roots)
    if exe is None:
        raise SandboxRefused(
            "wxc-exec.exe was not found. Install Microsoft MXC and set MXC_BIN_DIR to the folder that holds "
            f"x64\\wxc-exec.exe, or put wxc-exec.exe on PATH. See {DOCS}")
    _check(exe)

    hidden = hidden_paths([*roots, cwd])
    # Outside the roots everything is read-only already, and a hidden folder
    # must not become readable again where it holds a protected file.
    protected = [
        p for p in _unique([*bounds["protected"], os.path.dirname(exe)])
        if any(_inside(p, r) for r in roots) and not any(_inside(p, h) for h in hidden)
    ]
    for path in protected:
        # MXC refuses a rule for a path whose folder does not exist.
        os.makedirs(os.path.dirname(path), exist_ok=True)

    config = request(command, cwd, env, roots, protected, hidden, network)
    value = base64.b64encode(json.dumps(config, ensure_ascii=False).encode("utf-8")).decode("ascii")
    if len(value) >= _MAX_CONFIG:
        raise SandboxRefused(
            "the command and its environment variables are too large for it. Shorten the command, or remove "
            "large environment variables and restart CowAgent.")

    # Rules go by path: a command that renamed a folder above a protected or
    # hidden path, or a writable folder itself, would slip past them.
    nested = [r for r in roots if any(r != other and _inside(r, other) for other in roots)]
    argv = _Argv([exe, "--config-env"], _unique([*_parents_within([*protected, *hidden], roots), *nested]))
    env[_CONFIG_ENV] = value
    return argv
