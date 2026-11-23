import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent import team
from agent.memory.feishu_identity import attach_identity, feishu_identity, identity_prompt, private_session_id
from channel.channel_instances import get_instance, save_feishu_registration, upsert_instance
from channel.feishu import feishu_channel, feishu_config_migration
from channel.feishu.owner_config import DEFAULT_MEMORY_MODE, LEGACY_SHARE_MEMORY, MEMORY_MODE, OWNER_IDS, owner_ids
from channel.web.api import channels as channels_api


def _bot(instance_id, app_id, **settings):
    return {"instance_id": instance_id, "channel_type": "feishu",
            "credentials": {"feishu_app_id": app_id, **settings}}


def _seed_roster(settings, *bots):
    path = team.team_file(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"channel_instances": bots}), encoding="utf-8")
    return path


def _legacy_config(tmp_path, **settings):
    settings.setdefault("agent_workspace", str(tmp_path))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    return settings, path


@pytest.mark.parametrize("existing", [None, [], ["ou_explicit"]])
def test_startup_migrates_global_owner_to_matching_app_once(tmp_path, existing):
    settings, config = _legacy_config(tmp_path, feishu_app_id="cli_old", feishu_owner_open_id="ou_old")
    chosen = _bot("bot-old", "cli_old", **({OWNER_IDS: existing} if existing is not None else {}))
    _seed_roster(settings, _bot("bot-other", "cli_other"), chosen)

    feishu_config_migration.migrate_feishu_settings(settings, config)
    assert get_instance(settings, "bot-old").credentials[OWNER_IDS] == (existing if existing is not None else ["ou_old"])
    assert OWNER_IDS not in get_instance(settings, "bot-other").credentials
    assert "feishu_owner_open_id" not in json.loads(config.read_text(encoding="utf-8"))
    assert "feishu_owner_open_id" not in settings

    upsert_instance(settings, "feishu", "bot-old", credentials={OWNER_IDS: []})
    feishu_config_migration.migrate_feishu_settings(settings, config)
    assert get_instance(settings, "bot-old").credentials[OWNER_IDS] == []


@pytest.mark.parametrize("apps", [("cli_other",), ("cli_old", "cli_old")])
def test_unresolved_app_id_preserves_legacy_source_without_binding(tmp_path, apps):
    settings, config = _legacy_config(tmp_path, feishu_app_id="cli_old", feishu_owner_open_id="ou_old")
    _seed_roster(settings, *(_bot(f"bot-{i}", app) for i, app in enumerate(apps)))

    feishu_config_migration.migrate_feishu_settings(settings, config)
    assert "feishu_owner_open_id" in json.loads(config.read_text(encoding="utf-8"))
    assert all(OWNER_IDS not in get_instance(settings, f"bot-{i}").credentials for i in range(len(apps)))
    assert owner_ids(settings) == []


