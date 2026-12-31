# encoding:utf-8
"""Several people on one instance: accounts, what each may do, and IM links.

- without members nothing changes and nothing is written;
- a member signs in with a username, has the rights of an admin, and still
  cannot open others' conversations, change their password or read key files;
- removing, disabling or changing a password signs the person out;
- an IM account is linked with a code or picked from the people a bot has
  talked to, and only a task's approvers settle what it asks;
- members and Agents are sorted into folders;
- memory is shared; each member has a USER.md of their own;
- a member's own variables reach the commands run for them, and nobody else's.
"""

import json
import time
from types import SimpleNamespace

import pytest

import config
from agent import members, org, user_profile
from agent.guest import contacts, store
from agent.members import MemberError
from agent.task import approval, commands, targets
from agent.task import store as st
from bridge.context import Context, ContextType
from channel.web.core import access


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COW_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    monkeypatch.setitem(config.conf(), "web_password", "owner-password")
    monkeypatch.setitem(config.conf(), "agent_workspace", str(tmp_path / "ws"))
    monkeypatch.setattr(members, "_links", {})
    monkeypatch.setattr(members, "_link_failures", [])
    monkeypatch.setattr(contacts, "_policies", None)
    monkeypatch.setattr(st, "_store", st.TaskStore(str(tmp_path / "tasks.db")), raising=False)
    monkeypatch.setattr(st, "get_task_store", lambda: st._store)
    return tmp_path


@pytest.fixture
def app(env):
    from channel.web import web_channel
    import web

    return web.application(web_channel.URLS, vars(web_channel), autoreload=False)


class Client:
    def __init__(self, app, password="", username=""):
        self.app, self.headers = app, {"Content-Type": "application/json"}
        if password:
            res = self("POST", "/auth/login", password=password, username=username)
            self.login = res
            if res.get("token"):
                self.headers["Authorization"] = f"Bearer {res['token']}"

    def raw(self, method, url, /, **body):
        data = json.dumps(body) if method != "GET" else None
        return self.app.request(url, method=method, headers=dict(self.headers), data=data)

    def __call__(self, method, path, /, **body):
        return json.loads(self.raw(method, path, **body).data)

    def status(self, method, path, **body):
        return self.raw(method, path, **body).status[:3]


def _add(name="Lin", username="lin", role="member"):
    return members.create(name, username, "secret-1", role)


# -- accounts -------------------------------------------------------------------

def test_an_instance_without_members_stores_nothing(app, env):
    owner = Client(app, "owner-password")
    assert owner("GET", "/auth/check")["user"]["role"] == "owner"
    assert "accounts" not in Client(app)("GET", "/auth/check")
    assert [m["role"] for m in owner("GET", "/api/members")["members"]] == ["owner"]
    assert not members.has_members() and not list(env.rglob("members.db"))


def test_a_member_signs_in_with_their_own_password(app):
    owner = Client(app, "owner-password")
    made = owner("POST", "/api/members", name="Lin", username="lin", password="secret-1")
    assert made["member"]["role"] == "member"
    assert Client(app)("GET", "/auth/check")["accounts"] is True

    lin = Client(app, "secret-1", "LIN")
    assert lin("GET", "/auth/check")["user"]["name"] == "Lin"
    assert Client(app, "owner-password", "lin").login["reason"] == "wrong_password"
    assert Client(app, "secret-1").login["reason"] == "wrong_password"
    assert Client(app, "owner-password", "admin").login["status"] == "success"


def test_a_username_is_taken_once(env):
    _add()
    with pytest.raises(MemberError):
        _add("Other", "Lin")
    with pytest.raises(MemberError):
        _add("Other", "admin")


def test_members_need_an_access_password(app, monkeypatch):
    monkeypatch.setitem(config.conf(), "web_password", "")
    made = Client(app)("POST", "/api/members", name="Lin", username="lin", password="secret-1")
    assert made["reason"] == "password_required" and not members.has_members()


@pytest.mark.parametrize("change", [{"disabled": True}, {"password": "secret-2"}, None])
def test_losing_access_signs_a_member_out(app, change):
    owner, lin_id = Client(app, "owner-password"), _add().id
    lin = Client(app, "secret-1", "lin")
    assert lin.status("GET", "/api/tasks") == "200"
    if change is None:
        assert owner("DELETE", f"/api/members/{lin_id}")["status"] == "success"
    else:
        assert owner("PATCH", f"/api/members/{lin_id}", **change)["status"] == "success"
    assert lin.status("GET", "/api/tasks") == "401"
    assert owner.status("GET", "/api/tasks") == "200"


def test_changing_ones_own_password_takes_the_current_one(app):
    _add()
    lin, phone = Client(app, "secret-1", "lin"), Client(app, "secret-1", "lin")
    assert lin("PATCH", "/api/members/me", password="secret-2")["reason"] == "wrong_password"
    assert lin("PATCH", "/api/members/me", password="secret-2", current_password="secret-1")["status"] == "success"
    assert lin.status("GET", "/api/tasks") == "200"
    assert phone.status("GET", "/api/tasks") == "401"


def test_the_owner_changing_the_password_leaves_members_signed_in(app, env):
    _add()
    (env / "data" / "config.json").write_text(json.dumps({"web_password": "owner-password"}))
    owner, other, lin = Client(app, "owner-password"), Client(app, "owner-password"), Client(app, "secret-1", "lin")
    assert owner("POST", "/config", updates={"web_password": "new-password"})["status"] == "success"
    assert (owner.status("GET", "/api/tasks"), other.status("GET", "/api/tasks"),
            lin.status("GET", "/api/tasks")) == ("200", "401", "200")
    assert owner("POST", "/config", updates={"web_password": ""})["reason"] == "has_members"


