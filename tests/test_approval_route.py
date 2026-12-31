# encoding:utf-8
"""Where an approval is sent, and that each person hears of it once."""

import json
from unittest.mock import MagicMock, patch

import pytest

import config
from agent import members
from agent.guest import contacts, store
from agent.task import approval, approval_route, commands, notify, runner, targets
from agent.task import store as st
from channel.feishu import feishu_approval_card as card
from channel.feishu.feishu_channel import FeiShuChanel

FEISHU = FeiShuChanel.__wrapped__


@pytest.fixture
def team(tmp_path, monkeypatch):
    """Lin and Wu with a private chat each, Mei with none, and one group bot."""
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    monkeypatch.setitem(config.conf(), "web_password", "owner-password")
    monkeypatch.setitem(config.conf(), "agent_workspace", str(tmp_path / "ws"))
    monkeypatch.setattr(contacts, "_policies", None)
    monkeypatch.setattr(st, "_store", st.TaskStore(str(tmp_path / "tasks.db")))
    ids = {n: members.create(n.title(), n, "secret-1", "member").id for n in ("lin", "wu", "mei")}
    for name in ("lin", "wu"):
        members.link(ids[name], "feishu", "bot", f"ou_{name}")
    chats = {ids[n]: {"channel_type": "feishu", "instance_id": "bot", "receiver": f"ou_{n}",
                      "is_group": False, "session_id": f"ou_{n}", "name": n} for n in ("lin", "wu")}
    monkeypatch.setattr(targets, "member_chat", chats.get)
    channel = MagicMock()
    channel.chat_has_member.return_value = True
    channel.send_approval_card.return_value = True
    with patch("agent.tools.scheduler.integration._resolve_delivery_channel", return_value=channel), \
            patch.object(store, "list_contacts", return_value=[]):
        yield ids, channel


def _origin(ids, kind, creator="lin", approvers=(), **extra):
    chat = {"group": {"channel_type": "feishu", "instance_id": "bot", "receiver": "oc_g", "is_group": True},
            "private": {"channel_type": "feishu", "instance_id": "bot", "receiver": f"ou_{creator}",
                        "is_group": False},
            "console": {}}[kind]
    origin = dict(chat, member_id=ids[creator], **extra)
    if approvers:
        origin["approvers"] = [ids.get(a, a) for a in approvers]
    return origin


_SET_GROUP = {"channel_type": "feishu", "instance_id": "bot", "receiver": "oc_other", "is_group": True}

# (kind, approvers, extra origin, target set afterwards, where it goes)
_ROUTES = [
    ("group", (), {}, None, ["oc_g"]),
    ("group", ("lin",), {}, None, ["oc_g"]),
    ("group", ("lin", "wu"), {}, None, ["oc_g"]),
    ("private", (), {}, None, ["ou_lin"]),
    ("private", ("wu",), {}, None, ["ou_wu"]),
    ("private", ("lin", "wu"), {}, None, ["ou_lin", "ou_wu"]),
    ("console", (), {}, None, ["ou_lin"]),
    ("console", ("lin", "wu"), {}, None, ["ou_lin", "ou_wu"]),
    ("console", ("mei",), {}, None, []),
    ("private", ("wu",), {}, _SET_GROUP, ["oc_other"]),
    ("group", ("wu",), {}, {"member_id": "lin"}, ["ou_lin"]),
    ("group", ("wu",), {}, "console", []),
    # A schedule's chat is its notify target; without one it is the console's.
    ("private", ("wu",), {"trigger": "scheduled"}, None, ["ou_lin"]),
    ("console", ("wu",), {"trigger": "scheduled"}, None, ["ou_wu"]),
]


@pytest.mark.parametrize("kind,approvers,extra,target,expected", _ROUTES)
def test_route(team, kind, approvers, extra, target, expected):
    ids, _ = team
    origin = _origin(ids, kind, approvers=approvers, **extra)
    if target == "console":
        origin = targets.apply_target(origin, None)
    elif target:
        target = dict(target, member_id=ids[target["member_id"]]) if "member_id" in target else target
        origin = targets.apply_target(origin, target)
    routed = approval_route.approval_origin(origin)
    assert [p["receiver"] for p in approval_route.places(routed)] == expected


@pytest.mark.parametrize("present,approvers,expected,waiting", [
    (False, ("wu",), ["ou_wu"], True),
    (False, ("mei",), ["oc_g"], False),  # nobody to send it to in private
    (None, ("wu",), ["oc_g"], False),    # the channel cannot tell
    (OSError, ("wu",), ["oc_g"], False),
])
def test_approver_outside_the_group(team, present, approvers, expected, waiting):
    ids, channel = team
    if present is OSError:
        channel.chat_has_member.side_effect = OSError("down")
    else:
        channel.chat_has_member.return_value = present
    if approvers == ("mei",):
        members.link(ids["mei"], "feishu", "bot", "ou_mei")
    routed = approval_route.approval_origin(_origin(ids, "group", approvers=approvers))
    assert [p["receiver"] for p in approval_route.places(routed)] == expected
    assert bool(routed.get("waiting")) == waiting
    if waiting:
        with patch("agent.task.origin.send_text_to_origin") as send:
            notify.notify_approval_pending({"id": 1, "label": "SECRET", "origin": routed},
                                           {"id": 9, "title": "t", "origin": _origin(ids, "group", approvers=approvers)})
        (place, text), = [c.args for c in send.call_args_list]
        assert place["receiver"] == "oc_g" and "Wu" in text and "SECRET" not in text


