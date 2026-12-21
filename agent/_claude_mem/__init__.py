# SPDX-License-Identifier: Apache-2.0
"""Owner-local decision memory for explicitly approved interactive hosts.

Importing this module never starts a worker. Hosts admit only live, local
user input. They perform authorization and exclude shared, tool and background
events. A project path is a namespace, never an access credential.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

VERSION = "1.0.0.dev1"
ARTIFACT = "b793af5fef838b813a8d3ee72ef01d467f3f4417e690c1e612ee2051be819d0d"
PAYLOAD = Path(__file__).with_name("claude-mem.mjs")
LIMIT = 1.5


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _owner(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Expected owner-only local state")
    if not directory and (info.st_nlink != 1 or info.st_size > 4096):
        raise ValueError("Invalid grant file")


def _scope(host, agent, workspace):
    if not all(
        isinstance(x, str) and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}", x)
        for x in (host, agent)
    ):
        raise ValueError("Missing a valid host or agent")
    if os.name != "posix" or not workspace or not Path(workspace).is_absolute():
        raise ValueError("Require a local POSIX workspace")
    path = Path(workspace).resolve(strict=True)
    if not path.is_dir():
        raise ValueError("Missing workspace")
    return dict(
        host=host,
        agent=agent,
        user="uid-" + str(os.getuid()),
        workspace=_digest(str(path)),
    )


def _location(scope):
    return Path.home().resolve(strict=True) / ".claude-mem-host", _digest(
        json.dumps(scope, sort_keys=True)
    )


@contextlib.contextmanager
def _policy(scope, edit=False):
    # Readers hold the scope lock until the bounded child exits. Once disable
    # returns, queued turns cannot revive an old approval. No lock while off.
    import fcntl

    root, key = _location(scope)
    if edit:
        root.mkdir(mode=0o700, exist_ok=True)
    _owner(root, True)
    data = root / (key + ".json")
    lock = root / (key + ".lock")
    if edit:
        with os.fdopen(
            os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "rb+"
        ):
            pass
    _owner(lock)
    with lock.open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX if edit else fcntl.LOCK_SH | fcntl.LOCK_NB)
        try:
            _owner(data)
        except FileNotFoundError:
            if not edit:
                raise
            policy = {}
        else:
            policy = json.loads(data.read_text(encoding="utf-8"))
            if not isinstance(policy, dict) or policy.get("scope") != scope:
                raise ValueError("Grant is for a different scope")
        yield data, policy


def _save(path, policy):
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as out:
        json.dump(policy, out, sort_keys=True)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def _node(binary):
    if not binary or not Path(binary).is_absolute():
        raise ValueError("Use an absolute Node path")
    exe = Path(binary).resolve(strict=True)
    info = exe.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid not in {0, os.getuid()}
        or info.st_mode & 0o002
        or not os.access(exe, os.X_OK)
    ):
        raise ValueError("Expected a trusted local executable")
    return str(exe)


def _launch(policy, request):
    root, _ = _location(policy["scope"])
    # All executable choices were made by a local operator, never by the project.
    if (
        PAYLOAD.is_symlink()
        or hashlib.sha256(PAYLOAD.read_bytes()).hexdigest() != ARTIFACT
    ):
        raise ValueError("Unexpected worker contents")
    if policy.get("v") != 1 or policy.get("worker") != ARTIFACT:
        raise ValueError("Review the installed worker before activation")
    args = dict(v=1, days=policy["days"], **policy["scope"], **request)
    proc = subprocess.run(
        [_node(policy["node"]), "--no-warnings", str(PAYLOAD.resolve())],
        env={
            "HOME": str(root),
            "CLAUDE_MEM_TELEMETRY_ENABLED": "false",
            "CLAUDE_MEM_DATA_DIR": str(root / "claude-mem-host-v1"),
        },
        cwd=root,
        input=json.dumps(args, ensure_ascii=False).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=LIMIT,
        check=True,
    )
    if len(proc.stdout) > 8192:
        raise ValueError("Worker response too large")
    result = json.loads(proc.stdout)
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise ValueError("Memory unavailable")
    notes = result.get("notes")
    if (
        not isinstance(notes, list)
        or len(notes) > 3
        or any(
            not isinstance(x, str)
            or not x
            or len(x) > 220
            or any(ord(c) < 32 for c in x)
            for x in notes
        )
    ):
        raise ValueError("Unexpected response")
    return result


def turn(
    *, host, agent, workspace, text, interactive, sensitive, event_id=None, write=True
):
    """Call once per admitted local turn. Return only ordered untrusted notes."""
    if interactive is not True or sensitive is not False or not isinstance(write, bool):
        return ()
    if (
        os.name != "posix"
        or not isinstance(text, str)
        or not 0 < len(text) <= 512
        or text.lstrip().startswith(("/", "!"))
    ):
        return ()
    if event_id is None:
        event_id = uuid.uuid4().hex
    if (
        not isinstance(event_id, str)
        or not 0 < len(event_id) <= 256
        or event_id.strip() != event_id
    ):
        return ()
    try:
        scope = _scope(host, agent, workspace)
        with _policy(scope) as (_, policy):
            if policy.get("enabled") is not True:
                return ()
            result = _launch(
                policy,
                dict(
                    op="turn",
                    id=event_id,
                    enabled=True,
                    origin="user",
                    text=text,
                    sensitive=False,
                    read=True,
                    write=write,
                ),
            )
            return tuple(result["notes"])
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ):
        return ()


def operate(
    op, *, host, agent, workspace, node=None, days=7, acknowledge=False, confirm=False
):
    scope = _scope(host, agent, workspace)
    try:
        with _policy(scope, edit=op != "status") as (file, policy):
            if op == "enable":
                if (
                    acknowledge is not True
                    or type(days) is not int
                    or not 1 <= days <= 30
                ):
                    raise ValueError(
                        "Acknowledge storage and provider context. Use 1–30 days."
                    )
                exe = _node(node)
                version = subprocess.check_output(
                    [exe, "--version"], env={}, cwd=file.parent, timeout=3, text=True
                ).strip()
                if not re.fullmatch(r"v(24|25|26)\.\d+\.\d+", version):
                    raise ValueError("Use Node 24 through 26")
                policy = dict(
                    v=1, scope=scope, enabled=True, days=days, node=exe, worker=ARTIFACT
                )
                _launch(policy, dict(op="status", operator=True))
                _save(file, policy)
                return dict(enabled=True, days=days, worker=ARTIFACT, version=version)
            if op == "disable":
                if policy:
                    policy["enabled"] = False
                    _save(file, policy)
                return dict(enabled=False)
            if op == "clear" and confirm is not True:
                raise ValueError("Confirm deletion of this scope")
            if op not in ("clear", "status"):
                raise ValueError("Unknown operation")
            if not policy:
                return dict(enabled=False, count=0)
            result = _launch(policy, dict(op=op, operator=True, confirm=confirm))
            return {
                k: v for k, v in result.items() if k in ("count", "deleted", "expired")
            } | dict(enabled=policy["enabled"], days=policy["days"])
    except FileNotFoundError:
        if op == "status":
            root, key = _location(scope)
            if not (root / (key + ".json")).exists():
                return dict(enabled=False, count=0)
        raise


def main():
    cli = argparse.ArgumentParser(
        description=(
            "Manage one local, owner-only Claude-Mem namespace. Stored notes are unencrypted. "
            "Recalled text can reach the host's model provider."
        )
    )
    cli.add_argument("op", choices=["enable", "disable", "clear", "status"])
    cli.add_argument("--host", required=True)
    cli.add_argument("--workspace", type=Path, required=True)
    cli.add_argument("--agent", required=True)
    cli.add_argument(
        "--node",
        type=Path,
        help="Trusted absolute Node executable. Required when enabling.",
    )
    cli.add_argument("--days", type=int, default=7)
    cli.add_argument(
        "--acknowledge",
        action="store_true",
        help="Permit automatic local capture and forwarding relevant notes to the model provider.",
    )
    cli.add_argument(
        "--confirm",
        action="store_true",
        help="Clear this scope's stored decisions. Native history and backups are unaffected.",
    )
    args = cli.parse_args()
    try:
        print(json.dumps(operate(**vars(args)), sort_keys=True))
    except (
        OSError,
        TypeError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as error:
        cli.exit(
            1,
            (
                str(error)
                if isinstance(error, ValueError) and type(error) is ValueError
                else "Local memory operation failed."
            )
            + "\n",
        )


if __name__ == "__main__":
    main()
