# encoding:utf-8
"""Channel access: who a channel's bot answers, and with what.

- with nothing configured every sender gets the bound Agent, as before, and is
  recorded in the contact directory;
- an admin is bound with a one-time code sent in a private chat;
- only with an admin can everyone else be limited (a sandbox set up on the
  channel itself) or ignored, and losing the last admin keeps it restricted;
- guests never reach the owner's plugins, commands or files;
- the scheduler's recipient directory lives in the contact table and still
  reads the old JSON file;
- plugins can rewrite the role and refuse tool calls.
"""

import json
import os
import shutil
import textwrap
from types import SimpleNamespace

import pytest

import agent.plugin as plugin_api
import config
from agent.guest import contacts, store
from agent.guest.profile import guests_root
from agent.guest.runtime import GuestError, TurnResult
from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType


@pytest.fixture
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("COW_DATA_DIR", str(data))
    monkeypatch.setitem(config.conf(), "guest_share", {})
    monkeypatch.setattr(contacts, "_claims", {})
    monkeypatch.setattr(contacts, "_setup_owners", {})
    monkeypatch.setattr(contacts, "_suggestions", {})
    monkeypatch.setattr(contacts, "_policies", None)
    monkeypatch.setattr(contacts, "_profile_tried", {})
    monkeypatch.setattr(contacts, "_profile_pool", SimpleNamespace(submit=lambda fn, *a: fn(*a)))
    root = guests_root()
    try:
        yield tmp_path
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _msg(sender, name="", group=False):
    if group:
        return SimpleNamespace(actual_user_id=sender, actual_user_nickname=name, from_user_id="grp",
                               other_user_nickname="Team", is_group=True)
    return SimpleNamespace(from_user_id=sender, from_user_nickname=name, actual_user_id=None, is_group=False)


def _ctx(text, sender="u1", name="", group=False, instance="feishu", **extra):
    kwargs = {
        "channel_type": "feishu", "instance_id": instance, "isgroup": group,
        "receiver": "grp" if group else sender, "session_id": "grp" if group else sender,
        "msg": _msg(sender, name, group),
    }
    kwargs.update(extra)
    return Context(ContextType.TEXT, text, kwargs=kwargs)


def _profile(slug="help"):
    from agent.guest import share
    share.save_and_confirm(slug, {"name": "Help desk"})
    return slug


def _bind_admin(sender="boss", instance="feishu"):
    code = contacts.new_claim(instance)["code"]
    return contacts.resolve(_ctx(f"/claim {code}", sender=sender, instance=instance))


# -- unconfigured -------------------------------------------------------------

def test_without_configuration_everyone_gets_the_bound_agent_and_is_recorded(env):
    access = contacts.resolve(_ctx("hi", sender="u1", name="Alice"))
    assert access.role == contacts.MEMBER and access.reply is None
    contacts.resolve(_ctx("again", sender="u1"))
    contacts.resolve(_ctx("@bot hi", sender="u2", name="Bob", group=True))

    alice = store.get_contact("feishu", "u1")
    assert alice["name"] == "Alice" and alice["messages"] == 2 and alice["receiver"] == "u1"
    bob = store.get_contact("feishu", "u2")
    assert bob["receiver"] == "" and bob["messages"] == 1
    group = store.get_contact("feishu", "grp", kind="group")
    assert group["name"] == "Team" and group["receiver"] == "grp"


def test_a_sender_nickname_names_the_contact_without_changing_the_message(env):
    msg = SimpleNamespace(from_user_id="d1", from_user_nickname=None, actual_user_id="d1",
                          sender_nickname="Dan", is_group=False)
    contacts.resolve(_ctx("hi", sender="d1", msg=msg))
    assert store.get_contact("feishu", "d1")["name"] == "Dan"
    assert msg.from_user_nickname is None


def test_owner_front_ends_and_scheduled_runs_are_not_gated(env):
    assert contacts.resolve(_ctx("hi", channel_type="web")) is None
    assert contacts.resolve(_ctx("hi", is_scheduled_task=True)) is None
    assert contacts.resolve(Context(ContextType.TEXT, "hi", kwargs={"channel_type": "feishu"})) is None


# -- claiming -----------------------------------------------------------------

def test_a_claim_code_binds_the_private_sender_once(env):
    code = contacts.new_claim("feishu")["code"]
    assert contacts.resolve(_ctx(f"/claim {code}", sender="boss", group=True)).reply is None

    access = contacts.resolve(_ctx(f"/claim {code}", sender="boss", name="Boss"))
    assert access.role == contacts.ADMIN and access.reply
    assert contacts.claim_status("feishu")["claimed_by"] == {"id": "boss", "name": "Boss"}
    assert store.get_contact("feishu", "boss")["role"] == contacts.ADMIN

    reused = contacts.resolve(_ctx(f"/claim {code}", sender="mallory"))
    assert reused.reply is None and reused.role == contacts.MEMBER


