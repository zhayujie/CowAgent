# encoding:utf-8
"""Feishu approval cards: what a click means and who may click."""

import json
from unittest.mock import patch

import pytest

from agent.task import store as st
from channel.feishu import feishu_approval_card as card


@pytest.fixture
def store(tmp_path):
    instance = st.TaskStore(str(tmp_path / "tasks.db"))
    with patch.object(st, "_store", instance):
        yield instance


def _approval(store, receiver="oc_1", instance_id="feishu"):
    task = store.create_task("ship", "p", checkpoints=["Ask before pushing"])
    return store.create_approval(
        task["id"], "Push to main?", "3 commits ahead", session_id=task["session_id"],
        origin={"channel_type": "feishu", "receiver": receiver, "is_group": True, "instance_id": instance_id},
    )


def test_pending_card_buttons_carry_the_action():
    built = card.build_pending_card({"id": 7, "label": "Push to main?", "summary": "3 commits ahead"},
                                    {"id": 3, "title": "ship"}, "oc_1")
    body = json.dumps(built, ensure_ascii=False)
    assert "cow_approval_approve_7" in body and "cow_approval_reject_7" in body
    assert "3 commits ahead" in body and "always" not in body


def test_parse_reads_value_then_name():
    by_value = {"value": {"cowagent": "approval", "action": "reject", "approval_id": 7},
                "form_value": {"note": " later "}}
    assert card.parse_action(by_value) == ("reject", 7, "later", None)
    assert card.parse_action({"name": "cow_approval_approve_9"}) == ("approve", 9, "", None)
    assert card.parse_action({"name": "cow_approval_approve_9_2"}) == ("approve", 9, "", 2)
    assert card.parse_action({"name": "cow_approval_always_9"}) is None
    assert card.parse_action({"value": {"cowagent": "scheduler", "action": "delete"}}) is None
    assert card.parse_action({"name": "something_else"}) is None


def test_click_from_another_chat_is_refused(store):
    appr = _approval(store)
    with patch("agent.task.approval.decide") as decide:
        response = card.handle_action(("approve", appr["id"], ""), {"oc_other", "ou_x"}, "feishu")
    decide.assert_not_called()
    assert response["toast"]["type"] == "error"


def test_click_from_another_bot_is_refused(store):
    appr = _approval(store, instance_id="feishu-a")
    with patch("agent.task.approval.decide") as decide:
        card.handle_action(("approve", appr["id"], ""), {"oc_1"}, "feishu-b")
    decide.assert_not_called()


def test_click_settles_and_replaces_the_card(store):
    appr = _approval(store)
    with patch("agent.task.approval._carry_out"):
        response = card.handle_action(("reject", appr["id"], "run tests first"), {"oc_1"}, "feishu")
    assert response["toast"]["type"] == "success"
    assert response["card"]["data"]["header"]["template"] == "red"
    settled = store.get_approval(appr["id"])
    assert settled["status"] == st.REJECTED and settled["decision_note"] == "run tests first"
    assert settled["decided_via"] == "feishu"

    again = card.handle_action(("approve", appr["id"], ""), {"oc_1"}, "feishu")
    assert again["toast"]["type"] == "info" and "card" in again


def test_options_become_buttons_and_the_click_picks_one(store):
    appr = store.create_approval(0, "PR #7?", session_id="s", options=["Merge", "Comment"],
                                 note_hint="Wording?",
                                 origin={"channel_type": "feishu", "receiver": "oc_1"})
    built = json.dumps(card.build_pending_card(appr, None, "oc_1"), ensure_ascii=False)
    assert "Merge" in built and "Comment" in built and "Wording?" in built
    assert f"cow_approval_approve_{appr['id']}_1" in built
    with patch("agent.task.approval._resume"):
        response = card.handle_action(("approve", appr["id"], "", 1), {"oc_1"}, "feishu")
    assert response["toast"]["type"] == "success"
    assert store.get_approval(appr["id"])["choice"] == "Comment"
