"""Portable backups include transactions committed before a WAL checkpoint."""
import json
import shutil
import sqlite3
import zipfile
from contextlib import closing

import pytest

from cli.commands import backup
from cli.commands.backup import create_backup_archive, restore_backup_archive


@pytest.mark.parametrize("db_name", [
    "memory/long-term/index.db", "system/tasks.db", "guests/data/guest.db",
])
def test_backup_survives_checkpoint_while_archiving(tmp_path, monkeypatch, db_name):
    workspace = tmp_path / "source"
    db = workspace / db_name
    db.parent.mkdir(parents=True)
    output = tmp_path / "backup.zip"
    member = f"workspace/{db_name}"
    original_write = zipfile.ZipFile.write
    # Fix one possible filesystem enumeration order: the main file before its WAL.
    walk = backup._iter_workspace_files
    monkeypatch.setattr(backup, "_iter_workspace_files", lambda *args: sorted(walk(*args)))

    with closing(sqlite3.connect(db)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE notes (value TEXT)")
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        writer.execute("INSERT INTO notes VALUES ('committed before backup')")
        writer.commit()

        def write_and_checkpoint(bundle, filename, arcname, *args, **kwargs):
            original_write(bundle, filename, arcname, *args, **kwargs)
            if arcname == member:
                assert writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0

        monkeypatch.setattr(zipfile.ZipFile, "write", write_and_checkpoint)
        create_backup_archive(output, tmp_path / "data", workspace)

    target = tmp_path / "restored"
    restore_backup_archive(output, tmp_path / "restored-data", target)
    with closing(sqlite3.connect(target / db_name)) as restored:
        assert restored.execute("SELECT value FROM notes").fetchall() == [("committed before backup",)]
    with zipfile.ZipFile(output) as bundle:
        assert set(bundle.namelist()) == {"manifest.json", member}
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["contents"]["workspace_files"] == 1
        assert manifest["contents"]["workspace_bytes"] == bundle.getinfo(member).file_size


def test_live_database_is_copied_in_a_single_step(tmp_path, monkeypatch):
    # A stepped copy restarts on every concurrent write, so a busy database
    # might never finish backing up.
    calls = []

    class RecordingConnection(sqlite3.Connection):
        def backup(self, target, **kwargs):
            calls.append(kwargs)
            return super().backup(target, **kwargs)

    workspace = tmp_path / "source"
    db = workspace / "memory/long-term/index.db"
    db.parent.mkdir(parents=True)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE notes (value)")
        conn.commit()
    connect = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, factory=RecordingConnection, **k))

    create_backup_archive(tmp_path / "backup.zip", tmp_path / "data", workspace)

    assert len(calls) == 1
    assert calls[0].get("pages", -1) <= 0


def test_restoring_snapshot_over_a_stopped_database_with_an_old_wal(tmp_path):
    relative = "memory/long-term/index.db"
    workspace, target = tmp_path / "source", tmp_path / "target"
    source, destination = workspace / relative, target / relative
    source.parent.mkdir(parents=True)
    destination.parent.mkdir(parents=True)
    with closing(sqlite3.connect(source)) as conn:
        conn.execute("CREATE TABLE notes (value)")
        conn.execute("INSERT INTO notes VALUES ('archived')")
        conn.commit()
    output = tmp_path / "backup.zip"
    create_backup_archive(output, tmp_path / "data", workspace)

    # Capture a stable main file and its matching WAL while the connection is
    # idle. No connection is open on the restore destination.
    old = tmp_path / "old.db"
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE notes (value)")
        conn.execute("INSERT INTO notes VALUES ('old destination')")
        conn.commit()
        for suffix in ("", "-wal"):
            shutil.copyfile(str(old) + suffix, str(destination) + suffix)

    restore_backup_archive(output, tmp_path / "restored-data", target)
    with closing(sqlite3.connect(destination)) as conn:
        assert conn.execute("SELECT value FROM notes").fetchall() == [("archived",)]