def test_claim_codes_are_per_instance_and_burn_after_wrong_guesses(env):
    code = contacts.new_claim("feishu")["code"]
    assert contacts.resolve(_ctx(f"/claim {code}", sender="x", instance="other")).reply is None

    wrong = "000000" if code != "000000" else "111111"
    for _ in range(contacts.CLAIM_ATTEMPTS):
        assert contacts.resolve(_ctx(f"/claim {wrong}", sender="x")).reply
    assert contacts.resolve(_ctx(f"/claim {code}", sender="x")).role == contacts.MEMBER
    assert contacts.claim_status("feishu")["pending"] is False


# -- everyone else ------------------------------------------------------------

def test_others_can_only_change_once_there_is_an_admin(env):
    with pytest.raises(ValueError):
        contacts.set_others("feishu", contacts.GUEST)
    _bind_admin()
    contacts.set_others("feishu", contacts.GUEST)

    assert contacts.resolve(_ctx("hi", sender="boss")).role == contacts.ADMIN
    guest = contacts.resolve(_ctx("hi", sender="stranger"))
    assert guest.role == contacts.GUEST and guest.guest_profile == ""
    assert contacts.resolve(_ctx("hi", sender="", group=True)).role == contacts.GUEST

    contacts.set_others("feishu", contacts.BLOCKED)
    assert contacts.resolve(_ctx("hi", sender="stranger")).role == contacts.BLOCKED
    assert contacts.resolve(_ctx("hi", sender="stranger", instance="dingtalk")).role == contacts.MEMBER


def test_removing_the_last_admin_keeps_the_channel_restricted(env):
    _bind_admin()
    contacts.set_others("feishu", contacts.BLOCKED)
    contacts.set_admin("feishu", "feishu", "boss", False)
    assert store.channel_access("feishu")["others"] == contacts.BLOCKED
    assert contacts.resolve(_ctx("hi", sender="boss")).role == contacts.BLOCKED
    assert _bind_admin().role == contacts.ADMIN

    contacts.set_admin("feishu", "feishu", "boss", False)
    contacts.set_others("feishu", "")
    assert contacts.resolve(_ctx("hi", sender="stranger")).role == contacts.MEMBER


def test_a_restricted_channel_stays_closed_when_its_check_fails(env, monkeypatch):
    _bind_admin()
    contacts.set_others("feishu", contacts.BLOCKED)
    assert contacts.resolve(_ctx("hi", sender="stranger")).role == contacts.BLOCKED

    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "get_contact", broken)
    assert contacts.resolve(_ctx("hi", sender="boss")).role == contacts.BLOCKED
    assert contacts.resolve(_ctx("hi", sender="u1", instance="dingtalk")) is None


def test_a_busy_database_holds_a_message_up_for_at_most_a_moment(env, monkeypatch):
    import threading
    import time
    _bind_admin()
    contacts.set_others("feishu", contacts.BLOCKED)
    monkeypatch.setattr(contacts, "MESSAGE_DB_WAIT", 0.3)

    held, release = threading.Event(), threading.Event()

    def hold():
        with store._db(write=True):
            held.set()
            release.wait(5)

    worker = threading.Thread(target=hold)
    worker.start()
    held.wait(5)
    try:
        started = time.monotonic()
        assert contacts.resolve(_ctx("@bot hi", sender="u2", group=True)).role == contacts.BLOCKED
        assert contacts.resolve(_ctx("hi", sender="u1", instance="dingtalk")) is None
        assert time.monotonic() - started < 1.5
    finally:
        release.set()
        worker.join()


# -- open channels --------------------------------------------------------------

def _tg(text, sender="u1", group=False, instance="telegram"):
    return _ctx(text, sender=sender, group=group, instance=instance, channel_type="telegram")


def test_an_open_channel_without_saved_access_treats_everyone_but_its_admin_as_a_guest(env, capsys):
    assert contacts.resolve(_tg("hi", sender="stranger")).role == contacts.GUEST
    assert contacts.resolve(_tg("hi", sender="u2", group=True)).role == contacts.GUEST
    assert contacts.access_summary("telegram", "telegram") == {"access_others": contacts.GUEST,
                                                               "access_unclaimed": True}
    assert contacts.channel_view("telegram", channel_type="telegram")["unclaimed"] is True

    assert contacts.claim_status("telegram")["pending"] is True
    code = capsys.readouterr().out.split("/claim ")[1].split()[0]
    assert contacts.resolve(_tg(f"/claim {code}", sender="boss")).role == contacts.ADMIN
    assert contacts.resolve(_tg("hi", sender="boss")).role == contacts.ADMIN
    assert contacts.resolve(_tg("hi", sender="stranger")).role == contacts.GUEST
    assert contacts.access_summary("telegram", "telegram")["access_unclaimed"] is False
    assert contacts.resolve(_ctx("hi", sender="stranger")).role == contacts.MEMBER


