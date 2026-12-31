"""Permission modes: how much a session is allowed to change.

Three modes, ordered from most to least restrictive:

- ``read-only``       Look, don't touch. File writes are refused, shell commands
                      are limited to an allowlist of read-only utilities, and
                      tool actions with side effects (browser clicks, scheduler
                      writes, env edits) are refused.
- ``workspace-write`` Free rein inside the session's working directory (the
                      project, plus the Agent's own state dir and the system
                      temp dir); writes that land outside it are refused, as
                      are writes to the files that widen the Agent's reach
                      (MCP servers, config, credentials, session settings).
                      Reading anywhere is still allowed.
- ``full-access``     No confinement. The historical behavior, kept as the
                      default so existing installs are untouched.

The mode is resolved per session (see ``agent.workspace.session_prefs``) and
falls back to the global ``agent_permission_mode`` setting.

Scope, and honesty about it: these checks are argument-level, not an OS sandbox.
``write``/``edit`` are exact - the target path is a parameter we resolve. ``bash``
is best effort: we parse the command line (following ``cd`` and the scripts
handed to ``sh -c`` / ``eval``) and refuse the recognizable out-of-scope cases
(redirects, ``rm``/``mv`` outside the roots, privilege escalation) as well as
a POSIX line we cannot parse, but a program the shell starts can still write
wherever the OS lets it. The UI says as much; anyone who needs a hard boundary
turns on ``agent_security.sandbox`` (see ``agent.security.sandbox``) or uses a
container.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from agent.permission.powershell import POSIX_NAMED_ALIASES as _PWSH_NATIVE_NAMES
from agent.permission.powershell import write_targets as _powershell_write_targets
from agent.permission.sed_awk import awk_effects as _awk_effects
from agent.permission.sed_awk import awk_invocation as _awk_invocation
from agent.permission.sed_awk import sed_effects as _sed_effects
from agent.permission.sed_awk import sed_invocation as _sed_invocation
from agent.permission.shell_syntax import SUBSTITUTION as _SUBSTITUTION
from agent.permission.shell_syntax import Word as _Word
from agent.permission.shell_syntax import abbreviates as _abbreviates
from agent.permission.shell_syntax import cmd_to_posix as _cmd_to_posix
from agent.permission.shell_syntax import is_operator as _is_operator
from agent.permission.shell_syntax import lex_line as _lex_line
from agent.permission.shell_syntax import long_option as _long_option
from agent.permission.shell_syntax import normalize_line as _normalize_line
from agent.permission.shell_syntax import pwsh_to_posix as _pwsh_to_posix
from agent.permission.shell_syntax import split_substitutions as _split_substitutions

from common.deployment import is_desktop, is_mobile

READ_ONLY = "read-only"
WORKSPACE_WRITE = "workspace-write"
FULL_ACCESS = "full-access"

MODES: Tuple[str, ...] = (READ_ONLY, WORKSPACE_WRITE, FULL_ACCESS)

# Preserve the behavior installs already have: unless someone opts in, nothing
# is gated. Fresh installs ship a stricter value via config-template.json.
DEFAULT_MODE = FULL_ACCESS

CONFIG_KEY = "agent_permission_mode"

_ALIASES = {
    "readonly": READ_ONLY,
    "read_only": READ_ONLY,
    "ro": READ_ONLY,
    "workspace": WORKSPACE_WRITE,
    "workspace_write": WORKSPACE_WRITE,
    "workspacewrite": WORKSPACE_WRITE,
    "write": WORKSPACE_WRITE,
    "full": FULL_ACCESS,
    "full_access": FULL_ACCESS,
    "fullaccess": FULL_ACCESS,
    "danger-full-access": FULL_ACCESS,
    "all": FULL_ACCESS,
}

_IS_WIN = sys.platform == "win32"


def available_modes() -> Tuple[str, ...]:
    """The modes this deployment offers.

    The phone's agent lives inside the app's sandbox and never reaches the
    rest of the device, so "full access" would promise what it cannot do.
    """
    return tuple(m for m in MODES if m != FULL_ACCESS) if is_mobile() else MODES


def normalize_mode(value: Any, default: Optional[str] = None) -> str:
    """Coerce anything the API or config may hold into a mode this deployment offers."""
    fallback = default if default in MODES else DEFAULT_MODE
    v = value.strip().lower() if isinstance(value, str) else ""
    mode = v if v in MODES else _ALIASES.get(v, fallback)
    return mode if mode in available_modes() else WORKSPACE_WRITE


def global_mode() -> str:
    """The instance-wide default, used by sessions with no override."""
    try:
        from config import conf

        return normalize_mode(conf().get(CONFIG_KEY))
    except Exception:
        return normalize_mode(None)


@dataclass
class Decision:
    """Outcome of a permission check."""

    allowed: bool
    reason: str = ""

    def __bool__(self) -> bool:  # pragma: no cover - convenience only
        return self.allowed


ALLOW = Decision(True)


# ---------------------------------------------------------------------------
# Tool classification
# ---------------------------------------------------------------------------

# Tools whose only job is to change a file at a path we can read from the args.
_FILE_WRITE_TOOLS = frozenset({"write", "edit"})

# Tools that change state the user can see outside this conversation.
_MUTATING_TOOLS = frozenset({"evolution_undo"})

# Tools where only some sub-actions mutate: (argument name, mutating values).
_ACTION_TOOLS: Dict[str, Tuple[str, frozenset]] = {
    # Clicking, typing, pressing keys, uploading and running scripts act on the
    # page; navigating and reading it does not.
    "browser": ("action", frozenset({"click", "fill", "select", "press", "evaluate", "upload"})),
    "scheduler": ("action", frozenset({"create", "delete", "enable", "disable"})),
    "phone_calendar": ("action", frozenset({"create"})),
    # Reading another app's screen does not change it; touching it does.
    "phone_ui": ("action", frozenset({"start", "tap", "type", "submit", "scroll", "back"})),
    "computer": ("action", frozenset({"open", "click", "type", "key", "scroll"})),
    "env_config": ("action", frozenset({"set", "delete"})),
}

# Built-in tools that only read. Listed so the MCP name heuristic below never
# fires on a first-party tool, and so unknown names are the only ones guessed at.
_KNOWN_TOOLS = frozenset({
    "read", "ls", "search_files", "memory_search", "memory_get", "web_search",
    "web_fetch", "image_search", "vision", "send", "subagent", "bash", "write", "edit",
    "browser", "scheduler", "env_config", "evolution_undo", "time",
    # Confined while it runs, write by write (see check_write_path).
    "python",
    # phone_open and phone_share only hand over to another app, where the user
    # finishes it, and phone_photos shares only what the user picks.
    "phone_open", "phone_location", "phone_contacts", "phone_photos", "phone_share", "phone_device",
    "phone_health",
})

# MCP tools arrive with names we have never seen. Rather than guess "safe", read
# the verb: `create_issue` clearly writes, `list_repos` clearly does not.
# Read-only mode and outbound confirmation only.
_MUTATING_NAME_RE = re.compile(
    r"(?:^|[_\-.])(create|new|add|insert|write|update|edit|modify|patch|set|put|post|"
    r"delete|remove|drop|destroy|purge|clear|reset|rename|move|upload|publish|deploy|"
    r"send|submit|execute|exec|run|invoke|install|approve|merge|revoke|grant|"
    r"reserve|book|order|buy|purchase|pay|transfer)"
    r"(?:$|[_\-.]|\d)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Shell command classification
# ---------------------------------------------------------------------------

# Commands that only read. Anything absent is refused in read-only mode, so an
# unknown command fails closed.
_READ_ONLY_COMMANDS = frozenset({
    # listing / reading
    "ls", "ll", "cat", "bat", "head", "tail", "nl", "wc", "less", "more", "tree",
    "file", "stat", "du", "df", "basename", "dirname", "realpath", "readlink",
    "pwd", "echo", "printf", "which", "type", "whereis", "locate",
    # searching / comparing
    "grep", "egrep", "fgrep", "rg", "ag", "ack", "find", "fd", "diff", "cmp",
    # text processing (writes are caught per-command by _READ_ONLY_WRITE_FORMS)
    "sort", "uniq", "cut", "paste", "join", "comm", "column", "tr", "awk", "sed",
    "jq", "yq", "xxd", "od", "strings", "fold", "rev", "expand", "unexpand",
    # hashing
    "md5", "md5sum", "sha1sum", "sha256sum", "shasum", "cksum",
    # environment / system inspection
    "date", "cal", "whoami", "id", "groups", "hostname", "uname", "printenv",
    "locale", "uptime", "ps", "free", "vm_stat", "sysctl", "lsof", "netstat",
    "ifconfig", "ip", "dig", "nslookup", "host", "sw_vers", "arch",
    "true", "false", "test", "seq", "sleep", "tty",
    # version control (sub-command checked separately)
    "git",
    # windows shell
    "dir", "findstr", "where", "ver", "systeminfo", "tasklist", "chdir", "cd",
})

# ``[`` and ``[[`` are POSIX spellings of ``test``. In PowerShell a leading
# ``[`` starts a type literal such as ``[IO.File]::...``, so they stay off there.
_POSIX_TEST_COMMANDS = frozenset({"[", "[["})

_PWSH_READ_ONLY_COMMANDS = frozenset({
    "get-content", "gc", "get-childitem", "gci", "select-string", "sls",
    "get-item", "test-path",
})

# Allowlisted read-only commands that write a file or start another program
# through a flag rather than a shell redirect (which is refused separately).
_READ_ONLY_WRITE_FORMS = {
    "find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls",
             "-fprint", "-fprint0", "-fprintf"),
    "fd": ("--exec", "--exec-batch"),
    "xxd": ("-r", "-revert"),
}

# The same through long options, which getopt_long accepts abbreviated
# (`sort --out=f`), so any prefix of these counts.
_READ_ONLY_WRITE_LONG = {
    "sort": ("output", "compress-program"),
    "yq": ("inplace", "in-place", "split-exp"),
    "rg": ("pre", "hostname-bin"),
    "ag": ("pager",),
    "ack": ("pager",),
    "bat": ("pager", "generate-config-file"),
    "less": ("log-file", "LOG-FILE"),
    "file": ("compile",),
}

# Short write options, which may be clustered (`-uo`) or carry a value (`-i.bak`).
_READ_ONLY_WRITE_SHORT = {
    "fd": "xX", "sort": "o", "yq": "is", "tree": "oR", "less": "oO", "file": "C",
}

_XXD_VALUE_FLAGS = frozenset({"-c", "-cols", "-g", "-groupsize", "-l", "-len",
                              "-n", "-name", "-o", "-offset", "-s", "-seek"})

# `uniq IN OUT` writes OUT.
_UNIQ_VALUE_FLAGS = frozenset({"-f", "-s", "-w", "--skip-fields", "--skip-chars", "--check-chars"})

# Where gawk's --profile, --pretty-print and --dump-variables write when
# given no file name.
_AWK_DEFAULT_OUTPUT = {"profile": "awkprof.out", "pretty-print": "awkprof.out",
                       "dump-variables": "awkvars.out"}

# Inline environment (`VAR=x cmd`) a read-only command may not be given: these
# point a program at code to run, or at config that does (GIT_CONFIG_*,
# LD_PRELOAD, RIPGREP_CONFIG_PATH, HOME for ~/.gitconfig, ...). Anything else,
# such as `LC_ALL=C` or `NODE_ENV=production`, is passed through.
_READ_ONLY_RISKY_ENV = frozenset({
    "PATH", "HOME", "ENV", "BASH_ENV", "PROMPT_COMMAND", "PS4", "IFS", "SHELL",
    "EDITOR", "VISUAL", "LESSOPEN", "LESSCLOSE", "ZDOTDIR", "PERL5LIB",
    "PERL5OPT", "RUBYOPT", "PWD",
})
_READ_ONLY_RISKY_ENV_PREFIXES = ("GIT_", "LD_", "DYLD_", "XDG_", "PYTHON")
_READ_ONLY_RISKY_ENV_SUFFIXES = ("PATH", "_OPTIONS", "_OPTS", "_CONFIG")
# git variables among those that cannot run anything.
_READ_ONLY_GIT_ENV = frozenset({"GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS"})
# `PAGER=cat`, `GIT_PAGER=less`: a pager variable is fine with these values.
_SAFE_PAGERS = frozenset({"", "cat", "less", "more"})

# Where the system keeps its programs. Read-only mode runs a command spelled
# with a path only from these.
_SYSTEM_BIN_DIRS = frozenset({
    "/bin", "/sbin", "/usr/bin", "/usr/sbin", "/usr/local/bin", "/opt/homebrew/bin",
})
_WINDOWS_BIN_DIR_RE = re.compile(r"[a-z]:/windows(/system32)?", re.IGNORECASE)

# Commands whose options can write a file, start a program or change a setting:
# read-only mode needs to see every argument they get.
_LITERAL_ARGUMENT_COMMANDS = frozenset({
    "find", "fd", "sort", "xxd", "uniq", "yq", "rg", "ag", "ack", "less", "file",
    "tree", "sed", "awk", "git", "date", "hostname", "sysctl", "ip", "ifconfig", "bat",
})

# Commands that only read whatever arguments `xargs` hands them.
_XARGS_READERS = frozenset({
    "cat", "head", "tail", "wc", "nl", "cut", "od", "strings", "grep", "egrep", "fgrep",
    "ls", "stat", "du", "echo", "basename", "dirname", "realpath", "readlink",
    "md5", "md5sum", "sha1sum", "sha256sum", "shasum", "cksum",
})

# `[[ a -eq b ]]` reads both sides as arithmetic.
_ARITHMETIC_TESTS = frozenset({"-eq", "-ne", "-lt", "-le", "-gt", "-ge"})
_INTEGER_RE = re.compile(r"-?\d+|\$[?#]")

# A PowerShell script block that only compares a property of the piped object.
_PWSH_PROPERTY_RE = re.compile(r"\$(?:_|PSItem)(?:\.\w+)*", re.IGNORECASE)
_PWSH_COMPARISON_RE = re.compile(r"-[ci]?(?:eq|ne|gt|lt|ge|le|like|notlike|match|notmatch|contains)", re.IGNORECASE)
_PWSH_PROPERTY_CALL_RE = re.compile(r"\$(?:_|PSItem)[.\w]*\s*(?:\(|::)", re.IGNORECASE)

# git sub-commands that only read the repository.
_GIT_READ_SUBCOMMANDS = frozenset({
    "status", "log", "diff", "show", "branch", "tag", "remote", "ls-files",
    "ls-tree", "ls-remote", "rev-parse", "rev-list", "describe", "blame",
    "shortlog", "cat-file", "reflog", "grep", "whatchanged", "name-rev",
    "symbolic-ref", "count-objects", "verify-commit", "version", "help",
    "stash", "worktree", "notes", "config", "show-ref", "for-each-ref",
})

# Flags that turn a read-only git sub-command into a write.
_GIT_WRITE_FLAGS = frozenset({
    "-d", "-D", "--delete", "-m", "-M", "--move", "-f", "--force", "--set-upstream",
    "--set-upstream-to", "--unset", "--unset-all", "--add", "--replace-all",
    "--edit", "-e", "--prune", "--rename", "--create", "--amend",
})

# `-c` / `-C` / `--copy` copy a branch under `git branch`, but only select
# rename detection or a config value elsewhere, so they are checked per sub-command.
_GIT_BRANCH_WRITE_FLAGS = frozenset({"-c", "-C", "--copy"})

# git's own options that come before the sub-command and take a value.
_GIT_GLOBAL_VALUE_OPTIONS = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
})

# Config a read-only `git -c KEY=VALUE` may set. Most other keys can name a
# program git runs (core.fsmonitor, diff.external, core.sshCommand, ...).
_GIT_SAFE_CONFIG_PREFIXES = (
    "color.", "column.", "advice.", "i18n.", "log.", "pretty.", "grep.",
    "blame.", "status.", "format.", "user.", "init.",
)
_GIT_SAFE_CONFIG_KEYS = frozenset({
    "safe.directory", "core.quotepath", "core.abbrev", "core.autocrlf",
    "core.safecrlf", "core.filemode", "core.ignorecase", "core.precomposeunicode",
    "core.longpaths", "diff.renames", "diff.renamelimit",
    "diff.algorithm", "diff.noprefix", "diff.mnemonicprefix", "diff.context",
    "diff.interhunkcontext", "diff.indentheuristic", "diff.colormoved",
    "diff.relative", "diff.statgraphwidth", "diff.submodule",
    "diff.ignoresubmodules", "diff.suppressblankempty", "diff.wserrorhighlight",
})

# Long options of the read sub-commands that write a file (`diff --output`)
# or run a program (`grep --open-files-in-pager`, `ls-remote --upload-pack`).
# (`ls-remote --exec` is another name for `--upload-pack`.)
_GIT_UNSAFE_LONG = ("output", "open-files-in-pager", "upload-pack", "exec")
# Their short forms, per sub-command.
_GIT_UNSAFE_SHORT = {"grep": "O", "ls-remote": "u"}

# git sub-commands that only read in their "list" form.
_GIT_LIST_ONLY = {"stash": "list", "worktree": "list", "notes": "list"}

# Sub-commands that create a ref when handed a bare name (`git tag v1`), and
# only list when invoked bare or with a listing flag.
_GIT_LIST_OR_CREATE = frozenset({"branch", "tag"})

# Flags that make those sub-commands list. `-a` is branch-only: it annotates a tag.
_GIT_LISTING_FLAGS = frozenset({
    "-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
})

_GIT_EXTRA_LISTING_FLAGS = {
    "branch": frozenset({"-a", "-r", "--all", "--remotes", "-av", "-avv", "-rv", "-rvv", "-va", "-vva"}),
    # `git tag -v NAME` verifies a tag; under branch, `-v NAME` creates one.
    "tag": frozenset({"-v", "--verify", "-n"}),
}

# Listing options whose value may be the next word.
_GIT_LISTING_VALUE_FLAGS = frozenset({"--sort", "--format"})

# `git reflog` verbs that remove or write entries.
_GIT_REFLOG_WRITE_VERBS = frozenset({"expire", "delete", "drop", "write"})

# `git config` options whose value is the next word.
_GIT_CONFIG_VALUE_OPTIONS = frozenset({"-f", "--file", "--blob", "--type", "--default"})

# `git remote` verbs that change remotes; bare `git remote` / `show` only read.
_GIT_REMOTE_WRITE_VERBS = frozenset({
    "add", "rename", "remove", "rm", "set-head", "set-branches", "set-url",
    "prune", "update", "set", "unset",
})

# `git config` only reads with one of these.
_GIT_CONFIG_READ_FLAGS = frozenset({
    "--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l",
})

# Commands that create, delete or overwrite files at paths readable off the
# command line. Used by workspace-write to keep changes inside the roots.
# Package managers are deliberately absent: `pip install` writes outside the
# workspace by design, and refusing it would break ordinary work for a boundary
# this mode never promised to enforce.
_PATH_MUTATING_COMMANDS = frozenset({
    "rm", "rmdir", "unlink", "mv", "cp", "rsync", "install", "dd", "truncate",
    "shred", "ln", "mkdir", "touch", "chmod", "chown", "chgrp", "chflags",
    "tee", "sed", "zip", "unzip", "tar", "gzip", "gunzip", "del", "erase",
    "move", "copy", "ren", "rename", "md", "rd",
    # Allowlisted text tools whose write form is a flag rather than a redirect.
    "find", "fd", "sort", "xxd", "awk",
})

# Read-only tools that also write through an option or operand (`git diff
# --output`, `tree -o`, `uniq IN OUT`, `yq -i`); workspace-write checks only
# those destinations.
_FLAG_WRITE_COMMANDS = frozenset({"git", "tree", "less", "uniq", "yq"})

# Shells whose `-c` script is checked like the outer line.
_SHELL_COMMANDS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "ash"})

# Options of ln / cp that take the next word as their value.
_LINK_VALUE_FLAGS = frozenset({"-S", "--suffix", "-t", "--target-directory"})
# Their short option letters; a cluster with anything else is not theirs
# (`cp -Destination x` is PowerShell's Copy-Item spelling).
_LINK_SHORT_OPTIONS = {"cp": "abdfHilLnPpRrsStTuvxZ", "ln": "bdfFinLPrsStTv"}

# A destination _workspace_write_paths cannot name: sed's `e` runs a command
# the script builds.
_RUNTIME_ONLY = "\x01"

# Directories a line may be in after its `cd`s; more fails closed.
_MAX_CWDS = 8

# For these only the destination (last positional) is written; reading a source
# from outside the workspace is fine.
_DESTINATION_ONLY_COMMANDS = frozenset({
    "cp", "copy", "rsync", "install", "ln", "unzip", "tar", "zip",
})

# When their last operand is a directory, the sources land inside it by name.
_INTO_DIRECTORY_COMMANDS = frozenset({
    "mv", "move", "cp", "copy", "rsync", "install", "ln",
})

# Privilege escalation is out of scope for every gated mode.
_ESCALATION_COMMANDS = frozenset({"sudo", "doas", "su", "runas", "pkexec"})

# PowerShell can start an elevated child without spelling `runas` as the
# command. Refuse the explicit Verb=RunAs form in every gated mode.
_PWSH_ELEVATION_RE = re.compile(
    r"(?is)\b(?:Start-Process|saps|start)\b(?:(?![;&|\n]).)*?\s-Verb(?:\s+|\s*:\s*)['\"]?RunAs\b"
)
# Shells the bash tool can run on Windows; both treat a backslash literally.
_WINDOWS_SHELLS = frozenset({"pwsh", "cmd"})

# Slash options belong to these CMD builtins. External programs can use a
# forward slash in a rooted path, so keep their arguments intact.
_CMD_BUILTIN_SWITCHES = {
    "copy": {"/?", "/a", "/b", "/d", "/n", "/v", "/y", "/-y", "/z"},
    "move": {"/?", "/y", "/-y"},
    "del": {"/?", "/p", "/f", "/s", "/q", "/a"},
    "erase": {"/?", "/p", "/f", "/s", "/q", "/a"},
    "rd": {"/?", "/s", "/q"},
    "rmdir": {"/?", "/s", "/q"},
    "md": {"/?"},
    "mkdir": {"/?"},
    "ren": {"/?"},
    "rename": {"/?"},
}
_CMD_DELETE_ATTRIBUTES = re.compile(r"/a:?(?:-?[adilorhs])+")

# Wrappers that run another command; the real command follows.
_WRAPPER_COMMANDS = frozenset({
    "env", "nohup", "time", "timeout", "nice", "ionice", "stdbuf", "xargs",
    "command", "builtin", "exec", "watch", "setsid",
})

# Redirect targets that are not real files.
_NULL_SINKS = frozenset({
    "/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "/dev/fd/1", "/dev/fd/2",
    "nul", "NUL", "con", "CON",
})

# Tokens that end one command and start the next. Redirect operators are absent
# on purpose: they belong to the command they follow.
_SEPARATORS = frozenset({";", "&&", "||", "|", "&", "|&", "(", ")", "{", "}", "\n", ";;", ";&", ";;&"})

# One shell operator, longest first, for splitting a glued operator token.
_OPERATOR_RE = re.compile(r"&>>|;;&|&&|\|\||;;|;&|\|&|>>|<<<|<<|>&|<&|&>|<>|>\||[;&|()<>\n]")

# Wrapper options whose value is a separate token; unskipped, the value would
# be read as the wrapped command. ``env`` has its own parser below: the value
# of its ``-S`` is the command itself.
_WRAPPER_VALUE_OPTIONS = {
    # `exec -a NAME cmd`: NAME is only argv[0], the program is cmd.
    "exec": frozenset({"-a"}),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "--class", "-n", "--classdata", "-p", "--pid"}),
    "stdbuf": frozenset({"-i", "-o", "-e", "--input", "--output", "--error"}),
    "xargs": frozenset({
        "-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a",
        "--replace", "--max-args", "--max-procs", "--delimiter",
        "--max-lines", "--max-chars", "--eof", "--arg-file", "--process-slot-var",
    }),
    "watch": frozenset({"-n", "--interval"}),
}

# Words that may come before a command without being one.
_KEYWORDS = frozenset({"{", "!", "if", "then", "elif", "else", "while", "until", "do", "coproc"})

# GNU env's options; ``-S`` / ``--split-string`` carries the command line itself.
_ENV_LONG_OPTIONS = (
    "argv0", "block-signal", "chdir", "debug", "default-signal", "help",
    "ignore-environment", "ignore-signal", "list-signal-handling", "null",
    "split-string", "unset", "version",
)
_ENV_VALUE_LONG = frozenset({"argv0", "chdir", "split-string", "unset"})
_ENV_SHORT_VALUE = {"a": "argv0", "C": "chdir", "S": "split-string", "u": "unset"}

_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

# ``timeout``'s mandatory duration operand, e.g. ``10`` or ``1.5h``.
_TIMEOUT_DURATION_RE = re.compile(r"^\d+(?:\.\d+)?[smhd]?$", re.IGNORECASE)

# Substitutions and `sh -c` scripts nested deeper than this fail closed.
_MAX_NESTING = 8


def _collect_segments(
    command: str, segments: List[List[str]], shell: Optional[str] = None, depth: int = 0,
    evaluated: Optional[List[str]] = None,
) -> bool:
    """Append the token lists of ``command`` and of anything it substitutes.

    Returns False when any part cannot be lexed, so the whole line fails closed.
    """
    if depth > _MAX_NESTING:
        return False
    posix = shell not in _WINDOWS_SHELLS
    if depth == 0 and shell == "cmd":
        command = _cmd_to_posix(command)
    elif depth == 0 and shell == "pwsh":
        command = _pwsh_to_posix(command)
        if command is None:
            return False
    normalized = _normalize_line(command, posix=posix, comments=shell != "cmd", evaluated=evaluated)
    if normalized is None:
        return False
    command, expansions = normalized
    split = _split_substitutions(command, posix=posix)
    if split is None:
        return False
    outer, bodies = split
    # Classify substituted bodies first so the outer command cannot mask them.
    for body in expansions + bodies:
        if not _collect_segments(body, segments, shell, depth + 1, evaluated):
            return False

    tokens = _lex_line(outer)
    if tokens is None:
        return False

    current: List[str] = []
    for token in tokens:
        # The lexer glues adjacent operators into one token (`);`, `&&(`),
        # which would hide the command after them inside this segment.
        for part in _OPERATOR_RE.findall(token) if _is_operator(token) else (token,):
            if _is_operator(part) and part in _SEPARATORS or part in ("{", "}") and _groups(part, current):
                if current:
                    segments.append(current)
                    current = []
                continue
            current.append(part)
    if current:
        segments.append(current)
    return True


def _groups(brace: str, current: Sequence[str]) -> bool:
    """Whether ``{`` / ``}`` here opens or closes a group. Anywhere else it is an
    ordinary word, as in ``find . -exec cat {} +``."""
    if isinstance(brace, _Word):
        return False
    return all(word in _KEYWORDS for word in current) or current[0] in ("function", "coproc")


def _parse_segments(
    command: str, shell: Optional[str] = None, evaluated: Optional[List[str]] = None,
) -> Optional[List[List[str]]]:
    """Split a command line into per-command token lists, honoring quotes.

    ``punctuation_chars`` makes the lexer emit ``&&``, ``|``, ``>`` and friends
    as their own tokens while leaving quoted text alone, so ``grep "a|b"`` is one
    command and not two. Returns None when the line cannot be lexed at all.
    """
    command = command or ""
    if shell in _WINDOWS_SHELLS:
        # A backslash is a path separator there, not an escape. Doubling it
        # keeps `del C:\\x` from lexing as the drive-relative `C:x`.
        command = command.replace("\\", "\\\\")
    segments: List[List[str]] = []
    if not _collect_segments(command, segments, shell, evaluated=evaluated):
        return None
    return segments


def _split_words(text: str) -> List[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return [_SUBSTITUTION]


def _skip_env_options(
    args: List[str], dropped: Optional[List[str]] = None
) -> Tuple[List[str], Optional[str]]:
    """Drop ``env``'s own options, returning the rest and the ``-C`` directory.

    ``-S``/``--split-string`` holds the command itself, options included. The
    variables it takes away are appended to ``dropped``, ``*`` for all of them.
    """
    chdir = None
    while args and args[0].startswith("-") and args[0] != "-":
        arg = args[0]
        if arg == "--":
            return args[1:], chdir
        option, value, taken = None, "", 1
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            option = _long_option(name, _ENV_LONG_OPTIONS)
            if option in _ENV_VALUE_LONG and not eq:
                value, taken = (args[1] if len(args) > 1 else ""), 2
        else:
            for j, letter in enumerate(arg[1:], 1):
                if letter == "i" and dropped is not None:
                    dropped.append("*")
                if letter in _ENV_SHORT_VALUE:
                    option, value = _ENV_SHORT_VALUE[letter], arg[j + 1:]
                    if not value:
                        value, taken = (args[1] if len(args) > 1 else ""), 2
                    break
        args = args[taken:]
        if dropped is not None and option in ("ignore-environment", "unset"):
            dropped.append(value if option == "unset" else "*")
        if option == "chdir":
            chdir = value
        elif option == "split-string":
            args = _split_words(value) + args
    return args, chdir


def _option_width(arg: str, value_options: Iterable[str]) -> int:
    """2 when the wrapper option ``arg`` takes the next word as its value."""
    if arg in value_options:
        return 2
    if arg.startswith("--"):
        longs = [option[2:] for option in value_options if option.startswith("--")]
        return 2 if "=" not in arg and _abbreviates(arg, longs) else 1
    for j, letter in enumerate(arg[1:], 1):
        if "-" + letter in value_options:
            return 2 if j == len(arg) - 1 else 1
    return 1


def _command_name(
    tokens: Sequence[str],
    assignments: Optional[List[str]] = None,
    chdirs: Optional[List[str]] = None,
    programs: Optional[List[str]] = None,
    dropped: Optional[List[str]] = None,
) -> Tuple[Optional[str], List[str]]:
    """Return ``(command, args)``, unwrapping ``VAR=x``/``env``/``nohup``/... .

    So ``env FOO=1 nohup rm -rf /`` is classified as ``rm``. The ``VAR=x``
    words passed over are appended to ``assignments``, ``env -C`` targets to
    ``chdirs``, each program word as spelled (wrappers, then the command) to
    ``programs``, and variables ``env`` removes to ``dropped``, when those lists
    are given.
    """
    args = list(tokens)
    while args:
        head = args[0]
        if _is_operator(head):
            # A redirect in front of the command takes its target with it.
            args = args[2:] if "<" in head or ">" in head else args[1:]
            continue
        if head.isdigit() and len(args) > 1 and _is_operator(args[1]):
            args = args[1:]
            continue
        if _ASSIGNMENT_RE.match(head):
            if assignments is not None:
                assignments.append(head)
            args = args[1:]
            continue
        name = os.path.basename(head).lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if programs is not None and not (head in _KEYWORDS and len(args) > 1):
            programs.append(head)
        if name == "env":
            args, chdir = _skip_env_options(args[1:], dropped)
            if chdir is not None and chdirs is not None:
                chdirs.append(chdir)
            # env takes every leading operand holding a `=` as a variable.
            while args and "=" in args[0]:
                if assignments is not None:
                    assignments.append(args[0])
                args = args[1:]
            continue
        if name in _WRAPPER_COMMANDS:
            value_options = _WRAPPER_VALUE_OPTIONS.get(name, ())
            args = args[1:]
            while args and args[0].startswith("-"):
                args = args[_option_width(args[0], value_options):]
            if name == "timeout" and args and _TIMEOUT_DURATION_RE.match(args[0]):
                args = args[1:]
            continue
        if head in _KEYWORDS and not isinstance(head, _Word) and len(args) > 1:
            args = args[1:]
            continue
        return name, args[1:]
    return None, []


def _redirect_targets(tokens: Sequence[str]) -> List[str]:
    """Paths this command redirects output into (fd duplications excluded)."""
    targets: List[str] = []
    for i, token in enumerate(tokens):
        if ">" not in token or not _is_operator(token):
            continue
        if i + 1 >= len(tokens):
            continue
        target = tokens[i + 1]
        # `2>&1` / `>&-`: duplicating or closing a descriptor, not a file.
        if "&" in token and (target.isdigit() or target == "-"):
            continue
        if _is_operator(target):
            continue
        targets.append(target)
    return targets


def _positional_paths(args: Sequence[str]) -> List[str]:
    """Non-flag operands, which for file commands are the paths it touches."""
    out: List[str] = []
    skip_next = False
    for i, token in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if _is_operator(token):
            skip_next = True  # its operand belongs to the redirect
            continue
        if token.startswith("-"):
            continue
        nxt = args[i + 1] if i + 1 < len(args) else None
        # A bare fd number in front of a redirect (`2> log`) is not a path.
        if token.isdigit() and nxt and _is_operator(nxt):
            continue
        out.append(token)
    return out


# ---------------------------------------------------------------------------
# Path containment
# ---------------------------------------------------------------------------

def _real(path: str, cwd: Optional[str]) -> str:
    # A substituted part (`out/"$(date)"`) stands for one path component.
    expanded = os.path.expanduser(os.path.expandvars(path.replace(_SUBSTITUTION, "_")))
    # In Windows shells a rooted path without a drive uses the shell's drive.
    return os.path.realpath(os.path.join(cwd or os.getcwd(), expanded))


def _temp_roots() -> List[str]:
    # The same temp dirs the shell sandbox leaves writable: on macOS the
    # per-user temp dir is not /tmp, yet scripts write to /tmp all the time.
    return [tempfile.gettempdir()] + (["/tmp"] if os.name != "nt" else [])


def _normalize_roots(
    roots: Optional[Iterable[str]],
    cwd: Optional[str],
    include_cwd: bool = True,
) -> List[str]:
    """Absolute, de-duplicated write roots, including temp and (by default) cwd."""
    out: List[str] = []
    candidates = list(roots or []) + ([cwd] if include_cwd else []) + _temp_roots()
    for root in candidates:
        if not root:
            continue
        try:
            real = os.path.realpath(os.path.expanduser(root))
        except Exception:
            continue
        if real and real not in out:
            out.append(real)
    return out


def _inside_roots(path: str, roots: Sequence[str], cwd: Optional[str]) -> bool:
    return _resolved_inside_roots(_real(path, cwd), roots)


def _resolved_inside_roots(real: str, roots: Sequence[str]) -> bool:
    for root in roots:
        try:
            if os.path.commonpath([root, real]) == root:
                return True
        except ValueError:
            # Different drives on Windows: simply not inside this root.
            continue
    return False


def _normalize_protected(paths: Optional[Iterable[str]]) -> frozenset:
    out = set()
    for path in paths or []:
        try:
            out.add(os.path.normcase(os.path.realpath(os.path.expanduser(path))))
        except Exception:
            continue
    return frozenset(out)


def _is_protected(path: str, protected: frozenset, cwd: Optional[str]) -> bool:
    return bool(protected) and os.path.normcase(_real(path, cwd)) in protected


def _protected_operand(
    name: str, paths: Sequence[str], protected: frozenset, cwd: Optional[str]
) -> Optional[str]:
    """The operand through which ``name`` would write a protected file, if any."""
    if not protected or not paths:
        return None
    if name in _DESTINATION_ONLY_COMMANDS:
        targets = paths[-1:] if len(paths) > 1 else []
    else:
        targets = paths
    for path in targets:
        if _is_protected(path, protected, cwd):
            return path
    if name in _INTO_DIRECTORY_COMMANDS and len(paths) > 1:
        dest = _real(paths[-1], cwd)
        if os.path.isdir(dest):
            for src in paths[:-1]:
                landed = os.path.join(dest, os.path.basename(src.rstrip("/\\")))
                if _is_protected(landed, protected, cwd):
                    return paths[-1]
    return None


def _deny_protected(path: str) -> Decision:
    return _deny(
        f"'{path}' controls what this Agent may run or reach (MCP servers, "
        f"permissions, config or credentials), so it can only be changed in "
        f"full-access mode. Nothing was written.",
        WORKSPACE_WRITE,
    )


def _roots_hint(roots: Sequence[str]) -> str:
    return ", ".join(roots[:2]) if roots else "the working directory"


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------

def _switch_hint() -> str:
    """One line telling the model what to do, without a UI location that could
    mislead a channel user.

    The permission selector lives in the console — the desktop app, the mobile
    app or the Web console — so a user chatting through a channel (WeChat, Telegram, ...)
    cannot see anything "under the chat input". We name the console by build so
    the model can point the user to the right place, and keep it short.
    """
    where = "the desktop app" if is_desktop() else "the mobile app" if is_mobile() else "the Web console"
    return (
        f"To allow it, the user can change this session's permission in {where} "
        f"(or the global security setting). Do not retry the same call: use a "
        f"route the current mode allows, or tell the user which mode is needed."
    )


def _deny(what: str, mode: str) -> Decision:
    return Decision(False, f"Blocked by permission mode '{mode}': {what}\n\n{_switch_hint()}")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def check_tool_call(
    mode: str,
    tool_name: str,
    arguments: Optional[Dict[str, Any]] = None,
    cwd: Optional[str] = None,
    write_roots: Optional[Iterable[str]] = None,
    protected_paths: Optional[Iterable[str]] = None,
    shell: Optional[str] = None,
    include_cwd_in_roots: bool = True,
) -> Decision:
    """Decide whether ``tool_name`` may run with ``arguments`` under ``mode``.

    Args:
        mode: one of :data:`MODES`; anything else is normalized.
        tool_name: the tool being called.
        arguments: the call's arguments (paths, commands, actions).
        cwd: working directory that relative paths resolve against.
        write_roots: directories writes are confined to in workspace-write mode.
            The system temp dir is always included, and ``cwd`` is included
            unless ``include_cwd_in_roots`` is False.
        protected_paths: files workspace-write refuses even inside the roots.
        shell: the Windows shell the bash tool runs (``"pwsh"`` or ``"cmd"``),
            or None for a POSIX shell. Windows shells keep backslashes literal,
            and pwsh binds aliases such as ``rm`` and ``cp`` as cmdlets.
        include_cwd_in_roots: whether to also treat ``cwd`` as a writable root.
            Pass False when ``cwd`` comes from an untrusted command argument
            rather than the session's workspace directory.

    Returns:
        A :class:`Decision` whose ``reason`` is written for the model: what was
        refused, and what to do instead.
    """
    mode = normalize_mode(mode)
    if mode == FULL_ACCESS:
        return ALLOW

    tool_name = (tool_name or "").strip()
    args = arguments if isinstance(arguments, dict) else {}

    if mode == READ_ONLY:
        return _check_read_only(tool_name, args, shell)
    return _check_workspace_write(
        tool_name, args, cwd, write_roots, protected_paths, shell,
        include_cwd_in_roots=include_cwd_in_roots,
    )


def check_write_path(
    mode: str,
    path: str,
    cwd: Optional[str] = None,
    write_roots: Optional[Iterable[str]] = None,
    protected_paths: Optional[Iterable[str]] = None,
) -> Decision:
    """Whether code running under ``mode`` may write ``path``.

    For tools that run code in-process and so see each write as it happens,
    rather than reading the targets from their arguments up front.
    """
    mode = normalize_mode(mode)
    if mode == FULL_ACCESS:
        return ALLOW
    if mode == READ_ONLY:
        return _deny(f"'{path}' was not written: this session is read-only.", READ_ONLY)
    if _is_protected(path, _normalize_protected(protected_paths), cwd):
        return _deny_protected(path)
    roots = _normalize_roots(write_roots, cwd)
    if not _inside_roots(path, roots, cwd):
        return _deny(
            f"'{path}' is outside the writable area ({_roots_hint(roots)}), so it was not written.",
            WORKSPACE_WRITE,
        )
    return ALLOW


def _check_read_only(tool_name: str, args: Dict[str, Any], shell: Optional[str]) -> Decision:
    if tool_name in _FILE_WRITE_TOOLS:
        path = str(args.get("path") or "")
        return _deny(
            f"this session cannot modify files, so {tool_name} did not run"
            + (f" (target: {path})" if path else "")
            + ". Nothing was written.",
            READ_ONLY,
        )

    if tool_name in _MUTATING_TOOLS:
        return _deny(f"{tool_name} changes state, which this session cannot do.", READ_ONLY)

    if tool_name in _ACTION_TOOLS:
        arg_name, mutating = _ACTION_TOOLS[tool_name]
        action = str(args.get(arg_name) or "").strip().lower()
        if action in mutating:
            return _deny(
                f"the {tool_name} action '{action}' changes state; its read-only "
                f"actions are still available.",
                READ_ONLY,
            )
        return ALLOW

    if tool_name == "bash":
        return _check_bash_read_only(args, shell)

    if tool_name not in _KNOWN_TOOLS:
        from agent import plugin
        writes = plugin.tool_writes(tool_name)
        if writes is not None:
            if writes:
                return _deny(
                    f"'{tool_name}' comes from a plugin that declares write access, "
                    f"and this session is read-only.",
                    READ_ONLY,
                )
            return ALLOW

    if tool_name not in _KNOWN_TOOLS and _MUTATING_NAME_RE.search(tool_name):
        return _deny(
            f"'{tool_name}' looks like it changes state (judged from its name) and "
            f"this session is read-only.",
            READ_ONLY,
        )

    return ALLOW


def _check_workspace_write(
    tool_name: str,
    args: Dict[str, Any],
    cwd: Optional[str],
    write_roots: Optional[Iterable[str]],
    protected_paths: Optional[Iterable[str]] = None,
    shell: Optional[str] = None,
    include_cwd_in_roots: bool = True,
) -> Decision:
    roots = _normalize_roots(write_roots, cwd, include_cwd=include_cwd_in_roots)
    protected = _normalize_protected(protected_paths)

    if tool_name in _FILE_WRITE_TOOLS:
        path = str(args.get("path") or "")
        if path and _is_protected(path, protected, cwd):
            return _deny_protected(path)
        if path and not _inside_roots(path, roots, cwd):
            return _deny(
                f"'{path}' is outside the writable area ({_roots_hint(roots)}), so "
                f"{tool_name} did not run and nothing was written. Reading it is "
                f"still allowed.",
                WORKSPACE_WRITE,
            )
        return ALLOW

    if tool_name == "bash":
        return _check_bash_workspace_write(args, cwd, roots, protected, shell)

    if tool_name == "env_config":
        return _check_env_config_write(args)

    return ALLOW


# Variables env_config may not set or delete in workspace-write. They reach the
# whole process and every program it starts, so they would change more than the
# session that asked: security settings, where programs and libraries are
# loaded from, where traffic goes and which certificates are trusted.
_PROCESS_ENV = frozenset({
    "PATH", "HOME", "SHELL", "ENV", "BASH_ENV", "IFS", "PS4", "PROMPT_COMMAND",
    "ZDOTDIR", "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "PERL5LIB", "PERL5OPT",
    "RUBYOPT", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE", "PLAYWRIGHT_BROWSERS_PATH", "AGENT_PERMISSION_MODE",
    "HF_ENDPOINT",
})
_PROCESS_ENV_PREFIXES = (
    "WEB_SECURITY_", "AGENT_SECURITY", "COW_", "LD_", "DYLD_", "PYTHON", "GIT_", "XDG_",
)
_PROCESS_ENV_SUFFIXES = ("_PROXY", "NO_PROXY")
# Who a commit is by, unlike the other GIT_ variables, runs nothing.
_GIT_IDENTITY = frozenset({
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
})

# What env_config is for: credentials, the account and address they go with, and
# the model a skill uses. Other names are the user's to set.
_STORABLE_ENV_RE = re.compile(
    r"[A-Z][A-Z0-9_]*_(KEY|SECRET|TOKEN|PASSWORD|PASSWD|COOKIE|ID|USER|USERNAME|ACCOUNT|EMAIL"
    r"|API_BASE|API_URL|BASE_URL|ENDPOINT|REGION|MODEL|PROVIDER)"
)
# A config setting the environment overrides is only fair game when it holds
# a credential or an endpoint for one, which is what env_config is for.
_CREDENTIAL_SETTING_RE = re.compile(r"(_key|_secret|_token|_api_base|_base_url)$")


def env_key_reaches_process(key: str) -> bool:
    upper = key.strip().upper()
    if upper in _GIT_IDENTITY:
        return False
    if (
        upper in _PROCESS_ENV
        or upper.startswith(_PROCESS_ENV_PREFIXES)
        or upper.endswith(_PROCESS_ENV_SUFFIXES)
        or not _STORABLE_ENV_RE.fullmatch(upper)
    ):
        return True
    try:
        from config import available_setting
    except Exception:
        return False
    lower = upper.lower()
    return lower in available_setting and not _CREDENTIAL_SETTING_RE.search(lower)


def _check_env_config_write(args: Dict[str, Any]) -> Decision:
    action = str(args.get("action") or "").strip().lower()
    key = str(args.get("key") or "")
    if action not in ("set", "delete") or not env_key_reaches_process(key):
        return ALLOW
    return _deny(
        f"'{key.strip()}' is not a credential or an API address, and may change how "
        f"CowAgent or the programs it starts behave, so this session cannot "
        f"change it. API keys can still be set; ask the user to change this one "
        f"or to switch the permission mode.",
        WORKSPACE_WRITE,
    )


def _is_short_cluster(arg: str) -> bool:
    return len(arg) > 1 and arg[0] == "-" and arg[1] != "-"


def _xxd_output(args: Sequence[str]) -> List[str]:
    """xxd writes its second operand, or stdout when there is none."""
    operands = [a for i, a in enumerate(args) if not (i and args[i - 1] in _XXD_VALUE_FLAGS)]
    return _positional_paths(operands)[1:2]


def _option_values(args: Sequence[str], letters: str = "", longs: Sequence[str] = ()) -> List[str]:
    """Values given to the short options in ``letters`` or the long ``longs``
    (abbreviations included), attached or as the next word."""
    values: List[str] = []
    for i, arg in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if arg.startswith("--"):
            if _abbreviates(arg, longs):
                values.append(arg.split("=", 1)[1] if "=" in arg else nxt)
        elif letters and _is_short_cluster(arg):
            for j, letter in enumerate(arg[1:], 1):
                if letter in letters:
                    values.append(arg[j + 1:] or nxt)
                    break
    return [value for value in values if value]


def _operands(args: Sequence[str], value_flags: Iterable[str] = ()) -> List[str]:
    """Operands, with ``-`` (stdin) kept and the values of ``value_flags`` dropped."""
    out: List[str] = []
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
            continue
        if _is_operator(arg) or arg in value_flags:
            skip = True
            continue
        if arg.startswith("-") and arg != "-":
            continue
        nxt = args[i + 1] if i + 1 < len(args) else None
        if arg.isdigit() and nxt and _is_operator(nxt):
            continue
        out.append(arg)
    return out


def _without_redirects(args: Sequence[str]) -> List[str]:
    """The words the program gets: no ``2>/dev/null`` or ``2>&1``."""
    out: List[str] = []
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
        elif _is_operator(arg):
            skip = True
        elif not (arg.isdigit() and i + 1 < len(args) and _is_operator(args[i + 1])):
            out.append(arg)
    return out


def _sed_write_form(args: Sequence[str]) -> Optional[str]:
    scripts, in_place, script_file, _ = _sed_invocation(args)
    if in_place or script_file:
        return in_place or script_file
    for script in scripts:
        effects = _sed_effects(script)
        if effects is None:
            return f"'{script}' (a script it cannot read)"
        if effects:
            return effects[0][0]
    return None


def _awk_write_form(args: Sequence[str]) -> Optional[str]:
    programs, options, _ = _awk_invocation(args)
    if options:
        return "--" + options[0][0] if len(options[0][0]) > 1 else "-" + options[0][0]
    for program in programs:
        for kind, target in _awk_effects(program):
            if kind == ">" and target in _NULL_SINKS:
                continue
            return f'print > "{target}"' if kind == ">" and target else kind
    return None


def _read_only_write_form(
    name: str,
    args: Sequence[str],
) -> Optional[str]:
    """The flag or script form through which *name* writes a file or runs a
    program, or None."""
    forms = _READ_ONLY_WRITE_FORMS.get(name, ())
    longs = _READ_ONLY_WRITE_LONG.get(name, ())
    letters = _READ_ONLY_WRITE_SHORT.get(name, "")
    for arg in args:
        if any(arg == form or arg.startswith(form + "=") for form in forms):
            return arg
        if longs and _abbreviates(arg, longs):
            return arg
        if letters and _is_short_cluster(arg) and any(c in letters for c in arg[1:]):
            return arg

    if name == "sed":
        return _sed_write_form(args)
    if name == "awk":
        return _awk_write_form(args)
    if name == "xxd" and _xxd_output(args):
        return _xxd_output(args)[0]
    if name == "uniq":
        operands = _operands(args, _UNIQ_VALUE_FLAGS)
        return operands[1] if len(operands) > 1 else None
    if name == "bat" and args and args[0] == "cache":
        # `bat cache --build` writes the syntax/theme cache (or --target DIR)
        # and `--clear` deletes it. bat only takes `cache` as the first word.
        for arg in args[1:]:
            if _abbreviates(arg, ("build", "clear")) or (
                _is_short_cluster(arg) and any(c in "bc" for c in arg[1:])
            ):
                return f"cache {arg}"
    return None


# `date`, `hostname` and `sysctl` print system state, and change it when given
# a value: the clock, the host name, a kernel parameter. POSIX spellings only:
# cmd's `date /t` and PowerShell's `date -Format` read the same words differently.
_DATE_VALUE_FLAGS = frozenset({"--date", "--file", "--reference", "--rfc-3339"})
# A short cluster whose last letter takes the next word as its value, as in `date -ud @0`.
_DATE_VALUE_CLUSTER_RE = re.compile(r"-[^dfrvIs]*[dfrv]")


def _system_setting_form(name: str, args: Sequence[str]) -> Optional[str]:
    """The option or operand through which *name* changes a system setting, or None."""
    if name == "date":
        for arg in args:
            if _abbreviates(arg, ("set",)):
                return arg
            if _is_short_cluster(arg):
                for letter in arg[1:]:
                    if letter == "s":
                        return arg
                    if letter in "dfrvI":
                        break  # the rest of the word is this option's value
        # `date MMDDhhmm[[CC]YY]` sets the clock; only a `+FORMAT` operand prints.
        # BSD `date -j` parses the operand without setting anything.
        if any(_is_short_cluster(a) and "j" in a[1:] for a in args):
            return None
        clusters = {a for a in args if _DATE_VALUE_CLUSTER_RE.fullmatch(a)}
        for operand in _operands(args, _DATE_VALUE_FLAGS | clusters):
            if not operand.startswith("+"):
                return operand
        return None
    if name == "hostname":
        for arg in args:
            if _abbreviates(arg, ("file", "boot")):
                return arg
            if _is_short_cluster(arg) and any(c in "Fb" for c in arg[1:]):
                return arg
        operands = _operands(args)
        return operands[0] if operands else None
    if name == "sysctl":
        for arg in args:
            if _abbreviates(arg, ("write", "load", "system")):
                return arg
            if _is_short_cluster(arg) and any(c in "wpf" for c in arg[1:]):
                return arg
        for operand in _operands(args):
            if "=" in operand:
                return operand
    if name == "ip":
        return _ip_setting_form(args)
    if name == "ifconfig":
        # `ifconfig [-a] [IFACE]` prints; any word after the interface sets it
        # (`ifconfig eth0 down`, `ifconfig eth0 10.0.0.2`), except for a lone
        # address family, which picks what is printed (`ifconfig en0 inet`).
        operands = _operands(args)
        if len(operands) == 2 and operands[1] in ("inet", "inet6", "ether"):
            return None
        return operands[1] if len(operands) > 1 else None
    return None


# `ip [OPTIONS] OBJECT [COMMAND ...]`. A bare object lists it; other commands
# change the network configuration, and `ip netns exec` / `ip vrf exec` run
# another program. ip matches commands by prefix in an order that differs per
# object (`ip link s` is `set`), so only these words read.
_IP_READ_COMMANDS = frozenset({
    "show", "sh", "list", "lst", "ls", "l", "get", "help", "showdump", "identify",
    "pids", "list-id", "xstats", "afstats",
})
# The objects for which `s` is `show`, as people type them.
_IP_S_SHOWS = frozenset({
    "a", "addr", "address", "r", "ro", "route", "ru", "rule", "n", "neigh",
})
_IP_VALUE_OPTIONS = frozenset({
    "-f", "-family", "-n", "-netns", "-l", "-loops", "-rc", "-rcvbuf",
})


def _ip_setting_form(args: Sequence[str]) -> Optional[str]:
    words = _without_redirects(args)
    i = 0
    while i < len(words) and words[i].startswith("-"):
        opt = "-" + words[i].lstrip("-")
        if len(opt) > 1 and "-batch".startswith(opt):
            return words[i]  # runs the commands listed in a file
        i += 2 if opt in _IP_VALUE_OPTIONS else 1
    if i >= len(words) or words[i] == "monitor":
        return None  # `ip monitor` only watches
    command = words[i + 1] if i + 1 < len(words) else None
    if command is None or command.startswith("-") or command in _IP_READ_COMMANDS:
        return None
    if command == "s" and words[i] in _IP_S_SHOWS:
        return None
    return f"{words[i]} {command}"


def _unsafe_read_only_assignment(assignments: Sequence[str]) -> Optional[str]:
    """The first inline ``VAR=value`` that could make a read-only command run code."""
    for assignment in assignments:
        var, _, value = assignment.partition("=")
        upper = var.upper()
        if upper.endswith("PAGER"):
            if value.strip().lower() not in _SAFE_PAGERS:
                return var
        elif upper in _READ_ONLY_GIT_ENV:
            continue
        elif (
            upper in _READ_ONLY_RISKY_ENV
            or upper.startswith(_READ_ONLY_RISKY_ENV_PREFIXES)
            or upper.endswith(_READ_ONLY_RISKY_ENV_SUFFIXES)
        ):
            return var
    return None


def _outside_system_dirs(program: str, shell: Optional[str]) -> bool:
    """Whether ``program`` is spelled with a path to somewhere the system does
    not keep programs, so its file name says nothing about what it does."""
    windows = shell in _WINDOWS_SHELLS
    if windows:
        program = program.replace("\\", "/")
    if "/" not in program:
        return False
    directory = program.rsplit("/", 1)[0]
    if windows and _WINDOWS_BIN_DIR_RE.fullmatch(directory):
        return False
    return directory not in _SYSTEM_BIN_DIRS


def _runtime_argument(
    name: str, rest: Sequence[str], tokens: Sequence[str], programs: Sequence[str], assigns: bool,
) -> Optional[str]:
    """Why what ``name`` will do cannot be known before the line runs, or None.

    ``assigns``: the line sets variables, so their values are its own.
    """
    wrappers = [os.path.basename(word).lower() for word in (programs[:-1] if name else programs)]
    if "watch" in wrappers:
        return "'watch' runs its arguments as a new command line"
    if "xargs" in wrappers:
        if name is None and len(wrappers) > 1:
            return "'xargs' supplies the command to run from its input"
        if name is not None and name not in _XARGS_READERS:
            return f"'xargs' adds arguments to '{name}' from its input"
    if wrappers:
        before = tokens[:len(tokens) - len(rest) - (1 if name else 0)]
        if any(getattr(word, "splits", False) for word in before):
            return "an unquoted expansion in front of the command can add words to it"
    if name is None:
        return None
    open_words = [word for word in rest if getattr(word, "open", False)]
    if name in _LITERAL_ARGUMENT_COMMANDS and open_words:
        return f"'{name}' gets '{open_words[0].replace(_SUBSTITUTION, '$(...)')}', known only when it runs"
    if name == "printf" and rest and (rest[0].startswith("-v") or getattr(rest[0], "open", False)):
        return "'printf -v' assigns to a name only known from its arguments"
    if name in ("test", "[", "[["):
        if assigns and open_words:
            return f"'{name}' gets a value set on this line"
        for flag, operand in zip(rest, rest[1:]):
            if flag == "-v" and ("[" in operand or getattr(operand, "open", False)):
                return f"'{name} -v' with a subscript or an expansion depends on a value"
    if name == "[[":
        for i, word in enumerate(rest):
            if word in _ARITHMETIC_TESTS:
                sides = [rest[i - 1] if i else "", rest[i + 1] if i + 1 < len(rest) else ""]
                if not all(_INTEGER_RE.fullmatch(side) for side in sides):
                    return f"'[[ {word} ]]' with operands other than numbers depends on their values"
    return None


def _check_bash_read_only(args: Dict[str, Any], shell: Optional[str]) -> Decision:
    command = str(args.get("command") or "").strip()
    if not command:
        # Reading from or killing a background job the agent itself started.
        return ALLOW

    evaluated: List[str] = []
    segments = _parse_segments(command, shell, evaluated)
    if segments is None:
        return _deny(
            "this command could not be parsed, and an unparsable command cannot be "
            "confirmed read-only.",
            READ_ONLY,
        )
    if _PWSH_ELEVATION_RE.search(command):
        return _deny("'Start-Process -Verb RunAs' escalates privileges.", READ_ONLY)

    if evaluated:
        return _deny(
            f"'{evaluated[0]}' evaluates the value of a variable, so this session "
            f"cannot confirm it is read-only. Write the value out.",
            READ_ONLY,
        )

    assigns = any(_ASSIGNMENT_RE.match(token) for tokens in segments for token in tokens)
    for tokens in segments:
        if shell == "pwsh" and _PWSH_PROPERTY_RE.fullmatch(tokens[0]) and (
            len(tokens) == 1 or _PWSH_COMPARISON_RE.fullmatch(tokens[1])
        ) and not _PWSH_PROPERTY_CALL_RE.search(command):
            continue
        real_targets = [t for t in _redirect_targets(tokens) if t not in _NULL_SINKS]
        if real_targets:
            return _deny(
                f"the command redirects output into '{real_targets[0]}', which writes "
                f"a file.",
                READ_ONLY,
            )

        assignments: List[str] = []
        programs: List[str] = []
        dropped: List[str] = []
        name, rest = _command_name(tokens, assignments, programs=programs, dropped=dropped)
        unsafe_var = _unsafe_read_only_assignment(assignments)
        if unsafe_var:
            return _deny(
                f"setting '{unsafe_var}' can point a program at other code to run, so "
                f"this session cannot set it. Run the command without it.",
                READ_ONLY,
            )
        runtime = _runtime_argument(name, rest, tokens, programs, assigns) if shell != "cmd" else None
        if runtime:
            return _deny(
                f"{runtime}, so it cannot be confirmed read-only. Write the arguments out.",
                READ_ONLY,
            )
        if name is None:
            continue
        if name in _ESCALATION_COMMANDS:
            return _deny(f"'{name}' escalates privileges.", READ_ONLY)
        by_path = next((p for p in programs if _outside_system_dirs(p, shell)), None)
        if by_path is not None:
            return _deny(
                f"'{by_path}' names a program by path, so this session cannot tell "
                f"what it does. Run the command by its name.",
                READ_ONLY,
            )
        if name == "git":
            if any(var == "*" or var.upper().startswith("GIT_") for var in dropped):
                return _deny(
                    "git runs with this session's settings here, so 'env' cannot "
                    "remove them. Run the git command without it.",
                    READ_ONLY,
                )
            decision = _check_git_read_only(rest)
            if not decision.allowed:
                return decision
            continue
        write_form = _read_only_write_form(name, rest)
        if write_form is not None:
            return _deny(
                f"'{name} {write_form}' writes a file or runs another program without "
                f"a redirect, so this session cannot run it.",
                READ_ONLY,
            )
        setting = _system_setting_form(name, rest) if shell is None else None
        if setting is not None:
            return _deny(
                f"'{name} {setting}' changes a system setting, so this session cannot run it.",
                READ_ONLY,
            )
        if shell == "pwsh" and tokens[0].lower() in _PWSH_READ_ONLY_COMMANDS:
            continue
        if shell is None and name in _POSIX_TEST_COMMANDS:
            continue
        if name not in _READ_ONLY_COMMANDS:
            return _deny(
                f"'{name}' is not on the read-only command allowlist, so it may change "
                f"something. Reading files (read / ls / search_files / grep) and "
                f"fetching pages (web_fetch / web_search) still work.",
                READ_ONLY,
            )
    return ALLOW


def read_only_git_env(env: Mapping[str, str]) -> Dict[str, str]:
    """git settings for a read-only session, added to the config ``env`` carries:
    a bare repository is used only when named with --git-dir (git 2.38+)."""
    try:
        count = max(int(env.get("GIT_CONFIG_COUNT") or 0), 0)
    except ValueError:
        count = 0
    return {
        "GIT_CONFIG_COUNT": str(count + 1),
        f"GIT_CONFIG_KEY_{count}": "safe.bareRepository",
        f"GIT_CONFIG_VALUE_{count}": "explicit",
    }


def _skip_git_global_options(args: Sequence[str]) -> Sequence[str]:
    """Drop git's leading global options (`-C dir`, `-c k=v`, `--no-pager`, ...)."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in _GIT_GLOBAL_VALUE_OPTIONS else 1
    return args[i:]


