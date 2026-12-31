"""The people who share this instance.

One instance has one owner, who signs in with the access password. The owner
can add members, each with a sign-in name, a password and a role:

- ``admin``   may do whatever the owner can
- ``member``  works with the Agents, but does not manage the instance

A member may link the accounts they use on IM channels, so a message or an
approval click there is known to be theirs. Someone who only uses the console
or the desktop app has none.

Members keep their own conversations, and a USER.md each so an Agent knows who
is talking (see ``profile_of``). Everything else is shared: Agents, memory,
skills, knowledge, files and the task board. This tells people apart and keeps
settings in the hands of whoever runs the instance. It is not an isolation boundary: everyone here can ask an
Agent to run commands on the same machine.

Accounts that stand for one person (a code host, a mailbox) are variables of
their own, see ``env_for``.

Everything lives in ``members.db`` in the device directory, which the Agent's
file tools refuse to open. The file is only created with the first member or
folder, so an instance used by one person never has it.

Tables carry no UNIQUE or composite keys: each "one row per ..." rule is
checked in code inside the write transaction that depends on it.
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional

from common import i18n
from common.log import logger

OWNER_ID = "owner"
OWNER_USERNAME = "admin"
ADMIN = "admin"
MEMBER = "member"
ROLES = (ADMIN, MEMBER)

DB_FILE = "members.db"
MAX_MEMBERS = 100
NAME_MAX = 40
PASSWORD_MIN = 6
_USERNAME_RE = re.compile(r"^[^\s/\\:]{2,40}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    id            INTEGER PRIMARY KEY,
    member_id     TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    username      TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL DEFAULT '',
    role          TEXT NOT NULL DEFAULT 'member',
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    REAL NOT NULL DEFAULT 0,
    updated_at    REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_members_member ON members(member_id);

CREATE TABLE IF NOT EXISTS member_identities (
    id          INTEGER PRIMARY KEY,
    member_id   TEXT NOT NULL,
    source      TEXT NOT NULL,
    instance_id TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL,
    person_id   TEXT NOT NULL DEFAULT '',
    name        TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_member_identities_member ON member_identities(member_id);

CREATE TABLE IF NOT EXISTS member_sessions (
    id         INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    member_id  TEXT NOT NULL,
    created_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_member_sessions_session ON member_sessions(session_id);
CREATE INDEX IF NOT EXISTS idx_member_sessions_member ON member_sessions(member_id);

CREATE TABLE IF NOT EXISTS member_env (
    id         INTEGER PRIMARY KEY,
    member_id  TEXT NOT NULL,
    name       TEXT NOT NULL,
    value      TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_member_env_member ON member_env(member_id);

-- A picture a member uploaded, as a small data URL.
CREATE TABLE IF NOT EXISTS member_avatars (
    id        INTEGER PRIMARY KEY,
    member_id TEXT NOT NULL,
    avatar    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_member_avatars_member ON member_avatars(member_id);

-- An Agent's variables; see agent.env_layers.
CREATE TABLE IF NOT EXISTS agent_env (
    id         INTEGER PRIMARY KEY,
    agent_id   TEXT NOT NULL,
    name       TEXT NOT NULL,
    value      TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_agent_env_agent ON agent_env(agent_id);

-- How the team page is arranged; see agent.org.
CREATE TABLE IF NOT EXISTS team_folders (
    id         INTEGER PRIMARY KEY,
    folder_id  TEXT NOT NULL,
    parent_id  TEXT NOT NULL DEFAULT '',
    name       TEXT NOT NULL DEFAULT '',
    position   INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_team_folders_folder ON team_folders(folder_id);

CREATE TABLE IF NOT EXISTS team_places (
    id        INTEGER PRIMARY KEY,
    kind      TEXT NOT NULL,
    ref_id    TEXT NOT NULL,
    folder_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_team_places_ref ON team_places(kind, ref_id);
"""


