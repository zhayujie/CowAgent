"""A file two devices changed differently, put to the user in the inbox.

Sync never waits on the answer: the newer version is already in place, or
for two devices' separate copies, both put together (an agent's identity
is left as this device has it), and every version is
in history. The card only offers to switch, and a later conflict on the same
file replaces an unanswered card rather than piling up.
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
    if conflict.kept == "both":
        _record_both(store, conflict)
        return
    if conflict.kept == "apart":
        summary = i18n.t(
            f"「{kept}」和「{other}」各有一份 `{path}`，内容不同，没有合并，这里保留的是「{kept}」的。"
            f"也可以换成「{other}」的。",
            f"\"{kept}\" and \"{other}\" each had their own `{path}`. They were not put together; "
            f"this one stays as \"{kept}\" has it. You can switch to \"{other}\"'s here.",
        )
    else:
        summary = i18n.t(
            f"两台设备改了 `{path}` 的同一处，这一处保留了较晚的修改（来自「{kept}」），其余改动都已合并。"
            f"也可以在这里换成「{other}」的改法。",
            f"Two devices changed the same part of `{path}`. That part keeps the later edit, "
            f"from \"{kept}\"; every other change was merged. You can switch to \"{other}\"'s edit here.",
        )
    store.create_approval(
        task_id=0,
        label=i18n.t(f"同步冲突：{path}", f"Sync conflict: {path}"),
        summary=summary,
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


def _record_both(store, conflict) -> None:
    path = conflict.path
    (first, _, _), (second, _, _) = conflict.versions
    first, second = first or "?", second or "?"
    store.create_approval(
        task_id=0,
        label=i18n.t(f"同步冲突：{path}", f"Sync conflict: {path}"),
        summary=i18n.t(
            f"「{first}」和「{second}」各有一份 `{path}`，已合在一起，两边的内容都在。"
            f"也可以只留其中一份。",
            f"\"{first}\" and \"{second}\" each had their own `{path}`. They were put together, "
            f"keeping all of both. You can keep just one of them instead.",
        ),
        session_id=_session(path),
        options=[
            i18n.t("保留合在一起的内容", "Keep both together"),
            i18n.t(f"只用「{first}」的", f"Use only \"{first}\"'s"),
            i18n.t(f"只用「{second}」的", f"Use only \"{second}\"'s"),
        ],
        kind=KIND,
        payload={
            "path": path,
            "versions": [{"device": d, "mode": m, "sha": s.decode("ascii")} for d, m, s in conflict.versions],
        },
    )
    logger.info(f"[Assets] {path} existed on {first} and {second}; kept both together")


def retire_stale() -> int:
    """Close conflict cards that no longer ask anything: the file stopped being
    synced (a skill the installation ships), or its versions are the same file."""
    from agent.assets import manifest
    from agent.task.store import PENDING, get_task_store

    store = get_task_store()
    closed = 0
    for appr in store.list_approvals(status=PENDING, limit=500):
        if appr.get("kind") != KIND:
            continue
        payload = appr.get("payload") or {}
        path = payload.get("path") or ""
        shas = {v.get("sha") for v in payload.get("versions") or []}
        if not manifest.is_asset_path(path) or len(shas) == 1:
            closed += store.expire_for_session(_session(path))
    if closed:
        logger.info(f"[Assets] Closed {closed} conflict card(s) that no longer apply")
    return closed


def carry_out(approval: dict, approve: bool) -> None:
    """Switch to the version the user picked, when it is not the one in place."""
    options = approval.get("options") or []
    choice = approval.get("choice")
    if not approve or choice not in options[1:]:
        return
    payload = approval.get("payload") or {}
    path = payload.get("path") or ""
    versions = payload.get("versions")
    index = options.index(choice) - 1
    if versions:
        picked = versions[index] if index < len(versions) else {}
    else:
        picked = {"device": payload.get("other_device"), "mode": payload.get("other_mode"),
                  "sha": payload.get("other_sha")}
    sha = picked.get("sha") or ""
    if not path or not sha:
        return
    from agent.assets import manifest

    # Asked about before the file stopped being synced (a skill the installation ships).
    if not manifest.is_asset_path(path):
        return
    from agent.assets.service import get_service

    service = get_service()
    if service is None:
        return
    mode = int(picked.get("mode") or 0o100644)
    service.repo.write_files({path: (mode, sha.encode("ascii"))}, "resolve")
    service.after_local_change()
    logger.info(f"[Assets] {path}: switched to the version from {picked.get('device')}")