def _git_config_overrides(args: Sequence[str]) -> List[Tuple[str, Optional[str]]]:
    """``(key, value)`` for each leading ``-c`` / ``--config-env``; the value of
    ``--config-env`` comes from the environment, so it is None."""
    overrides: List[Tuple[str, Optional[str]]] = []
    i = 0
    while i < len(args) and args[i].startswith("-"):
        arg = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if arg == "-c":
            key, _, value = nxt.partition("=")
            overrides.append((key, value))
        elif arg == "--config-env" or arg.startswith("--config-env="):
            spec = arg.split("=", 1)[1] if "=" in arg else nxt
            overrides.append((spec.split("=", 1)[0], None))
        i += 2 if arg in _GIT_GLOBAL_VALUE_OPTIONS else 1
    return overrides


def _safe_git_config(key: str, value: Optional[str]) -> bool:
    key = key.lower()
    if key == "core.pager" or key.startswith("pager."):
        return value is not None and value.strip().lower() in _SAFE_PAGERS | {"true", "false"}
    return key in _GIT_SAFE_CONFIG_KEYS or key.startswith(_GIT_SAFE_CONFIG_PREFIXES)


def _git_output_paths(args: Sequence[str]) -> List[str]:
    """Files ``git ... --output=FILE`` writes."""
    return _option_values(args, longs=("output",))


