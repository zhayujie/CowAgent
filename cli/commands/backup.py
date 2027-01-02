"""Portable local backup and restore commands for CowAgent user data."""

import errno
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Optional, Set

import click

from cli.config_json import merge_duplicate_keys
from cli.data_root import data_root
from cli.utils import _ensure_project_on_path, get_project_root, with_env_workspace


def _team():
    """The team file module.

    Imported on use, not at module load: the CLI is installed as its own
    package and only puts the project root on ``sys.path`` when it needs
    something from it.
    """
    _ensure_project_on_path()
    from agent import team

    return team


BACKUP_FORMAT = "cowagent-backup"
# v2 only describes the multi-Agent layout. A single-workspace archive is
# structurally identical to what v1 produced, so it keeps declaring v1 and
# stays restorable by older CowAgent versions.
BACKUP_VERSION = 2
_SINGLE_WORKSPACE_VERSION = 1
_SUPPORTED_BACKUP_VERSIONS = {_SINGLE_WORKSPACE_VERSION, BACKUP_VERSION}
_AGENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SKIP_DIRS = {".git", "__pycache__", "tmp"}
_SKIP_FILES = {".DS_Store"}

# SQLite files owned by CowAgent, relative to each Agent's workspace.
_DATABASES = {Path("memory/long-term/index.db"), Path("system/tasks.db"), Path("guests/data/guest.db")}
_JOURNALS = ("-wal", "-shm", "-journal")

# Zip dates cover 1980-2107. Clamp other mtimes instead of failing the whole
# backup over one file (Python 3.7 has no such option).
_ZIP_OPTIONS = {"strict_timestamps": False} if sys.version_info >= (3, 8) else {}


def _sidecars(path: Path):
    return [path.with_name(path.name + suffix) for suffix in _JOURNALS]


def _is_sqlite(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(16) == b"SQLite format 3\x00"


def _archive_database(archive, path: Path, member: str, staging: Path):
    """Archive one SQLite read snapshot, including any committed WAL frames."""
    if any(p.is_symlink() for p in _sidecars(path)):
        raise ValueError(f"cannot snapshot a database with a symlinked journal: {path}")
    with tempfile.TemporaryDirectory(dir=staging) as directory:
        snapshot = Path(directory) / "snapshot.db"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(str(snapshot))) as target:
                # A stepped copy restarts whenever another connection writes
                # between steps, so it may never finish while CowAgent runs.
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
        shutil.copymode(path, snapshot)
        archive.write(str(snapshot), member)


def _data_root() -> Path:
    return Path(data_root(get_project_root())).resolve()


def _read_config(data_root: Path) -> Optional[dict]:
    """A missing config is valid. None means we must preserve the original bytes."""
    path = data_root / "config.json"
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            value = json.load(handle, object_pairs_hook=merge_duplicate_keys)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _workspace_from_config(config: dict) -> Path:
    return Path(config.get("agent_workspace") or "~/cow").expanduser().resolve()


def _configured_workspaces(config: dict, fallback: Path):
    """Return archive profiles and whether config uses the explicit registry."""
    if config.get("agents"):
        from agent.registry import AgentRegistry

        registry = AgentRegistry.from_config(config)
        return registry.list(), True, registry.default_agent_id
    from agent.registry import AgentProfile

    return [
        AgentProfile("default", "Default", str(Path(fallback).resolve()))
    ], False, "default"


def _legacy_user_data_path(data_root: Path, config: dict) -> Path:
    appdata_dir = config.get("appdata_dir") or ""
    return (data_root / appdata_dir / "user_datas.pkl").resolve()


def _is_within(path: Path, root: Path) -> bool:
    try:
        return os.path.commonpath([str(path.resolve()), str(root.resolve())]) == str(root.resolve())
    except (OSError, ValueError):
        return False


def _iter_workspace_files(
    workspace: Path,
    excluded: Set[Path],
    pruned_dirs: Optional[Set[Path]] = None,
):
    pruned = {Path(path).resolve() for path in (pruned_dirs or ())}
    if not workspace.is_dir():
        return

    def on_error(error: OSError) -> None:
        # A skipped subtree would silently publish an incomplete backup or rollback.
        raise error

    for current, dirnames, filenames in os.walk(str(workspace), onerror=on_error, followlinks=False):
        current_path = Path(current)
        dirnames[:] = [
            name for name in dirnames
            if name not in _SKIP_DIRS
            and not (current_path / name).is_symlink()
            and (current_path / name).resolve() not in pruned
        ]
        for name in filenames:
            path = current_path / name
            if name in _SKIP_FILES or name.endswith((".pyc", ".pyo")):
                continue
            if path.is_symlink() or path.resolve() in excluded:
                continue
            if path.is_file():
                yield path


