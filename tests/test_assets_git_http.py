"""Two devices syncing through another one's /api/assets/git over HTTP, with
the sync token checked on every request."""

import os
import threading
from pathlib import Path
from types import SimpleNamespace
from wsgiref.simple_server import WSGIRequestHandler, make_server

import pytest

pytest.importorskip("dulwich")
web = pytest.importorskip("web")

from agent.assets import hub  # noqa: E402
from agent.assets.activity import Activity  # noqa: E402
from agent.assets.repo import AssetRepo  # noqa: E402
from agent.assets.service import MODE_HUB, AssetService  # noqa: E402
from agent.assets.sync import Remote, SyncError, sync_round  # noqa: E402
from channel.web.api import assets as assets_api  # noqa: E402

TOKEN = "cowd.d_abc.secret"
OTHER = "cowd.d_xyz.secret"


class _Quiet(WSGIRequestHandler):
    def log_message(self, *args):
        pass


class _FakeService:
    def __init__(self, hub_path):
        self.hub_path = hub_path
        self.activity = Activity(hub_path.parent / "activity.json")
        self.kicked = 0

    def mode(self):
        return MODE_HUB

    def kick(self):
        self.kicked += 1

    note_transfer = AssetService.note_transfer


@pytest.fixture
def server(tmp_path, monkeypatch):
    from channel.web.core import devices

    hub_path = tmp_path / "hub.git"
    hub.init(hub_path)
    service = _FakeService(hub_path)
    monkeypatch.setattr(assets_api, "_service", lambda: service)

    def verify(token, ip=""):
        if token == TOKEN:
            return {"id": "d_abc", "name": "laptop", "scope": "sync"}
        if token == OTHER:
            return {"id": "d_xyz", "name": "phone", "scope": "sync"}
        if token == "cowd.d_console.secret":
            return {"id": "d_console", "name": "browser", "scope": ""}
        return None

    monkeypatch.setattr(devices, "verify", verify)
    app = web.application(("/api/assets/git(/.*)?", "AssetsGitHandler"),
                          {"AssetsGitHandler": assets_api.AssetsGitHandler})
    httpd = make_server("127.0.0.1", 0, app.wsgifunc(), handler_class=_Quiet)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_port}/api/assets/git", service
    httpd.shutdown()


def _repo(tmp_path: Path, name: str) -> AssetRepo:
    root = tmp_path / name
    root.mkdir()
    return AssetRepo(root, tmp_path / f"{name}.git", author=f"{name} <{name}@cowagent>".encode())


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def test_sync_over_http(tmp_path, server):
    url, service = server
    a, b = _repo(tmp_path, "laptop"), _repo(tmp_path, "phone")
    _write(a.root, "MEMORY.md", "- likes tea\n")
    sync_round(a, Remote(url, "cow", TOKEN))
    assert service.kicked == 1
    sync_round(b, Remote(url, "cow", TOKEN), joining=True)
    assert (b.root / "MEMORY.md").read_text() == "- likes tea\n"
    _write(b.root, "MEMORY.md", "- likes tea\n- runs on sundays\n")
    sync_round(b, Remote(url, "cow", TOKEN))
    sync_round(a, Remote(url, "cow", TOKEN))
    assert "runs on sundays" in (a.root / "MEMORY.md").read_text()


def test_the_hub_notes_what_went_where(tmp_path, server):
    url, service = server
    a, b = _repo(tmp_path, "laptop"), _repo(tmp_path, "phone")
    _write(a.root, "MEMORY.md", "- likes tea\n")
    _write(a.root, "USER.md", "name: Zhang\n")
    sync_round(a, Remote(url, "cow", TOKEN))
    sync_round(b, Remote(url, "cow", OTHER), joining=True)
    _write(a.root, "MEMORY.md", "- likes tea\n- runs\n")
    sync_round(a, Remote(url, "cow", TOKEN))
    sync_round(b, Remote(url, "cow", OTHER))
    sync_round(b, Remote(url, "cow", OTHER))

    view = service.activity.view()
    moves = [(e["device"], e["dir"], e["files"]) for e in reversed(view["events"])]
    assert moves == [
        ("d_abc", "up", ["MEMORY.md", "USER.md"]),
        ("d_xyz", "down", ["MEMORY.md", "USER.md"]),
        ("d_abc", "up", ["MEMORY.md"]),
        ("d_xyz", "down", ["MEMORY.md"]),
    ]
    assert view["devices"]["d_abc"]["up_files"] == 1
    assert view["devices"]["d_xyz"]["down_at"] > 0


def test_the_main_device_turns_one_away(tmp_path, server, monkeypatch):
    from agent.assets import service as service_mod
    from channel.web.core import devices

    url, service = server
    removed = []
    monkeypatch.setattr(service_mod, "hub_devices", lambda: [{"id": "d_abc", "name": "laptop", "scope": "sync"}])
    monkeypatch.setattr(devices, "remove", lambda device_id: removed.append(device_id) or True)
    service._round_lock = threading.Lock()
    service.status = lambda: {}
    a = _repo(tmp_path, "laptop")
    _write(a.root, "MEMORY.md", "- likes tea\n")
    sync_round(a, Remote(url, "cow", TOKEN))
    assert "d_abc" in service.activity.view()["devices"]

    AssetService.remove_device(service, "d_abc")
    assert removed == ["d_abc"]
    assert "d_abc" not in service.activity.view()["devices"]
    with pytest.raises(SyncError) as e:
        AssetService.remove_device(service, "d_console")
    assert e.value.reason == "not_found"


@pytest.mark.parametrize("token", ["", "wrong", "cowd.d_console.secret"])
def test_only_sync_tokens_get_in(tmp_path, server, token):
    url, _ = server
    a = _repo(tmp_path, "laptop")
    _write(a.root, "USER.md", "u\n")
    with pytest.raises(SyncError) as e:
        sync_round(a, Remote(url, "cow", token))
    assert e.value.reason == "auth"


def test_a_repository_out_of_reach_is_told_from_a_device_out_of_reach():
    # A closed port: nothing answers, which is not the same as a wrong token.
    probe = make_server("127.0.0.1", 0, None)
    port = probe.server_port
    probe.server_close()
    service = SimpleNamespace(_ensure_free=lambda: None)

    with pytest.raises(SyncError) as failed:
        AssetService.use_git(service, f"http://127.0.0.1:{port}/me/notes.git", "", "secret-token")

    assert failed.value.reason == "git_unreachable"
    assert "secret-token" not in str(failed.value)
