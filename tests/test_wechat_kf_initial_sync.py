"""An interrupted first sync must never turn a history cursor into a live one."""
from unittest.mock import Mock

import pytest

from channel.wechat_kf.wechat_kf_cursor_store import CursorStore
from tests.test_wechat_kf_cursor_delivery import make_channel


def page(cursor, *messages, more=False):
    return {
        "next_cursor": cursor,
        "has_more": more,
        "msg_list": [
            {"msgtype": "text", "external_userid": "user", "send_time": when,
             "text": {"content": text}}
            for text, when in messages
        ],
    }


def channel_for(monkeypatch, tmp_path, sync):
    channel = make_channel(monkeypatch, [])
    channel.cursor_store = CursorStore(str(tmp_path / "cursor.json"))
    channel._call_sync_msg = sync
    channel._compose_context = lambda kind, text, **kwargs: text
    return channel


@pytest.mark.parametrize("interrupted", [False, True])
def test_first_sync_drains_history_before_the_next_callback(monkeypatch, tmp_path, interrupted):
    pages = [page("a", ("old1", 10), more=True)]
    if interrupted:
        pages.append(None)
    pages.extend([page("b", ("old2", 10)), page("c", ("new", 10))])
    channel = channel_for(monkeypatch, tmp_path, Mock(side_effect=pages))

    channel.consume_callback("first", "desk")
    channel.produce.assert_not_called()
    assert channel.cursor_store.get("desk") == "b"

    channel.consume_callback("next", "desk")
    channel.produce.assert_called_once_with("new")
    assert channel.cursor_store.get("desk") == "c"


@pytest.mark.parametrize("failed_page", [0, 1, 2])
@pytest.mark.parametrize("restart", [False, True])
def test_resume_filters_history_even_on_a_mixed_page(monkeypatch, tmp_path, failed_page, restart):
    monkeypatch.setattr("time.time", lambda: 100)
    cursors = ["", "a", "b"]
    history = {cursor: page(after, ("old", 80), more=True)
               for cursor, after in zip(cursors, ["a", "b", "c"])}

    def sync(token, kfid, cursor):
        if cursor == cursors[failed_page]:
            if token == "first":
                return None
            return page("d", ("old", 99), ("boundary", 100), ("new", 101), more=True)
        if cursor == "d":
            return page("e", ("newer", 102))
        return history[cursor]

    channel = channel_for(monkeypatch, tmp_path, sync)
    channel.consume_callback("first", "desk")
    channel.produce.assert_not_called()
    monkeypatch.setattr("time.time", lambda: 200)
    if restart:
        channel = channel_for(monkeypatch, tmp_path, sync)
    channel.consume_callback("next", "desk")
    assert [call.args[0] for call in channel.produce.call_args_list] == ["new", "newer"]
    assert channel.cursor_store.get("desk") == "e"


def test_failed_dispatch_keeps_history_filter_for_retry(monkeypatch, tmp_path):
    monkeypatch.setattr("time.time", lambda: 100)

    def sync(token, kfid, cursor):
        if not cursor:
            return page("a", ("old1", 60), more=True)
        if token == "first":
            return None
        return page("b", ("old2", 70), ("new", 101))

    channel = channel_for(monkeypatch, tmp_path, sync)
    channel.consume_callback("first", "desk")
    channel.produce.side_effect = RuntimeError("dispatch failed")
    with pytest.raises(RuntimeError, match="dispatch failed"):
        channel.consume_callback("next", "desk")

    channel = channel_for(monkeypatch, tmp_path, sync)
    channel.consume_callback("retry", "desk")
    channel.produce.assert_called_once_with("new")
    assert channel.cursor_store.get("desk") == "b"
