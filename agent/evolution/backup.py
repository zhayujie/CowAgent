"""File backup / rollback support for self-evolution.

Before the evolution agent edits MEMORY.md or a skill file, we snapshot the
current state into ``memory/.evolution_backups/<backup_id>/`` so a later "undo"
can restore it. File-level restore only — simple and reliable.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from common.log import logger

_BACKUP_DIRNAME = ".evolution_backups"
_MANIFEST_NAME = "manifest.json"
_BACKUP_ID_RE = re.compile(r"^\d{8}-\d{6}-\d+$")
# Keep only the most recent N backups to bound disk usage.
_MAX_BACKUPS = 10


def _backups_root(workspace_dir: Path) -> Path:
    return Path(workspace_dir) / "memory" / _BACKUP_DIRNAME


def _is_within_workspace(workspace: Path, candidate: Path) -> bool:
    """Whether ``candidate`` really lands inside ``workspace``."""
    root = os.path.realpath(workspace)
    try:
        return os.path.commonpath([root, os.path.realpath(candidate)]) == root
    except ValueError:
        return False


def _discard_incomplete(target: Path) -> None:
    """Drop a snapshot directory that never got a usable manifest. Never raises."""
    try:
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
    except OSError as e:  # pragma: no cover - rmtree already swallows most
        logger.debug(f"[Evolution] Could not remove incomplete backup: {e}")


def _allocate_backup_dir(root: Path):
    """Create and return a fresh (directory, backup_id) under ``root``."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-") + f"{int(time.time() * 1000) % 1000:03d}"
    root.mkdir(parents=True, exist_ok=True)
    for attempt in range(100):
        backup_id = stamp + (f"{attempt:02d}" if attempt else "")
        target = root / backup_id
        try:
            target.mkdir()
        except FileExistsError:
            continue
        return target, backup_id
    raise FileExistsError(f"no free backup id for {stamp}")


def _write_manifest(target: Path, manifest: list) -> None:
    (target / _MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _append_change_entries(ws: Path, target: Path, manifest: list, changes: dict) -> None:
    """Append pre-write snapshots for files changed by one evolution pass.

    ``changes`` maps an absolute path to ``(before, after)`` bytes; ``None``
    means the file did not exist before or after the pass. A created file is
    recorded by its post-pass hash so restoring only removes it when the pass's
    content is still there.
    """
    existing = {entry.get("rel") for entry in manifest if isinstance(entry, dict)}
    used_baks = {
        entry.get("bak") for entry in manifest
        if isinstance(entry, dict) and isinstance(entry.get("bak"), str)
    }
    for raw_path in sorted(changes, key=lambda path: str(path)):
        path = Path(raw_path).resolve()
        try:
            rel = path.relative_to(ws).as_posix()
        except ValueError as e:
            raise ValueError(f"changed path is outside the workspace: {path}") from e
        if rel in existing:
            continue
        before, after = changes[raw_path]
        if before is None:
            if after is None:
                continue
            manifest.append({
                "rel": rel,
                "created": True,
                "sha256": hashlib.sha256(after).hexdigest(),
            })
        else:
            idx = 0
            while f"{idx}.bak" in used_baks:
                idx += 1
            bak = f"{idx}.bak"
            used_baks.add(bak)
            (target / bak).write_bytes(before)
            manifest.append({"rel": rel, "bak": bak})
        existing.add(rel)


def create_backup_from_changes(workspace_dir: Path, changes: dict) -> Optional[str]:
    """Snapshot files changed by a pass, including files the pass created."""
    if not changes:
        return None
    ws = Path(workspace_dir).resolve()
    root = _backups_root(ws)
    target = None
    try:
        target, backup_id = _allocate_backup_dir(root)
        manifest: list = []
        _append_change_entries(ws, target, manifest, changes)
        if not manifest:
            _discard_incomplete(target)
            return None
        _write_manifest(target, manifest)
        _prune_old_backups(root)
        logger.debug(f"[Evolution] Created backup {backup_id} ({len(manifest)} changed file(s))")
        return backup_id
    except Exception as e:
        logger.warning(f"[Evolution] Failed to create change backup: {e}")
        if target is not None:
            _discard_incomplete(target)
        return None


def add_backup_changes(workspace_dir: Path, backup_id: str, changes: dict) -> bool:
    """Narrow a pre-pass backup to the paths the pass changed.

    The initial backup holds every candidate file. Entries for files the pass
    left alone are dropped, or undo would also revert later edits to them.
    """
    if not changes:
        return True
    if not backup_id or not _BACKUP_ID_RE.match(backup_id):
        return False
    ws = Path(workspace_dir).resolve()
    target = _backups_root(ws) / backup_id
    manifest_path = target / _MANIFEST_NAME
    if not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, list):
            raise ValueError("backup manifest must contain file entries")
        _append_change_entries(ws, target, manifest, changes)
        changed = {Path(path).resolve().relative_to(ws).as_posix() for path in changes}
        _write_manifest(target, [entry for entry in manifest if entry["rel"] in changed])
        return True
    except Exception as e:
        logger.warning(f"[Evolution] Failed to extend backup {backup_id}: {e}")
        return False