def create_backup_archive(
    output: Path,
    data_root: Path,
    workspace: Path,
    excluded_paths: Optional[Iterable[Path]] = None,
    *,
    workspace_files: Optional[Iterable[Path]] = None,
) -> dict:
    """Archive the instance, or only the selected workspace files for a rollback."""
    output = Path(output).expanduser().resolve()
    workspace = Path(workspace).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    excluded = {Path(path).expanduser().resolve() for path in (excluded_paths or [])}
    excluded.add(output)

    config = {}
    config_path = legacy_path = None
    if workspace_files is None:
        data_root = Path(data_root).expanduser().resolve()
        config_path = data_root / "config.json"
        settings = _read_config(data_root)
        if settings is not None:
            # A roster can be the only configuration on disk. Use the
            # effective root even when it came entirely from the environment.
            # Fail rather than archive a partial roster after a read error.
            resolved = _team().resolve(
                {**settings, "agent_workspace": str(workspace)}, strict=True
            )
            if settings or resolved.get("agents"):
                config = resolved
        legacy_path = _legacy_user_data_path(data_root, config)
    profiles, explicit_registry, default_agent_id = _configured_workspaces(config, workspace)
    sources = {
        profile.id: Path(profile.workspace).expanduser().resolve()
        for profile in profiles
    }
    workspace_entries = []
    for profile in profiles:
        source = sources[profile.id]
        # The registry only rejects workspaces that are exactly equal, and the
        # default layout nests on purpose: the default Agent owns the instance
        # root while every other Agent lives in `<root>/agents/<id>`. Without
        # pruning, walking the default Agent packs every other Agent a second
        # time under its archive root.
        nested = {
            other
            for other_id, other in sources.items()
            if other_id != profile.id and other != source and _is_within(other, source)
        }
        if workspace_files is None:
            files = list(_iter_workspace_files(source, excluded, nested))
        else:
            files = [path for path in workspace_files if path.resolve() not in excluded]
        databases = {p for p in files if p.relative_to(source) in _DATABASES and _is_sqlite(p)}
        sidecars = {path for db in databases for path in _sidecars(db)}
        files = [p for p in files if p not in sidecars]
        archive_root = (
            f"agents/{profile.id}/workspace"
            if explicit_registry
            else "workspace"
        )
        workspace_entries.append((profile, source, archive_root, files, databases))

    manifest = {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION if explicit_registry else _SINGLE_WORKSPACE_VERSION,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "layout": "agents" if explicit_registry else "workspace",
        "workspace_source": str(sources[default_agent_id]),
        "agents": [],
        # Reserved for the user dimension. User assets live under
        # `<shared root>/users/<user_id>/`, so today they travel inside the
        # default Agent's workspace and this list stays empty. Declaring the
        # slot now means adding per-user archive roots later is an additive
        # change to the v2 manifest instead of a v3 format break.
        "users": [],
        "contents": {
            "config": explicit_registry or (config_path is not None and config_path.is_file()),
            "legacy_user_data": legacy_path is not None and legacy_path.is_file(),
            "agent_workspaces": len(workspace_entries),
            "workspace_files": 0,
            "workspace_bytes": 0,
        },
    }

    # os.replace requires the staging archive and output to share a filesystem.
    temp_dir = Path(tempfile.mkdtemp(prefix="cowagent-backup-", dir=str(output.parent)))
    temp_archive = temp_dir / "backup.zip"
    try:
        with zipfile.ZipFile(
            str(temp_archive), "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True,
            **_ZIP_OPTIONS
        ) as archive:
            if manifest["contents"]["config"]:
                # The archive keeps the roster inside config.json even though a
                # live install stores it separately. An archive is a snapshot,
                # not a layout, and folding it in here keeps one format that
                # every version can both write and read.
                if config:
                    archive.writestr(
                        "data/config.json",
                        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
                    )
                else:
                    # Keep an empty or unparseable file verbatim.
                    archive.write(str(config_path), "data/config.json")
            if manifest["contents"]["legacy_user_data"]:
                archive.write(str(legacy_path), "data/user_datas.pkl")
            for profile, source, archive_root, files, databases in workspace_entries:
                size = 0
                for path in files:
                    member = f"{archive_root}/{path.relative_to(source).as_posix()}"
                    if path in databases:
                        _archive_database(archive, path, member, temp_dir)
                    else:
                        archive.write(str(path), member)
                    size += archive.getinfo(member).file_size
                manifest["agents"].append({
                    "id": profile.id,
                    "name": profile.name,
                    "enabled": profile.enabled,
                    "workspace_source": str(source),
                    "archive_root": archive_root,
                    "workspace_files": len(files),
                    "workspace_bytes": size,
                })
                manifest["contents"]["workspace_files"] += len(files)
                manifest["contents"]["workspace_bytes"] += size
            archive.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            )
        try:
            os.replace(str(temp_archive), str(output))
        except OSError as exc:
            # os.replace is atomic but cannot cross filesystems; shutil.move
            # falls back to copy + remove when the staging dir lands elsewhere.
            if exc.errno != errno.EXDEV:
                raise
            shutil.move(str(temp_archive), str(output))
        try:
            os.chmod(str(output), stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass
    finally:
        shutil.rmtree(str(temp_dir), ignore_errors=True)

    manifest["archive"] = str(output)
    return manifest


def _validate_archive(archive: zipfile.ZipFile) -> dict:
    names = {info.filename for info in archive.infolist()}
    if "manifest.json" not in names:
        raise ValueError("archive is missing manifest.json")
    try:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("archive manifest is invalid") from exc
    version = manifest.get("version")
    if (
        manifest.get("format") != BACKUP_FORMAT
        or version not in _SUPPORTED_BACKUP_VERSIONS
    ):
        raise ValueError("unsupported CowAgent backup format or version")

    # The user dimension is declared but not yet produced. Checked at any
    # version, because the slot travels on single-workspace archives too.
    # Refuse an archive that carries per-user roots instead of silently
    # dropping them: a restore that quietly loses one user's memory is worse
    # than one that stops.
    users = manifest.get("users", [])
    if not isinstance(users, list):
        raise ValueError("archive manifest has an invalid users list")
    if users:
        raise ValueError(
            "archive contains user-scoped workspaces, which this CowAgent "
            "version cannot restore; upgrade before restoring"
        )

    allowed_agent_roots = set()
    if version >= 2 and manifest.get("layout") == "agents":
        agents = manifest.get("agents")
        if not isinstance(agents, list) or not agents:
            raise ValueError("multi-agent archive manifest is missing agents")
        seen_ids = set()
        for item in agents:
            if not isinstance(item, dict):
                raise ValueError("multi-agent archive manifest is invalid")
            agent_id = item.get("id")
            root = item.get("archive_root")
            if not isinstance(agent_id, str) or not _AGENT_ID_RE.fullmatch(agent_id):
                raise ValueError("multi-agent archive contains an invalid Agent ID")
            if agent_id in seen_ids or root != f"agents/{agent_id}/workspace":
                raise ValueError("multi-agent archive contains duplicate or invalid roots")
            seen_ids.add(agent_id)
            allowed_agent_roots.add(root + "/")

    for info in archive.infolist():
        name = info.filename
        path = PurePosixPath(name)
        if not name or path.is_absolute() or ".." in path.parts or "\\" in name:
            raise ValueError(f"unsafe archive path: {name!r}")
        mode = (info.external_attr >> 16) & 0o170000
        if mode == stat.S_IFLNK:
            raise ValueError(f"symbolic links are not allowed in backups: {name!r}")
        if allowed_agent_roots:
            allowed = name.startswith("data/") or any(
                name.startswith(root) for root in allowed_agent_roots
            )
        else:
            allowed = name.startswith(("data/", "workspace/"))
        if name != "manifest.json" and not allowed:
            raise ValueError(f"unexpected archive entry: {name!r}")
    return manifest


def _extract_validated(archive: zipfile.ZipFile, destination: Path) -> dict:
    file_modes = {}
    for info in archive.infolist():
        target = destination.joinpath(*PurePosixPath(info.filename).parts)
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info, "r") as source, target.open("wb") as output:
            shutil.copyfileobj(source, output)
        # Keep staging files readable for config parsing and copying. Apply
        # archived rwx bits only when publishing the destination's sibling.
        # DOS archives may have no Unix mode; keep their existing defaults.
        mode = (info.external_attr >> 16) & 0o777
        if os.name != "nt" and info.create_system == 3 and mode:
            file_modes[target] = mode
        else:
            file_modes.pop(target, None)
    return file_modes


