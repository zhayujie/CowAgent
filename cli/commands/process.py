"""cow start/stop/restart/status/logs - Process management commands."""

import os
import sys
import subprocess
import time
from typing import List, Optional

import click

from cli.utils import (
    _ensure_project_on_path,
    get_data_root,
    get_project_root,
    load_config_json,
    with_env_settings,
)

_IS_WIN = sys.platform == "win32"


def _configured_channels() -> List[str]:
    channel = with_env_settings(load_config_json()).get("channel_type", "")
    if isinstance(channel, str):
        names = [c.strip() for c in channel.split(",") if c.strip()]
    elif isinstance(channel, (list, tuple)):
        names = [str(c).strip() for c in channel if str(c).strip()]
    else:
        names = []
    return names


def _is_terminal_only() -> bool:
    """Whether terminal is the only configured channel.

    Terminal needs an interactive stdin/tty, which is incompatible with the
    background daemon mode (stdout/stdin detached). When terminal is the only
    channel, `start` must run in the foreground so it can own the tty.
    """
    return _configured_channels() == ["terminal"]


def _get_pid_file():
    return os.path.join(get_project_root(), ".cow.pid")


def _get_log_file():
    return os.path.join(get_data_root(), "nohup.out")


def _is_pid_alive(pid: int) -> bool:
    """Check whether a process is still running (cross-platform)."""
    if _IS_WIN:
        try:
            out = subprocess.check_output(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return str(pid) in out.decode(errors="ignore")
        except Exception:
            return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except ProcessLookupError:
            return False


def _kill_pid(pid: int, force: bool = False):
    """Terminate a process by PID (cross-platform)."""
    if _IS_WIN:
        cmd = ["taskkill"]
        if force:
            cmd.append("/F")
        cmd.extend(["/PID", str(pid)])
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.SubprocessError):
            # A taskkill that cannot run or will not finish must not wedge
            # `stop` -- the liveness loop below decides what actually happened.
            pass
    else:
        import signal
        sig = signal.SIGKILL if force else signal.SIGTERM
        os.kill(pid, sig)


def _read_pid() -> Optional[int]:
    pid_file = _get_pid_file()
    if not os.path.exists(pid_file):
        return None
    try:
        with open(pid_file, "r") as f:
            pid = int(f.read().strip())
        if _is_pid_alive(pid):
            return pid
        os.remove(pid_file)
        return None
    except (ValueError, OSError):
        try:
            os.remove(pid_file)
        except OSError:
            pass
        return None


def _write_pid(pid: int):
    with open(_get_pid_file(), "w") as f:
        f.write(str(pid))


def _remove_pid():
    pid_file = _get_pid_file()
    if os.path.exists(pid_file):
        os.remove(pid_file)


@click.command()
@click.option("--foreground", "-f", is_flag=True, help="Run in foreground (don't daemonize)")
@click.option("--no-logs", is_flag=True, help="Don't tail logs after starting")
def start(foreground, no_logs):
    """Start CowAgent."""
    pid = _read_pid()
    if pid:
        click.echo(f"CowAgent is already running (PID: {pid}).")
        return

    root = get_project_root()
    app_py = os.path.join(root, "app.py")
    if not os.path.exists(app_py):
        click.echo("Error: app.py not found in project root.", err=True)
        sys.exit(1)

    python = sys.executable

    # Terminal-only setups need an interactive tty; force foreground so the
    # terminal channel can read stdin instead of fighting the shell over the tty.
    if not foreground and _is_terminal_only():
        foreground = True
        click.echo("Detected terminal-only channel, starting in foreground...")

    if foreground:
        click.echo("Starting CowAgent in foreground...")
        if _IS_WIN:
            sys.exit(subprocess.call([python, app_py], cwd=root))
        else:
            os.chdir(root)
            os.execv(python, [python, app_py])
    else:
        log_file = _get_log_file()
        click.echo("Starting CowAgent...")

        popen_kwargs = dict(cwd=root)
        if _IS_WIN:
            CREATE_NO_WINDOW = 0x08000000
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            )
        else:
            popen_kwargs["start_new_session"] = True

        with open(log_file, "a") as log:
            proc = subprocess.Popen(
                [python, app_py],
                # A terminal channel reads the caller's stdin.
                stdin=None if "terminal" in _configured_channels() else subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                **popen_kwargs,
            )
        _write_pid(proc.pid)
        click.echo(click.style(f"✓ CowAgent started (PID: {proc.pid})", fg="green"))
        click.echo(f"  Logs: {log_file}")

        if not no_logs:
            click.echo("  Press Ctrl+C to stop tailing logs.\n")
            _tail_log(log_file)