# -- what a member may do -----------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("POST", "/config"), ("GET", "/api/channels"), ("GET", "/api/models"),
    ("GET", "/api/logs"), ("POST", "/api/skills"), ("POST", "/api/agents"), ("POST", "/api/members"),
    ("POST", "/api/tasks/settings"), ("DELETE", "/api/members/m_000000000000"),
])
def test_everyone_with_an_account_runs_the_instance(app, method, path):
    _add()
    assert Client(app, "secret-1", "lin").status(method, path) != "403"


def test_an_admin_member_runs_the_instance_but_not_the_owner(app):
    _add(role="admin")
    lin = Client(app, "secret-1", "lin")
    assert lin.status("GET", "/api/channels") == "200"
    assert lin("POST", "/api/members", name="Wu", username="wu", password="secret-1")["status"] == "success"
    assert lin.status("PATCH", "/api/members/owner", name="x") == "403"
    assert lin("DELETE", "/api/members/owner")["status"] == "error"


def test_nobody_changes_their_own_role(app):
    lin_id = _add().id
    Client(app, "secret-1", "lin")("PATCH", "/api/members/me", role="admin")
    assert members.get(lin_id).role == "member"


@pytest.mark.parametrize("who", ["member", "admin"])
def test_the_limits_on_what_everyone_may_do(app, env, monkeypatch, who):
    _, wu = _add(role=who), _add("Wu", "wu")
    monkeypatch.setattr("channel.web.api.config.is_desktop", lambda: True)
    client = Client(app, "secret-1", "lin")
    # Nobody else's password or chat accounts, and never the owner's.
    for method, path, body in (
            ("PATCH", f"/api/members/{wu.id}", {"password": "secret-9"}),
            ("PATCH", "/api/members/owner", {"disabled": True}),
            ("POST", f"/api/members/{wu.id}/link", {}),
            ("POST", f"/api/members/{wu.id}/identities", {"instance_id": "feishu", "id": "ou_1"}),
            ("POST", "/config", {"updates": {"web_password": "taken-over"}}),
    ):
        assert client.status(method, path, **body) == "403", path
    assert client("DELETE", "/api/members/owner")["status"] == "error"
    assert "web_password" not in client("GET", "/config")
    # Files with keys open for nobody, the owner included.
    ws = env / "ws"
    ws.mkdir(exist_ok=True)
    for name in ("config.json", "mcp.json", ".env"):
        (ws / name).write_text("key", encoding="utf-8")
        for person in (client, Client(app, "owner-password")):
            assert person.status("GET", f"/api/workspace/read?path={name}") == "403", name
            assert person.status("GET", f"/api/file?path={ws / name}") != "200", name
    # Others' conversations stay theirs.
    members.claim_session("session_wu", wu.id)
    assert client.status("GET", "/api/history?session_id=session_wu") == "403"


def test_a_member_sees_settings_with_keys_masked(app, monkeypatch):
    _add()
    monkeypatch.setitem(config.conf(), "open_ai_api_key", "sk-0123456789abcdef")
    lin = Client(app, "secret-1", "lin")
    seen = lin("GET", "/config")
    assert seen["status"] == "success" and "sk-0123456789abcdef" not in json.dumps(seen)


def test_conversations_are_their_owners(app):
    lin = _add()
    wu = _add("Wu", "wu")
    members.claim_session("session_a", lin.id)
    boss = _add("Boss", "boss", "admin")
    for other in (members.owner(), boss):
        assert not access.may_use_session(other, "session_a")
        assert access.may_use_session(other, "task_1") == access.may_use_session(wu, "task_1")
    for signed_in in (Client(app, "owner-password"), Client(app, "secret-1", "boss")):
        assert signed_in.status("GET", "/api/history?session_id=session_a") == "403"
        assert signed_in.status("DELETE", "/api/sessions/session_a") == "403"
        assert signed_in.status("GET", "/api/channels") == "200"
    assert access.may_use_session(lin, "session_a") and access.may_use_session(lin, "session_new")
    assert not access.may_use_session(wu, "session_a")
    client = Client(app, "secret-1", "wu")
    assert client.status("GET", "/api/history?session_id=session_a") == "403"
    assert client.status("POST", "/message", session_id="session_a", message="hi") == "403"
    assert client.status("DELETE", "/api/sessions/session_a") == "403"
    members.delete(lin.id)
    assert members.session_owner("session_a") == ""


def test_a_paired_device_belongs_to_whoever_made_the_code(app):
    _add()
    made = Client(app, "secret-1", "lin")("POST", "/api/pairing", base_url="https://agent.example.com")
    phone = Client(app)
    paired = phone("POST", "/auth/pair", code=made["code"], device={"platform": "ios"})
    phone.headers["Authorization"] = f"Bearer {paired['token']}"
    assert phone("GET", "/auth/check")["user"]["name"] == "Lin"
    assert phone.status("GET", "/api/channels") == "200"


# -- tasks ----------------------------------------------------------------------------

def _task(member_id="", **origin):
    task = st._store.create_task("t", "do it", origin={"member_id": member_id, **origin})
    return st._store.get_task(task["id"] if isinstance(task, dict) else task)


def _approval(task):
    made = st._store.create_approval(task["id"], "Send?", "body")
    return made["id"] if isinstance(made, dict) else made