def _git_redirected_program_source(options: Sequence[str]) -> Optional[str]:
    """The global option that makes git take programs from a chosen directory:
    its helpers (``--exec-path``), or a config that names them (``--git-dir``)."""
    for i, arg in enumerate(options):
        if arg.startswith("--exec-path="):
            return arg
        if arg == "--git-dir" or arg.startswith("--git-dir="):
            value = arg.partition("=")[2] if "=" in arg else "".join(options[i + 1:i + 2])
            # A repository's own `.git` is the one git would use anyway.
            if value.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1] != ".git":
                return f"--git-dir={value}"
    return None


def _git_config_reads(args: Sequence[str]) -> bool:
    """Whether ``git config`` is told to read before its first operand; git
    takes anything after that as more operands, a read flag included."""
    words = iter(args[list(args).index("config") + 1:])
    for word in words:
        if word in _GIT_CONFIG_READ_FLAGS:
            return True
        if word == "--" or not word.startswith("-"):
            return False
        if word in _GIT_CONFIG_VALUE_OPTIONS:
            next(words, None)
    return False


def _check_git_read_only(args: Sequence[str]) -> Decision:
    overrides = _git_config_overrides(args)
    source = _git_redirected_program_source(args[:len(args) - len(_skip_git_global_options(args))])
    if source:
        return _deny(
            f"'git {source}' can make git run programs from that directory, so this "
            f"session cannot run it.",
            READ_ONLY,
        )
    args = _skip_git_global_options(args)
    positional = [a for a in args if not a.startswith("-") and not _is_operator(a)]
    sub = positional[0].lower() if positional else ""
    if sub and sub not in _GIT_READ_SUBCOMMANDS:
        return _deny(f"'git {sub}' can change the repository.", READ_ONLY)
    for key, value in overrides:
        if not _safe_git_config(key, value):
            return _deny(
                f"'git -c {key}=...' can make git run another program, so it was "
                f"refused. Run the git command without that override.",
                READ_ONLY,
            )
    if not sub:
        return ALLOW
    letters = _GIT_UNSAFE_SHORT.get(sub, "")
    for arg in args:
        if _abbreviates(arg, _GIT_UNSAFE_LONG) or (
            letters and _is_short_cluster(arg) and any(c in letters for c in arg[1:])
        ):
            return _deny(
                f"'git {sub} {arg}' writes a file or runs another program, so this "
                f"session cannot run it.",
                READ_ONLY,
            )
    if sub in _GIT_LIST_ONLY:
        second = positional[1].lower() if len(positional) > 1 else ""
        if second != _GIT_LIST_ONLY[sub]:
            return _deny(f"only 'git {sub} {_GIT_LIST_ONLY[sub]}' is read-only.", READ_ONLY)
        return ALLOW
    # The operand checks below only refuse; whatever passes them still has to
    # clear the write-flag check at the end (`git branch -v -D topic`).
    if sub in _GIT_LIST_OR_CREATE:
        listing = _GIT_LISTING_FLAGS | _GIT_EXTRA_LISTING_FLAGS.get(sub, frozenset())
        values = {i + 1 for i, a in enumerate(args) if a in _GIT_LISTING_VALUE_FLAGS}
        names = [a for i, a in enumerate(args)
                 if i not in values and not a.startswith("-") and not _is_operator(a)]
        if len(names) > 1 and not any(a.split("=", 1)[0] in listing for a in args):
            return _deny(
                f"'git {sub} {names[1]}' creates a {sub}, so it was refused. "
                f"Listing is read-only: 'git {sub}', or 'git {sub} -l <pattern>'.",
                READ_ONLY,
            )
    if sub == "remote":
        for verb in positional[1:]:
            if verb.lower() in _GIT_REMOTE_WRITE_VERBS:
                return _deny(
                    f"'git remote {verb}' changes the repository's remotes.",
                    READ_ONLY,
                )
    if sub == "reflog" and len(positional) > 1 and positional[1].lower() in _GIT_REFLOG_WRITE_VERBS:
        return _deny(f"'git reflog {positional[1]}' changes the reflog.", READ_ONLY)
    # A second operand makes symbolic-ref set the ref instead of reading it.
    if sub == "symbolic-ref" and len(positional) > 2:
        return _deny(
            f"'git symbolic-ref {positional[1]} {positional[2]}' sets the "
            "reference. Reading it is 'git symbolic-ref <ref>'.",
            READ_ONLY,
        )
    if sub == "config":
        if not _git_config_reads(args):
            return _deny("'git config' without --get/--list can write config.", READ_ONLY)
        return ALLOW
    write_flags = _GIT_WRITE_FLAGS | _GIT_BRANCH_WRITE_FLAGS if sub == "branch" else _GIT_WRITE_FLAGS
    offending = [a for a in args if a in write_flags]
    if offending:
        return _deny(f"'git {sub} {offending[0]}' modifies the repository.", READ_ONLY)
    return ALLOW