def create_backup(workspace_dir: Path, files: List[Path]) -> Optional[str]:
    """Snapshot ``files`` (those that exist) under a new backup id.

    Returns the backup_id, or None when there is nothing to back up.
    """
    existing = [Path(f) for f in files if Path(f).exists()]
    if not existing:
        return None

    root = _backups_root(workspace_dir)
    target = None
    try:
        # Snapshots taken in the same millisecond must not share a directory,
        # or undoing one would restore the other's files.
        target, backup_id = _allocate_backup_dir(root)
        ws = Path(workspace_dir)
        manifest = []
        for idx, src in enumerate(existing):
            # Store under a flat index plus the relative path so restore knows
            # where it came from, even for nested skill files.
            try:
                rel = src.relative_to(ws).as_posix()
            except ValueError:
                rel = src.name
            dst = target / f"{idx}.bak"
            shutil.copy2(src, dst)
            manifest.append({"rel": rel, "bak": f"{idx}.bak"})
        _write_manifest(target, manifest)
        _prune_old_backups(root)
        # Caller logs a combined backup+review line; keep this at debug.
        logger.debug(f"[Evolution] Created backup {backup_id} ({len(manifest)} file(s))")
        return backup_id
    except Exception as e:
        logger.warning(f"[Evolution] Failed to create backup: {e}")
        # A half-written snapshot must not take one of the _MAX_BACKUPS slots.
        if target is not None:
            _discard_incomplete(target)
        return None


def restore_backup_report(workspace_dir: Path, backup_id: str) -> tuple[bool, list[str]]:
    """Restore ``backup_id`` and return ``(ok, created_files_left_in_place)``."""
    if not backup_id or not _BACKUP_ID_RE.match(backup_id):
        return False, []
    target = _backups_root(workspace_dir) / backup_id
    manifest_path = target / _MANIFEST_NAME
    if not manifest_path.exists():
        logger.warning(f"[Evolution] Backup not found: {backup_id}")
        return False, []
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        ws = Path(workspace_dir)
        # Validate the entire snapshot before changing any workspace file.
        # Otherwise a missing payload silently reports success, or a malformed
        # later entry leaves an earlier file restored even though undo failed.
        if not isinstance(manifest, list) or not manifest:
            raise ValueError("backup manifest must contain file entries")
        actions = []
        for entry in manifest:
            if not isinstance(entry, dict) or not isinstance(entry.get("rel"), str) or not entry["rel"]:
                raise ValueError("invalid backup manifest entry")
            dst = ws / entry["rel"]
            # The manifest is a workspace file, so its paths are untrusted.
            if not _is_within_workspace(ws, dst):
                raise ValueError(f"backup entry escapes its directory: {entry}")
            if entry.get("created") is True:
                sha = entry.get("sha256")
                if "bak" in entry or not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha):
                    raise ValueError("invalid created-file manifest entry")
                actions.append(("created", dst, entry["rel"], sha))
            else:
                bak_name = entry.get("bak")
                if not isinstance(bak_name, str) or not bak_name:
                    raise ValueError("invalid backup manifest entry")
                bak = target / bak_name
                if not _is_within_workspace(target, bak):
                    raise ValueError(f"backup entry escapes its directory: {entry}")
                if not bak.is_file():
                    raise FileNotFoundError(f"missing backup payload: {bak_name}")
                actions.append(("restore", dst, entry["rel"], bak))
        skipped: list[str] = []
        for action, dst, rel, payload in actions:
            if action == "restore":
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(payload, dst)
                continue
            if not dst.exists() and not dst.is_symlink():
                continue
            if dst.is_dir() and not dst.is_symlink():
                skipped.append(rel)
                continue
            if hashlib.sha256(dst.read_bytes()).hexdigest() != payload:
                skipped.append(rel)
                continue
            dst.unlink()
        if skipped:
            logger.warning(
                f"[Evolution] Backup {backup_id}: left created file(s) in place "
                f"because they changed after the pass: {', '.join(skipped)}"
            )
        logger.info(f"[Evolution] Restored backup {backup_id} ({len(manifest)} file(s))")
        return True, skipped
    except Exception as e:
        logger.warning(f"[Evolution] Failed to restore backup {backup_id}: {e}")
        return False, []


def restore_backup(workspace_dir: Path, backup_id: str) -> bool:
    """Restore all files captured under ``backup_id``. Returns success."""
    return restore_backup_report(workspace_dir, backup_id)[0]


def _prune_old_backups(root: Path) -> None:
    """Drop the oldest backups beyond _MAX_BACKUPS (sorted by name = chronological).

    Only restorable snapshots consume a slot. A directory without a manifest
    cannot be restored, so keeping it would evict a snapshot the user can still
    undo -- either crash debris or a failure from an older create_backup that
    predates _discard_incomplete.
    """
    try:
        dirs = sorted(
            [d for d in root.iterdir() if d.is_dir()],
            key=lambda p: p.name,
        )
        complete = [d for d in dirs if (d / _MANIFEST_NAME).is_file()]
        for debris in [d for d in dirs if d not in complete]:
            shutil.rmtree(debris, ignore_errors=True)
        for old in complete[:-_MAX_BACKUPS]:
            shutil.rmtree(old, ignore_errors=True)
    except Exception as e:
        logger.debug(f"[Evolution] Backup prune skipped: {e}")