@pytest.mark.parametrize("which_write", ["roster", "config"])
def test_legacy_migration_recovers_from_each_write_failure(tmp_path, monkeypatch, which_write):
    settings, config = _legacy_config(tmp_path, feishu_app_id="cli_old", feishu_owner_open_id="ou_old")
    roster = _seed_roster(settings, _bot("bot-old", "cli_old"))
    writer_module = team if which_write == "roster" else feishu_config_migration
    write = writer_module.write_text_atomic
    failed_path = roster if which_write == "roster" else config

    def fail_target(path, content, **kwargs):
        if path == failed_path:
            raise OSError("disk unavailable")
        write(path, content, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(writer_module, "write_text_atomic", fail_target)
        feishu_config_migration.migrate_feishu_settings(settings, config)

    assert "feishu_owner_open_id" in json.loads(config.read_text(encoding="utf-8"))
    before = get_instance(settings, "bot-old").credentials
    if which_write == "config":
        assert before[OWNER_IDS] == ["ou_old"]
        upsert_instance(settings, "feishu", "bot-old", credentials={OWNER_IDS: []})
    else:
        assert OWNER_IDS not in before
    feishu_config_migration.migrate_feishu_settings(settings, config)
    assert get_instance(settings, "bot-old").credentials[OWNER_IDS] == ([] if which_write == "config" else ["ou_old"])
    assert "feishu_owner_open_id" not in json.loads(config.read_text(encoding="utf-8"))


@pytest.mark.parametrize("shared", [False, True])
def test_config_only_bot_migrates_credentials_and_sharing(tmp_path, shared):
    settings, config = _legacy_config(
        tmp_path, channel_type="web,feishu,dingtalk", feishu_app_id="cli_old",
        feishu_app_secret="secret", feishu_private_chat_enabled=False, dingtalk_client_id="ding",
        **{LEGACY_SHARE_MEMORY: shared},
    )
    feishu_config_migration.migrate_feishu_settings(settings, config)
    instance = get_instance(settings, "feishu")
    assert instance.credentials.get(MEMORY_MODE, DEFAULT_MEMORY_MODE) == ("shared" if shared else DEFAULT_MEMORY_MODE)
    assert instance.credentials["feishu_private_chat_enabled"] is False
    assert instance.credentials["feishu_app_secret"] == "secret"
    assert get_instance(settings, "dingtalk").legacy
    saved = json.loads(config.read_text(encoding="utf-8"))
    assert saved["dingtalk_client_id"] == "ding"
    assert LEGACY_SHARE_MEMORY not in saved


def test_feishu_startup_keeps_other_channels_in_config_across_restarts(tmp_path, monkeypatch):
    import app
    import config
    from channel.channel_instances import read_raw_instances

    settings, path = _legacy_config(
        tmp_path, channel_type="web,feishu,dingtalk,wechatmp", feishu_app_id="cli_old",
        feishu_app_secret="secret", dingtalk_client_id="ding",
    )
    monkeypatch.setattr(config, "conf", lambda: settings)
    monkeypatch.setattr(config, "get_data_root", lambda: str(path.parent))
    monkeypatch.setattr(app, "conf", lambda: settings)

    for _ in range(2):
        app._migrate_team_roster()
        assert [r["channel_type"] for r in read_raw_instances(settings)] == ["feishu"]
        web, feishu, dingtalk, wechatmp = app._resolve_startup_channels(settings["channel_type"])
        assert feishu.instance_id == "feishu" and not feishu.legacy
        assert (web, dingtalk, wechatmp) == ("web", "dingtalk", "wechatmp")
        assert app.ChannelManager._resolve_instance_entry("dingtalk") is None
        assert app.ChannelManager._resolve_instance_entry("feishu") == feishu
    assert json.loads(path.read_text(encoding="utf-8"))["dingtalk_client_id"] == "ding"


def test_feishu_registration_preserves_legacy_channel_until_explicit_team_setup(tmp_path):
    from channel.channel_instances import read_raw_instances

    settings, _ = _legacy_config(tmp_path, channel_type="web,dingtalk", dingtalk_client_id="ding")
    instance = save_feishu_registration(settings, "feishu-new", None, "cli_new", "secret")
    assert owner_ids(instance.credentials) == []
    assert team.adopt_legacy_channels(settings) is None
    assert [r["channel_type"] for r in read_raw_instances(settings)] == ["feishu"]

    roster = team.read(settings)
    roster["agents"] = [{"id": "default"}, {"id": "secondary"}]
    team.write(settings, roster)
    assert team.LEGACY_CHANNEL_IMPORT_TYPES not in team.read(settings)
    assert get_instance(settings, "dingtalk").credentials["dingtalk_client_id"] == "ding"


def test_feishu_migration_keeps_preexisting_dingtalk_instance(tmp_path):
    settings, config = _legacy_config(
        tmp_path, channel_type="web,feishu,dingtalk", feishu_app_id="cli_old",
        feishu_app_secret="secret", dingtalk_client_id="global-ding",
    )
    _seed_roster(settings, {
        "instance_id": "dingtalk-team", "channel_type": "dingtalk", "agent_id": "ops",
        "credentials": {"dingtalk_client_id": "instance-ding"},
    })
    feishu_config_migration.migrate_feishu_settings(settings, config)
    ding = get_instance(settings, "dingtalk-team")
    assert ding.agent_id == "ops"
    assert ding.credentials["dingtalk_client_id"] == "instance-ding"
    assert team.LEGACY_CHANNEL_IMPORT_TYPES not in team.read(settings)


def test_replacing_app_does_not_reuse_its_owner_or_sharing(tmp_path):
    settings = {"agent_workspace": str(tmp_path)}
    _seed_roster(settings, _bot("bot", "cli_old", **{OWNER_IDS: ["ou_old"], MEMORY_MODE: "shared"}))
    instance = upsert_instance(settings, "feishu", "bot", credentials={"feishu_app_id": "cli_new"})
    assert instance.credentials[OWNER_IDS] == []
    assert instance.credentials[MEMORY_MODE] == DEFAULT_MEMORY_MODE


def test_terminal_setup_keeps_same_app_memory_grants(tmp_path):
    settings = {"agent_workspace": str(tmp_path)}
    _seed_roster(settings, _bot("bot", "cli_old", **{OWNER_IDS: ["ou_old"], MEMORY_MODE: "shared"}))
    expected = get_instance(settings, "bot")
    with pytest.raises(ValueError, match="different App ID"):
        save_feishu_registration(settings, "bot", expected, "cli_new", "secret")
    updated = save_feishu_registration(settings, "bot", expected, "cli_old", "secret")
    assert updated.credentials[OWNER_IDS] == ["ou_old"]
    assert updated.credentials[MEMORY_MODE] == "shared"
    with pytest.raises(ValueError, match="instance changed"):
        save_feishu_registration(settings, "bot", expected, "cli_old", "secret")


@pytest.mark.parametrize("sender, owners, mode, group, is_owner, uses_workspace", [
    ("ou_a", ["ou_a", "ou_b"], "owner_workspace", False, True, True),
    ("ou_b", ["ou_a", "ou_b"], "owner_workspace", False, True, True),
    ("ou_c", ["ou_a", "ou_b"], "owner_workspace", False, False, False),
    ("ou_a", [], "shared", False, False, True),
    ("ou_b", [], "shared", False, False, True),
    ("ou_a", ["ou_a"], "shared", True, True, False),
    ("ou_a", ["ou_a"], "per_user", False, True, False),
    ("ou_a", [], "owner_workspace", False, False, False),
    ("", [], "shared", False, False, False),
])
def test_workspace_rule_applies_to_profile_search_and_summary_scope(
    tmp_path, sender, owners, mode, group, is_owner, uses_workspace,
):
    msg = SimpleNamespace(actual_user_id=sender, to_user_id="cli_app", is_group=group, other_user_id="oc_group")
    who = feishu_identity(msg, owner_open_ids=owners, private_memory_mode=mode)
    assert who["is_owner"] is is_owner
    assert who["legacy_private"] is uses_workspace
    search = SimpleNamespace(name="memory_search")
    get = SimpleNamespace(name="memory_get")
    agent = SimpleNamespace(workspace_dir=str(tmp_path), tools=[search, get])
    attach_identity(agent, who)
    assert agent._current_user_id == (None if uses_workspace else who["memory_scope"])
    assert search.user_id == get.allowed_memory_scope == agent._current_user_id
    assert search.include_shared is uses_workspace
    if uses_workspace:
        assert "MEMORY.md" in identity_prompt(tmp_path, who)
        assert len(agent.tools) == 2


def test_webhook_uses_the_controller_instance(monkeypatch):
    event = {"sender": {}, "message": {}}
    request = {"header": {"token": "verified", "event_type": "im.message.receive_v1"}, "event": event}
    bot = SimpleNamespace(feishu_token="verified", _handle_message_event=Mock())
    monkeypatch.setattr(feishu_channel.web, "data", lambda: json.dumps(request).encode())
    result = feishu_channel.FeishuController(bot).POST()
    assert json.loads(result)["success"] is True
    bot._handle_message_event.assert_called_once_with(event)


def test_dm_history_changes_scope_without_reusing_workspace_transcript():
    msg = SimpleNamespace(actual_user_id="ou_a", identity_app_id="cli_app",
                          identity_sender_type="user", identity_tenant_key="tenant",
                          identity_owner_open_ids=["ou_a"])
    workspace = private_session_id(msg, "bot")
    msg.identity_owner_open_ids = []
    personal = private_session_id(msg, "bot")
    assert workspace != personal
    assert personal != private_session_id(msg, "another-bot")
    msg.identity_private_memory_mode = "per_user"
    assert personal == private_session_id(msg, "bot")
    msg.identity_private_memory_mode = "shared"
    assert workspace == private_session_id(msg, "bot")


def test_scoped_file_tools_cannot_read_or_change_workspace_memory(tmp_path):
    from agent.tools.read.read import Read
    from agent.tools.write.write import Write

    workspace_memory = tmp_path / "MEMORY.md"
    workspace_memory.write_text("workspace private", encoding="utf-8")
    identity = feishu_identity(SimpleNamespace(actual_user_id="ou_member", identity_app_id="cli_app"))
    reader, writer = Read({}), Write({})
    reader.cwd = writer.cwd = str(tmp_path)
    agent = SimpleNamespace(workspace_dir=str(tmp_path), tools=[reader, writer])
    attach_identity(agent, identity)

    scoped_path = f"memory/users/{identity['memory_scope']}/MEMORY.md"
    assert reader.execute({"path": "MEMORY.md"}).status == "error"
    assert writer.execute({"path": "MEMORY.md", "content": "overwritten"}).status == "error"
    assert writer.execute({"path": "agents/team.json", "content": "{}"}).status == "error"
    assert writer.execute({"path": scoped_path, "content": "personal note"}).status == "success"
    assert reader.execute({"path": scoped_path}).status == "success"
    assert workspace_memory.read_text(encoding="utf-8") == "workspace private"


def test_admin_binding_and_migrated_memory_grants_are_independent(tmp_path, monkeypatch):
    from agent.guest import contacts, store

    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(contacts, "_setup_owners", {})
    settings, path = _legacy_config(tmp_path, feishu_app_id="cli_app", feishu_owner_open_id="ou_memory")
    _seed_roster(settings, _bot("bot", "cli_app"))
    feishu_config_migration.migrate_feishu_settings(settings, path)

    contacts.remember_setup_owner("feishu", "cli_app", "ou_scanner")
    channels_api.ChannelsHandler._bind_setup_owner("feishu", "bot", {"feishu_app_id": "cli_app"})

    grants = owner_ids(get_instance(settings, "bot").credentials)
    assert grants == ["ou_memory"]
    assert store.get_contact("bot", "ou_scanner")["role"] == contacts.ADMIN
    assert store.get_contact("bot", "ou_memory") is None
    for sender, uses_workspace in (("ou_memory", True), ("ou_scanner", False)):
        msg = SimpleNamespace(actual_user_id=sender, identity_app_id="cli_app", identity_sender_type="user")
        assert feishu_identity(msg, owner_open_ids=grants)["legacy_private"] is uses_workspace
