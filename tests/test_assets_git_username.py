"""Gitee private repositories need the account name as the Basic Auth username."""

from types import SimpleNamespace

from agent.assets import service as service_mod
from agent.assets.service import AssetService


class _Remote:
    seen = []

    def __init__(self, url, username="", password=""):
        self.url = url
        self.username = username
        self.password = password
        _Remote.seen.append((url, username, password))

    def head(self):
        return "abc"


def _service():
    saved = {}
    service = SimpleNamespace(
        _ensure_free=lambda: None,
        _save_credential=lambda cred: saved.update(cred),
        _save_settings=lambda settings: None,
        state={},
        kick=lambda: None,
        status=lambda: saved,
    )
    return service, saved


def test_gitee_url_uses_the_owner_when_the_client_sends_no_username(monkeypatch):
    monkeypatch.setattr("agent.assets.sync.Remote", _Remote)
    _Remote.seen = []
    service, saved = _service()
    AssetService.use_git(service, "https://gitee.com/suveng/cow.git", "", "secret-token")
    assert _Remote.seen[-1][1] == "suveng"
    assert saved["username"] == "suveng"


def test_username_embedded_in_the_url_is_kept_when_a_token_is_also_sent(monkeypatch):
    monkeypatch.setattr("agent.assets.sync.Remote", _Remote)
    _Remote.seen = []
    service, saved = _service()
    AssetService.use_git(service, "https://suveng@gitee.com/suveng/cow.git", "", "secret-token")
    assert _Remote.seen[-1][1] == "suveng"
    assert _Remote.seen[-1][0] == "https://gitee.com/suveng/cow.git"
    assert saved["username"] == "suveng"


def test_explicit_username_wins_and_github_keeps_the_git_default(monkeypatch):
    monkeypatch.setattr("agent.assets.sync.Remote", _Remote)
    _Remote.seen = []
    service, saved = _service()
    AssetService.use_git(service, "https://gitee.com/suveng/cow.git", "other-user", "secret-token")
    assert _Remote.seen[-1][1] == "other-user"
    AssetService.use_git(service, "https://github.com/me/notes.git", "", "secret-token")
    assert _Remote.seen[-1][1] == "git"
    assert saved["username"] == "git"
