"""CowAgent account sign-in: device code, polling, and saving the issued key."""

import hashlib
import time

import pytest

from models import cowagent_login as login_mod


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


@pytest.fixture
def server(monkeypatch):
    """Scripted token responses; records every request the sign-in makes."""
    calls = []
    script = {"code": _Resp(200, {
        "device_code": "dev-code-123456789", "user_code": "ABCD-EFGH",
        "verification_uri": "https://example.test/device",
        "verification_uri_complete": "https://example.test/device?code=ABCD-EFGH",
        "expires_in": 30, "interval": 1,
    }), "token": []}

    def post(url, json=None, timeout=None):
        calls.append((url, json))
        if url.endswith("/auth/device/code"):
            return script["code"]
        return script["token"].pop(0) if len(script["token"]) > 1 else script["token"][0]

    monkeypatch.setattr(login_mod.requests, "post", post)
    monkeypatch.setattr(login_mod, "_origin", lambda base: "https://api.example.test")
    return calls, script


def _wait(login, phases, timeout=8.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = login.dispatch("status")
        if state["phase"] in phases:
            return state
        time.sleep(0.05)
    raise AssertionError(f"still {login.dispatch('status')}")


def _fast(monkeypatch):
    # The poll waits `interval` seconds on the cancel event; shrink it for tests.
    real_wait = login_mod.Event.wait
    monkeypatch.setattr(login_mod.Event, "wait", lambda self, t=None: real_wait(self, 0.01))


def test_approved_sign_in_saves_the_key_once(server, monkeypatch):
    calls, script = server
    _fast(monkeypatch)
    script["token"] = [
        _Resp(400, {"error": "authorization_pending"}),
        _Resp(400, {"error": "slow_down"}),
        _Resp(200, {"api_key": "sk-cow-new", "api_base": "https://api.example.test/v1", "account": {"name": "Ann"}}),
    ]
    saved = []
    login = login_mod.CowAgentLogin()

    login.dispatch("start", {"api_base": "https://api.example.test/v1", "name": "CowAgent · Test",
                             "platform": "desktop", "previous_key": "sk-cow-old"},
                   lambda key, base: saved.append((key, base)))
    waiting = _wait(login, {"waiting", "done"})
    done = _wait(login, {"done"})

    assert waiting.get("user_code") in ("ABCD-EFGH", None)
    assert done == {"phase": "done", "account_name": "Ann"}
    assert saved == [("sk-cow-new", "https://api.example.test/v1")]
    code_body = calls[0][1]
    assert code_body["platform"] == "desktop"
    assert code_body["previous_key_hash"] == hashlib.sha256(b"sk-cow-old").hexdigest()
    assert "sk-cow-old" not in str(calls)
    assert login.dispatch("status", {"ack": True}) == {"phase": "idle"}


@pytest.mark.parametrize("error,phase", [("access_denied", "denied"), ("expired_token", "expired")])
def test_refusal_and_expiry_save_nothing(server, monkeypatch, error, phase):
    _, script = server
    _fast(monkeypatch)
    script["token"] = [_Resp(400, {"error": error})]
    saved = []
    login = login_mod.CowAgentLogin()

    login.dispatch("start", {"api_base": "https://api.example.test/v1"}, lambda *a: saved.append(a))

    assert _wait(login, {phase})["phase"] == phase
    assert saved == []


def test_cancel_stops_polling(server, monkeypatch):
    calls, script = server
    script["token"] = [_Resp(400, {"error": "authorization_pending"})]
    saved = []
    login = login_mod.CowAgentLogin()

    login.dispatch("start", {"api_base": "https://api.example.test/v1"}, lambda *a: saved.append(a))
    _wait(login, {"waiting"})
    assert login.dispatch("cancel") == {"phase": "idle"}
    count = len(calls)
    time.sleep(1.5)

    assert login.dispatch("status") == {"phase": "idle"}
    assert len(calls) <= count + 1
    assert saved == []


def test_unavailable_service_reports_an_error(server, monkeypatch):
    _, script = server
    script["code"] = _Resp(503, {"error": "unavailable"})
    login = login_mod.CowAgentLogin()

    login.dispatch("start", {"api_base": "https://api.example.test/v1"})

    assert _wait(login, {"error"}) == {"phase": "error", "message_key": "cowagent_login_unavailable"}