def test_anyone_manages_a_task_but_only_its_approvers_approve(app):
    lin, _ = _add(), _add("Wu", "wu")
    task = _task(lin.id)
    mine, other = Client(app, "secret-1", "lin"), Client(app, "secret-1", "wu")
    card = other("GET", f"/api/tasks/{task['id']}")["task"]
    assert card["creator"]["name"] == "Lin" and card["can_manage"] is True
    assert card["can_approve"] is False and card["can_change_approvers"] is False
    assert mine.status("POST", f"/api/tasks/{task['id']}/delete") == "200"


def test_an_approval_is_settled_by_its_creator_or_an_admin(app):
    lin, _ = _add(), _add("Wu", "wu")
    aid = _approval(_task(lin.id))
    other = Client(app, "secret-1", "wu")
    assert other("GET", "/api/tasks/summary")["pending_approvals"] == 0
    assert other.status("POST", f"/api/approvals/{aid}/decide", decision="approve") == "403"
    mine = Client(app, "secret-1", "lin")
    assert mine("GET", "/api/tasks/summary")["pending_approvals"] == 1
    assert mine("POST", f"/api/approvals/{aid}/decide", decision="approve")["status"] == "success"
    assert st._store.get_approval(aid)["decided_by"] == "Lin"


# -- IM -----------------------------------------------------------------------------------

def _ctx(text, sender="ou_1", group=False, instance="feishu", **extra):
    msg = SimpleNamespace(from_user_id="grp" if group else sender, from_user_nickname="N",
                          actual_user_id=sender if group else None, actual_user_nickname="N",
                          other_user_nickname="Team", is_group=group, union="on_1")
    return Context(ContextType.TEXT, text, kwargs={
        "channel_type": "feishu", "instance_id": instance, "isgroup": group,
        "receiver": "grp" if group else sender, "session_id": sender, "msg": msg, **extra})


CHANNEL = SimpleNamespace(contact_person_id=lambda msg: msg.union)


def test_a_code_links_an_im_account_for_every_bot(env):
    lin = _add()
    command = members.new_link_code(lin.id)["command"]
    in_group = contacts.resolve(_ctx(command, group=True), CHANNEL)
    assert not in_group.member_id
    assert "Lin" in contacts.resolve(_ctx(command), CHANNEL).reply
    assert contacts.resolve(_ctx("hi"), CHANNEL).member_id == lin.id
    assert contacts.resolve(_ctx("hi", sender="ou_other", instance="feishu-2"), CHANNEL).member_id == lin.id
    assert contacts.resolve(_ctx("hi", sender="ou_other", instance="feishu-2")).member_id == ""
    assert "expired" in contacts.resolve(_ctx(command, sender="ou_9"), CHANNEL).reply  # used up


def test_a_linked_role_applies_to_the_turn(env):
    lin, boss = _add(), _add("Boss", "boss", "admin")
    members.link(lin.id, "feishu", "feishu", "ou_1")
    members.link(boss.id, "feishu", "feishu", "ou_2")
    assert contacts.resolve(_ctx("hi")).role == contacts.ADMIN
    assert contacts.resolve(_ctx("hi", sender="ou_2")).role == contacts.ADMIN
    web_turn = Context(ContextType.TEXT, "hi", kwargs={"channel_type": "web", "member_id": lin.id})
    assert contacts.is_admin_turn(web_turn)
    web_turn["member_id"] = members.OWNER_ID
    assert contacts.is_admin_turn(web_turn)


def test_only_approvers_settle(env):
    lin, wu, boss = _add(), _add("Wu", "wu"), _add("Boss", "boss", "admin")
    item = {"task_id": _task(lin.id)["id"]}
    for is_group in (True, False):
        for other in (wu, boss, members.owner()):
            assert "Lin" in approval.refusal(other, item, is_group)
        assert not approval.refusal(lin, item, is_group)
    # Several may be named; whoever is named or set it up may change them.
    named = _task(lin.id, approvers=[wu.id, boss.id])
    item = {"task_id": named["id"]}
    assert not approval.refusal(wu, item, True) and not approval.refusal(boss, item, True)
    assert approval.refusal(lin, item, True)
    origin = named["origin"]
    assert members.may_change_approvers(lin, origin) and members.may_change_approvers(wu, origin)
    assert not members.may_change_approvers(members.owner(), origin)
    # Gone approvers hand it back to whoever set it up, and then to the owner.
    members.delete(wu.id), members.delete(boss.id)
    assert members.approvers_of(origin) == [lin.id]
    members.delete(lin.id)
    assert members.approvers_of(origin) == [members.OWNER_ID]
    # Someone without an account settles their own private chat's.
    own = {"task_id": _task("")["id"]}
    _add("Zed", "zed")
    assert not approval.refusal(None, own, False) and approval.refusal(None, own, True)


def test_the_three_ways_to_settle_ask_the_same(app, env):
    from channel.feishu.feishu_approval_card import handle_action

    lin, wu = _add(), _add("Wu", "wu")
    members.link(wu.id, "feishu", "feishu", "ou_2")
    task = _task(lin.id, channel_type="feishu", receiver="oc_1", is_group=True)
    item = st._store.create_approval(task_id=task["id"], label="merge?", summary="s", origin=task["origin"])
    other, starter = Client(app, "secret-1", "wu"), Client(app, "secret-1", "lin")

    seen = other("GET", "/api/approvals")
    assert seen["status"] == "success"
    detail = other("GET", f"/api/tasks/{task['id']}")["approvals"][0]
    assert detail["can_decide"] is False and detail["approvers"][0]["name"] == "Lin"
    # Console, card and text reply.
    assert other.status("POST", f"/api/approvals/{item['id']}/decide", decision="approve") == "403"
    assert "Lin" in handle_action(("approve", item["id"], ""), {"oc_1"}, "feishu", "ou_2", member=wu)[
        "toast"]["content"]
    assert "Lin" in commands.try_handle(f"通过 {item['id']}", "feishu", "oc_1", member=wu, is_group=True)
    assert st._store.get_approval(item["id"])["status"] == st.PENDING
    # Nobody adds themselves; once named by the starter they may.
    update = f"/api/tasks/{task['id']}/update"
    assert other.status("POST", update, approvers=[wu.id]) == "403"
    assert starter("POST", update, approvers=[lin.id, wu.id])["status"] == "success"
    assert other("POST", f"/api/approvals/{item['id']}/decide", decision="approve")["status"] == "success"