def test_an_unclaimed_open_channel_warns_once_per_code_and_never_logs_it(env, capsys, monkeypatch):
    logged = []
    monkeypatch.setattr(contacts.logger, "warning", lambda msg, *a, **k: logged.append(msg))
    contacts.warn_if_unclaimed("discord", "")
    contacts.warn_if_unclaimed("discord", "discord")
    contacts.resolve(_ctx("hi", sender="x", instance="discord", channel_type="discord"))
    assert len(logged) == 1
    code = capsys.readouterr().out.split("/claim ")[1].split()[0]
    assert code not in logged[0]

    contacts.warn_if_unclaimed("feishu", "feishu")
    assert len(logged) == 1


def test_an_open_channel_owner_may_still_let_everyone_in(env):
    contacts.set_others("telegram", "", channel_type="telegram")
    assert contacts.resolve(_tg("hi", sender="stranger")).role == contacts.MEMBER
    with pytest.raises(ValueError):
        contacts.set_others("telegram", contacts.BLOCKED, channel_type="telegram")


def test_a_bot_connected_from_the_console_answers_only_its_admins(env, capsys):
    assert contacts.setup_open_channel("telegram", "telegram-1") is True
    assert contacts.resolve(_tg("hi", sender="stranger", instance="telegram-1")).role == contacts.BLOCKED
    assert contacts.access_summary("telegram", "telegram-1") == {"access_others": contacts.BLOCKED,
                                                                 "access_unclaimed": True}
    code = capsys.readouterr().out.split("/claim ")[1].split()[0]
    assert contacts.resolve(_tg(f"/claim {code}", sender="boss", instance="telegram-1")).role == contacts.ADMIN
    assert contacts.resolve(_tg("hi", sender="boss", instance="telegram-1")).role == contacts.ADMIN
    assert contacts.setup_open_channel("telegram", "telegram-1") is False

    contacts.set_others("telegram-2", "", channel_type="telegram")
    assert contacts.setup_open_channel("telegram", "telegram-2") is True
    assert contacts.resolve(_tg("hi", sender="stranger", instance="telegram-2")).role == contacts.MEMBER

    assert contacts.setup_open_channel("feishu", "feishu") is False
    assert contacts.resolve(_ctx("hi", sender="stranger")).role == contacts.MEMBER


def test_a_discord_bot_connected_from_the_console_still_answers_everyone_as_a_guest(env):
    assert contacts.setup_open_channel("discord", "discord-1") is True
    assert store.channel_access("discord-1")["others"] == contacts.GUEST
    dm = _ctx("hi", sender="stranger", instance="discord-1", channel_type="discord")
    assert contacts.resolve(dm).role == contacts.GUEST


def test_only_a_newly_connected_open_channel_is_set_up(env, monkeypatch):
    import channel.channel_instances as ci
    from channel.web.api import channels as api

    setup = []
    monkeypatch.setattr(ci, "upsert_instance",
                        lambda settings, channel_type, instance_id, credentials:
                        SimpleNamespace(instance_id=instance_id or f"{channel_type}-new"))
    monkeypatch.setattr(contacts, "setup_open_channel", lambda kind, iid: setup.append(iid) or True)
    handler = api.ChannelsHandler()
    monkeypatch.setattr(handler, "_bot_already_connected", lambda *a: False)
    monkeypatch.setattr(handler, "_channel_mgr", lambda: None)

    out = json.loads(handler._handle_instance_connect("telegram", "", {"telegram_token": "t"}))
    assert out["needs_admin"] is True and setup == ["telegram-new"]
    out = json.loads(handler._handle_instance_connect("telegram", "telegram-new", {"telegram_token": "t"}))
    assert out["needs_admin"] is False and setup == ["telegram-new"]


def test_an_unclaimed_warning_says_what_everyone_else_gets(env, capsys, monkeypatch):
    logged = []
    monkeypatch.setattr(contacts.logger, "warning", lambda msg, *a, **k: logged.append(msg))
    monkeypatch.setattr(contacts.i18n, "get_language", lambda: "en")
    contacts.warn_if_unclaimed("telegram", "telegram")
    contacts.setup_open_channel("telegram", "telegram-1")
    contacts.warn_if_unclaimed("telegram", "telegram-1")
    assert "everyone uses it as a guest" in logged[0]
    assert "the bot answers no one for now" in logged[1]


def test_an_open_channel_stays_closed_when_its_check_fails(env, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "get_contact", broken)
    assert contacts.resolve(_tg("hi", sender="stranger")).role == contacts.BLOCKED


def test_admins_can_be_picked_from_contacts(env):
    contacts.resolve(_ctx("hi", sender="u9", name="Nine"))
    contacts.set_admin("feishu", "feishu", "u9", True)
    view = contacts.channel_view("feishu")
    assert [a["id"] for a in view["admins"]] == ["u9"]
    assert all(c["id"] != "u9" for c in view["contacts"])


