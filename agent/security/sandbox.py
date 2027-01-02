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

Reads are restricted only for credentials: the paths the file tools already
refuse (``agent.tools.utils.credentials.credential_paths``) and any listed in
``sandbox_hidden_paths`` can be neither read nor written, in every mode the
sandbox covers. ``sandbox_network: false`` also cuts outbound
network access. macOS uses Seatbelt (``sandbox-exec``), Linux uses
bubblewrap (``bwrap``). Where neither works (Windows, a container without
user namespaces, bwrap not installed) commands run exactly as they would
without the setting, and the reason is logged once. On Windows,
``sandbox_mxc`` turns on Microsoft MXC instead (see ``agent.security.mxc``).

Only shell commands are covered: file tools are checked by the permission
module, and the python tool runs in-process.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from common.log import logger

from agent.security import mxc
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


def boundary(agent: Any, strict: bool = False) -> Optional[dict]:
    """Writable and protected paths for ``agent``'s session, or None when the
    session is in full-access mode or its mode cannot be read. ``strict``
    raises when the mode or the protected paths cannot be read."""
    try:
        from agent.permission import FULL_ACCESS, READ_ONLY

        mode = agent.effective_permission_mode()
    except Exception as e:
        if strict:
            raise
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
        if strict:
            raise
        protected = []
    return {"mode": mode, "writable": _unique(writable), "protected": _unique(protected)}


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def _configured_hidden() -> List[str]:
    from agent.tools.utils.credentials import credential_paths

    listed = security_settings().get("sandbox_hidden_paths") or []
    return [*credential_paths(), *(os.path.expandvars(p) for p in listed if p.strip())]


def hidden_paths(keep: Sequence[str]) -> List[str]:
    """Existing paths that sandboxed commands may neither read nor write.

    A path that is, or holds, one of ``keep`` (the writable directories and
    the working directory) is skipped with a warning: hiding it would hide the
    session's own work. A path inside another hidden one is dropped, since the
    outer one already covers it.
    """
    keep = [k for k in (_real(k) for k in keep) if k]
    out: List[str] = []
    for path in sorted(_unique(_real(p) for p in _configured_hidden()), key=len):
        if not os.path.exists(path) or any(_inside(path, h) for h in out):
            continue
        if any(_inside(k, path) for k in keep):
            _log_once(f"hide-{path}", f"[Sandbox] not hiding {path}: it holds the working or a writable directory")
            continue
        out.append(path)
    return out


_QUOTED = re.compile(r"['\"`‘]([^'\"`’]+)['\"’]")


def _refused_candidates(line: str) -> set:
    """Parts of a refusal line that may be the refused path: quoted strings,
    ``: ``-separated fields (unquoted paths with spaces) and single words."""
    fields = [f.strip() for f in line.split(": ")]
    words = re.split(r"[\s:'\"`‘’]+", line)
    return {c for c in (*_QUOTED.findall(line), *fields, *words) if c}


def mentions_hidden(text: str, cwd: Optional[str] = None) -> bool:
    """Whether a refusal in ``text`` names a hidden path. Relative paths are
    resolved against ``cwd``; symlinks are followed."""
    try:
        hidden = hidden_paths([cwd] if cwd else [])
        if not hidden:
            return False
        base = cwd or os.getcwd()
        for line in text.splitlines():
            if "Permission denied" not in line and "Operation not permitted" not in line and not mxc.refused(line):
                continue
            for candidate in _refused_candidates(line):
                path = _real(os.path.join(base, os.path.expanduser(candidate)))
                if path and any(_inside(path, h) for h in hidden):
                    return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# macOS: Seatbelt
# ---------------------------------------------------------------------------

def _sb_str(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def seatbelt_profile(writable: Sequence[str], protected: Sequence[str], network: bool,
                     hidden: Sequence[str] = ()) -> str:
    """Allow everything, then take writes away except under ``writable``
    minus ``protected``, then take reads and writes of ``hidden`` away. The
    later, more specific rule wins in Seatbelt."""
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
    # The directories holding them are not moved or removed either.
    pinned = _parents_within([*protected, *hidden], writable)
    if pinned:
        rules.append("(deny file-write-unlink" + "".join(f" (literal {_sb_str(d)})" for d in pinned) + ")")
    if hidden:
        rules.append("(deny file-read* file-write*" + "".join(f" (subpath {_sb_str(h)})" for h in hidden) + ")")
    if not network:
        rules.append("(deny network-outbound (remote ip))")
    return "".join(rules)


# ---------------------------------------------------------------------------
# Linux: bubblewrap
# ---------------------------------------------------------------------------

_BWRAP_BASE = ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid", "--die-with-parent"]


_placeholder_lock = threading.Lock()
_placeholder_root: Optional[str] = None


def _placeholders() -> Tuple[str, str, str]:
    """An empty file and an empty directory, both mode 000, and the directory
    holding them. Bound over a hidden path they make every read and write of
    it fail with "Permission denied", on any bubblewrap version."""
    global _placeholder_root
    with _placeholder_lock:
        root = _placeholder_root
        if not root or not os.path.isdir(root):
            root = _placeholder_root = tempfile.mkdtemp(prefix="cow-sandbox-")
        file, folder = os.path.join(root, "file"), os.path.join(root, "dir")
        if not os.path.exists(file):
            open(file, "w").close()
        if not os.path.exists(folder):
            os.mkdir(folder)
        os.chmod(file, 0)
        os.chmod(folder, 0)
        return root, file, folder


def _reserve(path: str) -> None:
    """Make sure a protected file exists, so there is something to bind over.

    The new file reads the same as a missing one: blank, or an empty object for
    the JSON stores that are parsed as they are. config.json is left alone, as
    a blank one would not load.
    """
    name = os.path.basename(path)
    if name == "config.json" or os.path.lexists(path):
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "x", encoding="utf-8") as f:
            if name.endswith(".json") and name != "mcp.json":
                f.write("{}\n")
    except OSError as e:
        logger.warning(f"[Sandbox] could not create {path}: {e}")


