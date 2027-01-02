"""History of the other workspace files: what is recorded, undo, the turn
hook, the API and the console tab, and that none of it reaches sync."""

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("dulwich")

from agent.assets import service as svc  # noqa: E402
from agent.assets.repo import AssetError  # noqa: E402
from agent.protocol.agent_stream import AgentStreamExecutor  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def write(root: Path, rel: str, text: str = "x\n") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    # Same-second edits keep the size; move mtime so the stat pass notices.
    write.clock += 1_000_000_000
    os.utime(path, ns=(write.clock, write.clock))


write.clock = 1_700_000_000_000_000_000


def names(repo) -> list:
    return sorted(repo.entries(repo.head()))


@pytest.fixture
def paths(monkeypatch):
    from config import conf

    def use(*value):
        monkeypatch.setitem(conf(), "assets_workspace_paths", list(value))

    use("projects")
    return use


@pytest.fixture
def service(tmp_path, monkeypatch, paths):
    monkeypatch.setattr(svc, "_author", lambda: b"laptop <laptop@cowagent>")
    root = tmp_path / "ws"
    root.mkdir()
    s = svc.AssetService(root, root / "system" / "assets")
    monkeypatch.setattr(svc, "_service", s)
    return s


# ---------------------------------------------------------------- what is recorded

def test_off_until_paths_are_listed(service, paths):
    paths()
    write(service.root, "projects/app/main.py")
    write(service.root, "MEMORY.md")
    service.tick()
    assert service.workspace() is None
    assert not (service.base / "workspace.git").exists()
    assert names(service.repo) == ["MEMORY.md"]


def test_listed_paths_are_recorded_for_every_agent(service, paths):
    paths("projects/**", "scripts/*.py", "src/**/*.ts")
    for rel in ["projects/app/main.py", "agents/dev/projects/api/server.go", "scripts/run.py", "scripts/notes.txt",
                "src/a.ts", "src/deep/er/b.ts", "src/a.js", "other/x.py", "MEMORY.md"]:
        write(service.root, rel)
    service.tick()
    assert names(service.workspace()) == [
        "agents/dev/projects/api/server.go", "projects/app/main.py", "scripts/run.py", "src/a.ts", "src/deep/er/b.ts"]


def test_the_whole_workspace_leaves_out_secrets_state_and_assets(service, paths, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(service.root / "data"))
    paths("*")
    kept = ["Makefile", "app/keyboard.py", "app/main.py"]
    for rel in kept + [
        ".env", "app/.env", "app/prod.env", "config.json", "app/config.json", "mcp.json", "app/server.pem",
        "app/id_rsa", "app/data.db", "app/data.sqlite3-wal", "data/device/session_key", "app/.git/HEAD",
        "app/node_modules/x/index.js", "app/.venv/lib.py", "app/__pycache__/m.pyc", "users/u1/notes.txt",
        "guests/g/x.txt", "system/menu.txt", "scheduler/tasks.txt", "tmp/a.txt", "runs/r.txt",
        "MEMORY.md", "memory/2026-12-24.md", "knowledge/a.md", "skills/s/run.py", "agents/dev/system/x.txt",
    ]:
        write(service.root, rel)
    service.tick()
    assert names(service.workspace()) == kept


def test_entries_outside_the_workspace_are_ignored(service, paths):
    from agent.assets.workspace import parse_paths

    assert parse_paths(["/etc", "~/x", "../up", "C:\\x", "", 3, "./src/", "src/**", "a\\b"]) == ("src", "a/b")
    assert parse_paths("projects") == ("projects",)
    assert parse_paths(None) == ()
    paths("../up")
    assert service.workspace() is None


def test_a_scan_does_not_walk_folders_that_are_not_listed(service, monkeypatch):
    from agent.assets import manifest

    write(service.root, "projects/app/main.py")
    write(service.root, "datasets/deep/a.txt")
    walked = []
    listing = manifest._listing
    monkeypatch.setattr(manifest, "_listing", lambda d, *a, **k: walked.append(Path(d).name) or listing(d, *a, **k))
    service.workspace().snapshot()
    assert "app" in walked and "datasets" not in walked


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_links_are_not_followed(service, tmp_path):
    write(tmp_path, "outside/secret.txt")
    write(service.root, "projects/a.py")
    (service.root / "projects" / "link").symlink_to(tmp_path / "outside")
    (service.root / "projects" / "one.txt").symlink_to(tmp_path / "outside" / "secret.txt")
    service.tick()
    assert names(service.workspace()) == ["projects/a.py"]


