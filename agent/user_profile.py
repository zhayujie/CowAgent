"""Who an Agent is talking to, when several people share it.

Everything an Agent knows is shared: persona, rules, skills, knowledge and
memory. Only USER.md is one per person, which is how the Agent tells them
apart. The workspace's own is the owner's; every other member has theirs under
``memory/users/<id>/``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from common import i18n
from common.log import logger

FILENAME = "USER.md"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


def path_of(user_id: str) -> str:
    """The person's USER.md, relative to the workspace."""
    if not user_id:
        return FILENAME
    if not _SAFE_ID.match(user_id):
        raise ValueError(f"invalid user id: {user_id!r}")
    return f"memory/users/{user_id}/{FILENAME}"


def ensure(workspace_dir: str, user_id: str, name: str) -> None:
    """Create a member's USER.md on their first turn, opening with the name on
    their account. It says that what only concerns them goes here: MEMORY.md,
    where an Agent notes preferences otherwise, is read to everybody."""
    path = Path(workspace_dir) / path_of(user_id)
    if path.exists():
        return
    text = i18n.t(
        f"# USER.md - 用户基本信息\n\n"
        f"*{name}的个人档案。MEMORY.md 由多人共用，只和{name}有关的信息与偏好写在本文件，不写入 MEMORY.md。*\n\n"
        f"- **姓名**: {name}\n",
        f"# USER.md - User basics\n\n"
        f"*{name}'s own profile. MEMORY.md is shared by several people: information and preferences "
        f"that only concern {name} go in this file, not in MEMORY.md.*\n\n"
        f"- **Name**: {name}\n")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as e:
        logger.warning(f"[UserProfile] Could not create {path}: {e}")


def point_to(prompt: str, workspace_dir: str, user_id: str) -> str:
    """The prompt with USER.md named by this person's path. The prompt is
    written once, for the workspace's own."""
    base = re.escape(workspace_dir.rstrip("/") + "/") if workspace_dir else r"(?!)"
    return re.sub(rf"({base}|(?<![\w./-]))USER\.md", lambda m: f"{m[1]}{path_of(user_id)}", prompt)
