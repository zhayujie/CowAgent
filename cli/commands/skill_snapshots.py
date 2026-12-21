"""Inspect one skill in native self-evolution backups without applying undo."""
import difflib
import hashlib
import json
import re
import tempfile
from contextlib import suppress
from pathlib import Path

import click

from cli.utils import get_workspace_dir

_MAX_BYTES = 4 * 1024 * 1024


def _checked(root, *parts):
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("Linked paths are not supported")
    return path


def _read(path):
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Missing or invalid {path.name}")
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError(f"{path.name} exceeds 4 MiB")
    return data


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate manifest field")
    return result


def _find(folder, rel):
    """Return a previous file or a creation marker. Ignore unrelated content."""
    from agent.evolution.backup import _MANIFEST_NAME

    raw = _read(_checked(folder, _MANIFEST_NAME))
    entries = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(entries, list) or not all(
        isinstance(e, dict) and isinstance(e.get("rel"), str) for e in entries
    ):
        raise ValueError("Invalid manifest")
    # Older Windows snapshots used native separators.
    matches = [e for e in entries if e["rel"].replace("\\", "/") == rel]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Ambiguous skill entry")
    entry = matches[0]
    if entry.get("created") is True:
        digest = entry.get("sha256")
        if "bak" in entry or not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("Invalid creation marker")
        return digest, None
    bak = entry.get("bak")
    if ("created" in entry or not isinstance(bak, str) or not re.fullmatch(r"[0-9]+\.bak", bak)
            or sum(e.get("bak") == bak for e in entries) != 1):
        raise ValueError("Invalid or ambiguous backup payload")
    data = _read(_checked(folder, bak))
    return hashlib.sha256(data).hexdigest(), data


def _diff(previous, current, backup_id):
    if current is None:
        click.echo("The current file is missing. Use --export-to to recover a copy.")
        return
    try:
        lines = [data.decode("utf-8").splitlines(keepends=True) for data in (previous, current)]
    except UnicodeDecodeError:
        raise ValueError("Diff requires UTF-8. Use --export-to for a byte copy.") from None
    if any(len(side) > 2000 or any(len(line) > 4096 for line in side) for side in lines):
        raise ValueError("Too large for terminal diff. Use --export-to for a byte copy.")
    for line in difflib.unified_diff(*lines, fromfile=backup_id, tofile="current", lineterm=""):
        # Do not send terminal control sequences from a skill to the console.
        text = "".join(c if c.isprintable() else ascii(c)[1:-1] for c in line.rstrip("\n"))
        click.echo(text)
        if line.startswith(("+", "-", " ")) and not line.startswith(("+++", "---")) and not line.endswith("\n"):
            click.echo("\\ No newline at end of file")


def _export(workspace, directory, name, previous):
    target = Path(directory).resolve(strict=True)
    if workspace == target or workspace in target.parents:
        raise ValueError("Choose a directory outside this agent's workspace")
    stream = tempfile.NamedTemporaryFile(dir=target, prefix=name + "-", suffix=".txt", delete=False)
    try:
        with stream:
            stream.write(previous)
    except BaseException:
        with suppress(OSError):
            Path(stream.name).unlink()
        raise
    click.echo(f"Saved a separate copy to {stream.name}")


def inspect_snapshots(name, agent, backup, diff, export_to):
    if (diff or export_to) and not backup:
        raise click.UsageError("Select one snapshot with --backup ID")
    if diff and export_to:
        raise click.UsageError("Choose --diff or --export-to")
    try:
        workspace = Path(get_workspace_dir(agent)).resolve()
        from agent.evolution.backup import _BACKUP_DIRNAME, _BACKUP_ID_RE

        if backup is not None and not _BACKUP_ID_RE.fullmatch(backup):
            raise ValueError("Invalid backup ID")
        folder = _checked(workspace, "memory", _BACKUP_DIRNAME)
        current = None
        if not export_to:
            path = _checked(workspace, "skills", name, "SKILL.md")
            if path.exists():
                current = _read(path)
        current_sha = hashlib.sha256(current).hexdigest() if current is not None else None
        ids = []
        if backup:
            ids = [backup]
        elif folder.is_dir():
            ids = sorted((p.name for p in folder.iterdir() if _BACKUP_ID_RE.fullmatch(p.name)),
                         reverse=True)
        found = False
        for key in ids:
            try:
                item = _find(_checked(folder, key), f"skills/{name}/SKILL.md")
            except (OSError, ValueError, RecursionError) as exc:
                if backup:
                    raise
                click.echo(f"{key} unavailable: {exc}", err=True)
                continue
            if item is None:
                continue
            found = True
            digest, prior = item
            if export_to:
                if prior is None:
                    raise ValueError("This pass created the skill. No earlier copy to export.")
                _export(workspace, export_to, name, prior)
                return
            status = "missing" if current is None else "same" if digest == current_sha else "different"
            if prior is None:
                click.echo(f"{key} created, no earlier copy (current vs created: {status})")
                if diff:
                    raise ValueError("This pass created the skill. No previous file to recover.")
                continue
            click.echo(f"{key} current: {status}  before SHA-256: {digest}")
            if diff:
                _diff(prior, current, key)
        if not found:
            raise ValueError("No retained snapshot for this skill and selection")
    except KeyError:
        raise click.ClickException("Unknown agent") from None
    except (OSError, ValueError, RuntimeError) as exc:
        raise click.ClickException(str(exc)) from exc