def test_without_members_nothing_changes(team):
    origin = {"channel_type": "feishu", "receiver": "oc_g", "is_group": True}
    with patch.object(members, "has_members", return_value=False):
        assert approval_route.approval_origin(origin) == origin


def test_mentions_use_this_bots_ids_and_fall_back_to_names(team):
    ids, _ = team
    members.link(ids["mei"], "feishu", "another-bot", "ou_mei_elsewhere")
    routed = approval_route.approval_origin(_origin(ids, "group", approvers=("wu", "mei")))
    assert routed["mentions"] == [{"id": "ou_wu", "name": "Wu"}, {"id": "", "name": "Mei"}]
    built = json.dumps(card.build_pending_card({"id": 1}, None, "oc_g", routed["mentions"]), ensure_ascii=False)
    assert "<at id=ou_wu></at>" in built and "Mei" in built and "ou_mei" not in built


def test_a_refused_mention_does_not_stop_the_card():
    channel = MagicMock()
    channel._send_to.side_effect = [{"code": 230099}, {"code": 0}]
    origin = {"receiver": "oc_g", "is_group": True, "mentions": [{"id": "ou_wu", "name": "Wu"}]}
    with patch.object(FEISHU, "fetch_access_token", create=True):
        assert FEISHU.send_approval_card(channel, {"id": 1}, None, origin)
    assert "<at" not in channel._send_to.call_args.args[2]["content"]


def test_changing_approvers_reaches_only_who_has_not_heard(team):
    ids, channel = team
    task = st._store.create_task("t", "p", origin=_origin(ids, "private", approvers=("wu",)))
    st._store.create_approval(task["id"], "Ship?", session_id=task["session_id"],
                              origin=approval_route.approval_origin(task["origin"]))

    def sent_after(*names):
        channel.send_approval_card.reset_mock()
        runner.configure_task(task["id"], approvers=[ids[n] for n in names], background=False)
        return [c.args[2]["receiver"] for c in channel.send_approval_card.call_args_list]

    assert sent_after("wu", "lin") == ["ou_lin"]
    assert sent_after("lin") == []
    assert sent_after("lin", "wu") == []

    # In a group the card stays; someone added is only mentioned.
    group = st._store.create_task("g", "p", origin=_origin(ids, "group"))
    st._store.create_approval(group["id"], "Ship?", session_id=group["session_id"],
                              origin=approval_route.approval_origin(group["origin"]))
    channel.send_approval_card.reset_mock()
    runner.configure_task(group["id"], approvers=[ids["lin"], ids["wu"]], background=False)
    channel.send_approval_card.assert_not_called()
    assert channel.send_mention.call_args.args[2] == [{"id": "ou_wu", "name": "Wu"}]


def test_one_of_several_approvers_settles_it(team):
    ids, _ = team
    task = st._store.create_task("t", "p", origin=_origin(ids, "private", approvers=("lin", "wu")))
    aid = st._store.create_approval(
        task["id"], "Ship?", session_id=task["session_id"],
        origin=approval_route.approval_origin(task["origin"]))["id"]
    wu = members.get(ids["wu"])
    with patch.object(approval, "_carry_out") as carry_out:
        first = card.handle_action(("approve", aid, ""), {"ou_wu"}, "bot", "ou_wu", member=wu)
        again = card.handle_action(("approve", aid, ""), {"ou_lin"}, "bot", "ou_lin", member=members.get(ids["lin"]))
        late = commands.try_handle(f"通过 {aid}", "feishu", "ou_lin", member=members.get(ids["lin"]))
    assert first["toast"]["type"] == "success" and again["toast"]["type"] == "info"
    assert "处理过" in late or "settled" in late
    carry_out.assert_called_once()


def test_a_named_approver_settles_in_a_group_others_administer(team):
    ids, _ = team
    origin = _origin(ids, "group", approvers=("wu",), sender_id="ou_lin", sender_instance="bot")
    task = st._store.create_task("t", "p", origin=origin)
    aid = st._store.create_approval(task["id"], "Ship?", session_id=task["session_id"],
                                    origin=approval_route.approval_origin(origin))["id"]
    with patch.object(store, "contacts_with_role", return_value=[{}]), \
            patch.object(store, "get_contact", return_value=None), patch.object(approval, "_carry_out"):
        response = card.handle_action(("approve", aid, ""), {"oc_g"}, "bot", "ou_wu", member=members.get(ids["wu"]))
    assert response["toast"]["type"] == "success"
