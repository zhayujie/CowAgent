"""A file two devices changed differently, put to the user in the inbox.

Sync never waits on the answer: the newer version is already in place and
the other one is in history. The card only offers to switch, and a later
conflict on the same file replaces an unanswered card rather than piling up.
"""

from __future__ import annotations

from common import i18n
from common.log import logger

KIND = "asset_conflict"


def _session(path: str) -> str:
    return f"assets:{path}"


def record(conflict) -> None:
    from agent.task.store import get_task_store

    store = get_task_store()
    path = conflict.path
    kept, other = conflict.kept_device or "?", conflict.other_device or "?"
    store.expire_for_session(_session(path))
    store.create_approval(
        task_id=0,
        label=i18n.t(f"同步冲突：{path}", f"Sync conflict: {path}"),
        summary=i18n.t(
            f"两台设备改了 `{path}` 的同一处，这一处保留了较晚的修改（来自「{kept}」），其余改动都已合并。"
            f"也可以在这里换成「{other}」的改法。",
            f"Two devices changed the same part of `{path}`. That part keeps the later edit, "
            f"from \"{kept}\"; every other change was merged. You can switch to \"{other}\"'s edit here.",
        ),
        session_id=_session(path),
        options=[
            i18n.t("保留当前的改法", "Keep the current edit"),
            i18n.t(f"改用「{other}」的改法", f"Use \"{other}\"'s edit"),
        ],
        kind=KIND,
        payload={
            "path": path,
            "other_sha": conflict.other_sha.decode("ascii"),
            "other_mode": conflict.other_mode,
            "other_device": other,
        },
    )
    logger.info(f"[Assets] Conflict on {path}: kept the version from {kept}")


def carry_out(approval: dict, approve: bool) -> None:
    """Switch to the other version when that is what the user picked."""
    options = approval.get("options") or []
    if not approve or len(options) < 2 or approval.get("choice") != options[1]:
        return
    payload = approval.get("payload") or {}
    path, sha = payload.get("path") or "", payload.get("other_sha") or ""
    if not path or not sha:
        return
    from agent.assets.service import get_service

    service = get_service()
    if service is None:
        return
    mode = int(payload.get("other_mode") or 0o100644)
    service.repo.write_files({path: (mode, sha.encode("ascii"))}, "resolve")
    service.after_local_change()
    logger.info(f"[Assets] {path}: switched to the version from {payload.get('other_device')}")
