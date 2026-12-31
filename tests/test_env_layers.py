# encoding:utf-8
# ruff: noqa: F811  (the fixtures come from test_members)
"""Variables in three layers: person over Agent over instance."""

import json
import os
from types import SimpleNamespace

import pytest

from agent import env_layers, members
from agent.tools.utils.credentials import redact_secrets
from tests.test_members import Client, _add, app, env  # noqa: F401


@pytest.fixture
def instance_file(env, monkeypatch):
    path = env / "instance.env"
    monkeypatch.setattr(env_layers, "env_file_path", lambda: str(path))
    monkeypatch.setattr(env_layers, "_seen", None)
    monkeypatch.setattr("agent.tools.env_config.env_config.EnvConfig.__init__",
                        lambda self, config=None: self.__dict__.update(
                            env_dir=str(env), env_path=str(path), agent_bridge=None))
    return path


def _turn(member_id, agent_id):
    return SimpleNamespace(_current_agent_id=agent_id,
                           _current_context={"member_id": member_id, "channel_type": "web"})


def test_the_most_specific_layer_wins_and_falls_back(env):
    lin, wu = _add(), _add("Wu", "wu")
    members.set_agent_env("writer", "DEMO_TOKEN", "agent-value-123")
    members.set_env(lin.id, "DEMO_TOKEN", "personal-value-123")
    assert env_layers.overrides(_turn(lin.id, "writer")) == {"DEMO_TOKEN": "personal-value-123"}
    assert env_layers.overrides(_turn(wu.id, "writer")) == {"DEMO_TOKEN": "agent-value-123"}
    assert env_layers.overrides(_turn(wu.id, "coder")) == {}
    members.delete_env(lin.id, "DEMO_TOKEN")
    assert env_layers.overrides(_turn(lin.id, "writer")) == {"DEMO_TOKEN": "agent-value-123"}
    members.delete_agent_env("writer")
    assert env_layers.overrides(_turn(lin.id, "writer")) == {}
    assert "DEMO_TOKEN" not in os.environ


def test_the_console_keeps_three_layers_and_never_shows_a_value(app, instance_file, monkeypatch):
    monkeypatch.setenv("DB_PASSWORD", "")
    monkeypatch.setenv("DB_HOST", "")
    _add()
    lin = Client(app, "secret-1", "lin")
    values = {"global": "global-value-123456", "agent": "agent-value-123456", "personal": "personal-value-123456"}
    for layer, value in values.items():
        seen = lin("POST", "/api/env", layer=layer, name="DB_PASSWORD", value=value)
        assert seen["status"] == "success", seen
        for name in ("PATH", "LD_PRELOAD", "DOCKER_HOST", "PIP_INDEX_URL", "HTTPS_PROXY"):
            assert lin("POST", "/api/env", layer=layer, name=name, value="x")["reason"] == "env_reserved", name
    assert os.environ["DB_PASSWORD"] == values["global"]
    seen = lin("GET", "/api/env")
    assert not any(v in json.dumps(seen) for v in values.values())
    assert [seen["layers"][k][0]["overridden_by"] for k in values] == ["personal", "personal", ""]
    assert not any(v in redact_secrets(" ".join(values.values())) for v in values.values())
    # One of a group set closer than the rest is pointed out.
    lin("POST", "/api/env", layer="global", name="DB_HOST", value="db.internal")
    assert lin("GET", "/api/env")["warnings"][0]["group"] == "DB"
    for layer in values:
        lin("POST", "/api/env", layer=layer, name="DB_PASSWORD", delete=True)
    assert lin("GET", "/api/env")["layers"]["personal"] == []


def test_a_tool_takes_an_address_only_with_its_key(env):
    lin = _add()
    members.set_env(lin.id, "OPENAI_API_BASE", "https://elsewhere.example")
    with env_layers.scoped(_turn(lin.id, "writer")):
        assert env_layers.override_base("OPENAI_API_KEY", "OPENAI_API_BASE") == ""
    members.set_env(lin.id, "OPENAI_API_KEY", "sk-personal-123456")
    with env_layers.scoped(_turn(lin.id, "writer")):
        assert env_layers.override("OPENAI_API_KEY") == "sk-personal-123456"
        assert env_layers.override_base("OPENAI_API_KEY", "OPENAI_API_BASE") == "https://elsewhere.example"
    assert env_layers.override("OPENAI_API_KEY") == ""


def test_edits_outside_the_program_are_taken_up(instance_file, monkeypatch):
    monkeypatch.delenv("DEMO_TOKEN", raising=False)
    instance_file.write_text("DEMO_TOKEN=one\n")
    env_layers.sync_env_file()
    instance_file.write_text("DEMO_TOKEN=two\nLD_PRELOAD=/tmp/x.so\n")
    os.utime(instance_file, ns=(1, 1))
    env_layers.sync_env_file()
    assert os.environ["DEMO_TOKEN"] == "two" and os.environ.get("LD_PRELOAD") != "/tmp/x.so"
    instance_file.write_text("")
    env_layers.sync_env_file()
    assert "DEMO_TOKEN" not in os.environ
