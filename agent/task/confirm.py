"""What a task checks with the user about: kinds of action, held by the
system before they run, and checkpoints, points in the work written in the
user's own words where the model pauses and asks (see ``request_approval``).

A task lists the kinds it wants confirmed (``push_code``, ``delete_files`` ...).
Each tool call is matched against them here, in code, before it runs; the
model cannot talk its way past a match. Shell commands are read with the
permission module's parser, so quoting, ``&&`` chains and wrappers such as
``env`` or ``nohup`` are seen through. Two kinds, sending messages and network
writes, can be reached in too many ways to catch them all; they are matched
on a best-effort basis and the task's brief asks the model to respect them
as well.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence

from common import i18n
from common.log import logger

PUSH_CODE = "push_code"
DELETE_FILES = "delete_files"
INSTALL = "install"
OUTSIDE_WRITE = "outside_write"
NETWORK_WRITE = "network_write"
SEND_MESSAGE = "send_message"

# (key, zh, en, matched reliably)
_CATEGORIES = (
    (PUSH_CODE, "推送代码 / 提交 PR", "Push code / open PRs", True),
    (DELETE_FILES, "删除文件", "Delete files", True),
    (INSTALL, "安装软件 / 改系统配置", "Install software / change system config", True),
    (OUTSIDE_WRITE, "写工作区以外的文件", "Write files outside the workspace", True),
    (NETWORK_WRITE, "联网提交数据", "Send data online", False),
    (SEND_MESSAGE, "对外发消息 / 邮件", "Send messages / email", False),
)
KEYS = tuple(c[0] for c in _CATEGORIES)


def label(key: str) -> str:
    for k, zh, en, _ in _CATEGORIES:
        if k == key:
            return i18n.t(zh, en)
    return key


def catalog() -> List[Dict[str, Any]]:
    return [{"key": k, "label": i18n.t(zh, en), "exact": exact} for k, zh, en, exact in _CATEGORIES]


def normalize(raw: Any) -> List[str]:
    """Known kinds only, in catalog order."""
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.split(",")]
    wanted = {str(k).strip() for k in (raw or []) if str(k).strip()}
    return [k for k in KEYS if k in wanted]


MAX_CHECKPOINTS = 10
CHECKPOINT_LIMIT = 200


def normalize_checkpoints(raw: Any) -> List[str]:
    """Non-empty, trimmed, de-duplicated checkpoint texts, in the given order."""
    if isinstance(raw, str):
        raw = raw.splitlines()
    seen, result = set(), []
    for item in raw or []:
        text = " ".join(str(item or "").split())[:CHECKPOINT_LIMIT]
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result[:MAX_CHECKPOINTS]


# ---------------------------------------------------------------------------
# Shell commands
# ---------------------------------------------------------------------------

_DELETE_COMMANDS = frozenset({"rm", "rmdir", "unlink", "shred", "del", "erase", "rd", "remove-item"})
_PACKAGE_MANAGERS = {
    "pip": ("install", "uninstall"), "pip3": ("install", "uninstall"), "pipx": ("install", "uninstall"),
    "uv": ("add", "remove", "install", "pip"), "poetry": ("add", "remove"),
    "npm": ("install", "i", "add", "uninstall", "remove", "rm"),
    "pnpm": ("install", "i", "add", "remove", "rm"), "yarn": ("add", "remove", "global"),
    "bun": ("add", "install", "i", "remove"),
    "brew": ("install", "uninstall", "reinstall", "upgrade"),
    "apt": ("install", "remove", "purge", "upgrade"), "apt-get": ("install", "remove", "purge", "upgrade"),
    "yum": ("install", "remove", "update"), "dnf": ("install", "remove", "upgrade"),
    "apk": ("add", "del"), "pacman": ("-S", "-R", "-Syu"),
    "gem": ("install", "uninstall"), "cargo": ("install", "uninstall"), "go": ("install",),
    "conda": ("install", "remove", "create"), "mamba": ("install", "remove", "create"),
    "winget": ("install", "uninstall"), "choco": ("install", "uninstall"), "scoop": ("install", "uninstall"),
}
_SYSTEM_COMMANDS = frozenset({"systemctl", "launchctl", "crontab", "chsh", "update-alternatives"})
_GH_WRITE = {"pr": ("create", "merge"), "release": ("create",), "repo": ("create",)}
_GLAB_WRITE = {"mr": ("create", "merge"), "release": ("create",)}
_MESSAGE_COMMANDS = frozenset({"sendmail", "mail", "mailx", "mutt", "msmtp", "swaks"})
_MESSAGE_CLI_VERBS = re.compile(r"(?:^|[-_+:/])(send|reply|message|messages|post|notify)(?:$|[-_+:/])", re.I)
_MESSAGE_CLIS = frozenset({"lark", "lark-cli", "feishu", "dingtalk", "wecom", "slack", "telegram"})
_GH_COMMENT = {"issue": ("comment", "create"), "pr": ("comment", "review")}
_CURL_DATA_FLAGS = ("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode", "--json",
                    "-F", "--form", "--form-string", "-T", "--upload-file")
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Incoming-webhook endpoints of common chat apps: posting to one sends a message.
_CHAT_WEBHOOK_RE = re.compile(
    r"open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/|oapi\.dingtalk\.com/robot/send"
    r"|qyapi\.weixin\.qq\.com/cgi-bin/webhook/send|hooks\.slack\.com/|discord(?:app)?\.com/api/webhooks/"
    r"|api\.telegram\.org/bot",
    re.I,
)


def _segments(command: str) -> List[List[str]]:
    from agent.permission import policy

    segments = policy._parse_segments(command or "")
    if segments is None:
        # Unlexable: fall back to whitespace so obvious words still count.
        segments = [str(command or "").split()]
    return segments


def _git_sub(args: Sequence[str]) -> str:
    from agent.permission import policy

    rest = policy._skip_git_global_options(list(args))
    return rest[0] if rest else ""


def _sub_in(args: Sequence[str], table: Dict[str, Iterable[str]]) -> bool:
    words = [a for a in args if not a.startswith("-")]
    return len(words) >= 2 and words[1] in table.get(words[0], ())


def _curl_writes(args: Sequence[str]) -> bool:
    for i, arg in enumerate(args):
        if arg in _CURL_DATA_FLAGS or any(arg.startswith(f + "=") for f in _CURL_DATA_FLAGS if f.startswith("--")):
            return True
        if arg in ("-X", "--request") and i + 1 < len(args) and args[i + 1].upper() in _WRITE_METHODS:
            return True
        if arg.startswith("-X") and arg[2:].upper() in _WRITE_METHODS:
            return True
    return False


def _wget_writes(args: Sequence[str]) -> bool:
    for i, arg in enumerate(args):
        if arg.startswith(("--post-data", "--post-file", "--body-data", "--body-file")):
            return True
        if arg.startswith("--method"):
            method = arg.split("=", 1)[1] if "=" in arg else (args[i + 1] if i + 1 < len(args) else "")
            if method.upper() in _WRITE_METHODS:
                return True
    return False


def _httpie_writes(args: Sequence[str]) -> bool:
    words = [a for a in args if not a.startswith("-")]
    return bool(words) and words[0].upper() in _WRITE_METHODS


def _bash_kinds(command: str) -> List[str]:
    from agent.permission import policy

    found = set()
    for tokens in _segments(command):
        name, args = policy._command_name(tokens)
        if not name:
            continue
        if name == "git":
            sub = _git_sub(args)
            if sub == "push":
                found.add(PUSH_CODE)
            elif sub == "clean":
                found.add(DELETE_FILES)
            elif sub == "rm":
                found.add(DELETE_FILES)
        elif name == "gh":
            if _sub_in(args, _GH_WRITE):
                found.add(PUSH_CODE)
            if _sub_in(args, _GH_COMMENT):
                found.add(SEND_MESSAGE)
        elif name == "glab" and _sub_in(args, _GLAB_WRITE):
            found.add(PUSH_CODE)
        elif name in _DELETE_COMMANDS:
            found.add(DELETE_FILES)
        elif name == "find" and any(a in ("-delete",) for a in args):
            found.add(DELETE_FILES)
        elif name in _PACKAGE_MANAGERS:
            verbs = _PACKAGE_MANAGERS[name]
            words = [a for a in args if not a.startswith("-") or a in verbs]
            if words and words[0] in verbs:
                found.add(INSTALL)
        elif name in _SYSTEM_COMMANDS:
            found.add(INSTALL)
        elif name in _MESSAGE_COMMANDS:
            found.add(SEND_MESSAGE)
        elif name in _MESSAGE_CLIS and any(_MESSAGE_CLI_VERBS.search(a) for a in args):
            found.add(SEND_MESSAGE)
        elif name == "curl" and _curl_writes(args):
            found.add(NETWORK_WRITE)
        elif name == "wget" and _wget_writes(args):
            found.add(NETWORK_WRITE)
        elif name in ("http", "https", "xh") and _httpie_writes(args):
            found.add(NETWORK_WRITE)
        if name in ("curl", "wget", "http", "https", "xh") and _CHAT_WEBHOOK_RE.search(" ".join(args)):
            found.add(SEND_MESSAGE)
    return [k for k in KEYS if k in found]


# ---------------------------------------------------------------------------
# Tool calls
# ---------------------------------------------------------------------------

# Integration tools arrive with names we have never seen; read their verbs.
_MCP_SEND_RE = re.compile(r"(?:^|[_\-.])(send|reply|post_message|notify|email|mail|comment)(?:$|[_\-.])", re.I)
_MCP_WRITE_RE = re.compile(
    r"(?:^|[_\-.])(create|add|insert|update|edit|modify|patch|set|put|post|delete|remove|"
    r"drop|upload|publish|deploy|submit|merge|approve)(?:$|[_\-.])",
    re.I,
)
_BUILTIN_TOOLS = frozenset({
    "read", "ls", "search_files", "memory_search", "memory_get", "web_search", "web_fetch",
    "vision", "send", "subagent", "bash", "write", "edit", "browser", "scheduler",
    "env_config", "evolution_undo", "time", "python", "task", "request_approval",
})


def _outside_workspace(agent, tool_name: str, args: dict, shell: Optional[str]) -> bool:
    if agent is None or tool_name not in ("bash", "write", "edit", "python"):
        return False
    try:
        from agent.permission import WORKSPACE_WRITE, check_tool_call

        verdict = check_tool_call(
            WORKSPACE_WRITE, tool_name, args, cwd=agent.effective_cwd(),
            write_roots=agent.write_roots(), protected_paths=agent.protected_paths(), shell=shell,
        )
        return not verdict.allowed
    except Exception as e:
        logger.debug(f"[Task] Workspace check skipped for {tool_name}: {e}")
        return False


def kinds_of(tool_name: str, arguments: Any, agent=None, shell: Optional[str] = None) -> List[str]:
    """Every kind of action this call is, in catalog order."""
    args = arguments if isinstance(arguments, dict) else {}
    found = set()
    if tool_name == "bash":
        found.update(_bash_kinds(str(args.get("command") or "")))
    elif tool_name == "env_config" and str(args.get("action") or "") in ("set", "delete"):
        found.add(INSTALL)
    elif tool_name not in _BUILTIN_TOOLS:
        if _MCP_SEND_RE.search(tool_name):
            found.add(SEND_MESSAGE)
        elif _MCP_WRITE_RE.search(tool_name):
            found.add(NETWORK_WRITE)
    if _outside_workspace(agent, tool_name, args, shell):
        found.add(OUTSIDE_WRITE)
    return [k for k in KEYS if k in found]


def match(wanted: Iterable[str], tool_name: str, arguments: Any, agent=None,
          shell: Optional[str] = None) -> Optional[str]:
    """The first of ``wanted`` this call is, or None."""
    wanted = set(wanted or ())
    if not wanted:
        return None
    for kind in kinds_of(tool_name, arguments, agent=agent, shell=shell):
        if kind in wanted:
            return kind
    return None


def brief_note(wanted: Iterable[str], checkpoints: Iterable[str] = ()) -> str:
    """What the task's brief tells the model about checking with the user."""
    parts = []
    points = normalize_checkpoints(list(checkpoints or []))
    if points:
        listed = "\n".join(f"- {p}" for p in points)
        parts.append(i18n.t(
            f"用户要求在这些节点先确认再继续：\n{listed}\n"
            "到达其中一个节点时，调用 request_approval，把用户需要判断的内容写清楚，然后结束本轮；"
            "用户决定后任务会接着执行。",
            f"The user wants to check in at these points before you go on:\n{listed}\n"
            "When you reach one, call request_approval with what they need to decide, then end "
            "the turn; the task carries on once they decide.",
        ))
    labels = [label(k) for k in normalize(list(wanted or []))]
    if labels:
        joined = i18n.t("、", ", ").join(labels)
        parts.append(i18n.t(
            f"用户要求以下操作先经过确认再执行：{joined}。系统会在执行前自动暂停并请用户确认；"
            "不要换一种写法绕开（例如改用脚本、别的命令或间接调用达成同样的效果）。",
            f"The user wants these actions confirmed before they run: {joined}. The system pauses "
            "them for the user's approval; do not work around it (for example through a script, "
            "another command or an indirect call that has the same effect).",
        ))
    return "\n\n".join(parts)