class MemberError(ValueError):
    """A change that cannot be made; ``reason`` names why for clients."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Member:
    id: str
    name: str
    username: str
    role: str = MEMBER
    disabled: bool = False
    created_at: float = 0

    @property
    def is_owner(self) -> bool:
        return self.id == OWNER_ID

    @property
    def is_admin(self) -> bool:
        return has_full_rights(self)


def has_full_rights(member: Member) -> bool:
    """The one place that says who may do what an admin may. For now everyone
    with an account; the stored role is kept for when that changes. A request
    whose account is gone has no id and no role."""
    return bool(member.id) or member.role == ADMIN


# --- database ----------------------------------------------------------------

_lock = threading.RLock()
_ready_path: Optional[str] = None
# Members and their identities, read on every request and every IM message.
_cache: Optional[Dict[str, Any]] = None


def _db_path() -> str:
    from config import get_device_dir

    return os.path.join(get_device_dir(create=False), DB_FILE)


def db_exists() -> bool:
    return os.path.exists(_db_path())


@contextmanager
def _db(write: bool = False) -> Iterator[sqlite3.Connection]:
    global _ready_path, _cache
    path = _db_path()
    with _lock:
        fresh = _ready_path != path or not os.path.exists(path)
        if fresh:
            from config import get_device_dir

            get_device_dir()
        conn = sqlite3.connect(path, timeout=10, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            if fresh:
                conn.executescript(_SCHEMA)
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
                _ready_path = path
            if not write:
                yield conn
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
            _cache = None
        finally:
            conn.close()


def _load() -> Dict[str, Any]:
    global _cache
    path = _db_path()
    with _lock:
        if _cache is not None and _cache["path"] == path:
            return _cache
        rows: List[dict] = []
        identities: List[dict] = []
        env: Dict[str, Dict[str, str]] = {}
        agent_env: Dict[str, Dict[str, str]] = {}
        avatars: Dict[str, str] = {}
        if os.path.exists(path):
            with _db() as conn:
                rows = [dict(r) for r in conn.execute("SELECT * FROM members ORDER BY id")]
                identities = [dict(r) for r in conn.execute("SELECT * FROM member_identities ORDER BY id")]
                for r in conn.execute("SELECT * FROM member_env ORDER BY name"):
                    env.setdefault(r["member_id"], {})[r["name"]] = r["value"]
                avatars = {r["member_id"]: r["avatar"] for r in conn.execute("SELECT * FROM member_avatars")}
                for r in conn.execute("SELECT * FROM agent_env ORDER BY name"):
                    agent_env.setdefault(r["agent_id"], {})[r["name"]] = r["value"]
        _cache = {
            "path": path,
            "rows": {r["member_id"]: r for r in rows},
            "identities": identities,
            "env": env,
            "agent_env": agent_env,
            "avatars": avatars,
        }
        return _cache


def _member(row: dict) -> Member:
    owner = row["member_id"] == OWNER_ID
    return Member(
        id=row["member_id"], name=row["name"], username=row["username"],
        role=ADMIN if owner else (row["role"] if row["role"] in ROLES else MEMBER),
        disabled=bool(row["disabled"]) and not owner, created_at=row["created_at"],
    )


# --- members -----------------------------------------------------------------

def owner() -> Member:
    row = _load()["rows"].get(OWNER_ID)
    if row is not None:
        return _member(row)
    return Member(id=OWNER_ID, name=i18n.t("管理员", "Owner"), username=OWNER_USERNAME, role=ADMIN)


def get(member_id: str) -> Optional[Member]:
    if member_id == OWNER_ID:
        return owner()
    row = _load()["rows"].get(member_id or "")
    return _member(row) if row is not None else None


def active(member_id: str) -> Optional[Member]:
    member = get(member_id)
    return member if member is not None and not member.disabled else None


def list_members() -> List[Member]:
    """The owner first, then everyone in the order they joined."""
    return [owner()] + [_member(r) for mid, r in _load()["rows"].items() if mid != OWNER_ID]


def has_members() -> bool:
    """Whether anyone besides the owner has an account here."""
    return any(mid != OWNER_ID for mid in _load()["rows"])


def name_of(member_id: str) -> str:
    member = get(member_id) if member_id else None
    return member.name if member is not None else ""


def avatar_of(member_id: str) -> str:
    """The picture they uploaded, or ""."""
    return _load()["avatars"].get(member_id or "", "")


def _clean_avatar(avatar: Any) -> str:
    from agent.guest.contacts import clean_avatar

    try:
        return clean_avatar(avatar)
    except ValueError as e:
        raise MemberError("avatar_invalid", str(e))


def _clean_name(name: Any) -> str:
    name = " ".join(str(name or "").split())[:NAME_MAX]
    if not name:
        raise MemberError("name_required", i18n.t("请填写姓名", "A name is required"))
    return name


def _clean_username(conn: sqlite3.Connection, username: Any, member_id: str) -> str:
    username = str(username or "").strip()
    if not _USERNAME_RE.match(username):
        raise MemberError("username_invalid", i18n.t("账号需为 2-40 个字符，不能包含空格和斜杠",
                                                     "A username is 2-40 characters without spaces or slashes"))
    wanted = username.casefold()
    taken = {r["member_id"]: r["username"] for r in conn.execute("SELECT member_id, username FROM members")}
    taken.setdefault(OWNER_ID, OWNER_USERNAME)
    if any(mid != member_id and name.casefold() == wanted for mid, name in taken.items()):
        raise MemberError("username_taken", i18n.t("这个账号已被使用", "This username is taken"))
    return username


def _hash_password(password: Any) -> str:
    from agent.guest.store import hash_password

    password = str(password or "")
    if len(password) < PASSWORD_MIN:
        raise MemberError("password_short", i18n.t(f"密码至少 {PASSWORD_MIN} 位",
                                                   f"The password needs at least {PASSWORD_MIN} characters"))
    return hash_password(password)


def _clean_role(role: Any) -> str:
    if role not in ROLES:
        raise MemberError("role_invalid", f"unknown role: {role!r}")
    return role


def create(name: Any, username: Any, password: Any, role: Any = MEMBER) -> Member:
    name, role, digest = _clean_name(name), _clean_role(role), _hash_password(password)
    member_id = "m_" + secrets.token_hex(6)
    now = time.time()
    with _db(write=True) as conn:
        if conn.execute("SELECT COUNT(*) FROM members").fetchone()[0] >= MAX_MEMBERS:
            raise MemberError("too_many", i18n.t("成员数量已达上限", "There are too many members"))
        username = _clean_username(conn, username, member_id)
        conn.execute(
            "INSERT INTO members (member_id, name, username, password_hash, role, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (member_id, name, username, digest, role, now, now),
        )
    logger.info(f"[Members] Added {member_id} ({role})")
    return get(member_id)


def update(member_id: str, **changes) -> Member:
    """Change ``name``, ``username``, ``password``, ``avatar``, ``role`` or
    ``disabled``; an empty ``avatar`` removes the uploaded one. The owner's password is the access password and is not kept here."""
    if get(member_id) is None:
        raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
    if member_id == OWNER_ID and set(changes) - {"name", "username", "avatar"}:
        raise MemberError("owner_fixed", i18n.t("不能修改所有者的角色和状态",
                                                "The owner's role and status cannot be changed"))
    values: Dict[str, Any] = {}
    if "name" in changes:
        values["name"] = _clean_name(changes["name"])
    if "role" in changes:
        values["role"] = _clean_role(changes["role"])
    if "disabled" in changes:
        values["disabled"] = 1 if changes["disabled"] else 0
    if "password" in changes:
        values["password_hash"] = _hash_password(changes["password"])
    avatar = _clean_avatar(changes["avatar"]) if "avatar" in changes else None
    now = time.time()
    with _db(write=True) as conn:
        row = conn.execute("SELECT id FROM members WHERE member_id = ?", (member_id,)).fetchone()
        if row is None and member_id == OWNER_ID:
            default = owner()
            conn.execute(
                "INSERT INTO members (member_id, name, username, role, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (OWNER_ID, default.name, default.username, ADMIN, now, now))
        elif row is None:
            raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
        if "username" in changes:
            values["username"] = _clean_username(conn, changes["username"], member_id)
        if values:
            sets = ", ".join(f"{column} = ?" for column in values)
            conn.execute(f"UPDATE members SET {sets}, updated_at = ? WHERE member_id = ?",
                         (*values.values(), now, member_id))
        if avatar is not None:
            conn.execute("DELETE FROM member_avatars WHERE member_id = ?", (member_id,))
            if avatar:
                conn.execute("INSERT INTO member_avatars (member_id, avatar) VALUES (?, ?)", (member_id, avatar))
    return get(member_id)


def delete(member_id: str) -> None:
    """Remove a member. Their conversations pass to the owner rather than
    becoming unreachable."""
    if member_id == OWNER_ID:
        raise MemberError("owner_fixed", i18n.t("不能删除所有者", "The owner cannot be removed"))
    with _db(write=True) as conn:
        if not conn.execute("DELETE FROM members WHERE member_id = ?", (member_id,)).rowcount:
            raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
        conn.execute("DELETE FROM member_identities WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM member_sessions WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM member_env WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM member_avatars WHERE member_id = ?", (member_id,))
        conn.execute("DELETE FROM team_places WHERE kind = 'member' AND ref_id = ?", (member_id,))
    logger.info(f"[Members] Removed {member_id}")


_dummy_hash = ""


def authenticate(username: Any, password: Any) -> Optional[Member]:
    """The member these credentials belong to. The owner is not checked here."""
    from agent.guest.store import hash_password, verify_password

    global _dummy_hash
    wanted = str(username or "").strip().casefold()
    row = next((r for mid, r in _load()["rows"].items()
                if mid != OWNER_ID and r["username"].casefold() == wanted), None)
    if row is None:
        # As slow as a real check, so timing does not tell which names exist.
        _dummy_hash = _dummy_hash or hash_password(secrets.token_hex(8))
        verify_password(str(password or ""), _dummy_hash)
        return None
    if not verify_password(str(password or ""), row["password_hash"]) or row["disabled"]:
        return None
    return _member(row)


def check_password(member_id: str, password: Any) -> bool:
    from agent.guest.store import verify_password

    row = _load()["rows"].get(member_id)
    return bool(row and row["password_hash"]) and verify_password(str(password or ""), row["password_hash"])


# --- IM accounts ---------------------------------------------------------------

def identities(member_id: str) -> List[Dict[str, Any]]:
    return [i for i in _load()["identities"] if i["member_id"] == member_id]


def find_identity(source: str, instance_id: str, external_id: str, person_id: str = "") -> Optional[Dict[str, Any]]:
    """The linked account an IM sender is. ``person_id`` is the id a channel
    keeps for one person across all of its bots, where it has one, so linking
    an account through one bot is enough for the others."""
    if not external_id and not person_id:
        return None
    for item in _load()["identities"]:
        if item["source"] != source:
            continue
        same_bot = external_id and item["instance_id"] == instance_id and item["external_id"] == external_id
        same_person = person_id and item["person_id"] == person_id
        if same_bot or same_person:
            return item
    return None


def find_by_identity(source: str, instance_id: str, external_id: str, person_id: str = "") -> Optional[Member]:
    """The active member an IM sender is."""
    item = find_identity(source, instance_id, external_id, person_id)
    return active(item["member_id"]) if item else None


def link(member_id: str, source: str, instance_id: str, external_id: str, person_id: str = "",
         name: str = "") -> None:
    """Link an IM account. An account belongs to one person, so linking it
    again moves it."""
    if active(member_id) is None:
        raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
    if not source or not external_id:
        raise MemberError("identity_invalid", i18n.t("缺少账号信息", "The account is incomplete"))
    with _db(write=True) as conn:
        conn.execute(
            "DELETE FROM member_identities WHERE source = ? AND "
            "((instance_id = ? AND external_id = ?) OR (person_id != '' AND person_id = ?))",
            (source, instance_id, external_id, person_id),
        )
        conn.execute(
            "INSERT INTO member_identities (member_id, source, instance_id, external_id, person_id, name, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (member_id, source, instance_id, external_id, person_id or "", str(name or "")[:NAME_MAX], time.time()),
        )
    logger.info(f"[Members] {member_id} linked an account on {source}")


def note_person(source: str, instance_id: str, external_id: str, person_id: str) -> None:
    """Complete an account linked before the channel had told who it is across
    its bots, so the link holds on the others too."""
    if not person_id or not external_id:
        return
    for item in _load()["identities"]:
        if (item["source"], item["instance_id"], item["external_id"]) == (source, instance_id, external_id):
            if not item["person_id"]:
                with _db(write=True) as conn:
                    conn.execute("UPDATE member_identities SET person_id = ? WHERE id = ?", (person_id, item["id"]))
            return


def unlink(member_id: str, identity_id: int) -> bool:
    with _db(write=True) as conn:
        return conn.execute("DELETE FROM member_identities WHERE id = ? AND member_id = ?",
                            (int(identity_id), member_id)).rowcount > 0


# A code sent to any bot of the instance in a private chat links the sender's
# account, whatever channel that is.
LINK_TTL = 600
_LINK_ATTEMPTS = 20
_LINK_RE = re.compile(r"^/bind\s+(\d{6})$", re.IGNORECASE)
_links: Dict[str, Dict[str, Any]] = {}
_link_failures: List[float] = []


def new_link_code(member_id: str) -> Dict[str, Any]:
    with _lock:
        now = time.time()
        for code in [c for c, v in _links.items() if v["member_id"] == member_id or now >= v["expires"]]:
            _links.pop(code)
        code = f"{secrets.randbelow(10 ** 6):06d}"
        while code in _links:
            code = f"{secrets.randbelow(10 ** 6):06d}"
        _links[code] = {"member_id": member_id, "expires": now + LINK_TTL}
    return {"code": code, "command": f"/bind {code}", "expires_in": LINK_TTL}


def try_link(text: Any, source: str, instance_id: str, external_id: str, person_id: str = "",
             name: str = "") -> Optional[str]:
    """The answer to a ``/bind`` message, or None when the text is not one or
    there are no members to link to."""
    match = _LINK_RE.match(str(text or "").strip())
    if not match or not external_id:
        return None
    expired = i18n.t("绑定码已失效，请在成员页重新生成。",
                     "This code has expired. Get a new one on the member's page.")
    with _lock:
        now = time.time()
        if not any(now < v["expires"] for v in _links.values()):
            return expired if has_members() else None
        _link_failures[:] = [t for t in _link_failures if now - t < LINK_TTL]
        entry = _links.get(match.group(1))
        if len(_link_failures) >= _LINK_ATTEMPTS or not entry or now >= entry["expires"]:
            _link_failures.append(now)
            return expired
        _links.pop(match.group(1))
    try:
        link(entry["member_id"], source, instance_id, external_id, person_id, name)
    except MemberError as e:
        return str(e)
    who = name_of(entry["member_id"])
    return i18n.t(f"已绑定，你好，{who}。", f"Linked. Hello, {who}.")


# --- conversations -------------------------------------------------------------

def session_owners() -> Dict[str, str]:
    """Which member each conversation belongs to. The owner's are not listed."""
    if not has_members():
        return {}
    with _db() as conn:
        return {r["session_id"]: r["member_id"]
                for r in conn.execute("SELECT session_id, member_id FROM member_sessions")}


def session_owner(session_id: str) -> str:
    """The member a conversation belongs to, or "" for one nobody claimed."""
    if not session_id or not has_members():
        return ""
    with _db() as conn:
        row = conn.execute("SELECT member_id FROM member_sessions WHERE session_id = ? LIMIT 1",
                           (session_id,)).fetchone()
    return row["member_id"] if row else ""


def claim_session(session_id: str, member_id: str) -> str:
    """Give an unclaimed conversation to a member; returns whose it is."""
    with _db(write=True) as conn:
        row = conn.execute("SELECT member_id FROM member_sessions WHERE session_id = ? LIMIT 1",
                           (session_id,)).fetchone()
        if row is not None:
            return row["member_id"]
        conn.execute("INSERT INTO member_sessions (session_id, member_id, created_at) VALUES (?, ?, ?)",
                     (session_id, member_id, time.time()))
    return member_id


# --- who a turn is from ----------------------------------------------------------

def member_of(context) -> Optional[Member]:
    """The person behind a turn: whoever is signed in to the console, or the
    member an IM sender is linked to. None when nobody is known."""
    if context is None:
        return None
    # A teammate's turn is attributed to whoever asked the Agent that handed it
    # on, without acting with their rights (see contacts.is_admin_turn).
    member_id = str(context.get("member_id") or context.get("on_behalf_of") or "")
    if not member_id:
        access = context.get("access")
        member_id = str(getattr(access, "member_id", "") or "")
    return active(member_id) if member_id else None


def profile_of(context) -> str:
    """Whose USER.md a turn reads: a member's id, or "" for the workspace's own,
    which is the owner's. A group is no single person, so it keeps that one."""
    if context is None or context.get("isgroup") or context.get("from_group"):
        return ""
    person = member_of(context)
    return person.id if person is not None and person.id and not person.is_owner else ""


# --- a member's own variables --------------------------------------------------

# ``~/.cow/.env`` holds what everyone here shares. A member's own variables are
# laid over it for the commands run on their behalf and for nobody else's, so
# what is not set for them is missing rather than borrowed. They never enter
# ``os.environ``: turns of different people run at the same time.

ENV_MAX = 50
ENV_VALUE_MAX = 16 * 1024
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,99}$")