@click.command()
def stop():
    """Stop CowAgent."""
    pid = _read_pid()
    if not pid:
        click.echo("CowAgent is not running.")
        return

    click.echo(f"Stopping CowAgent (PID: {pid})...")
    try:
        _kill_pid(pid)
        for _ in range(30):
            time.sleep(0.1)
            if not _is_pid_alive(pid):
                break
        else:
            _kill_pid(pid, force=True)
    except PermissionError:
        click.echo(click.style(
            f"✗ No permission to stop PID {pid}; it was likely started by another user (try sudo).",
            fg="red",
        ))
        sys.exit(1)
    except (ProcessLookupError, OSError):
        pass

    _remove_pid()
    click.echo(click.style("✓ CowAgent stopped.", fg="green"))


@click.command()
@click.option("--no-logs", is_flag=True, help="Don't tail logs after restarting")
@click.pass_context
def restart(ctx, no_logs):
    """Restart CowAgent."""
    ctx.invoke(stop)
    time.sleep(1)
    ctx.invoke(start, no_logs=no_logs)


# Detached relay that survives the caller's process tree. Run via `python -c`
# with start_new_session=True so it keeps going after the agent's bash child
# (and the main app it kills) both die. Flow: self-check the new code FIRST
# (import app); abort without touching the old process if it fails. Only when
# the new code is loadable does it SIGTERM the old PID, wait for exit (SIGKILL
# fallback), then start a fresh app.py and write the pid.
_RELAY_SCRIPT = r"""
import os, sys, time, signal, subprocess

root, python, app_py, pid_file, log_file = sys.argv[1:6]
old_pid = int(sys.argv[6]) if len(sys.argv) > 6 and sys.argv[6] else 0


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def log(msg):
    try:
        with open(log_file, "a") as f:
            f.write("[self-restart] " + msg + "\n")
    except OSError:
        pass


# 0) Self-check: make sure the new code actually loads BEFORE killing anything.
# `import app` exercises top-level imports / syntax of the entry module. If it
# fails, abort and leave the running service untouched — never end up with the
# old process killed and the new one unable to start.
# A hung import (a top-level network call, a dependency waiting on something)
# must not leave the relay stuck forever, so it is bounded and aborts the same
# way a failing import does. The relay's stderr is discarded, so log it here.
try:
    check = subprocess.run(
        [python, "-c", "import app"], cwd=root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=60,
    )
except subprocess.TimeoutExpired:
    log("self-check timed out after 60s, aborting restart; service left running")
    sys.exit(1)
if check.returncode != 0:
    detail = (check.stdout or b"").decode("utf-8", "replace").strip()
    log("self-check FAILED, aborting restart; service left running:\n" + detail)
    sys.exit(1)
log("self-check passed")

# 1) Ask the old process to exit gracefully (its SIGTERM handler persists state).
if alive(old_pid):
    try:
        os.kill(old_pid, signal.SIGTERM)
    except OSError:
        pass
    # 2) Wait up to ~15s for it to go, then force-kill as a backstop.
    for _ in range(150):
        if not alive(old_pid):
            break
        time.sleep(0.1)
    else:
        try:
            os.kill(old_pid, signal.SIGKILL)
        except OSError:
            pass
        time.sleep(0.5)

# 3) Start a fresh instance, detached, logging to the same file.
with open(log_file, "a") as f:
    proc = subprocess.Popen(
        [python, app_py], cwd=root,
        stdout=f, stderr=f, start_new_session=True,
    )
with open(pid_file, "w") as f:
    f.write(str(proc.pid))
log("restarted, new pid=" + str(proc.pid))
"""


