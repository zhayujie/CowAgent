"""Local, provider-free comparison of Markdown with the published files table."""
import hashlib
import json
import os
import sqlite3
import stat
import sys
from collections import Counter
from contextlib import closing, redirect_stdout
from pathlib import Path, PurePosixPath, PureWindowsPath

import click

from cli.config_json import merge_duplicate_keys
from cli.utils import _ensure_project_on_path, get_data_root


_HINTS = {
    "unindexed": "No published hash. Check the next sync and its embedding errors.",
    "changed": "The indexed hash differs. The last published version may still be searchable.",
    "index_only": "No matching scan input. Check moves, deletions and knowledge root changes.",
    "unreadable": "Check file permissions and UTF-8 encoding, then audit again.",
    "skipped_link": "Inspect this link separately. The audit does not follow source links.",
    "unavailable": "Restore access to the source directory and retry before assuming deletion.",
}
_INCOMPLETE = {"unreadable", "skipped_link", "unavailable"}


def _linked(path):
    return path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def _index(path):
    # MemoryStorage opens a writer, initializes schema and schedules maintenance.
    # Read only published file metadata, never staged inputs or chunk text.
    if _linked(path):
        raise click.ClickException("Cannot audit a linked memory index.")
    try:
        initial = path.stat()
    except FileNotFoundError:
        return None
    if not path.is_file():
        raise click.ClickException("Expected a regular memory index file.")
    wal = path.with_name(path.name + "-wal")
    shm = path.with_name(path.name + "-shm")
    journal = path.with_name(path.name + "-journal")
    if any(_linked(sidecar) for sidecar in (wal, shm, journal)):
        raise click.ClickException("Cannot audit a linked SQLite journal.")
    # Opening even mode=ro on a stopped WAL database can create sidecars.
    # Only use immutable for a quiescent database, never to ignore a live WAL.
    live = wal.exists()
    if journal.exists() or (live and not shm.exists()):
        raise click.ClickException("SQLite journal state is incomplete. Retry after a clean shutdown.")
    uri = path.as_uri() + ("?mode=ro" if live else "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        rows = db.execute("SELECT source, path, hash FROM files WHERE source IN ('memory','knowledge')")
        published = {}
        for source, key, digest in rows:
            if not isinstance(key, str) or not isinstance(digest, str):
                raise click.ClickException("Invalid file metadata. Check SQLite integrity.")
            published[source, key] = digest
    after = path.stat()
    if not live and (wal.exists() or journal.exists() or initial.st_mtime_ns != after.st_mtime_ns
                     or not os.path.samestat(initial, after)):
        raise click.ClickException("The index changed during the audit. Retry when idle.")
    return published


def _digest(path):
    # Match sync's UTF-8 text read (including universal newlines) in bounded space.
    digest = hashlib.sha256()
    nonblank = False
    with path.open(encoding="utf-8") as stream:
        for block in iter(lambda: stream.read(65536), ""):
            nonblank = nonblank or bool(block.strip())
            digest.update(block.encode("utf-8"))
    return digest.hexdigest(), nonblank


def _audit(workspace, shared, knowledge_enabled):
    from common import state_dir
    from common.memory_sources import knowledge_page, memory_note

    memory = state_dir.memory_dir(base=workspace)
    index = state_dir.memory_index_db(base=workspace, ensure=False)
    if not workspace.is_dir():
        raise click.ClickException("Agent workspace unavailable. Check the selected Agent.")
    if _linked(memory) or _linked(index.parent):
        raise click.ClickException("Cannot audit a linked memory or index directory.")
    published = _index(index)
    remaining = published if published is not None else {}
    issues = []
    counts = Counter()

    def record(reason, key):
        counts[reason] += 1
        issues.append({"reason": reason, "path": key})

    def compare(source, key, path):
        old = remaining.pop((source, key), None)
        try:
            if _linked(path):
                record("skipped_link", key)
                return
            if not stat.S_ISREG(path.stat().st_mode):
                record("unreadable", key)
                return
            digest, nonblank = _digest(path)
        except (OSError, UnicodeError):
            record("unreadable", key)
            return
        if old is None:
            if nonblank:  # sync skips new blank notes
                record("unindexed", key)
        elif old != digest:
            record("changed", key)
        else:
            counts["current"] += 1

    def scan(source, root, eligible):
        # Never infer a deletion from an incomplete directory listing.
        complete = True

        def failed(error):
            nonlocal complete
            complete = False

        if _linked(root):
            record("skipped_link", source)
            return
        try:
            root.stat()
        except FileNotFoundError:
            if any(s == source for s, _ in remaining):
                record("unavailable", source)
            return
        except OSError:
            record("unavailable", source)
            return
        for directory, dirs, files in os.walk(root, onerror=failed):
            folder = Path(directory)
            for name in list(dirs):
                child = folder / name
                if source == "memory" and (name.startswith(".") or name == "dreams"):
                    dirs.remove(name)
                elif _linked(child):
                    dirs.remove(name)
                    record("skipped_link", (Path(source) / child.relative_to(root)).as_posix())
                    complete = False
            for name in files:
                path = folder / name
                relative = path.relative_to(root)
                if eligible(relative):
                    compare(source, (Path(source) / relative).as_posix(), path)
        if not complete:
            record("unavailable", source)
            return
        for kind, key in remaining:
            if kind == source:
                # Index keys are labels only. Never open a path supplied by SQLite.
                relative = PurePosixPath(key)
                if PureWindowsPath(key).anchor or ".." in relative.parts:
                    record("unreadable", source)
                else:
                    record("index_only", key)

    main = state_dir.memory_file(base=workspace)
    try:
        main.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        remaining.pop(("memory", "MEMORY.md"), None)
        record("unreadable", "MEMORY.md")
    else:
        compare("memory", "MEMORY.md", main)
    scan("memory", memory, memory_note)
    knowledge = "disabled"
    if knowledge_enabled:
        own = workspace / "knowledge"
        root = own if own.exists() or _linked(own) else shared / "knowledge"
        knowledge = "local" if root == own else "shared"
        scan("knowledge", root, knowledge_page)
    return {
        "index": "absent" if published is None else "present",
        "knowledge": knowledge,
        "current": counts.pop("current", 0),
        "counts": dict(sorted(counts.items())),
        "issues": sorted(issues, key=lambda item: item["path"]),
        "actions": {key: _HINTS[key] for key in sorted(counts)},
    }


def _read_object(path, pairs_hook=None):
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs_hook)
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict):
        raise ValueError
    return value