def turn_member(agent) -> Optional[Member]:
    """The person an Agent is working for right now, also inside a sub agent."""
    context = getattr(agent, "_current_context", None) or getattr(agent, "_parent_context", None)
    return member_of(context)


def env_of(member_id: str) -> Dict[str, str]:
    return dict(_load()["env"].get(member_id or "", {}))


def env_for(agent) -> Dict[str, str]:
    """The variables a command of this Agent gets on top of the shared ones:
    the Agent's, then those of whoever the turn is for."""
    from agent.env_layers import overrides

    return overrides(agent)


def all_env() -> List[tuple]:
    """Every member's and Agent's variables as ``(name, value)``."""
    data = _load()
    return [pair for kind in ("env", "agent_env") for own in data[kind].values() for pair in own.items()]


def check_var(name: str, value: str) -> None:
    """Whether a variable may be kept, whichever layer it is for."""
    from agent.env_layers import name_blocked

    if not _ENV_NAME_RE.match(name):
        raise MemberError("env_name", i18n.t("变量名只能包含字母、数字和下划线，且不能以数字开头",
                                             "A variable name takes letters, digits and underscores, "
                                             "and cannot start with a digit"))
    if name_blocked(name):
        raise MemberError("env_reserved", i18n.t(f"{name} 会影响程序的运行方式，不能设置",
                                                 f"{name} changes how programs run and cannot be set"))
    if not value or len(value) > ENV_VALUE_MAX or any(c in value for c in "\0\r\n"):
        raise MemberError("env_value", i18n.t("变量值不能为空、不能换行，且不超过 16 KB",
                                              "A value is required, on one line, up to 16 KB"))