def _awk_write_paths(args: Sequence[str]) -> List[str]:
    programs, options, operands = _awk_invocation(args)
    files = [operand for operand in operands if not _ASSIGNMENT_RE.match(operand)]
    paths: List[str] = []
    for option, value in options:
        if option in _AWK_DEFAULT_OUTPUT:
            paths.append(value or _AWK_DEFAULT_OUTPUT[option])
        elif option == "include" and value in ("inplace", "inplace.awk"):
            paths.extend(files)
    for program in programs:
        for kind, target in _awk_effects(program):
            # A computed name (`print > $1".csv"`) is out of scope, as for `$VAR`.
            if kind == ">" and target is not None:
                paths.append(target)
            elif kind == "@load":
                paths.extend(files)
    return paths


def _workspace_write_paths(name: str, args: Sequence[str]) -> List[str]:
    """Paths a path-mutating command writes, including flag-driven forms.

    A command run in place of a write comes back as ``_RUNTIME_ONLY``, which
    the caller refuses.
    """
    if name == "sort":
        return _option_values(args, "o", ("output",))

    if name == "sed":
        scripts, in_place, _script_file, operands = _sed_invocation(args)
        paths = list(operands) if in_place else []
        for script in scripts:
            # A script the scanner cannot read is left alone here; read-only
            # refuses it.
            effects = _sed_effects(script) or []
            # `e` runs a command the script builds: nothing to check statically.
            paths.extend(value if kind == "w" else _RUNTIME_ONLY for kind, value in effects)
        return paths

    if name == "awk":
        return _awk_write_paths(args)

    if name == "xxd":
        return _xxd_output(args)

    if name in ("find", "fd"):
        # Their write forms act on whatever they match, so the search roots
        # must stay inside the workspace.
        if _read_only_write_form(name, args) is None:
            return []
        return _positional_paths(args)

    if name == "tree":
        return _option_values(args, "o")
    if name == "less":
        return _option_values(args, "oO", ("log-file", "LOG-FILE"))
    if name == "uniq":
        return _operands(args, _UNIQ_VALUE_FLAGS)[1:2]
    if name == "yq":
        return _positional_paths(args) if _read_only_write_form(name, args) else []
    if name == "git":
        return _git_output_paths(args)

    return _positional_paths(args)