def _parents_within(paths: Sequence[str], roots: Sequence[str]) -> List[str]:
    """The directories between each path and the writable roots above it."""
    out = set()
    for path in paths:
        for root in roots:
            folder = os.path.dirname(path)
            while folder != root and _inside(folder, root):
                out.add(folder)
                folder = os.path.dirname(folder)
    return sorted(out)


def bwrap_args(writable: Sequence[str], protected: Sequence[str], network: bool, cwd: Optional[str],
               hidden: Sequence[str] = ()) -> List[str]:
    args = list(_BWRAP_BASE)
    if not network:
        args.append("--unshare-net")
    roots = [w for w in writable if os.path.exists(w)]
    for p in protected:
        if any(_inside(p, root) for root in roots):
            _reserve(p)
    # The directories above protected and hidden files are bound too. Parents go
    # first: a later bind of a parent would cover the ones below it.
    pinned = _parents_within([*protected, *hidden], roots)
    for folder in sorted(_unique([*roots, *pinned]), key=len):
        if os.path.isdir(folder) or folder in roots:
            args += ["--bind", folder, folder]
    # Bound after the roots so they stay read-only inside a writable root.
    for p in protected:
        if os.path.exists(p):
            args += ["--ro-bind", p, p]
    # Bound last so they cover the roots and protected files they sit in.
    if hidden:
        root, file, folder = _placeholders()
        for h in hidden:
            args += ["--ro-bind", folder if os.path.isdir(h) else file, h]
        # The placeholders sit in the temp directory, which is writable: keep
        # a command from changing their mode or filling the empty directory.
        args += ["--ro-bind", root, root]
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

def mxc_on() -> bool:
    """Whether shell commands run in MXC, or not at all."""
    settings = security_settings()
    return sys.platform == "win32" and settings["sandbox"] and settings["sandbox_mxc"]


def wrap(
    command: Union[str, List[str]],
    agent: Any,
    cwd: Optional[str] = None,
    network: Optional[bool] = None,
    env: Optional[Dict[str, str]] = None,
) -> Optional[List[str]]:
    """The argv that runs ``command`` inside the sandbox, or None to run it
    exactly as before (setting off, full-access session, or no sandbox
    available on this machine). A string runs through ``/bin/sh -c`` as
    ``shell=True`` would; a list runs as-is. ``network`` overrides the
    ``sandbox_network`` setting for a process that cannot work offline.

    With ``sandbox_mxc`` on Windows, ``env`` is the environment the argv is
    started with, which this adds to, and ``mxc.SandboxRefused`` is raised
    when the command must not run."""
    settings = security_settings()
    if not settings.get("sandbox"):
        if sys.platform == "win32" and settings.get("sandbox_mxc"):
            _log_once("mxc-alone", "[Sandbox] agent_security.sandbox_mxc does nothing unless sandbox is on too")
        return None
    if network is None:
        network = settings.get("sandbox_network") is not False
    if mxc_on():
        return mxc.wrap(command, agent, cwd, network, {} if env is None else env)
    if agent is None:
        return None
    if sys.platform == "win32":
        _log_once("platform", "[Sandbox] off on Windows unless agent_security.sandbox_mxc is on too; shell commands "
                              f"run without the sandbox. It uses Microsoft MXC, which sends telemetry: see {mxc.DOCS}")
        return None
    try:
        bounds = boundary(agent)
        if bounds is None:
            return None
        inner = [SHELL, "-c", command] if isinstance(command, str) else list(command)
        hidden = hidden_paths([*bounds["writable"], *([cwd] if cwd else [])])
        if sys.platform == "darwin":
            if not os.path.exists(SANDBOX_EXEC):
                _log_once("seatbelt", "[Sandbox] sandbox-exec not found; shell commands run without the sandbox")
                return None
            profile = seatbelt_profile(bounds["writable"], bounds["protected"], network, hidden)
            return [SANDBOX_EXEC, "-p", profile, *inner]
        if sys.platform.startswith("linux"):
            bwrap = shutil.which("bwrap")
            if not bwrap:
                _log_once("bwrap", "[Sandbox] bwrap (bubblewrap) not installed; shell commands run without the sandbox")
                return None
            if not _bwrap_works(bwrap):
                return None
            args = bwrap_args(bounds["writable"], bounds["protected"], network, cwd, hidden)
            return [bwrap, *args, "--", *inner]
        _log_once("platform", f"[Sandbox] not supported on {sys.platform}; shell commands run without the sandbox")
        return None
    except Exception as e:
        _log_once("error", f"[Sandbox] could not prepare the sandbox ({e}); shell commands run without it")
        return None