def _store_var(table: str, key: str, owner_id: str, name: str, value: str) -> None:
    """``table`` and ``key`` are this module's own names, never input."""
    with _db(write=True) as conn:
        now = time.time()
        if conn.execute(f"UPDATE {table} SET value = ?, updated_at = ? WHERE {key} = ? AND name = ?",
                        (value, now, owner_id, name)).rowcount:
            return
        if conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {key} = ?", (owner_id,)).fetchone()[0] >= ENV_MAX:
            raise MemberError("env_full", i18n.t(f"最多 {ENV_MAX} 个变量", f"At most {ENV_MAX} variables"))
        conn.execute(f"INSERT INTO {table} ({key}, name, value, updated_at) VALUES (?, ?, ?, ?)",
                     (owner_id, name, value, now))


def set_env(member_id: str, name: Any, value: Any) -> None:
    name, value = str(name or "").strip(), str(value or "").strip()
    if get(member_id) is None:
        raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
    check_var(name, value)
    _store_var("member_env", "member_id", member_id, name, value)


def delete_env(member_id: str, name: str) -> bool:
    if not db_exists():
        return False
    with _db(write=True) as conn:
        return conn.execute("DELETE FROM member_env WHERE member_id = ? AND name = ?",
                            (member_id, name)).rowcount > 0