def test_a_group_visitor_stays_a_visitor(env):
    _add()
    assert contacts.resolve(_ctx("hi", sender="ou_9", group=True)).role != contacts.ADMIN


# -- picking the account of someone who has talked to a bot ----------------------------------

def _contact(external_id="ou_1", name="Lin W", instance="feishu", source="feishu", **extra):
    return store.touch_contact(source, instance, external_id=external_id, name=name, **extra)


def test_a_contact_becomes_a_member_with_their_account_linked(app):
    _contact(avatar="https://example.com/a.png", person_id="on_1")
    _contact("web-visitor", "Visitor", instance="web", source="web")
    store.touch_contact("feishu", "feishu", external_id="grp", name="Group", kind="group")
    owner = Client(app, "owner-password")
    listed = owner("GET", "/api/members/contacts")["contacts"]
    assert [(c["name"], c["avatar"], c["member"]) for c in listed] == [("Lin W", "https://example.com/a.png", None)]
    assert owner("GET", "/api/members/contacts?query=nobody")["contacts"] == []

    pick = {"instance_id": "feishu", "id": "ou_1"}
    made = owner("POST", "/api/members", name="Lin", username="lin", password="secret-1", contact=pick)["member"]
    assert [(i["name"], i["avatar"]) for i in made["identities"]] == [("Lin W", "https://example.com/a.png")]
    assert contacts.resolve(_ctx("hi", sender="ou_other", instance="feishu-2"), CHANNEL).member_id == made["id"]
    _contact("ou_other", "Lin W", instance="feishu-2", person_id="on_1")
    listed = owner("GET", "/api/members/contacts")["contacts"]
    assert [(c["member"]["name"], len(c["accounts"])) for c in listed] == [("Lin", 2)]

    wu = _add("Wu", "wu")
    assert owner("POST", f"/api/members/{wu.id}/identities", **pick)["member"]["identities"]
    assert not members.identities(made["id"])  # an account is one person's


def test_an_unknown_contact_creates_no_member(app):
    made = Client(app, "owner-password")("POST", "/api/members", name="Lin", username="lin", password="secret-1",
                                         contact={"instance_id": "feishu", "id": "ou_404"})
    assert made["reason"] == "not_found" and not members.has_members()


def test_only_the_owner_hands_out_an_account_without_a_code(app):
    lin, wu = _add(), _add("Wu", "wu")
    _contact()
    members.link(wu.id, "feishu", "feishu", "ou_1")
    client = Client(app, "secret-1", "lin")
    pick = {"instance_id": "feishu", "id": "ou_1"}
    assert client.status("GET", "/api/members/contacts") == "403"
    assert client.status("POST", f"/api/members/{lin.id}/identities", **pick) == "403"
    assert client.status("POST", "/api/members", name="Alt", username="alt", password="secret-1", contact=pick) == "403"
    assert members.find_by_identity("feishu", "feishu", "ou_1").id == wu.id
    assert len(members.list_members()) == 3  # the owner, Lin and Wu: no new account


def test_a_code_that_is_no_longer_open_says_so(env):
    assert contacts.resolve(_ctx("/bind 123456"), CHANNEL).reply is None  # no members: left to the Agent
    _add()
    assert "expired" in contacts.resolve(_ctx("/bind 123456"), CHANNEL).reply


# -- folders ------------------------------------------------------------------------------

def test_a_folder_holds_members_and_agents(app):
    lin, owner = _add(), Client(app, "owner-password")
    sales = owner("POST", "/api/team/folders", name="Sales")["id"]
    east = owner("POST", "/api/team/folders", name="East", parent_id=sales)["id"]
    owner("POST", "/api/team/place", kind="member", id=lin.id, folder_id=sales)
    owner("POST", "/api/team/place", kind="agent", id="default", folder_id=sales)
    moved = owner("POST", "/api/team/place", kind="agent", id="default", folder_id=east)["org"]
    assert sorted((p["kind"], p["folder_id"]) for p in moved["places"]) == [("agent", east), ("member", sales)]
    assert owner("PATCH", f"/api/team/folders/{sales}", parent_id=east)["reason"] == "folder_loop"
    assert owner("PATCH", f"/api/team/folders/{east}", name="North")["org"]["folders"][1]["name"] == "North"

    left = owner("DELETE", f"/api/team/folders/{east}")["org"]
    assert {p["folder_id"] for p in left["places"]} == {sales}
    assert owner("DELETE", f"/api/team/folders/{sales}")["org"] == {"folders": [], "places": []}
    assert Client(app, "secret-1", "lin")("GET", "/api/members")["org"] == {"folders": [], "places": []}


def test_removing_a_member_takes_them_out_of_their_folder(env):
    lin = _add()
    org.place("member", lin.id, org.create_folder("Sales"))
    members.delete(lin.id)
    assert org.layout()["places"] == []


# -- tasks for someone ---------------------------------------------------------------------