def _atomic_copy(
    source: Path, destination: Path, private: bool = False, mode: Optional[int] = None
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=destination.name + ".", dir=str(destination.parent))
    os.close(fd)
    try:
        shutil.copy2(str(source), temp_name)
        if mode is not None and not private:
            os.chmod(temp_name, mode)
        os.replace(temp_name, str(destination))
        if private:
            try:
                os.chmod(str(destination), stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
    finally:
        if os.path.exists(temp_name):
            os.remove(temp_name)


def _restore_workspace_file(source: Path, destination: Path, relative: Path, mode) -> None:
    # An interrupted installation can leave a valid WAL beside the old main
    # file even after the service stops. Let SQLite recover it before replacing
    # the main file, or the old WAL can be replayed over the restored snapshot.
    if relative in _DATABASES and not any(p.exists() for p in _sidecars(source)):
        journals = _sidecars(destination)
        if any(os.path.lexists(p) for p in journals) and _is_sqlite(source):
            if destination.is_symlink() or any(p.is_symlink() for p in journals):
                raise ValueError(f"cannot recover a symlinked database or journal: {destination}")
            if destination.is_file():
                with closing(sqlite3.connect(destination.as_uri() + "?mode=rw", uri=True)) as conn:
                    conn.execute("PRAGMA journal_mode=DELETE").fetchone()
            if any(p.exists() for p in journals):
                raise ValueError(f"could not retire existing SQLite journals: {destination}")
    _atomic_copy(source, destination, mode=mode)


def _workspace_copies(source_root: Path, target: Path):
    for source in _iter_workspace_files(source_root, set()):
        relative = source.relative_to(source_root)
        destination = target / relative
        if not _is_within(destination, target):
            raise ValueError(f"unsafe workspace destination: {relative}")
        yield source, destination, relative


def _multi_agent_destinations(
    manifest: dict,
    archived_config: dict,
    current_config: dict,
    workspace_root: Optional[Path],
):
    """Resolve safe restore destinations without trusting archived paths."""
    from agent.registry import AgentRegistry

    archived_registry = AgentRegistry.from_config(archived_config)
    manifest_ids = [item["id"] for item in manifest.get("agents", [])]
    configured_ids = [profile.id for profile in archived_registry.list()]
    if sorted(manifest_ids) != sorted(configured_ids):
        raise ValueError("archive Agent registry does not match its workspace manifest")

    current_registry = None
    if current_config.get("agents"):
        try:
            current_registry = AgentRegistry.from_config(current_config)
        except ValueError:
            current_registry = None

    # An explicit --workspace wins; otherwise reuse the instance root this
    # machine already runs on, and only fall back to the single-Agent default
    # on a fresh machine.
    base = (
        Path(workspace_root).expanduser().resolve()
        if workspace_root is not None
        else _workspace_from_config(current_config)
    )
    default_agent_id = archived_registry.default_agent_id
    destinations = {}
    for agent_id in manifest_ids:
        current = None
        if workspace_root is None and current_registry is not None:
            try:
                current = current_registry.get(agent_id, require_enabled=False)
            except KeyError:
                pass
        if current is not None:
            destinations[agent_id] = current.workspace_path.resolve()
            continue
        # Mirror AgentRegistry.from_config: the default Agent owns the instance
        # root, every other Agent lands in `agents/<id>`. Restoring into the
        # same layout the registry derives keeps the workspace keys in the
        # restored config redundant rather than load-bearing, so hand-removing
        # one later cannot relocate an Agent away from its restored data.
        destination = (
            base if agent_id == default_agent_id else base / "agents" / agent_id
        )
        if not _is_within(destination, base):
            raise ValueError(f"unsafe Agent workspace destination: {agent_id}")
        destinations[agent_id] = destination
    if len({str(path) for path in destinations.values()}) != len(destinations):
        raise ValueError("multiple Agents resolve to the same workspace destination")
    return archived_registry, destinations


def restore_backup_archive(
    archive_path: Path,
    data_root: Path,
    workspace: Optional[Path] = None,
    *,
    before_workspace_restore: Optional[Callable[[Optional[str], Path, Iterable[Path]], None]] = None,
) -> dict:
    """Merge a validated backup, optionally protecting its destinations before the first copy."""
    archive_path = Path(archive_path).expanduser().resolve()
    data_root = Path(data_root).expanduser().resolve()
    # Even the default ~/cow root can have a team.json without a config.json.
    current_config = _team().resolve(
        with_env_workspace(_read_config(data_root) or {}), strict=True
    )

    temp_dir = Path(tempfile.mkdtemp(prefix="cowagent-restore-"))
    try:
        with zipfile.ZipFile(str(archive_path), "r") as archive:
            manifest = _validate_archive(archive)
            file_modes = _extract_validated(archive, temp_dir)

        archived_config_path = temp_dir / "data" / "config.json"
        archived_config = {}
        if archived_config_path.is_file():
            with archived_config_path.open("r", encoding="utf-8-sig") as handle:
                value = json.load(handle, object_pairs_hook=merge_duplicate_keys)
            if not isinstance(value, dict):
                raise ValueError("archived config.json must contain an object")
            archived_config = value

        restored_config = dict(archived_config)
        multi_agent = (
            manifest.get("version", 1) >= 2
            and manifest.get("layout") == "agents"
        )
        destinations = {}
        if multi_agent:
            if not restored_config.get("agents"):
                raise ValueError("multi-agent archive is missing its Agent registry")
            archived_registry, destinations = _multi_agent_destinations(
                manifest, restored_config, current_config, workspace
            )
            restored_agents = []
            for raw in restored_config["agents"]:
                item = dict(raw)
                item["workspace"] = str(destinations[item["id"]])
                restored_agents.append(item)
            restored_config["agents"] = restored_agents
            default_agent_id = archived_registry.default_agent_id
            restored_config["default_agent_id"] = default_agent_id
            target_workspace = destinations[default_agent_id]
            # Keep the singular key aligned for older extensions that still
            # inspect it even when an explicit registry is configured.
            restored_config["agent_workspace"] = str(target_workspace)
            from agent.registry import AgentRegistry

            AgentRegistry.from_config(restored_config)
        else:
            if workspace is not None:
                target_workspace = Path(workspace).expanduser().resolve()
            elif current_config.get("agent_workspace"):
                target_workspace = _workspace_from_config(current_config)
            else:
                # Do not trust an archive-controlled absolute destination on a
                # fresh machine. Portable restores default to ~/cow unless the
                # operator supplies --workspace.
                target_workspace = Path("~/cow").expanduser().resolve()
            if restored_config:
                restored_config["agent_workspace"] = str(target_workspace)

        if restored_config:
            appdata_dir = restored_config.get("appdata_dir") or ""
            if appdata_dir:
                archived_appdata = (data_root / appdata_dir).resolve()
                if not _is_within(archived_appdata, data_root):
                    # Keep legacy user data under the selected data root
                    # instead of writing to an archive-controlled path.
                    restored_config["appdata_dir"] = ""
        restored_files = 0
        restored_agents = []
        if multi_agent:
            roots = [(item["id"], destinations[item["id"]], temp_dir / item["archive_root"])
                     for item in manifest["agents"]]
        else:
            roots = [(None, target_workspace, temp_dir / "workspace")]

        if before_workspace_restore is not None:
            for agent_id, target, source_root in roots:
                if not target.is_dir():
                    continue
                paths = [destination for _, destination, _ in _workspace_copies(source_root, target)]
                if multi_agent and agent_id == default_agent_id:
                    # team.write() also publishes a roster when the incoming
                    # archive carries it only inside config.json.
                    paths.append(_team().team_file(restored_config))
                before_workspace_restore(agent_id, target, paths)

        for agent_id, target, source_root in roots:
            count = 0
            for source, destination, relative in _workspace_copies(source_root, target):
                _restore_workspace_file(source, destination, relative, file_modes.get(source))
                count += 1
            restored_files += count
            if multi_agent:
                restored_agents.append({"id": agent_id, "workspace": str(target), "files": count})

        # Publish config only after every workspace file has been validated
        # and copied. A copy failure cannot leave config pointing at a partial
        # multi-agent restore.
        if restored_config:
            # Split the archive's single blob back into the two files a live
            # install keeps: the roster travels inside config.json, but it is
            # not read from there any more.
            team = _team()
            published = {
                key: value
                for key, value in restored_config.items()
                if key not in team.TEAM_KEYS
            }
            if multi_agent:
                team.write(
                    published,
                    {
                        "agents": team.compact(
                            restored_config["agents"], published, default_agent_id
                        ),
                        "default_agent_id": default_agent_id,
                        "channel_instances": restored_config.get("channel_instances") or [],
                    },
                )
            config_temp = temp_dir / "restored-config.json"
            with config_temp.open("w", encoding="utf-8") as handle:
                json.dump(published, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            _atomic_copy(config_temp, data_root / "config.json", private=True)

        legacy_source = temp_dir / "data" / "user_datas.pkl"
        if legacy_source.is_file():
            effective_config = restored_config or current_config
            legacy_destination = _legacy_user_data_path(data_root, effective_config)
            _atomic_copy(legacy_source, legacy_destination, private=True)

        return {
            "manifest": manifest,
            "workspace": str(target_workspace),
            "workspace_files": restored_files,
            "agents": restored_agents,
            "config_restored": bool(restored_config),
            "legacy_user_data_restored": legacy_source.is_file(),
        }
    finally:
        shutil.rmtree(str(temp_dir), ignore_errors=True)


@click.command("backup")
@click.option(
    "--output",
    "-o",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Output .zip path (default: ./cow-backup-<timestamp>.zip).",
)
def backup_command(output: Optional[Path]):
    """Back up config, persona, memory, skills, knowledge, and schedules."""
    data_root = _data_root()
    config = with_env_workspace(_read_config(data_root) or {})
    workspace = _workspace_from_config(config)
    if output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        output = Path.cwd() / f"cow-backup-{stamp}.zip"
    result = create_backup_archive(output, data_root, workspace)
    click.echo(click.style("✓ Backup created", fg="green"))
    click.echo(f"  Archive: {result['archive']}")
    click.echo(f"  Agent workspaces: {result['contents']['agent_workspaces']}")
    click.echo(f"  Workspace files: {result['contents']['workspace_files']}")
    click.echo("  Keep this archive private: it may contain API keys and personal data.")


@click.command("restore")
@click.argument("archive", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--workspace",
    type=click.Path(file_okay=False, path_type=Path),
    help="Restore a single workspace here, or use this as the root for Agent subdirectories.",
)
@click.option("--yes", is_flag=True, help="Confirm overwriting matching files.")
def restore_command(archive: Path, workspace: Optional[Path], yes: bool):
    """Restore a backup without deleting unrelated destination files."""
    from cli.commands.process import _read_pid

    pid = _read_pid()
    if pid:
        raise click.ClickException(
            f"CowAgent is running (PID: {pid}). Run 'cow stop' before restoring."
        )
    if not yes:
        click.confirm(
            "Restore this archive and overwrite matching config/workspace files?",
            abort=True,
        )

    data_root = _data_root()
    current_config = with_env_workspace(_read_config(data_root) or {})
    current_workspace = _workspace_from_config(current_config)
    archive = archive.resolve()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    rollback = archive.with_name(f"cow-pre-restore-{stamp}.zip")
    covered_workspace = None
    has_current_data = (data_root / "config.json").is_file() or current_workspace.is_dir()
    if has_current_data:
        snapshot = create_backup_archive(
            rollback,
            data_root,
            current_workspace,
            excluded_paths={archive},
        )
        if snapshot["layout"] == "workspace":
            covered_workspace = Path(snapshot["workspace_source"])
        click.echo(f"Rollback backup: {rollback}")

    def backup_target(agent_id, target, paths):
        if target == covered_workspace:
            return
        existing = [path for path in dict.fromkeys(paths)
                    if path.is_file() and not path.is_symlink() and _is_within(path, target)]
        if existing:
            suffix = f"-{agent_id}" if agent_id else ""
            output = archive.with_name(f"cow-pre-restore-workspace-{stamp}{suffix}.zip")
            create_backup_archive(output, data_root, target, workspace_files=existing)
            click.echo(f"Workspace rollback backup: {output}")
            click.echo(f"  Restore target (--workspace): {target}")

    result = restore_backup_archive(
        archive, data_root, workspace,
        before_workspace_restore=backup_target if workspace is not None else None,
    )
    click.echo(click.style("✓ Backup restored", fg="green"))
    click.echo(f"  Workspace: {result['workspace']}")
    if result["agents"]:
        click.echo(f"  Agent workspaces: {len(result['agents'])}")
    click.echo(f"  Restored files: {result['workspace_files']}")