def _is_absolute_path(path: str) -> bool:
    expanded = os.path.expanduser(os.path.expandvars(path))
    return os.path.isabs(expanded) and (os.name != "nt" or bool(os.path.splitdrive(expanded)[0]))


def _change_dir(cwds: Sequence[Optional[str]], target: Optional[str]) -> List[Optional[str]]:
    """Where each of ``cwds`` ends up after ``cd target``.

    A target only known at run time (``cd "$(git rev-parse --show-toplevel)"``,
    ``cd -``) leaves ``cwds`` as they are: like a ``$VAR`` path, it is out of
    scope for a best-effort check.
    """
    if target is None:
        return list(cwds)
    expanded = os.path.expanduser(os.path.expandvars(target or "~"))
    if target == "-" or "$" in expanded or _SUBSTITUTION in expanded or "`" in expanded:
        return list(cwds)
    return [None if c is None else os.path.realpath(os.path.join(c, expanded)) for c in cwds]


def _cd_target(name: str, args: Sequence[str]) -> Optional[str]:
    """The directory ``cd``/``pushd`` moves to: "" for home, None when unknown."""
    operands = [a for a in args if not (a.startswith("-") and a not in ("-", "--")) and not _is_operator(a)]
    operands = [a for a in operands if a != "--"]
    if not operands:
        return None if name == "pushd" else ""
    target = operands[0]
    if name == "pushd" and target[:1] in "+-":
        return None
    return target


