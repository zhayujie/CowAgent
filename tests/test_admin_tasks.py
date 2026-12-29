# encoding:utf-8
"""Whether a turn, or a task, comes from the owner: what lets it operate this computer."""

from types import SimpleNamespace

from agent.guest import contacts
from agent.guest.contacts import ADMIN, MEMBER, Access, created_by_admin, is_admin_turn
from agent.task.origin import origin_from_scheduled_action


def test_the_owners_channels_and_im_admins_are_the_owner():
    assert is_admin_turn({"channel_type": "web"})
    assert is_admin_turn({"channel_type": "terminal"})
    assert is_admin_turn({"channel_type": "openai_api"})
    assert is_admin_turn({"channel_type": "feishu", "access": Access(role=ADMIN, is_group=True)})
    assert not is_admin_turn({"channel_type": "feishu", "access": Access(role=MEMBER)})
    assert not is_admin_turn({"channel_type": "feishu"})
    assert not is_admin_turn(None)


def test_a_task_is_the_owners_when_one_set_it_up():
    assert is_admin_turn({"channel_type": "task", "is_task": True, "by_admin": True})
    assert not is_admin_turn({"channel_type": "web", "is_scheduled_task": True})
    assert created_by_admin({"by_admin": True, "channel_type": "feishu", "is_group": True})
    assert not created_by_admin({"by_admin": False, "channel_type": "web"})


def test_a_task_stored_before_it_was_recorded_is_judged_by_where_it_came_from(monkeypatch):
    admins = {("feishu-1", "ou_admin")}
    monkeypatch.setattr(contacts.store, "contact_by_receiver", lambda instance_id, receiver: (
        {"role": ADMIN} if (instance_id, receiver) in admins else {"role": MEMBER}))
    assert created_by_admin({"channel_type": "web", "receiver": "s1"})
    assert created_by_admin({"agent_id": "a1"})
    assert created_by_admin({"channel_type": "feishu", "instance_id": "feishu-1", "receiver": "ou_admin"})
    assert not created_by_admin({"channel_type": "feishu", "instance_id": "feishu-1", "receiver": "ou_other"})
    assert not created_by_admin({"channel_type": "feishu", "instance_id": "feishu-1", "receiver": "oc_group",
                                 "is_group": True})


def test_a_schedules_runs_carry_who_set_it_up():
    action = {"channel_type": "feishu", "receiver": "oc_group", "is_group": True, "by_admin": True}
    assert origin_from_scheduled_action(action)["by_admin"] is True
    assert "by_admin" not in origin_from_scheduled_action({"channel_type": "web", "receiver": "s1"})


def test_a_task_run_tells_the_tools_who_set_it_up(monkeypatch):
    from agent.task import runner

    seen = {}
    bridge = SimpleNamespace(agent_reply=lambda prompt, context, on_event: seen.update(context=context))
    monkeypatch.setattr(runner, "_get_bridge", lambda: bridge)
    monkeypatch.setattr("agent.task.origin.serving_web_channel", lambda: None)
    monkeypatch.setattr("agent.task.model.pin", lambda *args: None)
    task = {"id": 7, "session_id": "task_7", "origin": {"channel_type": "feishu", "by_admin": True}}
    runner._run_agent(task, "a1", "do it", "tok")
    assert seen["context"]["by_admin"] is True and is_admin_turn(seen["context"])
    task["origin"]["by_admin"] = False
    runner._run_agent(task, "a1", "do it", "tok")
    assert not is_admin_turn(seen["context"])