@click.command(name="self-restart", hidden=True)
def self_restart():
    """Restart from inside the running agent (detached; survives parent death).

    Intended to be invoked by the agent itself (e.g. via bash after editing its
    own code), not by users — so it is hidden from `cow help`. Unlike `restart`,
    the actual stop+start runs in a detached relay process that outlives the
    agent's bash child, which would otherwise die together with the main app it
    kills.
    """
    if _IS_WIN:
        click.echo("self-restart is not supported on Windows; use `cow restart`.", err=True)
        sys.exit(1)

    root = get_project_root()
    app_py = os.path.join(root, "app.py")
    if not os.path.exists(app_py):
        click.echo("Error: app.py not found in project root.", err=True)
        sys.exit(1)

    python = sys.executable
    pid = _read_pid() or 0

    subprocess.Popen(
        [
            python, "-c", _RELAY_SCRIPT,
            root, python, app_py, _get_pid_file(), _get_log_file(), str(pid),
        ],
        cwd=root,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    click.echo(click.style(
        "✓ Restart scheduled. The service will stop and come back in a few seconds.",
        fg="green",
    ))


def _pip_step_is_fatal(step, root: str, python: str, what: str) -> bool:
    """Whether a failed pip step left a service that can no longer start.

    `run.sh` installs with the `--break-system-packages` / `--ignore-installed`
    workarounds on PEP 668 and Debian systems and deliberately carries on past
    pip errors, while `cow update` runs a plain `pip install`. On those hosts
    the install fails on every update even though every dependency is already
    present, and the service starts fine without it -- so the exit status is
    not the question. Ask the one that matters: does `import app` still work?
    """
    if step.returncode == 0:
        return False
    if step.stdout:
        click.echo(step.stdout, err=True)
    from cli.update_service import self_check_app

    check = self_check_app(root, python)
    if check.returncode == 0:
        click.echo(click.style(
            f"Warning: {what} reported an error, but CowAgent still imports its "
            f"dependencies; continuing.", fg="yellow"), err=True)
        return False
    if check.stderr:
        click.echo(check.stderr, err=True)
    click.echo(f"Error: {what} failed and CowAgent can no longer import.", err=True)
    click.echo("Fix the error above and re-run `cow update`, or `cow start` to "
               "start anyway.", err=True)
    return True


@click.command()
@click.pass_context
def update(ctx):
    """Update CowAgent and restart."""
    from cli.update_service import is_managed, manage_url

    if is_managed():
        url = manage_url()
        click.echo("This install is updated by whoever runs it." + (f" Manage it at {url}" if url else ""), err=True)
        sys.exit(1)
    root = get_project_root()

    # 1. Stop service first so git pull won't conflict with running code
    ctx.invoke(stop)

    # 2. Git pull — same helper the Web console updater uses.
    from cli.update_service import run_git_pull

    if os.path.isdir(os.path.join(root, ".git")):
        click.echo("Pulling latest code...")
        pull = run_git_pull(root)
        if pull.returncode != 0:
            if pull.stdout:
                click.echo(pull.stdout, err=True)
            click.echo("Error: git pull failed.", err=True)
            sys.exit(1)
    else:
        click.echo("Not a git repository, skipping code update.")

    python = sys.executable
    req_file = os.path.join(root, "requirements.txt")

    if _IS_WIN:
        # On Windows, `cow.exe` (this process) locks the exe file, so
        # `pip install -e .` fails with WinError 5.  Write a small .bat
        # helper that waits for cow.exe to exit, then installs & starts.
        bat = os.path.join(root, "_cow_update.bat")
        lines = [
            "@echo off",
            "chcp 65001 >nul",
            "echo Waiting for cow.exe to exit...",
            "timeout /t 3 /nobreak >nul",
        ]
        if os.path.exists(req_file):
            lines.append('echo Installing dependencies...')
            lines.append(f'"{python}" -m pip install -r requirements.txt -q')
        lines += [
            "echo Reinstalling cow CLI...",
            f'"{python}" -m pip install -e . -q',
            "echo Starting CowAgent...",
            f'"{python}" -m cli.cli start --no-logs',
            "echo.",
            "echo Update complete. You can close this window.",
            "pause >nul",
            "del \"%~f0\"",
        ]
        with open(bat, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

        subprocess.Popen(
            ["cmd.exe", "/c", "start", "CowAgent Update", "/wait", bat],
            cwd=root,
        )
        click.echo(click.style(
            "✓ Update script launched. Please follow the new window for progress.",
            fg="green"))
    else:
        # 3. Install dependencies. Same helpers the Web console updater uses, so
        # both entry points read the exit status the same way; a bare
        # `subprocess.call` dropped it and carried on to start a service that
        # could no longer import its own dependencies.
        from cli.update_service import install_editable, install_requirements

        if os.path.exists(req_file):
            click.echo("Installing dependencies...")
            deps = install_requirements(root, python, quiet=True)
            if _pip_step_is_fatal(deps, root, python, "dependency install"):
                sys.exit(1)
        click.echo("Reinstalling cow CLI...")
        editable = install_editable(root, python, quiet=True)
        if _pip_step_is_fatal(editable, root, python, "CLI reinstall"):
            sys.exit(1)

        # 4. Start service
        click.echo("")
        time.sleep(1)
        ctx.invoke(start, no_logs=False)


@click.command()
def status():
    """Show CowAgent running status."""
    from cli import __version__
    from cli.utils import load_config_json, get_cli_language, get_project_root

    # get_cli_language() calls ensure_sys_path(), which adds the project root
    # to sys.path. Import `common` only AFTER that, otherwise it fails with
    # ModuleNotFoundError when `cow` runs from outside the project dir.
    get_cli_language()  # resolve cow_lang so i18n.t reflects config
    from common import i18n
    _t = i18n.t

    pid = _read_pid()
    if pid:
        click.echo(click.style(f"● CowAgent is running (PID: {pid})", fg="green"))
    else:
        click.echo(click.style("● CowAgent is not running", fg="red"))

    click.echo(_t(f"  版本: v{__version__}", f"  Version: v{__version__}"))

    # Project path bound to this `cow` CLI — disambiguates which checkout the
    # command actually controls when the user has multiple clones.
    project_root = get_project_root()
    click.echo(_t(f"  路径: {project_root}", f"  Path: {project_root}"))

    cfg = with_env_settings(load_config_json())
    if cfg:
        channel = cfg.get("channel_type", "unknown")
        if isinstance(channel, list):
            channel = ", ".join(channel)
        click.echo(_t(f"  通道: {channel}", f"  Channel: {channel}"))
        click.echo(_t(f"  模型: {cfg.get('model', 'unknown')}", f"  Model: {cfg.get('model', 'unknown')}"))
        mode = "Chat" if cfg.get("agent") is False else "Agent"
        click.echo(_t(f"  模式: {mode}", f"  Mode: {mode}"))
        lang_label = "中文" if i18n.get_language() == "zh" else "English"
        click.echo(_t(f"  语言: {lang_label}", f"  Language: {lang_label}"))


@click.command()
@click.option("--follow", "-f", is_flag=True, help="Follow log output")
@click.option("--lines", "-n", default=50, help="Number of lines to show")
def logs(follow, lines):
    """View CowAgent logs."""
    log_file = _get_log_file()
    if not os.path.exists(log_file):
        click.echo("No log file found.")
        return

    if follow:
        _tail_log(log_file, lines)
    else:
        _print_last_lines(log_file, lines)


def _print_last_lines(file_path: str, n: int = 50):
    """Print the last N lines of a file (cross-platform)."""
    _ensure_project_on_path()
    from common.utils import tail_lines

    try:
        for line in tail_lines(file_path, n):
            click.echo(line, nl=False)
    except Exception as e:
        click.echo(f"Error reading log file: {e}", err=True)


def _tail_log(log_file: str, lines: int = 50):
    """Follow log file output. Blocks until Ctrl+C (cross-platform)."""
    _print_last_lines(log_file, lines)

    try:
        with open(log_file, "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)
            while True:
                line = f.readline()
                if line:
                    click.echo(line, nl=False)
                else:
                    time.sleep(0.3)
    except KeyboardInterrupt:
        pass