def _shell_script(args: Sequence[str]) -> Tuple[str, Optional[str]]:
    """How a shell gets its commands: ``("c", script)``, ``("file", path)`` or
    ``("stdin", None)``."""
    words: List[str] = []
    skip = False
    for i, arg in enumerate(args):
        if skip:
            skip = False
        elif _is_operator(arg):
            # A redirect and its operand: `sh <<EOF`, `sh < script.sh`.
            skip = True
        elif not (arg.isdigit() and i + 1 < len(args) and _is_operator(args[i + 1])):
            words.append(arg)
    args = words
    from_string = from_stdin = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            i += 1
            break
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            i += 2
            continue
        if arg.startswith("--"):
            i += 1
            continue
        if len(arg) > 1 and arg[0] in "-+":
            if arg[0] == "-":
                from_string = from_string or "c" in arg[1:]
                from_stdin = from_stdin or "s" in arg[1:]
            i += 1
            continue
        break
    rest = args[i:]
    if from_string:
        return "c", rest[0] if rest else ""
    if from_stdin or not rest:
        return "stdin", None
    return "file", rest[0]


def _link_sources(name: str, args: Sequence[str], cwd: str) -> List[Tuple[str, str, bool]]:
    """``(operand, resolved, symbolic)`` for what a new link points at: ``ln``,
    and ``cp -l`` / ``cp -s``. A write through the link lands there."""
    valid = _LINK_SHORT_OPTIONS[name]

    def short(letter: str) -> bool:
        for arg in args:
            if not _is_short_cluster(arg):
                continue
            letters = arg[1:]
            for k, c in enumerate(letters):
                if c in "St":
                    letters = letters[:k + 1]
                    break
            if all(c in valid for c in letters) and letter in letters:
                return True
        return False

    if name == "cp":
        symbolic = short("s") or any(_abbreviates(a, ("symbolic-link",)) for a in args)
        if not (symbolic or short("l") or any(_abbreviates(a, ("link",)) for a in args)):
            return []
        relative = False
    else:
        symbolic = short("s") or any(_abbreviates(a, ("symbolic",)) for a in args)
        relative = short("r") or any(_abbreviates(a, ("relative",)) for a in args)
    target_dirs = _option_values(args, "t", ("target-directory",))
    operands = _operands(args, _LINK_VALUE_FLAGS)
    if target_dirs:
        link_dir, sources = target_dirs[-1], operands
    elif len(operands) == 1:
        link_dir, sources = ".", operands
    elif operands:
        dest, sources = operands[-1], operands[:-1]
        into = len(sources) > 1 or os.path.isdir(_real(dest, cwd))
        link_dir = dest if into else (os.path.dirname(dest) or ".")
    else:
        return []
    resolved = []
    for source in sources:
        expanded = os.path.expanduser(source.replace(_SUBSTITUTION, "_"))
        if symbolic and not relative and not os.path.isabs(expanded):
            # A relative symlink target is relative to the link, not to cwd.
            resolved.append((source, os.path.realpath(os.path.join(_real(link_dir, cwd), expanded)), True))
        else:
            resolved.append((source, _real(source, cwd), symbolic))
    return resolved