def test_whoever_set_up_the_app_becomes_its_admin(env):
    contacts.remember_setup_owner("feishu", "cli_a", "ou_boss")
    assert contacts.bind_setup_owner("feishu", "feishu", "cli_other") is False
    assert contacts.bind_setup_owner("feishu", "feishu", "cli_a") is True
    assert store.get_contact("feishu", "ou_boss")["role"] == contacts.ADMIN
    assert contacts.bind_setup_owner("feishu", "feishu", "cli_a") is False

    contacts.remember_setup_owner("feishu", "cli_b", "ou_late")
    contacts._setup_owners[("feishu", "cli_b")] = ("ou_late", "", 0)
    assert contacts.bind_setup_owner("feishu", "second", "cli_b") is False


def test_a_channel_can_suggest_an_admin_until_there_is_one(env):
    asked = []
    live = SimpleNamespace(suggest_admin=lambda: asked.append(1) or {"id": "ou_owner"})
    assert contacts.channel_view("feishu", live)["suggested"] == {"id": "ou_owner", "name": ""}
    assert contacts.channel_view("feishu", live)["suggested"]["id"] == "ou_owner"
    assert len(asked) == 1

    contacts.set_admin("feishu", "feishu", "ou_owner", True)
    assert contacts.channel_view("feishu", live)["suggested"] is None
    assert contacts.channel_view("feishu", SimpleNamespace())["suggested"] is None


# -- names, avatars and the directory -----------------------------------------

def test_an_incomplete_profile_is_asked_again_soon(env, monkeypatch):
    answers = [None, {"name": "Alice", "avatar": "https://img/u1"}]
    live = SimpleNamespace(contact_profile=lambda *a: answers.pop(0))
    now = [1_000_000.0]
    monkeypatch.setattr(contacts.time, "time", lambda: now[0])
    contacts.resolve(_ctx("hi", sender="u1"), live)
    contacts.resolve(_ctx("granted", sender="u1"), live)
    assert len(answers) == 1
    now[0] += contacts.PROFILE_RETRY_INCOMPLETE + 1
    contacts.resolve(_ctx("later", sender="u1"), live)
    assert store.get_contact("feishu", "u1")["avatar"] == "https://img/u1"


def test_profiles_are_looked_up_at_most_once_a_day(env):
    asked = []
    names = {"user": "Alice"}

    def profile(external_id, kind):
        asked.append((external_id, kind))
        return {"name": "Team" if kind == "group" else names["user"], "avatar": f"https://img/{external_id}"}

    live = SimpleNamespace(contact_profile=profile)
    contacts.resolve(_ctx("hi", sender="u1"), live)
    contacts.resolve(_ctx("again", sender="u1"), live)
    assert asked == [("u1", "user")]
    alice = store.get_contact("feishu", "u1")
    assert alice["name"] == "Alice" and alice["avatar"] == "https://img/u1"

    # A day later a rename on the channel comes through.
    names["user"] = "Alice W"
    contacts._profile_tried.clear()
    contacts.resolve(_ctx("next day", sender="u1"), live)
    assert store.get_contact("feishu", "u1")["name"] == "Alice W"

    contacts.resolve(_ctx("@bot hi", sender="u2", name="Bob", group=True), live)
    assert store.get_contact("feishu", "u2")["avatar"] == "https://img/u2"
    assert store.get_contact("feishu", "grp", kind="group")["avatar"] == "https://img/grp"

    silent = SimpleNamespace(contact_profile=lambda *a: None)
    contacts.resolve(_ctx("hi", sender="u3", name="Carol"), silent)
    assert store.get_contact("feishu", "u3")["name"] == "Carol"


def test_a_chat_names_its_unnamed_members_from_its_member_list(env):
    asked = []
    live = SimpleNamespace(
        contact_profile=lambda *a: None,
        chat_member_names=lambda chat_id: asked.append(chat_id) or {
            "u1": "Alice", "u2": "Robert", "u3": "Carol"},
    )
    contacts.resolve(_ctx("@bot hi", sender="u1", group=True, receiver="chat1"), live)
    assert store.get_contact("feishu", "u1")["name"] == "Alice"

    # A member who writes later in the same window is still named: the channel
    # serves the cached member list, so no new API call is needed.
    contacts.resolve(_ctx("@bot hi", sender="u2", group=True, receiver="chat1"), live)
    assert store.get_contact("feishu", "u2")["name"] == "Robert"

    # A name the message carried is not overwritten by the member list.
    contacts.resolve(_ctx("@bot hi", sender="u3", name="Carol C", group=True, receiver="chat1"), live)
    assert store.get_contact("feishu", "u3")["name"] == "Carol C"


