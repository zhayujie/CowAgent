"""
Shared credential-path guard for file tools.

The agent's API keys live in ~/.cow/.env and must only ever be reached through
the env_config tool. Every tool that can surface file contents to the model has
to apply the same check - guarding only the read tool leaves the others as
bypasses (a successful edit, for example, returns a diff containing the
surrounding lines).

Scope is deliberately narrow (the credential file and its process-environment
aliases) so this does not re-broaden the block that issue #2863 intentionally
narrowed to ~/.cow/.env. See also issue #2913 for the bypasses handled here.
Also covered are config.json, which holds the same keys (see ``_config_files``),
and the device directories (``config.get_device_dir``
and the others beside it): the console's session key and the list of who may
sign in, where a line the agent wrote would let someone in.

Keys also reach scripts through the process environment, and a program the
agent runs can open config.json itself (``cow`` commands need to).
``redact_secrets`` therefore masks the known secret values in every tool's
output as well.
"""

import os
import re
from typing import Iterable, List

from common.utils import expand_path

# Shorter values are too likely to occur in ordinary text.
_MIN_SECRET_LEN = 8

# Paths whose CONTENT mirrors the process environment (and thus any secrets
# loaded from ~/.cow/.env). Reading them bypasses the env_config boundary.
# Matches /proc/self/environ, /proc/thread-self/environ and /proc/<pid>/environ.
_PROC_ENVIRON_RE = re.compile(r"^/proc/(\d+|self|thread-self)/environ$")

DENIED_MESSAGE = (
    "Error: Access denied. API keys and credentials must be accessed "
    "through the env_config tool only. Other settings in config.json are "
    "changed by the user, in the console or with the /config command."
)


def is_credential_path(absolute_path: str) -> bool:
    """Return True if *absolute_path* points at protected credential data.

    Beyond the literal ~/.cow/.env file, this also blocks two real bypass
    surfaces reported in issue #2913:
      1. /proc/<pid|self|thread-self>/environ - a second view of the
         process environment that leaks secrets loaded from ~/.cow/.env.
      2. Symlinks resolving to ~/.cow/.env; an exact abspath match keeps the
         link target and can be bypassed.
    """
    # Compare on both the normalized path and the symlink-resolved path,
    # in POSIX form so the /proc regex matches regardless of os.sep.
    candidates = set()
    try:
        candidates.add(os.path.normpath(absolute_path).replace(os.sep, "/"))
        candidates.add(os.path.realpath(absolute_path).replace(os.sep, "/"))
    except OSError:
        candidates.add(absolute_path.replace(os.sep, "/"))

    # 1. /proc environ aliases (checked on raw and symlink-resolved forms).
    for candidate in candidates:
        if _PROC_ENVIRON_RE.match(candidate):
            return True

    # 2. The credential file itself, following symlinks on both sides.
    env_real = os.path.realpath(_credential_file()).replace(os.sep, "/")
    if env_real in candidates:
        return True

    # 3. Anything in a device directory, this instance's or another's on the
    # same machine (their keys would let the agent in there).
    for root in _device_dirs():
        root_real = os.path.realpath(root).replace(os.sep, "/")
        if any(c == root_real or c.startswith(root_real + "/") for c in candidates):
            return True

    # 4. config.json, and the backups kept beside it.
    for path in _config_files():
        real = os.path.realpath(path).replace(os.sep, "/")
        if any(c == real or c.startswith(real + ".") for c in candidates):
            return True
    return False


def _config_files() -> List[str]:
    """Every config.json an install on this machine may use: this one's, the
    default one and the one an older install keeps in the project directory."""
    from config import get_data_root, get_root

    roots = {get_data_root(), get_root(), expand_path("~/.cow")}
    return [os.path.join(root, "config.json") for root in roots]


_CONFIG_WORD_RE = re.compile(r"[^\s'\"`=@<>;|&(){},]*config\.json[^\s'\"`<>;|&(){},]*")


def names_credential_path(command: str, cwd: str) -> bool:
    """Whether a shell command names protected credential data outright. A
    path the command builds as it runs is not seen here."""
    if re.search(r"\.cow[/\\](\.env|device|config\.json)", command):
        return True
    if any(p and p in command for p in credential_paths()):
        return True
    return any(
        is_credential_path(os.path.join(cwd, os.path.expanduser(os.path.expandvars(word))))
        for word in _CONFIG_WORD_RE.findall(command)
    )


def _credential_file() -> str:
    return expand_path("~/.cow/.env")


def _device_dirs() -> List[str]:
    from config import get_device_base_dir, get_device_dir

    return list({get_device_dir(create=False), get_device_base_dir(), expand_path("~/.cow/device")})


def credential_paths() -> List[str]:
    """The concrete paths behind :func:`is_credential_path`: the credential
    file and the device directories.

    The shell sandbox hides these from commands. config.json is not among them:
    ``cow`` commands run by a skill read it to find the workspace. ``/proc/<pid>/environ`` is a pattern rather than a
    path; the sandbox runs commands in a PID namespace of their own, where the
    agent's process is not visible.
    """
    return [_credential_file(), *_device_dirs()]


def _is_secret_name(name: str) -> bool:
    from config import _SENSITIVE_KEY_PARTS

    lowered = str(name).lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


def _config_secrets(obj, out: List[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str):
                if _is_secret_name(k):
                    out.append(v)
            else:
                _config_secrets(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _config_secrets(item, out)


def _dotenv_pairs(path: str) -> Iterable[tuple]:
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    pairs = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        pairs.append((key, value.strip().strip("'\"")))
    return pairs


def known_secrets() -> List[str]:
    """Credential values the agent's tools could surface: credential-named
    entries in the loaded config, in ~/.cow/.env, in the process environment
    and among the members' own variables. Longest first, so a key containing another is masked whole."""
    values: List[str] = []
    try:
        from config import conf

        _config_secrets(dict(conf()), values)
    except Exception:
        pass
    values += [v for k, v in _dotenv_pairs(expand_path("~/.cow/.env")) if _is_secret_name(k)]
    values += [v for k, v in os.environ.items() if _is_secret_name(k)]
    try:
        from agent.members import all_env

        values += [v for k, v in all_env() if _is_secret_name(k)]
    except Exception:
        pass
    # A value that is part of the home or workspace path (a token set to the
    # login name, say) is no secret, and masking it would break every file
    # path a tool reports.
    local_paths = _local_paths()
    unique = {
        v for v in values
        if isinstance(v, str) and len(v) >= _MIN_SECRET_LEN
        and not any(v in p for p in local_paths)
    }
    return sorted(unique, key=len, reverse=True)


def _local_paths() -> List[str]:
    paths = [expand_path("~")]
    try:
        from common.state_dir import real_state_root

        paths.append(real_state_root())
    except Exception:
        pass
    return [p for p in paths if p]


def redact_secrets(text: str) -> str:
    """``text`` with every known credential value masked (``sk-*****b06``)."""
    if not text:
        return text
    secrets = [s for s in known_secrets() if s in text]
    if not secrets:
        return text
    from config import _mask_value

    for secret in secrets:
        text = text.replace(secret, _mask_value(secret))
    return text
