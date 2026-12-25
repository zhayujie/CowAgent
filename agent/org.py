"""How the team page is arranged: folders holding members and Agents.

A folder may sit inside another one. A member or an Agent is in one folder at
most; whoever is in none shows under the built-in "Members" or "Agents" group.
Folders only arrange the page today. They carry a stable id, so something
else (a permission, for one) can refer to a folder later.

The tables live in ``members.db`` next to the members. Like those they carry no
UNIQUE keys: one place per member or Agent is kept by the code that writes it.
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Dict, List, Optional

from agent import members
from agent.members import MemberError
from common import i18n

MEMBER = "member"
AGENT = "agent"
KINDS = (MEMBER, AGENT)

MAX_FOLDERS = 200
MAX_DEPTH = 5
NAME_MAX = 40


def _rows(conn) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT folder_id, parent_id, name, position FROM team_folders ORDER BY position, id")]


def layout() -> Dict[str, Any]:
    """``folders`` in display order, and ``places``: who is in which folder."""
    if not members.db_exists():
        return {"folders": [], "places": []}
    with members._db() as conn:
        folders = _rows(conn)
        known = {f["folder_id"] for f in folders}
        places = [dict(r) for r in conn.execute("SELECT kind, ref_id, folder_id FROM team_places ORDER BY id")]
    return {
        "folders": [{"id": f["folder_id"], "name": f["name"],
                     "parent_id": f["parent_id"] if f["parent_id"] in known else ""} for f in folders],
        "places": [{"kind": p["kind"], "id": p["ref_id"], "folder_id": p["folder_id"]}
                   for p in places if p["folder_id"] in known],
    }


def _clean_name(name: Any) -> str:
    name = " ".join(str(name or "").split())[:NAME_MAX]
    if not name:
        raise MemberError("name_required", i18n.t("请填写目录名称", "A folder needs a name"))
    return name


def _depth(parents: Dict[str, str], folder_id: str) -> int:
    depth = 0
    while folder_id and depth <= MAX_FOLDERS:
        depth, folder_id = depth + 1, parents.get(folder_id, "")
    return depth


def _height(parents: Dict[str, str], folder_id: str) -> int:
    children = [f for f, parent in parents.items() if parent == folder_id]
    return 1 + max((_height(parents, c) for c in children), default=0)


def _check_parent(parents: Dict[str, str], parent_id: str, folder_id: str = "") -> None:
    if not parent_id:
        return
    if parent_id not in parents:
        raise MemberError("not_found", i18n.t("目录不存在", "Folder not found"))
    at = parent_id
    while at and folder_id:
        if at == folder_id:
            raise MemberError("folder_loop", i18n.t("不能移动到自己的子目录里", "A folder cannot go inside itself"))
        at = parents.get(at, "")
    height = _height(parents, folder_id) if folder_id else 1
    if _depth(parents, parent_id) + height > MAX_DEPTH:
        raise MemberError("too_deep", i18n.t(f"目录最多 {MAX_DEPTH} 层", f"Folders go {MAX_DEPTH} levels deep at most"))


def create_folder(name: Any, parent_id: str = "") -> str:
    name = _clean_name(name)
    folder_id = "f_" + secrets.token_hex(6)
    with members._db(write=True) as conn:
        rows = _rows(conn)
        if len(rows) >= MAX_FOLDERS:
            raise MemberError("too_many", i18n.t("目录数量已达上限", "There are too many folders"))
        _check_parent({r["folder_id"]: r["parent_id"] for r in rows}, parent_id)
        position = max((r["position"] for r in rows), default=0) + 1
        conn.execute("INSERT INTO team_folders (folder_id, parent_id, name, position, created_at) "
                     "VALUES (?, ?, ?, ?, ?)", (folder_id, parent_id or "", name, position, time.time()))
    return folder_id


def update_folder(folder_id: str, name: Optional[Any] = None, parent_id: Optional[str] = None) -> None:
    with members._db(write=True) as conn:
        parents = {r["folder_id"]: r["parent_id"] for r in _rows(conn)}
        if folder_id not in parents:
            raise MemberError("not_found", i18n.t("目录不存在", "Folder not found"))
        if name is not None:
            conn.execute("UPDATE team_folders SET name = ? WHERE folder_id = ?", (_clean_name(name), folder_id))
        if parent_id is not None:
            _check_parent(parents, parent_id, folder_id)
            conn.execute("UPDATE team_folders SET parent_id = ? WHERE folder_id = ?", (parent_id, folder_id))


def delete_folder(folder_id: str) -> None:
    """Remove a folder. What it held moves up to the folder around it."""
    with members._db(write=True) as conn:
        parents = {r["folder_id"]: r["parent_id"] for r in _rows(conn)}
        if folder_id not in parents:
            raise MemberError("not_found", i18n.t("目录不存在", "Folder not found"))
        parent = parents[folder_id]
        conn.execute("UPDATE team_folders SET parent_id = ? WHERE parent_id = ?", (parent, folder_id))
        if parent:
            conn.execute("UPDATE team_places SET folder_id = ? WHERE folder_id = ?", (parent, folder_id))
        else:
            conn.execute("DELETE FROM team_places WHERE folder_id = ?", (folder_id,))
        conn.execute("DELETE FROM team_folders WHERE folder_id = ?", (folder_id,))


def place(kind: str, ref_id: str, folder_id: str = "") -> None:
    """Put a member or an Agent in a folder; "" takes them out of any."""
    if kind not in KINDS or not ref_id:
        raise MemberError("invalid", f"unknown item: {kind!r}")
    with members._db(write=True) as conn:
        if folder_id and folder_id not in {r["folder_id"] for r in _rows(conn)}:
            raise MemberError("not_found", i18n.t("目录不存在", "Folder not found"))
        conn.execute("DELETE FROM team_places WHERE kind = ? AND ref_id = ?", (kind, ref_id))
        if folder_id:
            conn.execute("INSERT INTO team_places (kind, ref_id, folder_id) VALUES (?, ?, ?)",
                         (kind, ref_id, folder_id))