def test_a_direct_chat_names_an_external_sender_from_its_member_list(env):
    asked = []
    live = SimpleNamespace(
        contact_profile=lambda *a: None,
        chat_member_names=lambda chat_id: asked.append(chat_id) or {"ou_ext": "External"},
    )
    msg = SimpleNamespace(from_user_id="ou_ext", from_user_nickname=None, actual_user_id=None,
                          is_group=False, chat_id="oc_direct")
    contacts.resolve(_ctx("hi", sender="ou_ext", msg=msg), live)
    assert asked == ["oc_direct"]
    assert store.get_contact("feishu", "ou_ext")["name"] == "External"


def test_the_directory_spans_channels_and_guest_pages(env):
    contacts.resolve(_ctx("hi", sender="u1", name="Alice"))
    contacts.resolve(_ctx("hi", sender="d1", name="Dan", channel_type="dingtalk", instance="dingtalk"))
    store.touch_contact("web", "help", external_id="v-123456", count=True)

    everyone = contacts.directory()
    assert {(c["channel_type"], c["id"]) for c in everyone} == {("feishu", "u1"), ("dingtalk", "d1"), ("web", "v-123456")}
    assert [c["id"] for c in contacts.directory(source="web")] == ["v-123456"]
    assert [c["id"] for c in contacts.directory(query="ali")] == ["u1"]
    assert [c["id"] for c in contacts.directory(query="D1")] == ["d1"]


def test_the_console_lists_contacts_with_guest_pages(env):
    from channel.web.api.channels import ChannelsHandler
    contacts.resolve(_ctx("hi", sender="u1", name="Alice"))
    _profile()
    store.touch_contact("web", "help", external_id="v-1", count=True)
    out = json.loads(ChannelsHandler._handle_contacts_list({"source": "feishu"}))
    assert [c["name"] for c in out["contacts"]] == ["Alice"]
    # The filter lists every source, not only those the filtered rows came from.
    assert out["sources"] == ["feishu", "web"]
    assert [p["slug"] for p in out["profiles"]] == ["help"]


def test_a_personal_channel_answers_its_owner_as_admin_without_access_settings(env):
    from channel.web.api.channels import ChannelsHandler

    access = contacts.resolve(_ctx("hi", sender="me", name="Me", channel_type="weixin", instance="weixin"))
    assert access.role == contacts.ADMIN
    row = store.get_contact("weixin", "me")
    assert row["role"] == "" and row["receiver"] == "me"
    assert contacts.directory(source="weixin")[0]["role"] == contacts.ADMIN

    refused = json.loads(ChannelsHandler()._handle_access("access_claim", "weixin", "weixin", {}))
    assert refused["status"] == "error"


A_PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def test_the_owner_names_a_contact_over_what_the_channel_reports(env):
    contacts.resolve(_ctx("hi", sender="u1", name="Alice"))
    view = contacts.set_alias("feishu", "u1", "user", "  Alice (sales)  ", A_PNG)
    assert view["name"] == "Alice (sales)" and view["avatar"] == A_PNG and view["channel_name"] == "Alice"

    # The channel keeps refreshing its own name underneath.
    contacts.resolve(_ctx("hi", sender="u1", name="Alice W"))
    shown = contacts.directory()[0]
    assert shown["name"] == "Alice (sales)" and shown["channel_name"] == "Alice W"
    assert [c["id"] for c in contacts.directory(query="sales")] == ["u1"]
    assert contacts.ContactRecipients("")._entry(store.get_contact("feishu", "u1"))["name"] == "Alice (sales)"

    cleared = contacts.set_alias("feishu", "u1", "user", "", "")
    assert cleared["name"] == "Alice W" and cleared["avatar"] == ""


def test_one_person_or_group_met_by_several_bots_is_one_contact(env):
    people = {"u1": "on_1", "u2": "on_1"}
    channel = SimpleNamespace(contact_person_id=lambda msg: people.get(msg.from_user_id, ""))
    contacts.resolve(_ctx("hi", sender="u1", name="Lin", instance="bot-a"), channel)
    contacts.resolve(_ctx("hi", sender="u2", name="Lin", instance="bot-b"), channel)
    contacts.resolve(_ctx("hi", sender="u3", name="Lin", instance="bot-b"), channel)  # only the name is the same
    for bot, name in (("bot-a", "Wu"), ("bot-b", "Xu")):
        store.touch_contact("wecom_bot", bot, external_id="same", name=name)  # only the id is the same
    for bot, name in (("bot-a", "Growth"), ("bot-b", "群聊")):
        store.touch_contact("feishu", bot, external_id="oc_1", name=name, kind="group")
    store.set_contact_role("feishu", "bot-a", "u1", contacts.ADMIN)

    found = {(c["name"], len(c["accounts"])): c for c in contacts.directory()}
    assert sorted(found) == [("Growth", 2), ("Lin", 1), ("Lin", 2), ("Wu", 1), ("Xu", 1)]
    lin = found[("Lin", 2)]
    assert (lin["id"], lin["instance_id"], lin["messages"], lin["role"]) == ("u2", "bot-b", 2, "admin")
    assert [c["id"] for c in contacts.directory(query="u1")] == ["u2"]

    assert len(contacts.set_alias("bot-b", "u2", "user", "Boss", "")["accounts"]) == 2
    assert store.get_contact("bot-a", "u1")["alias"] == "Boss"
    assert store.get_contact("bot-b", "u3")["alias"] == ""


