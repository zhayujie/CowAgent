"""Running shell commands inside an OS sandbox.

The permission modes decide what a session may change; for shell commands
that decision is made by reading the command line, which cannot see through
everything a shell can do. With ``agent_security.sandbox`` on, the operating
system enforces the same boundary for the command and every process it
starts:

- workspace-write: writes only inside the session's writable roots and the
  temp directory, never to the protected files (config, credentials, MCP and
  session settings) even where they sit inside a root.
- read-only: writes only to the temp directory.
- full-access: no sandbox; the user chose to give the Agent the machine.

Reads are not restricted. ``sandbox_network: false`` also cuts outbound
network access. macOS uses Seatbelt (``sandbox-exec``), Linux uses
bubblewrap (``bwrap``). Where neither works (Windows, a container without
user namespaces, bwrap not installed) commands run exactly as they would
without the setting, and the reason is logged once.

Only shell commands are covered: file tools are checked by the permission
module, and the python tool runs in-process.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any, List, Optional, Sequence, Union

from common.log import logger

from agent.security.settings import security_settings

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
SHELL = "/bin/sh"

_probe_lock = threading.Lock()
_bwrap_ok: Optional[bool] = None
_logged: set = set()


def _log_once(key: str, message: str) -> None:
    if key in _logged:
        return
    _logged.add(key)
    logger.warning(message)


def _real(path: str) -> Optional[str]:
    try:
        return os.path.realpath(os.path.expanduser(path)) if path else None
    except (OSError, ValueError):
        return None


def _unique(paths) -> List[str]:
    seen, out = set(), []
    for p in paths:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return out


def _temp_dirs() -> List[str]:
    dirs = [tempfile.gettempdir()]
    if sys.platform != "win32":
        dirs.append("/tmp")
    return _unique(_real(d) for d in dirs)


def boundary(agent: Any) -> Optional[dict]:
    """Writable and protected paths for ``agent``'s session, or None when the
    session is in full-access mode or its mode cannot be read."""
    try:
        from agent.permission import FULL_ACCESS, READ_ONLY

        mode = agent.effective_permission_mode()
    except Exception as e:
        logger.debug(f"[Sandbox] permission mode unavailable: {e}")
        return None
    if mode == FULL_ACCESS:
        return None
    writable = list(_temp_dirs())
    if mode != READ_ONLY:
        try:
            writable += [_real(r) for r in agent.write_roots()]
        except Exception as e:
            logger.debug(f"[Sandbox] write roots unavailable: {e}")
    try:
        protected = [_real(p) for p in agent.protected_paths()]
    except Exception:
        protected = []
    return {"mode": mode, "writable": _unique(writable), "protected": _unique(protected)}


# ---------------------------------------------------------------------------
# macOS: Seatbelt
# ---------------------------------------------------------------------------

def _sb_str(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(writable: Sequence[str], protected: Sequence[str], network: bool) -> str:
    """Allow everything, then take writes away except under ``writable``
    minus ``protected``. The later, more specific rule wins in Seatbelt."""
    keep_out = "".join(f" (require-not (subpath {_sb_str(p)}))" for p in protected)
    roots = "".join(
        f" (require-all (subpath {_sb_str(w)}){keep_out})" if keep_out else f" (subpath {_sb_str(w)})"
        for w in writable
    )
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f'(allow file-write* (subpath "/dev"){roots})',
    ]
    if not network:
        rules.append("(deny network-outbound (remote ip))")
    return "".join(rules)


# ---------------------------------------------------------------------------
# Linux: bubblewrap
# ---------------------------------------------------------------------------

_BWRAP_BASE = ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid", "--die-with-parent"]


def bwrap_args(writable: Sequence[str], protected: Sequence[str], network: bool, cwd: Optional[str]) -> List[str]:
    args = list(_BWRAP_BASE)
    if not network:
        args.append("--unshare-net")
    for w in writable:
        if os.path.exists(w):
            args += ["--bind", w, w]
    # Bound after the roots so they stay read-only inside a writable root.
    for p in protected:
        if os.path.exists(p):
            args += ["--ro-bind", p, p]
    if cwd and os.path.isdir(cwd):
        args += ["--chdir", cwd]
    return args


def _bwrap_works(bwrap: str) -> bool:
    """bwrap needs user namespaces, which containers and some hosts refuse."""
    global _bwrap_ok
    with _probe_lock:
        if _bwrap_ok is None:
            try:
                probe = subprocess.run(
                    [bwrap, *_BWRAP_BASE, "--", "/bin/true"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    timeout=10,
                )
                _bwrap_ok = probe.returncode == 0
                if not _bwrap_ok:
                    reason = probe.stderr.decode(errors="replace").strip()[:200]
                    _log_once("bwrap-probe", f"[Sandbox] bwrap is installed but cannot start ({reason}); "
                                             "shell commands run without the sandbox")
            except Exception as e:
                _bwrap_ok = False
                _log_once("bwrap-probe", f"[Sandbox] bwrap probe failed ({e}); shell commands run without the sandbox")
        return _bwrap_ok


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def wrap(
    command: Union[str, List[str]],
    agent: Any,
    cwd: Optional[str] = None,
    network: Optional[bool] = None,
) -> Optional[List[str]]:
    """The argv that runs ``command`` inside the sandbox, or None to run it
    exactly as before (setting off, full-access session, or no sandbox
    available on this machine). A string runs through ``/bin/sh -c`` as
    ``shell=True`` would; a list runs as-is. ``network`` overrides the
    ``sandbox_network`` setting for a process that cannot work offline."""
    settings = security_settings()
    if not settings.get("sandbox") or agent is None:
        return None
    if sys.platform == "win32":
        _log_once("platform", "[Sandbox] not supported on Windows; shell commands run without the sandbox")
        return None
    try:
        bounds = boundary(agent)
        if bounds is None:
            return None
        inner = [SHELL, "-c", command] if isinstance(command, str) else list(command)
        if network is None:
            network = settings.get("sandbox_network") is not False
        if sys.platform == "darwin":
            if not os.path.exists(SANDBOX_EXEC):
                _log_once("seatbelt", "[Sandbox] sandbox-exec not found; shell commands run without the sandbox")
                return None
            profile = seatbelt_profile(bounds["writable"], bounds["protected"], network)
            return [SANDBOX_EXEC, "-p", profile, *inner]
        if sys.platform.startswith("linux"):
            bwrap = shutil.which("bwrap")
            if not bwrap:
                _log_once("bwrap", "[Sandbox] bwrap (bubblewrap) not installed; shell commands run without the sandbox")
                return None
            if not _bwrap_works(bwrap):
                return None
            return [bwrap, *bwrap_args(bounds["writable"], bounds["protected"], network, cwd), "--", *inner]
        _log_once("platform", f"[Sandbox] not supported on {sys.platform}; shell commands run without the sandbox")
        return None
    except Exception as e:
        _log_once("error", f"[Sandbox] could not prepare the sandbox ({e}); shell commands run without it")
        return None