def _origin_for(notify="", approver="", creator=""):
    return {"agent_id": "default", "member_id": creator, "notify_member": notify, "approver": approver}


def _task_for(**people):
    return st._store.create_task(title="t", prompt="p", agent_id="default", origin=_origin_for(**people))


def test_a_result_is_in_the_inbox_of_whom_it_is_for(app):
    lin, wu = _add(), _add("Wu", "wu")
    for task in (_task_for(notify=wu.id, creator=lin.id), _task_for()):
        st._store.update_task(task["id"], status="done", result="r", finished_at=time.time())
    count = {n: Client(app, p, u)("GET", "/api/tasks/summary")["unread_results"]
             for n, p, u in (("owner", "owner-password", ""), ("lin", "secret-1", "lin"), ("wu", "secret-1", "wu"))}
    assert count == {"owner": 1, "lin": 0, "wu": 1}
    members.delete(wu.id)  # nobody is left to read it, so it is the owner's
    assert Client(app, "owner-password")("GET", "/api/tasks/summary")["unread_results"] == 2


def test_a_named_approver_settles_it(app):
    lin, wu = _add(), _add("Wu", "wu")
    aid = _approval(_task_for(creator=lin.id, approver=wu.id))
    path = f"/api/approvals/{aid}/decide"
    assert Client(app, "secret-1", "lin").status("POST", path, decision="approve") == "403"
    assert Client(app, "secret-1", "wu")("POST", path, decision="approve")["status"] == "success"


def test_a_task_for_a_member_reaches_the_chat_they_last_used(env, monkeypatch):
    lin = _add()
    monkeypatch.setattr(targets, "_bots", lambda: [{"instance_id": "feishu", "name": "Bot"}])
    assert targets.apply_target({}, targets.member_target(lin.id)) == {"notify_member": lin.id}
    _contact(receiver="chat_1")
    members.link(lin.id, "feishu", "feishu", "ou_1")
    origin = targets.apply_target({}, targets.find_target("Lin"))
    assert (origin["notify_member"], origin["receiver"], origin["instance_id"]) == (lin.id, "chat_1", "feishu")
    assert targets.describe(origin)["label"] == "Lin"


# -- memory -----------------------------------------------------------------------------------

def test_whose_profile_a_turn_reads(env):
    lin, boss = _add(), _add("Boss", "boss", "admin")

    def scope(**kwargs):
        return members.profile_of(Context(ContextType.TEXT, "hi", kwargs=kwargs))

    assert scope() == "" and scope(member_id=members.OWNER_ID) == ""
    assert scope(member_id=lin.id) == lin.id and scope(member_id=boss.id) == boss.id
    assert scope(member_id=lin.id, isgroup=True) == ""
    assert scope(on_behalf_of=lin.id) == lin.id and scope(on_behalf_of=lin.id, from_group=True) == ""
    assert not contacts.is_admin_turn(Context(ContextType.TEXT, "hi", kwargs={
        "channel_type": "agent", "on_behalf_of": boss.id}))


def test_only_the_profile_is_ones_own(tmp_path):
    from agent.prompt import load_context_files

    for name in ("AGENT.md", "USER.md", "RULE.md", "MEMORY.md", "BOOTSTRAP.md"):
        (tmp_path / name).write_text(f"shared {name}", encoding="utf-8")
    user_profile.ensure(str(tmp_path), "m_1", "Lin")
    files = {f.path: f.content for f in load_context_files(str(tmp_path), user_id="m_1")}
    assert set(files) == {"AGENT.md", "RULE.md", "MEMORY.md", "memory/users/m_1/USER.md"}
    assert "Lin" in files["memory/users/m_1/USER.md"] and files["MEMORY.md"] == "shared MEMORY.md"

    prompt = f"{tmp_path}/USER.md, `USER.md`, {tmp_path}/MEMORY.md, memory/YYYY-MM-DD.md"
    mine = user_profile.point_to(prompt, str(tmp_path), "m_1")
    assert mine == (f"{tmp_path}/memory/users/m_1/USER.md, `memory/users/m_1/USER.md`, "
                    f"{tmp_path}/MEMORY.md, memory/YYYY-MM-DD.md")
    assert user_profile.point_to(mine, str(tmp_path), "m_1") == mine

    path = tmp_path / user_profile.path_of("m_1")
    path.write_text("edited", encoding="utf-8")
    user_profile.ensure(str(tmp_path), "m_1", "Lin")
    assert path.read_text(encoding="utf-8") == "edited"


def test_shared_notes_say_whose_conversation_they_come_from(tmp_path):
    from agent.evolution.executor import _build_transcript
    from agent.external.session import ExternalSession
    from agent.memory.summarizer import MemoryFlushManager

    said = [{"role": "user", "content": "Reports go out on Mondays"}, {"role": "assistant", "content": "Noted."}]
    notes = MemoryFlushManager(tmp_path)
    assert "用户: Reports" in notes._format_conversation_for_summary(said)
    notes.speaker = "Lin"
    assert "Lin: Reports" in notes._format_conversation_for_summary(said)
    assert "Lin: Reports" in notes._summarize_messages(said)
    assert "User: Reports" in _build_transcript(said) and "Lin: Reports" in _build_transcript(said, user="Lin")

    import threading

    session = ExternalSession.__new__(ExternalSession)
    session._exchanges, session._exchanges_lock, session.speaker = said, threading.Lock(), ""
    assert session.exchanges() == said
    session.speaker = "Lin"
    assert session.exchanges()[0]["content"].startswith("Lin: ") and said[0]["content"].startswith("Reports")