def _segment_writes(tokens: Sequence[str]) -> bool:
    """Whether a segment writes in a way the checks below look at."""
    if any(target not in _NULL_SINKS for target in _redirect_targets(tokens)):
        return True
    name, _ = _command_name(tokens)
    return name is not None and (
        name in _PATH_MUTATING_COMMANDS or name in _FLAG_WRITE_COMMANDS
        or name in _SHELL_COMMANDS or name == "eval"
    )


def _check_bash_workspace_write(
    args: Dict[str, Any], cwd: Optional[str], roots: Sequence[str],
    protected: frozenset = frozenset(),
    shell: Optional[str] = None,
) -> Decision:
    command = str(args.get("command") or "").strip()
    if not command:
        return ALLOW
    return _check_workspace_line(command, cwd, roots, protected, shell, 0)


def _check_workspace_line(
    command: str, cwd: Optional[str], roots: Sequence[str], protected: frozenset,
    shell: Optional[str], depth: int,
) -> Decision:
    if depth > _MAX_NESTING:
        return _deny("the command nests shells too deeply to be checked.", WORKSPACE_WRITE)
    if _PWSH_ELEVATION_RE.search(command):
        return _deny("'Start-Process -Verb RunAs' escalates privileges.", WORKSPACE_WRITE)
    # Check PowerShell paths before POSIX tokenization can alter backslashes
    # or split PowerShell-only quoting and argument syntax. CMD has neither
    # cmdlets nor PowerShell quoting, and `sc` there is the service tool.
    shell_cwd = cwd or os.getcwd()
    pwsh_targets = ()
    if shell != "cmd":
        location, pwsh_targets = _powershell_write_targets(
            command, shell_cwd, powershell=shell == "pwsh",
        )
        if shell == "pwsh":
            shell_cwd = location
    for name, paths in pwsh_targets:
        for path in paths:
            if not path:
                if name == "redirect":
                    return _deny("the command redirects to a path that cannot be checked statically.", WORKSPACE_WRITE)
                return _deny(f"'{name}' has no statically checkable destination path.", WORKSPACE_WRITE)
            if path in _NULL_SINKS:
                continue
            # The lexer already resolved string quoting. PowerShell does not
            # expand percent-delimited variables or variables in single quotes.
            real = os.path.realpath(path)
            if os.path.normcase(real) in protected:
                return _deny_protected(path)
            if not _resolved_inside_roots(real, roots):
                if name == "redirect":
                    return _deny(
                        f"the command writes to '{path}', outside the writable area ({_roots_hint(roots)}).",
                        WORKSPACE_WRITE,
                    )
                return _deny(
                    f"'{name}' would change '{path}', outside the writable area ({_roots_hint(roots)}).",
                    WORKSPACE_WRITE,
                )

    segments = _parse_segments(command, shell)
    if segments is None:
        # cmd and PowerShell quote differently from the POSIX lexer (`echo
        # don't`, `@'...'@`), so a line it cannot read is usually fine there,
        # and PowerShell paths were checked above.
        if shell in _WINDOWS_SHELLS:
            return ALLOW
        return _deny(
            "this command could not be parsed (an unterminated quote or a trailing "
            "backslash, for example), so its writes cannot be checked. Nothing was run.",
            WORKSPACE_WRITE,
        )
    # Every directory the line may be in by now. A `cd` is tracked rather than
    # trusted: it may sit in a subshell, a pipeline or a failed `&&`, so the
    # directory before it stays possible too. None is a directory that cannot
    # be known statically.
    cwds: List[Optional[str]] = [shell_cwd]
    # A symlink to outside the roots made earlier in this line: a later write
    # through it would be checked against the path, not where it lands.
    outside_link: Optional[str] = None
    for tokens in segments:
        if outside_link is not None and _segment_writes(tokens):
            return _deny(
                f"the command links to '{outside_link}', outside the writable area, and "
                f"then writes in the same line, so where the write lands cannot be "
                f"checked. Create the link in a separate command.",
                WORKSPACE_WRITE,
            )
        for target in _redirect_targets(tokens) if shell != "pwsh" else ():
            if target in _NULL_SINKS:
                continue
            if None in cwds and not _is_absolute_path(target):
                return _deny("the command redirects to a path that cannot be checked statically.", WORKSPACE_WRITE)
            for base in cwds:
                if _is_protected(target, protected, base):
                    return _deny_protected(target)
                if not _inside_roots(target, roots, base):
                    return _deny(
                        f"the command writes to '{target}', outside the writable area "
                        f"({_roots_hint(roots)}).",
                        WORKSPACE_WRITE,
                    )

        chdirs: List[str] = []
        name, rest = _command_name(tokens, chdirs=chdirs)
        if name is None:
            continue
        here = cwds
        for chdir in chdirs:
            here = _change_dir(here, chdir)
        if name in _ESCALATION_COMMANDS:
            return _deny(f"'{name}' escalates privileges.", WORKSPACE_WRITE)
        if shell is None and name in ("cd", "pushd"):
            moved = _change_dir(cwds, _cd_target(name, rest))
            cwds = list(dict.fromkeys(cwds + moved))
            if len(cwds) > _MAX_CWDS:
                return _deny("the command changes directory too often to be checked.", WORKSPACE_WRITE)
            continue
        if name in _SHELL_COMMANDS or name == "eval":
            kind, script = ("c", " ".join(rest)) if name == "eval" else _shell_script(rest)
            if kind == "c":
                if None in here:
                    return _deny(
                        f"'{name}' runs in a directory that cannot be determined statically.",
                        WORKSPACE_WRITE,
                    )
                for base in here:
                    decision = _check_workspace_line(script or "", base, roots, protected, None, depth + 1)
                    if not decision.allowed:
                        return decision
            # A script file or standard input (`curl ... | sh`) is a program the
            # shell starts: out of scope, as for `python script.py`.
            continue
        if name not in _PATH_MUTATING_COMMANDS and name not in _FLAG_WRITE_COMMANDS:
            continue
        if shell == "pwsh" and name in _PWSH_NATIVE_NAMES and tokens[0].lower() == name:
            # The PowerShell pass bound this alias as a cmdlet. Keep the
            # generic checks for explicit native executables such as cp.exe.
            continue
        if shell == "cmd" and tokens[0].lower() in _CMD_BUILTIN_SWITCHES:
            switches = _CMD_BUILTIN_SWITCHES[name]
            attributes = _CMD_DELETE_ATTRIBUTES if name in {"del", "erase"} else None
            rest = [arg for arg in rest if arg.lower() not in switches
                    and not (attributes and attributes.fullmatch(arg.lower()))]

        paths = _workspace_write_paths(name, rest)
        if name == "dd":
            paths = [a.split("=", 1)[1] for a in rest if a.startswith("of=")]
        if _RUNTIME_ONLY in paths:
            return _deny(
                f"'{name}' runs a command its script builds, which cannot be checked. "
                f"Run that command directly instead.",
                WORKSPACE_WRITE,
            )
        links = _link_sources(name, rest, os.getcwd()) if name in ("ln", "cp") else []
        if None in here and any(
            path not in _NULL_SINKS and not _is_absolute_path(path)
            for path in list(paths) + [source for source, _, _ in links]
            if path
        ):
            return _deny(f"'{name}' has no statically checkable destination path.", WORKSPACE_WRITE)
        checked = paths
        if name in _DESTINATION_ONLY_COMMANDS:
            checked = paths[-1:] if len(paths) > 1 else []
        for base in here:
            base = base or os.getcwd()
            hit = _protected_operand(name, paths, protected, base)
            if hit:
                return _deny_protected(hit)
            for path in checked:
                if not path or path in _NULL_SINKS:
                    continue
                if not _inside_roots(path, roots, base):
                    return _deny(
                        f"'{name}' would change '{path}', outside the writable area "
                        f"({_roots_hint(roots)}). Reading it is still allowed.",
                        WORKSPACE_WRITE,
                    )
            for source, real, symbolic in _link_sources(name, rest, base) if links else ():
                if _resolved_inside_roots(real, roots):
                    continue
                if symbolic:
                    # A later command writing through the link resolves it and
                    # is refused there; only this line needs watching.
                    outside_link = source
                    continue
                return _deny(
                    f"'{name}' would hard-link '{source}', outside the writable area "
                    f"({_roots_hint(roots)}); writes to the link would change that file. "
                    f"Copy the file in instead.",
                    WORKSPACE_WRITE,
                )
    return ALLOW


