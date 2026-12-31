"""
Bash tool - Execute bash commands
"""

import os
import re
import signal
import sys
import subprocess
import tempfile
import threading
import time
from contextlib import suppress
from typing import Dict, Any, Tuple

from agent.security.mxc import SandboxRefused, refused
from agent.tools.base_tool import BaseTool, ToolResult
from agent.tools.bash import background, exit_codes
from agent.tools.bash.decode import decode_output
from agent.tools.utils.credentials import DENIED_MESSAGE, names_credential_path
from agent.tools.utils.script_env import script_env
from agent.tools.utils.truncate import truncate_tail, format_size, DEFAULT_MAX_LINES, DEFAULT_MAX_BYTES
from common.log import logger
from common.utils import expand_path
from common.deployment import is_desktop


class _Cancelled(Exception):
    """Raised inside the wait loop when the user cancelled the run."""


class Bash(BaseTool):
    """Tool for executing bash commands"""

    _IS_WIN = sys.platform == "win32"
    _PROGRESS_MAX_BYTES = 4 * 1024
    _PROGRESS_INTERVAL = 0.5
    # Short stderr section appended to a successful command's stdout.
    _STDERR_SECTION_LINES = 20
    _STDERR_SECTION_BYTES = 2 * 1024
    # cmd.exe command line limit is ~8191 chars; rewrite python -c above this.
    _WIN_CMD_SAFE_LEN = 7000
    # A command that finishes early returns early, so a generous default costs
    # nothing and spares the model a retry on every install or build. MAX is
    # the ceiling for waiting on a result; a long-lived process is a different
    # thing and goes to run_in_background.
    DEFAULT_TIMEOUT = 120
    MAX_TIMEOUT = 600

    name: str = "bash"
    description: str = f"""Execute a {'command' if _IS_WIN else 'bash command'} in the current working directory. Returns stdout and stderr. Output is truncated to last {DEFAULT_MAX_LINES} lines or {DEFAULT_MAX_BYTES // 1024}KB (whichever is hit first). If truncated, full output is saved to a temp file. To wait for something and then act on it, use the task tool (or the scheduler for checks repeated over a long period), not a detached shell loop.
{'''
PLATFORM: Windows (cmd.exe), not Bash, WSL, PowerShell, or Windows Terminal. Use cmd.exe syntax: double quotes (single quotes are literal), `>nul 2>&1` instead of `/dev/null`, `&&` instead of `;`, and `findstr /I "pattern"` without grep-style `-i`/`-e` flags. Do not invoke `bash script.sh` or use Unix-only commands such as grep, head, tail, sed, or awk. Use the search_files tool for file/content search and Python for portable scripting.
''' if _IS_WIN else ''}
ENVIRONMENT: All API keys from env_config are auto-injected. Use $VAR_NAME directly.

SAFETY:
- Freely create/modify/delete files within the workspace
- For destructive commands out of workspace ({{cwd}}), explain and confirm first"""

    params: dict = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Bash command to execute. Omit when reading from or killing a background command."
            },
            "timeout": {
                "type": "integer",
                "description": f"Seconds to wait, default {DEFAULT_TIMEOUT}, max {MAX_TIMEOUT}. The call returns as soon as the command finishes, so a high value never costs waiting time - set it generously for installs and local builds instead of risking a timeout."
            },
            "run_in_background": {
                "type": "boolean",
                "description": "Start the command and return immediately with a bash_id instead of waiting. Use this ONLY for a long-lived process that is meant to keep running, such as a server. It does not report back on its own. A command that is only slow should use a larger timeout rather than set this parameter, so its output comes back in the same call. No need to add '&' yourself. Background jobs keep running after the task ends unless you kill them."
            },
            "bash_id": {
                "type": "string",
                "description": "Read whatever a background command has printed since you last looked. Pass this instead of command."
            },
            "kill": {
                "type": "boolean",
                "description": "With bash_id, stop that background command."
            }
        },
        "required": []
    }

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.cwd = self.config.get("cwd", os.getcwd())
        # Ensure working directory exists
        if not os.path.exists(self.cwd):
            os.makedirs(self.cwd, exist_ok=True)
        self.default_timeout = self.config.get("timeout", self.DEFAULT_TIMEOUT)
        # Enable safety mode by default (can be disabled in config)
        self.safety_mode = self.config.get("safety_mode", True)
        # Keep the template with the {cwd} placeholder so the description can be
        # re-rendered when the working directory changes (e.g. opening a project).
        self.windows_shell = self.config.get("windows_shell", "cmd")
        if self.windows_shell not in ("cmd", "pwsh"):
            logger.warning(
                "Invalid windows_shell %r; falling back to cmd", self.windows_shell
            )
            self.windows_shell = "cmd"
            self.config["windows_shell"] = "cmd"
        self._shell_changed = False
        self._description_template = type(self).description
        self._render_shell_description()
        # Desktop runs on the user's own machine (often non-technical users),
        # so require explicit confirmation for destructive ops outside the workspace.
        if is_desktop():
            self._description_template = self._description_template.replace(
                "- For destructive commands out of workspace ({cwd}), explain and confirm first",
                "- For delete or destructive operations on files out of workspace ({cwd}), "
                "be cautious and confirm with the user before executing, unless the user explicitly requested it",
            )
        # Show the concrete workspace path so the model knows what "the workspace" is
        self.description = self._description_template.replace("{cwd}", self.cwd)

    def _render_shell_description(self):
        if not self._IS_WIN:
            return

        if self.windows_shell == "pwsh":
            platform = (
                "PLATFORM: Windows (PowerShell 7 / pwsh). Use PowerShell syntax: "
                "$env:NAME for environment variables, single or double quoted strings, "
                "$null for redirection, and Select-String for text search. Do not use "
                "cmd %VAR%, >nul, or Unix-only commands. Commands run without a profile, "
                "with UTF-8 output and $ErrorActionPreference='Stop'; cmdlet errors stop "
                "execution and return a nonzero exit code. Native process failures return "
                "their exit code.\n"
            )
            self._description_template = self._description_template.replace(
                "Use $VAR_NAME directly.", "Use $env:VAR_NAME."
            )
        else:
            platform = (
                "PLATFORM: Windows (cmd.exe), not Bash, WSL, PowerShell, or Windows Terminal. "
                "Use cmd.exe syntax: double quotes (single quotes are literal), `>nul 2>&1` "
                "instead of `/dev/null`, `&&` instead of `;`, and `findstr /I \"pattern\"` "
                "without grep-style `-i`/`-e` flags. Do not invoke `bash script.sh` or use "
                "Unix-only commands such as grep, head, tail, sed, or awk. Use the "
                "search_files tool for file/content search and Python for portable scripting.\n"
            )

        if re.search(r"PLATFORM: Windows.*?\n", self._description_template):
            self._description_template = re.sub(
                r"PLATFORM: Windows.*?\n", lambda _match: platform,
                self._description_template,
            )
        else:
            self._description_template = self._description_template.replace(
                "ENVIRONMENT:", platform + "ENVIRONMENT:", 1
            )
        self._description_template = self._description_template.replace(
            "Execute a bash command", "Execute a command"
        )

    def runtime_shell_notice(self):
        """Return a notice for PowerShell or a shell change, not default CMD."""
        if not self._IS_WIN:
            return ""
        changed = self._shell_changed
        self._shell_changed = False
        if self.windows_shell == "cmd" and not changed:
            return ""
        if self.windows_shell == "pwsh":
            notice = ("CURRENT COMMAND ENVIRONMENT: bash executes PowerShell 7 (pwsh). "
                      "Use $env:NAME for environment variables, never %NAME%.")
            if changed:
                notice += (" Earlier CMD commands in this conversation belong to an old setting; "
                           "generate all new commands using PowerShell syntax.")
            return notice
        return ("CURRENT COMMAND ENVIRONMENT: bash executes Windows cmd.exe. "
                "Use %NAME% for environment variables, never $env:NAME. "
                "Earlier PowerShell commands in this conversation belong to an old setting; "
                "generate all new commands using CMD syntax.")

    def refresh_runtime_config(self):
        """Refresh at schema construction, so syntax and execution change together."""
        from config import conf
        selected = conf().get("tools", {}).get("bash", {}).get("windows_shell", "cmd")
        if selected not in ("cmd", "pwsh"):
            selected = "cmd"
        if selected == self.windows_shell:
            return
        self._shell_changed = True
        self.windows_shell = selected
        self.config["windows_shell"] = selected
        self._description_template = type(self).description
        self._render_shell_description()
        if is_desktop():
            self._description_template = self._description_template.replace(
                "- For destructive commands out of workspace ({cwd}), explain and confirm first",
                "- For delete or destructive operations on files out of workspace ({cwd}), be cautious and confirm with the user before executing, unless the user explicitly requested it",
            )
        self.description = self._description_template.replace("{cwd}", self.cwd)

    def set_cwd(self, cwd: str) -> None:
        """Retarget the working directory and re-render the description.

        Called when the session opens a project directory so both the execution
        cwd and the path shown in the tool description follow the project.
        """
        if not cwd:
            return
        self.cwd = cwd
        if not os.path.exists(self.cwd):
            try:
                os.makedirs(self.cwd, exist_ok=True)
            except Exception:
                pass
        template = getattr(self, "_description_template", None)
        if template:
            self.description = template.replace("{cwd}", self.cwd)

    def execute(self, args: Dict[str, Any]) -> ToolResult:
        """
        Execute a bash command
        
        :param args: Dictionary containing the command and optional timeout
        :return: Command output or error
        """
        command = (args.get("command") or "").strip()
        timeout = args.get("timeout")
        if timeout is None:
            # Models send an explicit null for an optional argument too.
            timeout = self.default_timeout
        run_in_background = bool(args.get("run_in_background", False))
        bash_id = (args.get("bash_id") or "").strip()

        # Reading from or killing a background command needs no command string.
        if bash_id:
            return self._background_followup(bash_id, bool(args.get("kill", False)))

        if not command:
            return ToolResult.fail("Error: command parameter is required")

        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            return ToolResult.fail(f"Error: timeout must be an integer, got: {timeout!r}")
        if timeout <= 0:
            return ToolResult.fail("Error: timeout must be a positive integer")
        if timeout > self.MAX_TIMEOUT:
            return ToolResult.fail(
                f"Error: timeout above {self.MAX_TIMEOUT}s is not allowed. "
                f"Use run_in_background=true for a command that runs this long."
            )

        # Security check: Prevent direct access to credential files and device directories
        if names_credential_path(command, self.cwd):
            return ToolResult.fail(DENIED_MESSAGE)

        # Optional safety check - only warn about extremely dangerous commands
        if self.safety_mode:
            warning = self._get_safety_warning(command)
            if warning:
                return ToolResult.fail(
                    f"Safety Warning: {warning}\n\nIf you believe this command is safe and necessary, please ask the user for confirmation first, explaining what the command does and why it's needed.")

        try:
            # Prepare environment with .env file variables
            env = os.environ.copy()

            # The console connection belongs to this process. A child inheriting
            # these would, if it started another instance, log in as the same
            # client and take the connection over.
            for _name in ("CLOUD_DEPLOYMENT_ID", "CLOUD_CLIENT_ID"):
                env.pop(_name, None)

            env.update(script_env(self.cwd))

            # Load environment variables from ~/.cow/.env if it exists
            env_file = expand_path("~/.cow/.env")
            dotenv_vars = {}
            if os.path.exists(env_file):
                try:
                    from dotenv import dotenv_values
                    dotenv_vars = {key: value for key, value in dotenv_values(env_file).items() if value is not None}
                    env.update(dotenv_vars)
                    logger.debug(f"[Bash] Loaded {len(dotenv_vars)} variables from {env_file}")
                except ImportError:
                    logger.debug("[Bash] python-dotenv not installed, skipping .env loading")
                except Exception as e:
                    logger.debug(f"[Bash] Failed to load .env: {e}")

            env.update(self._session_git_env(env))

            # getuid() only exists on Unix-like systems
            if hasattr(os, 'getuid'):
                logger.debug(f"[Bash] Process UID: {os.getuid()}")
            else:
                logger.debug(f"[Bash] Process User: {os.environ.get('USERNAME', os.environ.get('USER', 'unknown'))}")
            
            # Temp script written for long `python -c` commands (Windows only),
            # cleaned up after execution.
            temp_script_path = None

            # On Windows, convert $VAR references to %VAR% for cmd.exe
            user_command = command
            if self._IS_WIN:
                env["PYTHONIOENCODING"] = "utf-8"
                if self.windows_shell == "pwsh":
                    from agent.tools.bash.shell import prepare_pwsh
                    # Convert only known injected shorthand, not PowerShell locals.
                    for name in sorted(dotenv_vars, key=len, reverse=True):
                        command = re.sub(r'\$' + re.escape(name) + r'\b', lambda m, n=name: '$env:' + n, command)
                    user_command = command
                    command, temp_script_path = prepare_pwsh(command)
                else:
                    command = self._convert_env_vars_for_windows(command, dotenv_vars)
                    user_command = command
                # cmd.exe stops at the first line feed and at ~8191 chars, so
                # multi-line or long `python -c "..."` code is silently cut off.
                # Spill the inline code into a temp .py file instead.
                if self.windows_shell == "cmd" and (len(command) > self._WIN_CMD_SAFE_LEN or "\n" in command or "\r" in command):
                    command, temp_script_path = self._rewrite_python_c(command)
                if self.windows_shell == "cmd" and command and not command.strip().lower().startswith("chcp"):
                    command = f"chcp 65001 >nul 2>&1 & {command}"

            try:
                sandboxed = self._sandboxed(command, env)
            except SandboxRefused as e:
                if temp_script_path:
                    with suppress(OSError):
                        os.remove(temp_script_path)
                return ToolResult.fail(f"Error: {e}")

            if run_in_background:
                # Ownership of temp_script_path passes to the registry - the
                # process is still reading it, so it can only go once the job does.
                try:
                    extra = {"argv": sandboxed} if sandboxed else {}
                    job_id = background.start(command, self.cwd, env, temp_script_path, **extra)
                except Exception:
                    # The registry owns the spill only after a successful start.
                    if temp_script_path:
                        try:
                            os.remove(temp_script_path)
                        except OSError:
                            pass
                    raise
                return ToolResult.success({
                    "output": (
                        f"Started in background (bash_id: {job_id}). "
                        f"Read its output with bash(bash_id=\"{job_id}\"), "
                        f"stop it with bash(bash_id=\"{job_id}\", kill=true)."
                    ),
                    "bash_id": job_id,
                })

            files_before = self._snapshot_files(user_command)
            try:
                result = self._run_streaming(
                    sandboxed or command,
                    timeout,
                    env,
                    dotenv_vars,
                )
            except subprocess.TimeoutExpired as e:
                return ToolResult.fail(self._timeout_message(e, timeout, dotenv_vars))
            finally:
                if temp_script_path:
                    try:
                        os.remove(temp_script_path)
                    except OSError:
                        pass
            
            logger.debug(f"[Bash] Exit code: {result.returncode}")
            logger.debug(f"[Bash] Stdout length: {len(result.stdout)}")
            logger.debug(f"[Bash] Stderr length: {len(result.stderr)}")
            
            # Workaround for exit code 126 with no output. Not in MXC, where the retry
            # would replace the result with an error of the launcher.
            if not (self._IS_WIN and sandboxed) and isinstance(command, str) and result.returncode == 126 and not result.stdout and not result.stderr:
                logger.warning("[Bash] Exit 126 with no output - trying alternative execution method")
                # Try using argument list instead of shell=True
                import shlex
                try:
                    parts = shlex.split(command)
                    if len(parts) > 0:
                        logger.info(f"[Bash] Retrying with argument list: {parts[:3]}...")
                        raw = subprocess.run(
                            self._sandboxed(parts, env) or parts,
                            cwd=self.cwd,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=timeout,
                            env=env
                        )
                        from types import SimpleNamespace
                        retry_result = SimpleNamespace(
                            returncode=raw.returncode,
                            stdout=decode_output(raw.stdout),
                            stderr=decode_output(raw.stderr),
                        )
                        logger.debug(f"[Bash] Retry exit code: {retry_result.returncode}, stdout: {len(retry_result.stdout)}, stderr: {len(retry_result.stderr)}")
                        
                        # If retry succeeded, use retry result
                        if retry_result.returncode == 0 or retry_result.stdout or retry_result.stderr:
                            result = retry_result
                        else:
                            # Both attempts failed - check if this is openai-image-vision skill
                            if 'openai-image-vision' in command or 'vision.sh' in command:
                                # Create a mock result with helpful error message
                                from types import SimpleNamespace
                                result = SimpleNamespace(
                                    returncode=1,
                                    stdout='{"error": "图片无法解析", "reason": "该图片格式可能不受支持，或图片文件存在问题", "suggestion": "请尝试其他图片"}',
                                    stderr=''
                                )
                                logger.info("[Bash] Converted exit 126 to user-friendly image error message for vision skill")
                except Exception as retry_err:
                    logger.warning(f"[Bash] Retry failed: {retry_err}")

            # When the command succeeds with stdout, keep stdout as the output but
            # still report stderr: tools like pip, git and curl warn there while
            # exiting 0. The section is capped so a noisy command cannot bury stdout.
            if result.returncode == 0 and result.stdout.strip():
                output = result.stdout
                if result.stderr.strip():
                    section = truncate_tail(
                        result.stderr.strip(),
                        self._STDERR_SECTION_LINES,
                        self._STDERR_SECTION_BYTES,
                    )
                    output += ("\n[stderr]\n" if output.endswith("\n") else "\n\n[stderr]\n")
                    output += section.content
                    if section.truncated:
                        output += "\n\n[stderr truncated]"
            else:
                output = result.stdout
                if result.stderr:
                    output += "\n" + result.stderr

            output_text, details = self._truncate_output(output)

            # Check exit code
            is_error, note = ((result.returncode != 0, None) if self._IS_WIN and self.windows_shell == "pwsh"
                              else exit_codes.interpret(user_command, result.returncode))
            if is_error:
                output_text += f"\n\nCommand exited with code {result.returncode}"
                hint = ("PowerShell 7 syntax: use $env:NAME, $null, and Select-String; cmdlet errors stop execution."
                        if self._IS_WIN and self.windows_shell == "pwsh" else self._windows_failure_hint(user_command))
                if hint:
                    output_text += f"\n\n{hint}"
                if sandboxed and self._names_hidden_path(output, self.cwd):
                    output_text += (
                        "\n\nThis command ran in the OS sandbox, which hides credential files from shell "
                        "commands. Manage API keys with the env_config tool; do not try to read these "
                        "files another way."
                    )
                elif sandboxed and (re.search(r"Operation not permitted|Read-only file system", output)
                                    or refused(output)):
                    # cmd.exe does not say which path it was refused.
                    hides = " It also hides credential files." if self._IS_WIN else ""
                    output_text += (
                        "\n\nThis command ran in the OS sandbox of the session's permission mode, which blocks "
                        f"writes outside the writable directories and to protected files.{hides} Do not try to work "
                        "around it; tell the user what was blocked and that a wider permission mode is needed."
                    )
                return ToolResult.fail({
                    "output": output_text,
                    "exit_code": result.returncode,
                    "details": details if details else None
                })
            if note:
                output_text += f"\n\n[Exit code {result.returncode}: {note}]"

            payload = {}
            files = self._files_written(user_command, files_before)
            if files:
                payload["files_written"] = files
            payload.update({
                "output": output_text,
                "exit_code": result.returncode,
                "details": details if details else None
            })
            return ToolResult.success(payload)

        except _Cancelled:
            return ToolResult.fail("Command was stopped because the user cancelled the run.")
        except Exception as e:
            return ToolResult.fail(f"Error executing command: {str(e)}")

    def _timeout_message(self, expired: subprocess.TimeoutExpired, timeout: int, dotenv_vars: dict) -> str:
        """The timeout error, followed by what the command had printed: it shows
        how far the command got and what it was waiting for."""
        message = f"Error: Command timed out after {timeout} seconds"
        output = expired.output
        if expired.stderr:
            output += "\n" + expired.stderr
        if not output.strip():
            return message
        # Masked like the progress it was already streamed as.
        output_text, _ = self._truncate_output(self._redact_progress(output, dotenv_vars))
        return f"{message}\n\nOutput before the timeout:\n{output_text}"

    @staticmethod
    def _truncate_output(output: str) -> Tuple[str, dict]:
        """``output`` cut to the tool's limits, with a notice naming the log that
        keeps all of it, and the result details."""
        # Check if we need to save full output to temp file
        temp_file_path = None
        truncation = truncate_tail(output)

        if truncation.truncated:
            # Save full output to temp file. encoding='utf-8' is required:
            # the default text-mode encoding is the platform locale (e.g.
            # cp936/GBK on Chinese Windows), which raises UnicodeEncodeError
            # for output containing emoji or other non-locale characters and
            # would discard an otherwise successful command result.
            # newline='' writes the line breaks as the command printed
            # them; on Windows, text mode turns each CRLF into CR CR LF.
            with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.log', prefix='bash-', encoding='utf-8', newline='') as f:
                f.write(output)
                temp_file_path = f.name

        output_text = truncation.content or "(no output)"

        # Build result
        details = {}

        if truncation.truncated:
            details["truncation"] = truncation.to_dict()
            if temp_file_path:
                details["full_output_path"] = temp_file_path

            # Build notice
            start_line = truncation.total_lines - truncation.output_lines + 1
            end_line = truncation.total_lines

            if truncation.last_line_partial:
                # Edge case: last line alone > 30KB
                trimmed = output[:-1] if output.endswith('\n') else output
                last_line = trimmed.split('\n')[-1]
                last_line_size = format_size(len(last_line.encode('utf-8')))
                output_text += f"\n\n[Showing last {format_size(truncation.output_bytes)} of line {end_line} (line is {last_line_size}). Full output: {temp_file_path}]"
            elif truncation.truncated_by == "lines":
                output_text += f"\n\n[Showing lines {start_line}-{end_line} of {truncation.total_lines}. Full output: {temp_file_path}]"
            else:
                output_text += f"\n\n[Showing lines {start_line}-{end_line} of {truncation.total_lines} ({format_size(DEFAULT_MAX_BYTES)} limit). Full output: {temp_file_path}]"

        return output_text, details

    def _session_git_env(self, env: Dict[str, str]) -> Dict[str, str]:
        """git settings for a read-only session; empty in the other modes."""
        try:
            from agent.permission.policy import READ_ONLY, read_only_git_env

            agent = getattr(self, "context", None)
            if agent is not None and agent.effective_permission_mode() == READ_ONLY:
                return read_only_git_env(env)
        except Exception as e:
            logger.warning(f"[Bash] git settings skipped: {e}")
        return {}

    def _sandboxed(self, command, env):
        """``command`` wrapped in the OS sandbox when the user turned it on,
        else None to run it as before. Only MXC on Windows, which is turned on
        separately, stops a command from running (``SandboxRefused``)."""
        try:
            from agent.security import sandbox

            return sandbox.wrap(command, getattr(self, "context", None), cwd=self.cwd, env=env)
        except SandboxRefused:
            raise
        except Exception as e:
            logger.warning(f"[Bash] sandbox skipped: {e}")
            return None

    @staticmethod
    def _names_hidden_path(output: str, cwd: str) -> bool:
        try:
            from agent.security import sandbox

            return sandbox.mentions_hidden(output, cwd)
        except Exception:
            return False

    def _snapshot_files(self, command: str) -> dict:
        if not self.cwd:
            return {}
        try:
            from agent.protocol.artifact import snapshot_command_files
            return snapshot_command_files(command, self.cwd)
        except Exception as e:
            logger.debug(f"[Bash] file snapshot skipped: {e}")
            return {}

    def _files_written(self, command: str, before: dict) -> list:
        """User-facing files the command created or changed, so they surface as outputs."""
        if not self.cwd:
            return []
        try:
            from agent.protocol.artifact import files_changed_by_command
            return files_changed_by_command(command, self.cwd, before)
        except Exception as e:
            logger.debug(f"[Bash] changed-file scan skipped: {e}")
            return []

    def _background_followup(self, bash_id: str, want_kill: bool) -> ToolResult:
        """Read from, or kill, an already-running background command."""
        if want_kill:
            if background.kill(bash_id) is None:
                return ToolResult.fail(self._unknown_job_message(bash_id))
            return ToolResult.success({"output": f"Killed background command {bash_id}."})

        state = background.read(bash_id)
        if state is None:
            return ToolResult.fail(self._unknown_job_message(bash_id))

        output = state["output"] or "(no new output)"
        if state["dropped_bytes"]:
            output = (
                f"[{format_size(state['dropped_bytes'])} of earlier output dropped - "
                f"buffer keeps only the most recent]\n" + output
            )
        if state["running"]:
            status = f"\n\n[Still running, {state['elapsed']}s elapsed]"
        else:
            status = f"\n\n[Finished with exit code {state['exit_code']} after {state['elapsed']}s]"

        payload = {
            "output": output + status,
            "running": state["running"],
            "exit_code": state["exit_code"],
        }
        # A non-zero exit is a failure the model should react to, same as
        # foreground - but only once the process has actually finished.
        if not state["running"] and state["exit_code"] != 0:
            return ToolResult.fail(payload)
        return ToolResult.success(payload)

    @staticmethod
    def _unknown_job_message(bash_id: str) -> str:
        jobs = background.list_jobs()
        if not jobs:
            return f"Error: no background command with id {bash_id} (none are being tracked)."
        known = ", ".join(j["id"] for j in jobs)
        return f"Error: no background command with id {bash_id}. Currently tracked: {known}."

    def _run_streaming(self, command: str, timeout: int, env: dict, dotenv_vars: dict):
        process = subprocess.Popen(
            command,
            shell=isinstance(command, str),
            cwd=self.cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=not self._IS_WIN,
        )
        stdout_chunks, stderr_chunks = [], []
        recent = bytearray()
        recent_lock = threading.Lock()

        def drain(stream, chunks):
            while True:
                chunk = os.read(stream.fileno(), 4096)
                if not chunk:
                    break
                chunks.append(chunk)
                with recent_lock:
                    recent.extend(chunk)
                    if len(recent) > self._PROGRESS_MAX_BYTES:
                        del recent[:-self._PROGRESS_MAX_BYTES]

        readers = [
            threading.Thread(target=drain, args=(process.stdout, stdout_chunks), daemon=True),
            threading.Thread(target=drain, args=(process.stderr, stderr_chunks), daemon=True),
        ]
        for reader in readers:
            reader.start()

        started = time.monotonic()
        last_reported_at = started
        last_snapshot = None
        timed_out = False
        try:
            while process.poll() is None:
                now = time.monotonic()
                elapsed = now - started
                if elapsed >= timeout:
                    self._kill_process(process)
                    timed_out = True
                    break
                if self.is_cancelled():
                    self._kill_process(process)
                    raise _Cancelled()
                if elapsed >= self._PROGRESS_INTERVAL and now - last_reported_at >= self._PROGRESS_INTERVAL:
                    with recent_lock:
                        snapshot = decode_output(bytes(recent))
                    snapshot = self._redact_progress(snapshot, dotenv_vars)
                    if snapshot and snapshot != last_snapshot:
                        self.report_progress(snapshot)
                        last_snapshot = snapshot
                    last_reported_at = now
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                self._kill_process(process)
            process.wait()
            join_deadline = time.monotonic() + 5
            for reader in readers:
                reader.join(timeout=max(0, join_deadline - time.monotonic()))

        if timed_out:
            raise subprocess.TimeoutExpired(
                command, timeout,
                output=decode_output(b"".join(stdout_chunks), cut=True),
                stderr=decode_output(b"".join(stderr_chunks), cut=True),
            )

        from types import SimpleNamespace
        return SimpleNamespace(
            returncode=process.returncode,
            stdout=decode_output(b"".join(stdout_chunks)),
            stderr=decode_output(b"".join(stderr_chunks)),
        )

    def _kill_process(self, process):
        if self._IS_WIN:
            try:
                result = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True,
                    timeout=5,
                )
                if result.returncode != 0 and process.poll() is None:
                    process.kill()
            except (OSError, subprocess.SubprocessError):
                if process.poll() is None:
                    process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (PermissionError, ProcessLookupError):
                if process.poll() is None:
                    process.kill()

    @staticmethod
    def _redact_progress(text: str, dotenv_vars: dict) -> str:
        text = re.sub(
            r'(?i)\b(API_KEY|TOKEN|PASSWORD|AUTHORIZATION)\s*=\s*[^\s]+',
            lambda match: f"{match.group(1)}=[REDACTED]",
            text,
        )
        for value in dotenv_vars.values():
            value = str(value or "")
            if len(value) >= 6:
                text = text.replace(value, "[REDACTED]")
        return text

    def _get_safety_warning(self, command: str) -> str:
        """
        Get safety warning for absolutely catastrophic commands only.
        Keep the blocklist minimal so the agent retains maximum freedom.

        :param command: Command to check
        :return: Warning message if dangerous, empty string if safe
        """
        # Tokenize to avoid substring false positives (e.g. `rm -rf /tmp/x`
        # must not match `rm -rf /`).
        tokens = command.lower().split()

        # `rm -rf /` or `rm -rf /*` targeting the real root.
        for i, tok in enumerate(tokens):
            if tok != "rm":
                continue
            has_r = False
            has_f = False
            for j in range(i + 1, len(tokens)):
                t = tokens[j]
                if t in ("--recursive",):
                    has_r = True
                elif t in ("--force",):
                    has_f = True
                elif t.startswith("--"):
                    continue
                elif t.startswith("-"):
                    if "r" in t:
                        has_r = True
                    if "f" in t:
                        has_f = True
                elif t in ("/", "/*"):
                    if has_r and has_f:
                        return "This command will delete the entire filesystem"
                    break
                else:
                    break

        # Disk wiping
        if "if=/dev/zero" in command.lower() and "dd " in command.lower():
            return "This command can destroy disk data"

        # Power control - match only as a standalone word (\b enforces word boundary)
        if re.search(r'\b(shutdown|reboot|halt|poweroff|stop-computer|restart-computer)\b', command.lower()):
            return "This command will shut down or restart the system"

        return ""

    @classmethod
    def _windows_failure_hint(cls, command: str) -> str:
        """Return focused cmd.exe corrections for detected Unix syntax.

        The hint is intentionally absent for ordinary command failures: only a
        recognized shell mismatch should add another instruction to the model.
        """
        if not cls._IS_WIN:
            return ""

        lower = command.lower()
        corrections = []
        if re.search(r"\bfindstr\b[^\r\n]*(?:^|\s)-[a-z]", lower):
            corrections.append(
                'findstr uses /I and a quoted search string, for example '
                'findstr /I "cow agent"; it does not accept grep-style -i/-e flags'
            )
        if "/dev/null" in lower:
            corrections.append("redirect to nul, for example >nul 2>&1, not /dev/null")
        if re.search(r"(?:^|[&|()]\s*|\s)(?:bash|sh)\s+\S", lower):
            corrections.append("do not invoke bash/sh; use a cmd.exe command or a Python script")
        if re.search(r"'[^'\r\n]*'", command):
            corrections.append("use double quotes because cmd.exe treats single quotes literally")
        if re.search(r"(?:^|[&|()]\s*|\s)(?:grep|head|tail|sed|awk)\b", lower):
            corrections.append("use search_files for file/content search instead of Unix text tools")
        if ";" in command:
            corrections.append("chain commands with && instead of ;")

        if not corrections:
            return ""
        return "[Windows cmd.exe hint: " + "; ".join(corrections) + ".]"

    @staticmethod
    def _convert_env_vars_for_windows(command: str, dotenv_vars: dict) -> str:
        """
        Convert bash-style $VAR / ${VAR} references to cmd.exe %VAR% syntax.
        Only converts variables loaded from .env (user-configured API keys etc.)
        to avoid breaking $PATH, jq expressions, regex, etc.
        """
        if not dotenv_vars:
            return command

        def replace_match(m):
            var_name = m.group(1) or m.group(2)
            if var_name in dotenv_vars:
                return f"%{var_name}%"
            return m.group(0)

        return re.sub(r'\$\{(\w+)\}|\$(\w+)', replace_match, command)

    # [path\]<python|python3|py>[.exe] [interpreter flags] -c, followed by a
    # quote, at the start of the command or right after an operator, so
    # `tool.py -c "..."` and `echo python -c "..."` are left alone.
    _PY_C_RE = re.compile(
        r'(?:^|[&|(])\s*(?:"[^"\r\n]*[\\/]|"|[^\s"&|<>()]*[\\/])?'
        r'(?:python3?|py)(?:\.exe)?"?'
        r'(?:\s+(?:-[XW]\s*\S+|-(?!c\b)\S+))*\s+-c\s+(?=["\'])',
        re.IGNORECASE,
    )

    @classmethod
    def _rewrite_python_c(cls, command: str):
        """
        Move the code of `python -c "<code>"` into a temp .py file.

        The file is loaded back through exec() under -c rather than run as a
        script, so sys.path[0], sys.argv[0], the missing __file__ and the
        `<string>` traceback filename all stay as with the original -c.

        Returns (new_command, temp_file_path). On any parse failure the original
        command and None are returned, so behavior is unchanged when unmatched.
        """
        m = cls._PY_C_RE.search(command)
        if not m:
            return command, None

        quote = command[m.end()]
        body_start = m.end() + 1
        end = cls._closing_quote(command, body_start, quote)
        if end < 0:
            return command, None
        code = command[body_start:end]
        if quote == '"':
            # Windows CRT argument parsing: a run of backslashes before a quote
            # or the closing delimiter contributes half as many literal ones.
            code = re.sub(r'(\\+)(?="|\Z)', lambda r: "\\" * (len(r.group(1)) // 2), code)
        else:
            code = code.replace("\\'", "'")
        suffix = command[end + 1:].strip()

        try:
            fd, path = tempfile.mkstemp(suffix=".py", prefix="bash-pyc-")
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(code)
        except OSError:
            return command, None

        # Hex keeps quote- and shell-sensitive path characters out of the loader.
        path_hex = path.encode("utf-8").hex()
        loader = (
            "exec(compile((lambda f:(f.read(),f.close())[0])"
            f"(open(bytes.fromhex('{path_hex}').decode('utf-8'),"
            "encoding='utf-8')),'<string>','exec'))"
        )
        new_command = f'{command[:m.end()]}"{loader}"'
        if suffix:
            new_command += f' {suffix}'
        return new_command, path

    @staticmethod
    def _closing_quote(command: str, start: int, quote: str) -> int:
        """Index of the quote that closes the -c code, or -1.

        Take the first unescaped quote followed by whitespace, an operator or
        the end of the command, so script arguments and a trailing
        `&& echo "done"` stay outside the code. Fall back to the last unescaped
        quote, which tolerates unescaped quotes inside the code.
        """
        last = -1
        index = command.find(quote, start)
        while index >= 0:
            backslashes = 0
            while index - backslashes - 1 >= start and command[index - backslashes - 1] == "\\":
                backslashes += 1
            if backslashes % 2 == 0:
                if re.match(r'(?:\s|$|[&|<>])', command[index + 1:]):
                    return index
                last = index
            index = command.find(quote, index + 1)
        return last