def test_a_turn_introduces_whoever_sent_it(env, tmp_path):
    from bridge.agent_bridge import AgentBridge

    lin = _add()
    notes = SimpleNamespace(speaker="")
    agent = SimpleNamespace(workspace_dir=str(tmp_path), memory_manager=SimpleNamespace(flush_manager=notes))
    AgentBridge._introduce(agent, Context(ContextType.TEXT, "hi", kwargs={"member_id": lin.id}))
    assert (agent._profile_of, notes.speaker) == (lin.id, "Lin")
    assert "Lin" in (tmp_path / user_profile.path_of(lin.id)).read_text(encoding="utf-8")
    AgentBridge._introduce(agent, Context(ContextType.TEXT, "hi", kwargs={"member_id": lin.id, "isgroup": True}))
    assert (agent._profile_of, notes.speaker) == ("", "")


def test_a_member_opens_the_teams_files_but_not_the_machines(app, env, monkeypatch):
    from urllib.parse import quote

    _add()
    ws, home = env / "ws", env / "home"
    monkeypatch.setitem(config.conf(), "web_file_serve_root", str(home))
    ws.mkdir(exist_ok=True)
    home.mkdir()
    for path in (ws / "MEMORY.md", ws / "report.md", ws / "mcp.json", home / "private.txt"):
        path.write_text("text", encoding="utf-8")
    owner, lin = Client(app, "owner-password"), Client(app, "secret-1", "lin")

    # Memory is the team's: anyone may read it and set it right.
    assert lin.status("GET", "/api/memory") == "200"
    assert lin("GET", "/api/workspace/read?path=MEMORY.md")["content"] == "text"
    saved = lin.raw("POST", "/api/workspace/write", **{"path": "MEMORY.md", "content": "new"})
    assert json.loads(saved.data)["status"] == "success" and (ws / "MEMORY.md").read_text() == "new"

    # Keys are not, by name, in a listing or beside a file a preview link opens.
    assert lin.status("GET", "/api/workspace/read?path=mcp.json") == "403"
    names = {e["name"] for e in lin("GET", "/api/workspace/tree")["entries"]}
    assert "report.md" in names and "mcp.json" not in names
    link = lin("GET", "/api/workspace/resolve?path=report.md")["file"]["preview_url"]
    assert app.request(link).status[:3] == "200"
    assert app.request(link.replace("report.md", "mcp.json")).status[:3] == "404"
    assert owner("GET", "/api/workspace/resolve?path=mcp.json")["status"] == "error"

    # The rest of the machine is, as to any admin.
    assert lin("GET", f"/api/workspace/resolve?path={quote(str(home / 'private.txt'))}")["status"] == "success"


def test_running_replies_are_listed_to_whose_conversation_it_is(app, monkeypatch):
    from channel.web.api import sessions

    running = [{"session_id": s, "agent_id": "", "request_id": s} for s in ("session_lin", "session_owner")]
    monkeypatch.setattr(sessions, "WebChannel", lambda: SimpleNamespace(running_sessions=lambda: running))

    def listed(*signed_in):
        return [s["session_id"] for s in Client(app, *signed_in)("GET", "/api/running_sessions")["sessions"]]

    assert listed("owner-password") == ["session_lin", "session_owner"]
    members.claim_session("session_lin", _add().id)
    _add("Boss", "boss", "admin")
    assert listed("secret-1", "lin") == ["session_lin"]
    assert listed("owner-password") == ["session_owner"]
    assert listed("secret-1", "boss") == []


def test_the_owners_conversations_are_closed_to_admins(app, monkeypatch):
    boss = _add("Boss", "boss", "admin")
    monkeypatch.setattr(access, "_session_exists", lambda sid: sid == "session_old")
    assert access.may_use_session(members.owner(), "session_old")
    assert not access.may_use_session(boss, "session_old") and access.may_use_session(boss, "session_new")


def test_a_schedule_is_named_after_and_runs_for_whoever_set_it_up(app, env, monkeypatch):
    from agent.tools.scheduler import integration
    from channel.web.api import scheduler

    lin = _add()
    rows = [{"id": "a", "action": {"type": "agent_task", "member_id": lin.id}}, {"id": "b", "action": {}}]
    monkeypatch.setattr(scheduler, "_global_task_store", lambda: SimpleNamespace(list_tasks=lambda agent_id=None: rows))
    seen = Client(app, "owner-password")("GET", "/api/scheduler?agent_id=")["tasks"]
    assert [r["creator_name"] for r in seen] == ["Lin", members.owner().name]

    used = {}

    class Bridge:
        def agent_reply(self, prompt, context=None, **kwargs):
            used["profile"] = members.profile_of(context)

    for action, whose in (({"member_id": lin.id}, lin.id), ({}, ""), ({"member_id": lin.id, "is_group": True}, "")):
        task = {"id": "t", "action": {"type": "agent_task", "task_description": "x", "receiver": "r",
                                      "channel_type": "web", **action}}
        integration._execute_agent_task(task, Bridge(), "default")
        assert used.pop("profile") == whose