@click.group(context_settings={"help_option_names": ["--help"]})
def memory():
    """Inspect local memory files without starting the Agent."""


@memory.command()
@click.option("--agent", help="Configured Agent ID (defaults to the default Agent).")
@click.option("--json", "as_json", is_flag=True, help="Print a machine-readable report.")
@click.option("--limit", type=click.IntRange(min=1), help="Limit listed paths without changing totals.")
def audit(agent, as_json, limit):
    """Compare memory and knowledge files to the published SQLite index.

    Exit 0 for a match, 1 for differences or no index, 2 for an incomplete audit.
    """
    try:
        _ensure_project_on_path()
        with redirect_stdout(sys.stderr):
            from agent import team
            from agent.registry import AgentRegistry

            settings = _read_object(Path(get_data_root()) / "config.json", merge_duplicate_keys)
            # Fail closed on a broken roster instead of auditing a fallback Agent.
            if not isinstance(settings.get("agent_workspace", ""), str):
                raise ValueError
            roster = _read_object(team.team_file(settings))
            settings.update({key: roster[key] for key in team.TEAM_KEYS if key in roster})
            registry = AgentRegistry.from_config(settings)
            try:
                selected = registry.get(agent, require_enabled=False)
            except KeyError:
                raise click.ClickException("Unknown Agent. Check --agent.") from None
            shared = registry.get().workspace_path
        report = _audit(selected.workspace_path, shared, settings.get("knowledge", True))
    except (ValueError, OSError, sqlite3.Error, click.ClickException) as exc:
        message = str(exc) if isinstance(exc, click.ClickException) else (
            "Cannot read the Agent configuration or memory index. Check permissions and SQLite schema."
        )
        click.echo(json.dumps({"error": message}) if as_json else message, err=True)
        raise click.exceptions.Exit(2)

    report["agent"] = selected.id
    report["omitted"] = max(0, len(report["issues"]) - limit) if limit else 0
    report["issues"] = report["issues"][:limit]
    if as_json:
        click.echo(json.dumps(report, sort_keys=True))
    else:
        click.echo(f"Agent {selected.id} | index {report['index']} | knowledge {report['knowledge']} "
                   f"| {report['current']} current")
        if report["index"] == "absent":
            click.echo("No published index. Initialize the Agent and allow the first sync to finish.")
        for item in report["issues"]:
            click.echo(f"{item['reason']:14} {item['path']!r}")
        if report["omitted"]:
            click.echo(f"{report['omitted']} more entries omitted")
        for reason, action in report["actions"].items():
            click.echo(f"{reason} ({report['counts'][reason]})  {action}")
    if _INCOMPLETE.intersection(report["counts"]):
        raise click.exceptions.Exit(2)
    if report["counts"] or report["index"] == "absent":
        raise click.exceptions.Exit(1)