# ---------------------------------------------------------------------------
# Prompt text
# ---------------------------------------------------------------------------

def describe_mode(mode: str, language: str = "zh", cwd: Optional[str] = None) -> List[str]:
    """Prompt lines telling the model what it may change this session.

    Empty for full-access: with nothing gated there is nothing to say, and the
    historical prompt stays byte-identical.
    """
    mode = normalize_mode(mode)
    if mode == FULL_ACCESS:
        return []

    if language == "en":
        if mode == READ_ONLY:
            body = [
                "This session is **read-only**: you cannot modify files, and shell "
                "commands are limited to read-only utilities.",
                "",
                "- Investigating, reading and explaining are unaffected: `read`, `ls`, "
                "`search_files`, `web_search`, `web_fetch` and read-only shell "
                "commands all work.",
                "- Do not attempt writes. If the task needs them, say so and ask the "
                "user to switch this session's permission mode.",
            ]
        else:
            area = f"`{cwd}`" if cwd else "the working directory"
            body = [
                f"This session is **workspace-write**: you may freely create and change "
                f"files inside {area}.",
                "",
                "- Writes outside it are refused; reading anywhere is fine.",
                "- `mcp.json`, `config.json`, `.env` and the session settings files "
                "are not writable in this mode, even inside it.",
                "- If the task genuinely needs to write elsewhere, explain why and let "
                "the user switch the permission mode.",
            ]
        return ["## 🔐 Permissions", ""] + body + [""]

    if mode == READ_ONLY:
        body = [
            "当前会话为**只读模式**：不能修改任何文件，命令行也仅限只读类命令。",
            "",
            "- 查看、分析、解释都不受影响：`read`、`ls`、`search_files`、`web_search`、"
            "`web_fetch` 以及只读命令均可正常使用。",
            "- 不要尝试写入。如果任务确实需要写入，请说明原因并提示用户切换该会话的权限模式。",
        ]
    else:
        area = f"`{cwd}`" if cwd else "当前工作目录"
        body = [
            f"当前会话为**工作区可写模式**：可以在 {area} 内自由创建和修改文件。",
            "",
            "- 该目录之外的写入会被拒绝；读取不受限制。",
            "- `mcp.json`、`config.json`、`.env` 和会话设置文件在该模式下不可修改，即使位于该目录内。",
            "- 如果任务确实需要写到其他位置，请说明原因，由用户切换权限模式。",
        ]
    return ["## 🔐 权限", ""] + body + [""]