def test_a_contact_avatar_must_be_a_small_image(env):
    contacts.resolve(_ctx("hi", sender="u1"))
    for bad in ("https://example.com/a.png", "data:image/svg+xml;base64,PHN2Zz4=",
                "data:image/png;base64," + "A" * contacts.ALIAS_AVATAR_MAX):
        with pytest.raises(ValueError):
            contacts.set_alias("feishu", "u1", "user", "", bad)
    with pytest.raises(ValueError):
        contacts.set_alias("feishu", "nobody", "user", "x", "")


def test_a_database_from_before_the_alias_columns_gets_them(env):
    import sqlite3

    path = store._db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    old_schema = store._SCHEMA.replace(
        "    last_seen   REAL NOT NULL DEFAULT 0,\n    alias        TEXT NOT NULL DEFAULT '',\n"
        "    alias_avatar TEXT NOT NULL DEFAULT '',\n    person_id    TEXT NOT NULL DEFAULT ''\n",
        "    last_seen   REAL NOT NULL DEFAULT 0\n")
    assert "alias" not in old_schema and "person_id" not in old_schema
    conn = sqlite3.connect(path)
    conn.executescript(old_schema)
    conn.execute("INSERT INTO guest_contacts (source, instance_id, external_id, name) VALUES ('feishu', 'feishu', 'u1', 'Old')")
    conn.commit()
    conn.close()
    store._ready_path = None

    assert contacts.set_alias("feishu", "u1", "user", "New", "")["name"] == "New"


# -- routing in the channel ---------------------------------------------------

@pytest.fixture
def channel(monkeypatch):
    from channel import chat_channel as mod

    def no_plugins(*a, **kw):
        raise AssertionError("a guest reached the owner's plugins")

    monkeypatch.setattr(plugin_api, "on_message", no_plugins)
    monkeypatch.setattr(mod, "PluginManager", lambda: SimpleNamespace(emit_event=no_plugins))
    return mod.ChatChannel.__new__(mod.ChatChannel)


def test_guests_and_blocked_senders_never_reach_plugins(channel, monkeypatch):
    guest = contacts.Access(role=contacts.GUEST, guest_profile="help")
    monkeypatch.setattr(contacts, "answer_as_guest", lambda ctx, acc: Reply(ReplyType.TEXT, "from guest"))
    ctx = _ctx("/help", access=guest)
    assert channel._generate_reply(ctx).content == "from guest"

    assert channel._generate_reply(_ctx("hi", access=contacts.Access(role=contacts.BLOCKED))).content is None
    voice = Context(ContextType.VOICE, "/tmp/a.mp3", kwargs={"access": guest})
    assert channel._generate_reply(voice).content is None
    claimed = contacts.Access(role=contacts.ADMIN, reply="ok")
    assert channel._generate_reply(_ctx("/claim 1", access=claimed)).content == "ok"


def test_guest_text_is_never_scanned_for_host_files(channel, monkeypatch, tmp_path):
    from channel import chat_channel as mod

    monkeypatch.setattr(mod, "PluginManager", lambda: SimpleNamespace(emit_event=lambda e: e))
    secret = tmp_path / "secret.png"
    secret.write_bytes(b"x")
    sent = []
    channel._send = lambda reply, ctx: sent.append(reply)
    ctx = _ctx("hi", access=contacts.Access(role=contacts.GUEST))
    channel._send_reply(ctx, Reply(ReplyType.TEXT, f"[图片: {secret}]"))
    assert [r.type for r in sent] == [ReplyType.TEXT]


# -- guest replies ------------------------------------------------------------

class _FakeService:
    def __init__(self, results, files_dir):
        self.results = list(results)
        self.calls = []
        self.states = []
        self.sinks = []
        self.cleared = []
        self.files_dir = files_dir

    def run_turn(self, state, visitor_id, session_id, text, on_agent_event=None):
        self.states.append(state)
        self.calls.append((visitor_id, session_id, text))
        self.sinks.append(on_agent_event)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def clear_context(self, state, visitor_id, session_id):
        self.cleared.append(session_id)

    def local_file(self, state, session_id, vpath):
        return str(self.files_dir / vpath.lstrip("/"))


