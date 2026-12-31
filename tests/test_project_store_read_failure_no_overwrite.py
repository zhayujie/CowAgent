"""A transient read failure on projects.json / session_prefs.json must not be
followed by a full rewrite of the empty fallback, which would erase every other
record (and, for session_prefs, every other session's permission pin).
"""

import builtins
import os

import pytest

from agent.workspace import project_store, session_prefs


@pytest.fixture
def store(tmp_path, monkeypatch):
    import common.state_dir as state_dir

    monkeypatch.setattr(state_dir, "shared_root", lambda *a, **k: tmp_path)
    proj = tmp_path / "proj"
    proj.mkdir()
    return tmp_path, str(proj)


def _fail_read_once(monkeypatch, path):
    real_open = builtins.open
    failed = [False]

    def failing_open(file, mode="r", *args, **kwargs):
        if (not failed[0] and os.fspath(file) == path
                and "r" in mode and "b" not in mode):
            failed[0] = True
            raise OSError("transient read failure")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", failing_open)


def test_project_read_failure_preserves_other_bindings(store, monkeypatch):
    root, proj = store
    project_store.set_project_dir("s1", proj, agent_id="a1")
    path = project_store._store_file()
    original = open(path, "rb").read()

    _fail_read_once(monkeypatch, path)
    with pytest.raises(OSError, match="read failure"):
        project_store.set_project_dir("s2", proj, agent_id="a1")
    assert open(path, "rb").read() == original


def test_session_prefs_read_failure_preserves_other_pins(store, monkeypatch):
    root, _ = store
    session_prefs.set_prefs("s1", "a1", permission="read-only", model="saved")
    path = session_prefs._store_file()
    original = open(path, "rb").read()

    _fail_read_once(monkeypatch, path)
    with pytest.raises(OSError, match="read failure"):
        session_prefs.set_prefs("s2", "a1", permission="full-access")
    assert open(path, "rb").read() == original
    assert session_prefs.get_prefs("s1", "a1")["permission"] == "read-only"


def test_healthy_read_still_writes(store):
    _, proj = store
    project_store.set_project_dir("s1", proj, agent_id="a1")
    project_store.set_project_dir("s2", proj, agent_id="a1")
    assert project_store.get_project_dir("s1", "a1") == proj
    assert project_store.get_project_dir("s2", "a1") == proj