# ---------------------------------------------------------------- it stays here

def test_workspace_files_never_reach_a_syncing_device(service):
    from agent.assets.repo import AssetRepo
    from agent.assets.sync import Remote

    write(service.root, "MEMORY.md", "- a\n")
    write(service.root, "projects/app/main.py")
    service.prepare_hub()
    service.tick()
    assert names(service.workspace()) == ["projects/app/main.py"]
    other = AssetRepo(service.root.parent / "other", service.root.parent / "other-git")
    head = Remote(str(service.hub_path)).fetch(other)
    assert sorted(other.entries(head)) == ["MEMORY.md"]


def test_a_failure_here_does_not_stop_the_assets_round(service, monkeypatch):
    from agent.assets.workspace import WorkspaceRepo

    def fail(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(WorkspaceRepo, "snapshot", fail)
    write(service.root, "MEMORY.md")
    write(service.root, "projects/a.py")
    service.tick()
    assert names(service.repo) == ["MEMORY.md"]


# ---------------------------------------------------------------- undo

def test_undo_keeps_later_edits_and_brings_back_a_deleted_file(service):
    repo = service.workspace()
    body = [f"line {i}" for i in range(12)]
    write(service.root, "projects/a.py", "\n".join(body) + "\n")
    write(service.root, "projects/only/b.py", "b\n")
    repo.snapshot()
    write(service.root, "projects/a.py", "\n".join(["changed"] + body[1:]) + "\n")
    (service.root / "projects/only/b.py").unlink()
    bad = repo.snapshot()
    write(service.root, "projects/a.py", "\n".join(["changed"] + body[1:-1] + ["later"]) + "\n")
    repo.revert(bad)
    assert (service.root / "projects/a.py").read_text() == "\n".join(body[:-1] + ["later"]) + "\n"
    assert (service.root / "projects/only/b.py").read_text() == "b\n"


def test_deleting_the_only_recorded_file_is_a_change(service):
    repo = service.workspace()
    write(service.root, "projects/a.py", "a\n")
    repo.snapshot()
    (service.root / "projects/a.py").unlink()
    gone = repo.snapshot()
    assert [f["status"] for f in repo.detail(gone)["files"]] == ["deleted"]
    repo.revert(gone)
    assert (service.root / "projects/a.py").read_text() == "a\n"


def test_undo_when_a_folder_took_the_name_of_a_file(service):
    repo = service.workspace()
    write(service.root, "projects/util", "one file\n")
    repo.snapshot()
    (service.root / "projects/util").unlink()
    write(service.root, "projects/util/a.py")
    split = repo.snapshot()
    repo.revert(split)
    assert (service.root / "projects/util").read_text() == "one file\n"


def test_a_missing_workspace_is_not_recorded_as_deleted(tmp_path):
    from agent.assets.workspace import WorkspaceRepo

    root = tmp_path / "ws"
    repo = WorkspaceRepo(root, tmp_path / "git", ("projects",))
    write(root, "projects/a.py")
    head = repo.snapshot()
    root.rename(tmp_path / "unmounted")
    with pytest.raises(AssetError):
        repo.snapshot()
    assert repo.head() == head


def test_a_path_taken_off_the_list_keeps_its_history_and_its_files(service, paths):
    paths("projects", "scripts")
    write(service.root, "projects/a.py", "1\n")
    write(service.root, "scripts/b.py", "1\n")
    service.tick()
    write(service.root, "projects/a.py", "2\n")
    write(service.root, "scripts/b.py", "2\n")
    service.tick()
    both = service.workspace().head()
    paths("projects")
    service.tick()
    repo = service.workspace()
    assert repo.head() == both
    with pytest.raises(AssetError) as refused:
        repo.revert(both)
    assert refused.value.reason == "not_here"
    with pytest.raises(AssetError):
        repo.restore("scripts/b.py", both)
    assert (service.root / "projects/a.py").read_text() == "2\n"
    assert (service.root / "scripts/b.py").read_text() == "2\n"


def test_a_file_deleted_while_off_the_list_can_be_restored(service, paths):
    paths("projects", "scripts")
    write(service.root, "projects/a.py")
    write(service.root, "scripts/b.py", "b\n")
    first = service.workspace().snapshot()
    paths("projects")
    (service.root / "scripts/b.py").unlink()
    service.tick()
    paths("projects", "scripts")
    service.tick()
    assert names(service.workspace()) == ["projects/a.py"]
    service.workspace().restore("scripts/b.py", first)
    assert (service.root / "scripts/b.py").read_text() == "b\n"


# ---------------------------------------------------------------- turns

def _join():
    for thread in threading.enumerate():
        if thread.name == "assets-workspace":
            thread.join(10)


class _Executor(AgentStreamExecutor):
    """The real agent loop; the model runs one shell command, then answers."""

    def __init__(self, command, cwd):
        agent = SimpleNamespace(name="test", messages=[], tools=[])
        super().__init__(agent=agent, model=SimpleNamespace(model="test"), system_prompt="",
                         tools=[], messages=agent.messages)
        self.command, self.cwd, self.calls = command, cwd, 0

    def _is_thinking_enabled(self):
        return False

    def _trim_messages(self):
        return None

    def _validate_and_fix_messages(self):
        return None

    def _call_llm_stream(self, retry_on_empty=True):
        self.calls += 1
        if self.calls > 1:
            self.messages.append({"role": "assistant", "content": [{"type": "text", "text": "done"}]})
            return "done", [], "end_turn"
        call = {"id": "call-1", "name": "bash", "arguments": {"command": self.command}}
        self.messages.append({"role": "assistant", "content": [
            {"type": "tool_use", "id": "call-1", "name": "bash", "input": call["arguments"]}]})
        return "", [call], "tool_use"

    def _execute_tool(self, tool_call):
        subprocess.run([sys.executable, "-c", self.command], cwd=self.cwd, check=True)
        return {"status": "success", "result": "", "execution_time": 0}


def test_an_agent_run_that_deletes_a_file_by_command_can_be_undone(service):
    write(service.root, "projects/a.py", "keep me\n")
    service.tick()
    assert _Executor("import os; os.remove('projects/a.py')", service.root).run_stream("clean up") == "done"
    _join()
    repo = service.workspace()
    version = repo.log()[0][0]
    assert version["files"] == [{"path": "projects/a.py", "status": "deleted"}]
    repo.revert(version["id"].encode())
    assert (service.root / "projects/a.py").read_text() == "keep me\n"


def test_the_end_of_a_turn_records_what_it_changed(service):
    write(service.root, "projects/a.py", "1\n")
    service.tick()
    write(service.root, "projects/a.py", "2\n")
    write(service.root, "projects/made_by_bash.txt")
    svc.turn_ended()
    _join()
    version = service.workspace().log()[0][0]
    assert version["files"] == [{"path": "projects/a.py", "status": "modified"},
                                {"path": "projects/made_by_bash.txt", "status": "added"}]


def test_the_end_of_a_turn_does_nothing_when_off(service, paths, monkeypatch):
    paths()
    monkeypatch.setattr(service, "record_workspace", lambda: pytest.fail("recorded"))
    svc.turn_ended()
    _join()


# ---------------------------------------------------------------- API

@pytest.fixture
def api(service, monkeypatch):
    import web

    from channel.web.api import assets

    monkeypatch.setattr(assets, "_require_auth", lambda: None)
    monkeypatch.setattr(assets, "_service", lambda: service)
    app = web.application((
        "/log", "AssetsLogHandler",
        "/versions/([0-9a-f]{40})", "AssetsVersionHandler",
        "/restore", "AssetsRestoreHandler",
    ), vars(assets))

    def call(url, body=None):
        method = "GET" if body is None else "POST"
        response = app.request(url, method=method, data=None if body is None else json.dumps(body))
        return json.loads(response.data)

    return call


def test_api_shows_undoes_and_restores_workspace_files(service, api):
    write(service.root, "MEMORY.md")
    write(service.root, "projects/a.py", "old\n")
    first = api("/log?scope=workspace")["versions"][0]["id"]
    write(service.root, "projects/a.py", "new\n")
    log = api("/log?scope=workspace")
    assert [len(v["files"]) for v in log["versions"]] == [1, 1]
    sha = log["versions"][0]["id"]
    diff = api(f"/versions/{sha}?scope=workspace&path=projects/a.py")["file"]
    assert diff["lines"][1:] == ["-old", "+new"]
    assert api(f"/versions/{sha}?scope=workspace&diffs=0")["version"]["files"][0]["path"] == "projects/a.py"

    assert api(f"/versions/{sha}", {"action": "revert", "scope": "workspace"})["status"] == "success"
    assert (service.root / "projects/a.py").read_text() == "old\n"
    write(service.root, "projects/a.py", "newer\n")
    done = api("/restore", {"path": "projects/a.py", "version": first, "scope": "workspace"})
    assert done["status"] == "success"
    assert (service.root / "projects/a.py").read_text() == "old\n"

    assets = api("/log")
    assert assets["workspace"] is True
    assert [f["path"] for v in assets["versions"] for f in v["files"]] == ["MEMORY.md"]


def test_api_says_when_workspace_history_is_off(service, api, paths):
    paths()
    write(service.root, "MEMORY.md")
    assert api("/log")["workspace"] is False
    assert api("/log?scope=workspace")["reason"] == "workspace_off"
    assert api("/log?scope=nope")["reason"] == "invalid"


# ---------------------------------------------------------------- console

CONSOLE = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const elements = {};
const element = (id) => elements[id] ||= {
  id, innerHTML: '', className: '', dataset: {}, hidden: false,
  classList: {
    add(c) { if (c === 'hidden') elements[id].hidden = true; },
    remove(c) { if (c === 'hidden') elements[id].hidden = false; },
    toggle(c, on) { if (c === 'hidden') elements[id].hidden = on; },
  },
};
const calls = [];
const waiting = [];
const page = {
  URLSearchParams, setTimeout, clearInterval, addEventListener() {},
  document: { getElementById: element, querySelectorAll: () => [], querySelector: () => null },
  escapeHtml: String, t: (key) => key, _shareToast() {},
  showConfirmDialog: (options) => options.onConfirm(),
  fetch: (url, options) => {
    calls.push(options ? [url, JSON.parse(options.body)] : [url]);
    return new Promise((resolve) => waiting.push((data) => resolve({ json: () => data })));
  },
};
page.window = page;
vm.createContext(page);
vm.runInContext(fs.readFileSync('channel/web/static/js/views/assets.js', 'utf8'), page);
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const log = (name) => ({ status: 'success', workspace: true, more: false, versions: [
  { id: name, time: 1, kind: 'edit', device_name: 'd', parents: ['p'], files: [{ path: name, status: 'modified' }] }] });
(async () => {
  page.openAssetsHistory();
  const hiddenAtFirst = elements['assets-history-scope'].hidden;
  page.setAssetsScope('workspace');
  waiting[1](log('code'));
  await settle();
  waiting[0](log('memory'));      // the slower answer for the tab just left
  await settle();
  const list = elements['assets-history-list'].innerHTML;
  page.confirmAssetsRevert('code');
  page.confirmAssetsRestore('a.py', 'code', 'assets_restore');
  process.stdout.write(JSON.stringify({ calls, hiddenAtFirst, shown: !elements['assets-history-scope'].hidden,
    code: list.includes("'code'"), memory: list.includes("'memory'") }));
})();
"""


def test_console_asks_for_the_history_of_the_open_tab():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is unavailable")
    run = subprocess.run([node, "-e", CONSOLE], cwd=ROOT, capture_output=True, encoding="utf-8", timeout=20)
    assert run.returncode == 0, run.stderr
    got = json.loads(run.stdout)
    assert got["calls"] == [
        ["/api/assets/log?limit=40&offset=0"],
        ["/api/assets/log?limit=40&offset=0&scope=workspace"],
        ["/api/assets/versions/code?diffs=0&scope=workspace"],
        ["/api/assets/versions/code", {"action": "revert", "scope": "workspace"}],
        ["/api/assets/restore", {"path": "a.py", "version": "code", "scope": "workspace"}],
    ]
    assert got["hiddenAtFirst"] and got["shown"]
    assert got["code"] and not got["memory"]