def agent_env_of(agent_id: str) -> Dict[str, str]:
    return dict(_load()["agent_env"].get(agent_id or "", {}))


def set_agent_env(agent_id: str, name: Any, value: Any) -> None:
    name, value = str(name or "").strip(), str(value or "").strip()
    check_var(name, value)
    _store_var("agent_env", "agent_id", agent_id, name, value)


def delete_agent_env(agent_id: str, name: Optional[str] = None) -> bool:
    """One variable of an Agent, or all of them when ``name`` is None."""
    if not db_exists():
        return False
    where, params = "agent_id = ?", [agent_id]
    if name is not None:
        where, params = where + " AND name = ?", params + [name]
    with _db(write=True) as conn:
        return conn.execute(f"DELETE FROM agent_env WHERE {where}", params).rowcount > 0


# --- tasks -----------------------------------------------------------------------

# A task's origin names the people around it: ``member_id`` set it up,
# ``notify_member`` gets its result, ``approver`` settles what it asks. The
# last two are optional; someone since removed or disabled counts as not set.

def _named(origin: dict, key: str) -> str:
    person = active(origin.get(key) or "") if origin.get(key) else None
    return person.id if person is not None else ""


def may_settle(member: Optional[Member], task: Optional[dict]) -> bool:
    """Whether this person may act on a task: an admin, whoever set it up, or
    whoever its result is for."""
    if member is None:
        return False
    if member.is_admin:
        return True
    origin = (task or {}).get("origin") or {}
    return bool(member.id) and member.id in (origin.get("member_id"), origin.get("notify_member"))