def test_a_follow_up_keeps_who_sent_it(app, env, monkeypatch):
    from agent.task.runner import create_task
    from agent.task.store import get_task_store

    monkeypatch.setattr("agent.task.runner.wake_runner", lambda: None)
    owner = Client(app, "owner-password")
    task = create_task(title="Report", prompt="Write it", agent_id="", origin={"member_id": members.OWNER_ID})
    get_task_store().update_task(task["id"], status="done")
    assert owner("POST", f"/api/tasks/{task['id']}/reply", message="Alone")["status"] == "success"
    assert "replies" not in owner("GET", f"/api/tasks/{task['id']}")["task"]

    lin = _add(role=members.ADMIN)
    assert Client(app, "secret-1", "lin")("POST", f"/api/tasks/{task['id']}/reply", message="Shorter")["status"] == "success"
    assert owner("POST", f"/api/tasks/{task['id']}/reply", message="Go on")["status"] == "success"
    view = owner("GET", f"/api/tasks/{task['id']}")["task"]
    assert view["me"]["id"] == members.OWNER_ID
    assert [(r["text"], r["by"]["id"]) for r in view["replies"]] == [("Shorter", lin.id), ("Go on", members.OWNER_ID)]
    # The Agent is told when it is not whoever set the task up.
    stored = get_task_store().get_task(task["id"])
    assert stored["pending_input"] == "Alone\n\nLin: Shorter\n\nGo on"
    assert view["pending_display"] == "Alone\n\nShorter\n\nGo on"
    get_task_store().delete_task(task["id"])
    assert get_task_store().list_replies(task["id"]) == []