def test_a_guest_reply_carries_its_files_and_ids_stay_separate(env, monkeypatch):
    from agent.guest import runtime

    files = [{"file_name": "a.png", "path": "/a.png", "file_type": "image", "size": 1},
             {"file_name": "b.pdf", "path": "/b.pdf", "file_type": "document", "size": 1}]
    service = _FakeService([TurnResult("done", "done", files, [], 1), TurnResult("x", "done", [], [], 1)], env)
    monkeypatch.setattr(runtime, "get_service", lambda: service)

    access = contacts.Access(role=contacts.GUEST, instance_id="feishu", sender_id="u1")
    reply = contacts.answer_as_guest(_ctx("hi"), access)
    assert reply.content == "done"
    assert [r.type for r in reply.extra_replies] == [ReplyType.IMAGE_URL, ReplyType.FILE]
    assert reply.extra_replies[1].file_name == "b.pdf"

    in_group = contacts.Access(role=contacts.GUEST, instance_id="feishu", sender_id="u1", group_id="grp")
    streaming = _ctx("hi")
    streaming["on_event"] = card = lambda event: None
    contacts.answer_as_guest(streaming, in_group)
    (v1, s1, _), (v2, s2, _) = service.calls
    assert v1 == v2 and s1 != s2
    assert all(len(i) <= 64 for i in (v1, s1, s2))
    # The channel's typing card follows the guest run.
    assert service.sinks == [None, card]
    assert {s.slug for s in service.states} == {"@feishu"}


def test_others_with_limits_are_set_on_the_channel_not_a_guest_page(env):
    from agent.guest.profile import list_slugs
    from channel.web.api.channels import ChannelsHandler

    from agent.guest.profile import DEFAULT_TOOLS

    _bind_admin()
    contacts.set_others("feishu", contacts.GUEST)
    state = contacts.channel_guest_state("feishu")
    assert state.active and state.slug == "@feishu"
    assert state.effective["tools"] == list(DEFAULT_TOOLS)
    assert state.effective["network"]["enabled"] is True
    assert state.effective["limits"]["daily_messages"] == 100
    assert state.effective["limits"]["daily_tokens"] == 0

    # An empty count means no daily limit; unknown tools are dropped.
    contacts.set_others("feishu", contacts.GUEST, {"tools": ["web_search", "bash", 3], "daily_messages": None})
    state = contacts.channel_guest_state("feishu")
    assert state.effective["tools"] == ["web_search"] and state.effective["network"]["enabled"] is True
    assert state.effective["limits"]["daily_messages"] == 0
    assert not os.path.exists(state.profile.path) and list_slugs() == []

    # Switching modes keeps the settings, and they survive a restart.
    contacts.set_others("feishu", contacts.BLOCKED)
    contacts._policies = None
    view = json.loads(ChannelsHandler()._handle_access("access_get", "feishu", "feishu", {}))
    assert view["others"] == contacts.BLOCKED
    assert view["guest"] == {"tools": ["web_search"], "daily_messages": 0}
    assert "profiles" not in view

    updated = json.loads(ChannelsHandler()._handle_access(
        "access_set_others", "feishu", "feishu",
        {"others": "guest", "guest": {"tools": ["time"], "daily_messages": 3}}))
    assert updated["others"] == contacts.GUEST and updated["guest"] == {"tools": ["time"], "daily_messages": 3}
    assert contacts.channel_slug("odd id/1").startswith("@") and "/" not in contacts.channel_slug("odd id/1")


def test_a_plugin_may_still_hand_a_sender_to_a_guest_page(env, monkeypatch):
    from agent.guest import runtime

    slug = _profile()
    service = _FakeService([TurnResult("hi", "done", [], [], 1)], env)
    monkeypatch.setattr(runtime, "get_service", lambda: service)
    access = contacts.Access(role=contacts.GUEST, guest_profile=slug, instance_id="feishu", sender_id="u1")
    assert contacts.answer_as_guest(_ctx("hi"), access).content == "hi"
    assert service.states[0].slug == slug


def test_a_full_conversation_starts_over_and_limits_are_explained(env, monkeypatch):
    from agent.guest import runtime

    slug = _profile()
    service = _FakeService([GuestError(429, "full", "max_turns"), TurnResult("again", "done", [], [], 1),
                            GuestError(429, "slow down", "rate_limited")], env)
    monkeypatch.setattr(runtime, "get_service", lambda: service)
    access = contacts.Access(role=contacts.GUEST, guest_profile=slug, instance_id="feishu", sender_id="u1")

    assert contacts.answer_as_guest(_ctx("hi"), access).content == "again"
    assert len(service.cleared) == 1
    refusal = contacts.answer_as_guest(_ctx("hi"), access)
    assert refusal.type == ReplyType.TEXT and refusal.content


def test_an_unavailable_profile_stays_silent(env):
    access = contacts.Access(role=contacts.GUEST, guest_profile="gone", instance_id="feishu", sender_id="u1")
    assert contacts.answer_as_guest(_ctx("hi"), access) is None


