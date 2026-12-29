"""Working on remote servers over SSH, on the hosts the user opened."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional, Tuple

from agent.guest.contacts import is_admin_turn
from agent.permission import READ_ONLY, check_tool_call
from agent.permission.policy import read_only_git_env
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.bash import exit_codes
from agent.tools.bash.bash import Bash
from agent.tools.bash.decode import decode_output
from agent.tools.ssh import audit, transport
from agent.tools.ssh.hosts import Host, visible_hosts
from agent.tools.utils.diff import generate_diff_string, looks_like_line_numbered_block
from agent.tools.utils.truncate import DEFAULT_MAX_BYTES, DEFAULT_MAX_LINES, truncate_tail

ACTIONS = ("exec", "read", "write", "edit")
FILE_TIMEOUT = 60
EDIT_MAX_BYTES = 512 * 1024

# Each script is a single line, and takes the host's workdir as $1.
_START = (
    'unset CDPATH; d=$1; case $d in "~") d=$HOME;; "~/"*) d=$HOME/${d#"~/"};; esac; '
    'if [ -n "$d" ]; then cd "$d" || exit 125; fi; '
)
# bash where the host has it, since that is what models write for.
_EXEC = _START + 'if command -v bash >/dev/null 2>&1; then exec bash -c "$2"; else exec sh -c "$2"; fi'

# $2 is the path. "./" keeps a name that starts with a dash from being an option.
_PATH = _START + (
    'p=$2; case $p in "~/"*) p=$HOME/${p#"~/"};; /*) ;; *) p=./$p;; esac; '
    'if [ -d "$p" ]; then echo "$2 is a directory" >&2; exit 1; fi; '
)
_EXISTING = _PATH + 'if [ ! -f "$p" ]; then echo "$2: no such regular file" >&2; exit 1; fi; '
_READABLE = _EXISTING + '[ -r "$p" ] || { echo "$2: permission denied" >&2; exit 1; }; '
# $3: first line, $4: lines, $5: bytes
_READ = _READABLE + 'tail -n "+$3" "$p" | head -n "$4" | head -c "$5"'
# $3: lines, $4: bytes, both counted from the end
_READ_END = _READABLE + 'tail -n "$3" "$p" | tail -c "$4"'
# $3: the largest file to load. The checksum comes first, so a change made while
# the file is sent is caught when it is written back.
_LOAD = _EXISTING + 'if [ $(wc -c < "$p") -gt "$3" ]; then echo "$2 is too large to edit" >&2; exit 1; fi; ' \
    'cksum < "$p" && cat "$p"'
# $3: size, $4: checksum the file must still have, or empty. The upload is
# complete and checked before the file is touched, so a lost connection cannot
# cut it short; writing into the file keeps its owner, mode and links.
_SAVE = _PATH + (
    't=$(mktemp) || exit 1; trap \'rm -f "$t"\' EXIT; cat > "$t" || exit 1; '
    'if [ $(wc -c < "$t") -ne "$3" ]; then echo "the upload was cut short, nothing was written" >&2; exit 1; fi; '
    'if [ -n "$4" ] && [ "$(cksum < "$p")" != "$4" ]; then '
    'echo "$2 changed on the host in the meantime, nothing was written; read it again" >&2; exit 1; fi; '
    'case $p in */*) mkdir -p "${p%/*}/" || exit 1;; esac; '
    'cat "$t" > "$p"'
)


class _Failure(Exception):
    """A call that did not do what was asked; the text is for the model."""

    def __init__(self, message: str, outcome: str = "failed", exit_code: Optional[int] = None):
        super().__init__(message)
        self.outcome = outcome
        self.exit_code = exit_code


class SSH(BaseTool):
    name: str = "ssh"
    description: str = (
        "Work on a remote server the user has set up, over SSH. exec runs a shell command there; read, write "
        "and edit work on a text file there. Use this instead of running ssh in bash for these hosts. Relative "
        "paths and commands start in the host's configured directory, or the remote home. Each call is a new "
        "shell: cd and variables do not carry over, and nothing can be typed into it, so use non-interactive "
        "flags. These are real servers: before restarting services, deleting or changing configuration, say "
        "what you will do on which host, unless the user asked for exactly that. Never ask for passwords or keys."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "host": {"type": "string", "description": "The server to work on."},
            "action": {"type": "string", "enum": list(ACTIONS)},
            "command": {"type": "string", "description": "exec: the shell command."},
            "timeout": {"type": "integer", "description": f"exec: seconds to wait, default {Bash.DEFAULT_TIMEOUT}, "
                        f"at most {Bash.MAX_TIMEOUT}."},
            "path": {"type": "string", "description": "read / write / edit: the file on the server."},
            "offset": {"type": "integer", "description": "read: first line, from 1; negative reads that many "
                       "lines from the end, e.g. -200 for the end of a log."},
            "limit": {"type": "integer", "description": f"read: number of lines, at most {DEFAULT_MAX_LINES}."},
            "content": {"type": "string", "description": "write: the whole new content; replaces the file."},
            "oldText": {"type": "string", "description": "edit: text to replace, exactly as in the file, "
                        "and found only once."},
            "newText": {"type": "string", "description": "edit: the text to put in its place."},
        },
        "required": ["host", "action"],
    }
    # Logs and files on a server hold text that strangers wrote.
    external_content: bool = True

    # -- who may use it --------------------------------------------------------

    def _by_admin(self) -> bool:
        """Only for the owner. A sub agent has no turn of its own that could
        tell, so it does not get the tool."""
        return is_admin_turn(getattr(getattr(self, "context", None), "_current_context", None))

    def is_available(self) -> bool:
        try:
            return self._by_admin() and bool(visible_hosts())
        except Exception:
            return False

    def get_json_schema(self) -> dict:
        """The hosts as they are configured now, with what each one allows."""
        hosts = visible_hosts()
        lines = [f"{h.name} ({h.access})" + (f": {h.description}" if h.description else "") for h in hosts]
        host = {
            "type": "string",
            "enum": [h.name for h in hosts],
            "description": "The server to work on. " + "; ".join(lines),
        }
        parameters = {**self.params, "properties": {**self.params["properties"], "host": host}}
        return {"name": self.name, "description": self.description, "parameters": parameters}

    # -- calls -----------------------------------------------------------------

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        if not self._by_admin():
            return ToolResult.fail("Error: remote servers are only available to the owner of this CowAgent.")
        hosts = {h.name: h for h in visible_hosts()}
        host = hosts.get(args.get("host"))
        if host is None:
            return ToolResult.fail(
                f"Error: unknown host {args.get('host')!r}. Available: {', '.join(hosts) or 'none'}. "
                "The user can add hosts under tools.ssh.hosts in config.json."
            )
        action = args.get("action")
        if action not in ACTIONS:
            return ToolResult.fail(f"Error: action must be one of {', '.join(ACTIONS)}.")
        subject = args.get("command" if action == "exec" else "path")
        if not isinstance(subject, str) or not subject.strip() or "\0" in subject:
            return ToolResult.fail(f"Error: {action} needs a {'command' if action == 'exec' else 'path'}.")

        started = time.monotonic()
        outcome, exit_code = "failed", None
        try:
            self._check_access(host, action, args)
            result, exit_code = getattr(self, f"_do_{action}")(host, subject, args)
            outcome = "ok"
            return ToolResult.success(result)
        except _Failure as failure:
            outcome, exit_code = failure.outcome, failure.exit_code
            return ToolResult.fail(f"[{host.name}] {failure}")
        finally:
            audit.record(host.name, action, subject, outcome, time.monotonic() - started, exit_code)

    @staticmethod
    def _check_access(host: Host, action: str, args: Dict[str, Any]) -> None:
        """The host's own limit, on top of the session's permission mode, which
        the agent loop has already checked."""
        if not host.read_only:
            return
        decision = check_tool_call(READ_ONLY, "ssh", args)
        if not decision.allowed:
            detail = decision.reason.partition("\n\n")[0].partition(": ")[2]
            raise _Failure(
                f"This host is set to read-only, so the {action} did not run: {detail} Do not look for a way "
                "around it. If the change is needed, tell the user; they can set the host's access to "
                "full-access in config.json.", "refused")

    def _run(self, host: Host, script: str, args: Tuple[str, ...], timeout: float,
             stdin: Optional[bytes] = None, progress: bool = False) -> transport.Outcome:
        """The finished script, whatever its exit code; a call that did not get
        that far raises."""
        try:
            done = transport.run(
                host.target, script, (host.workdir,) + args, stdin=stdin, timeout=timeout,
                is_cancelled=self.is_cancelled, on_progress=self.report_progress if progress else None,
            )
        except transport.Cancelled:
            raise _Failure("Stopped by the user. What was already started on the host may still be running.",
                           "cancelled")
        except transport.TimedOut as e:
            if not e.partial.started:
                raise _Failure(f"No connection within {timeout} seconds.", "timeout")
            output = _joined(e.partial)
            raise _Failure(
                f"Timed out after {timeout} seconds. The command may still be running on the host."
                + (f"\n\nOutput before the timeout:\n{output}" if output else ""), "timeout")
        except FileNotFoundError:
            raise _Failure("The OpenSSH client (ssh) is not installed on the machine CowAgent runs on.")
        except OSError as e:
            raise _Failure(f"Could not start ssh: {e}")
        if not done.started:
            raise _Failure(_connection_error(host, decode_output(done.stderr).strip()), "unreachable")
        return done

    def _run_file(self, host: Host, script: str, args: Tuple[str, ...], stdin: Optional[bytes] = None) -> bytes:
        done = self._run(host, script, args, FILE_TIMEOUT, stdin)
        if done.returncode != 0:
            raise _Failure(decode_output(done.stderr).strip() or f"Exited with code {done.returncode}.",
                           exit_code=done.returncode)
        return done.stdout

    # -- actions ---------------------------------------------------------------

    def _do_exec(self, host: Host, command: str, args: Dict[str, Any]):
        timeout = args.get("timeout")
        timeout = Bash.DEFAULT_TIMEOUT if timeout is None else timeout
        if not 0 < timeout <= Bash.MAX_TIMEOUT:
            raise _Failure(f"timeout must be between 1 and {Bash.MAX_TIMEOUT} seconds. Start longer work in the "
                           "background on the host, with its output in a file.")
        warning = Bash._get_safety_warning(self, command)
        if warning:
            raise _Failure(f"Safety Warning: {warning}. It did not run. Ask the user to do this themselves.",
                           "refused")
        script = _EXEC
        if host.read_only or self._session_read_only():
            env = " ".join(f"{key}={value}" for key, value in read_only_git_env({}).items())
            script = f"export {env}; {script}"
        done = self._run(host, script, (command,), timeout, progress=True)
        output = _joined(done) or "(no output)"
        failed, note = exit_codes.interpret(command, done.returncode)
        if failed:
            lost = " (the connection may have been lost)" if done.returncode == 255 else ""
            raise _Failure(f"{output}\n\nCommand exited with code {done.returncode}{lost}",
                           exit_code=done.returncode)
        if note:
            output += f"\n\n[Exit code {done.returncode}: {note}]"
        return {"host": host.name, "output": output, "exit_code": done.returncode}, done.returncode

    def _session_read_only(self) -> bool:
        return self.context.effective_permission_mode() == READ_ONLY

    def _do_read(self, host: Host, path: str, args: Dict[str, Any]):
        offset = args.get("offset") or 1
        limit = args.get("limit") or DEFAULT_MAX_LINES
        if limit < 0:
            raise _Failure("limit must be a positive number.")
        limit = min(limit, DEFAULT_MAX_LINES)
        result = {"host": host.name, "path": path}
        # One byte and one line more than is shown, to tell whether there is more.
        size = str(DEFAULT_MAX_BYTES + 1)
        if offset < 0:
            data = self._run_file(host, _READ_END, (path, str(min(-offset, limit)), size))
        else:
            data = self._run_file(host, _READ, (path, str(offset), str(limit + 1), size))
        if b"\0" in data:
            raise _Failure(f"{path} is a binary file.")
        cut = len(data) > DEFAULT_MAX_BYTES
        if offset < 0:
            if cut:
                # Start at a whole line; one line longer than the limit starts mid-way.
                data = data[data.find(b"\n", 0, -1) + 1 or 1:]
                result["note"] = "Cut at the size limit: the first of these lines are missing."
            result["content"] = data.decode("utf-8", errors="replace")
            return result, 0
        lines = data[:DEFAULT_MAX_BYTES].split(b"\n")
        lines = [line + b"\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])
        more = cut or len(lines) > limit
        if cut and len(lines) > 1 and not lines[-1].endswith(b"\n"):
            lines.pop()  # Shown whole by the next read.
        lines = lines[:limit]
        result["content"] = b"".join(lines).decode("utf-8", errors="replace")
        if more:
            result["note"] = f"There is more: continue with offset={offset + len(lines)}."
        return result, 0

    def _do_write(self, host: Host, path: str, args: Dict[str, Any]):
        content = args.get("content")
        if not isinstance(content, str):
            raise _Failure("write needs content.")
        if looks_like_line_numbered_block(content):
            raise _Failure("content has the '12|' line numbers that the read tool shows. Leave them out.")
        size = self._save(host, path, content.encode("utf-8"))
        return {"host": host.name, "path": path, "message": f"Wrote {size} bytes to {path}"}, 0

    def _do_edit(self, host: Host, path: str, args: Dict[str, Any]):
        old, new = args.get("oldText"), args.get("newText")
        if not isinstance(old, str) or not old or not isinstance(new, str):
            raise _Failure("edit needs oldText and newText.")
        checksum, _, data = self._run_file(host, _LOAD, (path, str(EDIT_MAX_BYTES))).partition(b"\n")
        try:
            before = data.decode("utf-8")
        except UnicodeDecodeError:
            raise _Failure(f"{path} is not UTF-8 text, so it was left unchanged.")
        if "\r\n" in before:
            old, new = (text.replace("\r\n", "\n").replace("\n", "\r\n") for text in (old, new))
        count = before.count(old)
        if count != 1:
            raise _Failure(f"oldText was not found in {path}. It must match exactly, whitespace included."
                           if count == 0 else
                           f"oldText is in {path} {count} times. Give more of the text around it.")
        after = before.replace(old, new)
        if after == before:
            raise _Failure("oldText and newText are the same.")
        self._save(host, path, after.encode("utf-8"), checksum.decode("ascii", errors="replace"))
        diff = generate_diff_string(before.replace("\r\n", "\n"), after.replace("\r\n", "\n"))
        return {"host": host.name, "path": path, "message": f"Replaced text in {path}", "diff": diff["diff"]}, 0

    def _save(self, host: Host, path: str, data: bytes, checksum: str = "") -> int:
        self._run_file(host, _SAVE, (path, str(len(data)), checksum), stdin=data)
        return len(data)


def _joined(done: transport.Outcome) -> str:
    """stdout, then stderr, cut to what a tool result holds with the end kept."""
    text = decode_output(done.stdout, cut=True)
    shown = truncate_tail(text)
    output = shown.content.rstrip("\n")
    if shown.truncated or done.dropped:
        output = ("[Only the end of the output is shown. Filter it on the host, or write it to a file there "
                  f"and read that.]\n{output}")
    errors = truncate_tail(decode_output(done.stderr, cut=True).strip(), max_bytes=DEFAULT_MAX_BYTES // 5).content
    if errors:
        output = f"{output}\n[stderr]\n{errors}" if output else errors
    return output


def _connection_error(host: Host, detail: str) -> str:
    message = f"Could not connect: {detail or 'ssh gave no reason'}"
    if "Host key verification failed" in detail or "host key is known" in detail:
        message += (f"\n\nThe host's key has not been accepted on this machine, or it changed. Ask the user to run "
                    f"`ssh {host.target}` in a terminal and check the key. Do not turn the check off.")
    elif "Permission denied" in detail:
        message += (f"\n\nOnly key or agent login works here. Ask the user to make `ssh {host.target}` work without "
                    "a password. Do not ask for the password.")
    return message