def test_files_a_turn_changed(tmp_path):
    from agent.protocol.artifact import written_files

    def call(n, name, args, result, error=False):
        return [{"role": "assistant", "content": [{"type": "tool_use", "id": n, "name": name, "input": args}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": n, "content": result, "is_error": error}]}]

    messages = (call("1", "edit", {"path": "MEMORY.md"}, "done") + call("2", "write", {"path": "no.md"}, "failed", True)
                + call("3", "bash", {}, json.dumps({"files_written": ["/abs/knowledge/a.md"]}))
                + call("4", "read", {"path": "RULE.md"}, "text"))
    assert written_files(messages, str(tmp_path)) == [str(tmp_path / "MEMORY.md"), "/abs/knowledge/a.md"]


# -- variables of their own ------------------------------------------------------------------

def _agent(context=None, **attrs):
    return SimpleNamespace(_current_context=context, **attrs)


def _shell(agent, command="echo [$GITHUB_TOKEN]"):
    from agent.tools.bash.bash import Bash

    tool = Bash()
    tool.context = agent
    return str(tool.execute({"command": command}).result)


def test_a_command_gets_the_variables_of_whoever_it_runs_for(env, monkeypatch):
    lin, wu = _add(), _add("Wu", "wu")
    members.set_env(lin.id, "GITHUB_TOKEN", "lin-token")
    members.set_env(members.OWNER_ID, "GITHUB_TOKEN", "own-token")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("HOME", str(env))
    members.link(lin.id, "feishu", "feishu", "ou_1")

    def said_by(sender):
        context = _ctx("hi", sender=sender, group=True)
        context["access"] = contacts.resolve(context)
        return _agent(context)

    assert "[lin-token]" in _shell(_agent({"member_id": lin.id}))
    assert "[own-token]" in _shell(_agent({"member_id": members.OWNER_ID}))
    assert "[lin-token]" in _shell(_agent({"on_behalf_of": lin.id}))  # a schedule or a teammate
    assert "[lin-token]" in _shell(said_by("ou_1"))
    # Nobody else's is borrowed.
    for agent in (_agent({"member_id": wu.id}), said_by("ou_stranger"), _agent(), None):
        assert "[]" in _shell(agent)

    monkeypatch.setenv("GITHUB_TOKEN", "shared-token")
    assert "[shared-token]" in _shell(_agent({"member_id": wu.id}))
    assert "[lin-token]" in _shell(_agent({"member_id": lin.id}))
    members.delete(lin.id)
    assert "lin-token" not in str(members.all_env())


def test_a_sub_agent_works_for_the_same_person(env):
    from agent.subagent.runner import SubagentTask, _build_child

    lin = _add()
    members.set_env(lin.id, "GITHUB_TOKEN", "lin-token")
    parent = _agent({"member_id": lin.id}, tools=[], model=None, max_steps=10, max_context_tokens=None,
                    workspace_dir=None, skill_manager=None, enable_skills=False, runtime_info=None,
                    project_dir=None, permission_mode=None)
    template = SimpleNamespace(name="general", prompt="", tools=[], select_tools=lambda tools: [],
                               inherits_skills=lambda: False, allows_all_tools=lambda: True)
    child = _build_child(parent, template, SubagentTask(goal="x"))
    assert members.env_for(child) == {"GITHUB_TOKEN": "lin-token"}


def test_env_config_keeps_a_members_variables_apart(env, monkeypatch):
    from agent.tools.env_config.env_config import EnvConfig

    monkeypatch.setenv("HOME", str(env))
    monkeypatch.setenv("SHARED_KEY", "")
    lin = _add()

    def call(context, **args):
        tool = EnvConfig()
        tool.env_dir, tool.env_path = str(env), str(env / ".env")
        tool.context = _agent(context)
        return tool.execute(args)

    mine, owner = {"member_id": lin.id, "channel_type": "web"}, {"member_id": members.OWNER_ID, "channel_type": "web"}
    assert call(owner, action="set", key="SHARED_KEY", value="shared-1").result["scope"].startswith("shared")
    assert call(mine, action="set", key="GITHUB_TOKEN", value="lin-token").result["scope"].startswith("personal")
    assert members.env_of(lin.id) == {"GITHUB_TOKEN": "lin-token"}
    assert "GITHUB_TOKEN" not in (env / ".env").read_text()
    assert set(call(mine, action="list").result["variables"]) == {"SHARED_KEY", "GITHUB_TOKEN"}
    assert set(call(owner, action="list").result["variables"]) == {"SHARED_KEY"}
    call(mine, action="delete", key="SHARED_KEY")
    assert "SHARED_KEY=shared-1" in (env / ".env").read_text()

    stranger = _ctx("hi", sender="ou_9")
    stranger["access"] = contacts.Access(role=contacts.MEMBER, channel_type="feishu")
    assert call(stranger, action="set", key="SHARED_KEY", value="x").status == "error"


def test_variables_go_in_through_the_console_and_never_come_back(app):
    from agent.skills.config import has_env_var
    from agent.tools.utils.credentials import redact_secrets

    lin, _, _ = _add(), _add("Wu", "wu"), _add("Boss", "boss", "admin")
    me, admin, owner = Client(app, "secret-1", "lin"), Client(app, "secret-1", "boss"), Client(app, "owner-password")
    token = "ghp_0123456789"
    saved = me("POST", "/api/members/me/env", name="TEAM_TEST_TOKEN", value=token)["member"]
    assert [v["name"] for v in saved["env"]] == ["TEAM_TEST_TOKEN"] and token not in json.dumps(saved)
    assert has_env_var("TEAM_TEST_TOKEN") and token not in redact_secrets(f"token={token}")

    assert admin("POST", f"/api/members/{lin.id}/env", name="GIT_AUTHOR_NAME", value="Lin")["status"] == "success"
    assert admin.status("POST", "/api/members/owner/env", name="A", value="b") == "403"
    owner("POST", "/api/members/me/env", name="MAIL_KEY", value="mail-secret")
    seen = {m["id"]: m.get("env") for m in admin("GET", "/api/members")["members"]}
    assert seen["owner"] is None and len(seen[lin.id]) == 2

    for name in ("PATH", "LD_PRELOAD", "GIT_SSH_COMMAND", "1A", "A-B", ""):
        assert me("POST", "/api/members/me/env", name=name, value="x")["status"] == "error"
    assert me("DELETE", "/api/members/me/env/TEAM_TEST_TOKEN")["member"]["env"][0]["name"] == "GIT_AUTHOR_NAME"


def test_a_new_task_takes_attachments_like_a_follow_up(app, monkeypatch):
    monkeypatch.setattr("agent.task.runner.wake_runner", lambda: None)
    made = Client(app, "owner-password")(
        "POST", "/api/tasks", prompt="Summarise this",
        attachments=[{"file_path": "/x/a.pdf", "file_type": "file"}, {"file_path": "/x/b.png", "file_type": "image"}])
    task = st.get_task_store().get_task(made["task"]["id"])
    assert task["title"] == "Summarise this"
    assert task["prompt"].startswith("Summarise this\n") and "/x/a.pdf]" in task["prompt"] and "/x/b.png]" in task["prompt"]


def test_a_placeholder_name_gives_way_to_a_real_one_or_the_members(app):
    lin = _add()
    _contact("ou_1", "用户", instance="feishu", person_id="on_1")
    _contact("ou_2", "", instance="feishu-2", person_id="on_1")
    members.link(lin.id, "feishu", "feishu", "ou_1", "on_1")
    owner = Client(app, "owner-password")

    def shown():
        listed, = owner("GET", "/api/members/contacts")["contacts"]
        member = next(m for m in owner("GET", "/api/members")["members"] if m["id"] == lin.id)
        identity, = member["identities"]
        return listed["name"], identity["name"], identity["avatar"]

    assert shown() == ("Lin", "Lin", "")  # never "用户" or the raw id
    assert store.fill_contact_names("feishu", "feishu", {"ou_1": "用户"}) == 0
    # What another bot learns shows on the account that was linked.
    _contact("ou_2", "Lin W", instance="feishu-2", avatar="https://example.com/a.png", person_id="on_1")
    assert shown() == ("Lin W", "Lin W", "https://example.com/a.png")
    assert store.fill_contact_names("feishu", "feishu", {"ou_1": "Lin Wang"}) == 1


def test_the_log_shows_no_credentials_to_members(env):
    from channel.channel_instances import ChannelInstance
    from channel.web.api.logs import _masked

    instance = ChannelInstance("feishu-1", "feishu", credentials={"feishu_app_secret": "s3cretvalue"})
    assert "s3cretvalue" not in f"{[instance]}"
    old = "credentials={'feishu_app_id': 'cli_1', 'feishu_app_secret': 's3cretvalue'}"
    assert _masked(old) == old  # nobody to keep it from
    _add()
    assert _masked(old) == "credentials={'feishu_app_id': 'cli_1', 'feishu_app_secret': '********'}"


def test_a_member_picture_is_theirs_or_the_owners_to_set(app):
    owner = Client(app, "owner-password")
    lin, bo = _add(), _add("Bo", "bo")
    as_lin, as_bo = Client(app, "secret-1", "lin"), Client(app, "secret-1", "bo")
    picture = "data:image/png;base64,iVBORw0KGgo="

    saved = as_lin("PATCH", f"/api/members/{lin.id}", avatar=picture)["member"]
    assert (saved["avatar"], saved["own_avatar"]) == (picture, True)
    assert as_lin("GET", "/auth/check")["user"]["avatar"] == picture
    assert as_bo.status("PATCH", f"/api/members/{lin.id}", avatar="") == "403"
    assert as_lin("PATCH", f"/api/members/{lin.id}", avatar="https://x.test/a.png")["reason"] == "avatar_invalid"
    assert owner("PATCH", f"/api/members/{lin.id}", avatar="")["member"]["own_avatar"] is False
    assert owner("PATCH", "/api/members/owner", avatar=picture)["member"]["avatar"] == picture

    members.update(bo.id, avatar=picture)
    members.delete(bo.id)
    assert members.avatar_of(bo.id) == ""