# -- scheduler recipients -----------------------------------------------------

def test_recipients_live_in_the_contact_table_and_read_the_old_file(env):
    legacy = env / "recipients.json"
    legacy.write_text(json.dumps({"recipients": {"feishu::old": {
        "channel_type": "feishu", "instance_id": "feishu", "receiver": "old", "name": "Old",
        "is_group": False, "session_id": "old", "last_seen_at": "2026-01-01T00:00:00+00:00"}}}), encoding="utf-8")
    before = legacy.read_text(encoding="utf-8")
    recipients = contacts.ContactRecipients(str(legacy))

    entry = recipients.remember("feishu", "new", name="New", is_group=True, instance_id="feishu")
    assert entry["is_group"] is True and entry["name"] == "New"
    assert recipients.remember("web", "x") is None
    assert legacy.read_text(encoding="utf-8") == before

    assert recipients.get("feishu", "new")["name"] == "New"
    assert recipients.get("feishu", "old")["name"] == "Old"
    assert {e["receiver"] for e in recipients.list()} == {"new", "old"}

    recipients.remember("feishu", "old", name="Renamed", instance_id="feishu")
    assert [e["name"] for e in recipients.list() if e["receiver"] == "old"] == ["Renamed"]


def test_a_message_and_a_later_remember_share_one_row(env):
    contacts.resolve(_ctx("hi", sender="u1", name="Alice"))
    contacts.ContactRecipients(str(env / "r.json")).remember("feishu", "u1", instance_id="feishu")
    rows = [r for r in store.list_contacts("feishu") if r["kind"] == "user"]
    assert len(rows) == 1 and rows[0]["name"] == "Alice"


# -- plugin hooks -------------------------------------------------------------

@pytest.fixture
def host(tmp_path, monkeypatch):
    from agent.plugin.host import PluginHost

    h = PluginHost(builtin_dir=tmp_path / "builtin", user_dir=tmp_path / "user",
                   state_file=tmp_path / "plugins.json")
    h.loaded = True
    h.user_dir.mkdir(parents=True)
    monkeypatch.setattr(plugin_api, "_host", h)
    yield h
    h._pool.shutdown(wait=False)


def _plugin(host, plugin_id, code, permissions):
    d = host.user_dir / plugin_id
    d.mkdir()
    (d / "plugin.yaml").write_text(f"id: {plugin_id}\npermissions: [{permissions}]\n", encoding="utf-8")
    (d / "__init__.py").write_text(textwrap.dedent(code), encoding="utf-8")
    host.discover()
    return host.enable(plugin_id)


SSO = """
    def apply(ctx):
        @ctx.on("identity.resolve", modify=True)
        def resolve(ev):
            if ev.sender_id == "ceo":
                ev.role = "admin"
                ev.user_id = "emp-1"
"""


def test_identity_resolve_needs_its_own_permission(host):
    ok, err = _plugin(host, "sso", SSO, "hook.modify")
    assert not ok and "identity" in err


def test_identity_resolve_rewrites_the_role(env, host):
    assert _plugin(host, "sso", SSO, "identity")[0]
    _bind_admin()
    contacts.set_others("feishu", contacts.BLOCKED)
    access = contacts.resolve(_ctx("hi", sender="ceo"))
    assert access.role == contacts.ADMIN and access.user_id == "emp-1"
    assert contacts.resolve(_ctx("hi", sender="other")).role == contacts.BLOCKED


def test_tool_before_can_refuse_but_a_broken_hook_allows(host):
    assert _plugin(host, "guard", """
        def apply(ctx):
            @ctx.on("tool.before", modify=True)
            def check(ev):
                if ev.tool_name == "bash" and ev.guest_profile == "help":
                    ev.deny = "no shell for guests"
                if ev.tool_name == "boom":
                    raise RuntimeError("bug")
    """, "hook.modify")[0]
    agent = SimpleNamespace(guest_slug="help")
    assert "no shell for guests" in plugin_api.before_tool("bash", {"command": "ls"}, agent=agent)
    assert plugin_api.before_tool("bash", {"command": "ls"}) is None
    assert plugin_api.before_tool("boom", {}) is None


def test_hooks_see_the_channel_sender(host):
    assert _plugin(host, "audit", """
        SEEN = []
        def apply(ctx):
            @ctx.on("tool.before", modify=True)
            def check(ev):
                SEEN.append((ev.user_id, ev.channel_type))
    """, "hook.modify")[0]
    import sys
    module = next(m for name, m in sys.modules.items() if name.endswith("audit") and hasattr(m, "SEEN"))
    with contacts.use_access(contacts.Access(channel_type="feishu", sender_id="u1")):
        plugin_api.before_tool("read", {})
    assert module.SEEN == [("u1", "feishu")]