def named_approvers(origin: Optional[dict]) -> List[str]:
    """Those the task names to settle what it asks, as recorded."""
    origin = origin or {}
    # ``approver`` is how a single one was stored before.
    named = origin.get("approvers") or [origin.get("approver")]
    return [i for i in named if i]


def starter_of(origin: Optional[dict]) -> str:
    """Whoever set the task up; the owner once they have no account."""
    starter = (origin or {}).get("member_id") or ""
    return starter if starter and active(starter) else OWNER_ID


def approvers_of(origin: Optional[dict]) -> List[str]:
    """Who settles what a task asks: those named who are still around, else
    whoever set it up, else the owner."""
    named = [i for i in named_approvers(origin) if active(i)]
    return named or [starter_of(origin)]


def may_approve(member: Optional[Member], task: Optional[dict]) -> bool:
    """Whether this person may settle what a task asks. Full rights do not
    count: only the approvers. What belongs to no task is anyone's with them."""
    if member is None:
        return False
    if task is None:
        return member.is_admin
    return bool(member.id) and member.id in approvers_of(task.get("origin"))


def may_change_approvers(member: Optional[Member], origin: Optional[dict]) -> bool:
    """Whoever set the task up and its approvers, so nobody else can add
    themselves and then approve."""
    if member is None or not member.id:
        return False
    return member.id == starter_of(origin) or member.id in approvers_of(origin)


def inbox_of(member: Member) -> Optional[Dict[str, Any]]:
    """Whose results and approvals a person's inbox holds, for the task store:
    ``only`` one member's or, for the owner, all ``but`` those of members who
    are around to see to them. None while there is a single user."""
    if not has_members():
        return None
    if not member.is_owner:
        return {"only": member.id}
    return {"but": [m.id for m in list_members() if not m.is_owner and not m.disabled]}
