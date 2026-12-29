"""A finished WeCom turn must free its stream state and close the stream,
whatever the reply type, including when the media send raises."""
import threading

import pytest

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.wecom_bot.wecom_bot_channel import WecomBotChannel
from channel.wecom_bot.wecom_bot_message import WecomBotMessage

REQ_ID = "req-1"
STREAM_ID = "stream-1"
STREAMED = "Here is the picture."

MEDIA_REPLY_TYPES = [
    ReplyType.IMAGE,
    ReplyType.IMAGE_URL,
    ReplyType.FILE,
    ReplyType.VIDEO,
    ReplyType.VIDEO_URL,
    ReplyType.VOICE,
]


def _channel():
    """A channel with a websocket send stub -- no socket, no thread, no config."""
    cls = WecomBotChannel.__wrapped__  # the class behind the @singleton wrapper
    channel = cls.__new__(cls)
    channel.mode = "websocket"
    channel._stream_states = {}
    return channel


def _context():
    """The reply context: a websocket message that carries a req_id."""
    msg = WecomBotMessage({
        "msgid": "msg-1",
        "create_time": 1758000000,
        "msgtype": "text",
        "chattype": "single",
        "aibotid": "bot-1",
        "chatid": "chat-1",
        "from": {"userid": "user-1"},
        "text": {"content": "draw me a cat"},
    })
    msg.req_id = REQ_ID
    return Context(ContextType.TEXT, msg.content, {
        "msg": msg, "isgroup": False, "receiver": "chat-1",
    })


def _streamed(channel, content=STREAMED):
    """Seed the state _make_stream_callback leaves behind after streaming."""
    channel._stream_states[REQ_ID] = {
        "stream_id": STREAM_ID,
        "committed": content,
        "current": "",
        "last_push_time": 0,
        "last_push_len": 0,
    }


def _collect(channel):
    """Record what send() puts on the wire instead of writing to a socket."""
    sent = []
    channel._ws_send = sent.append
    return sent


def _stub_media_senders(channel):
    """Neutralise the media paths -- they hit the filesystem and the network."""
    for name in ("_send_image", "_send_file", "_send_voice"):
        setattr(channel, name, lambda *args, **kwargs: None)


def _finishes(sent):
    return [d for d in sent
            if d["body"].get("msgtype") == "stream" and d["body"]["stream"]["finish"]]


@pytest.mark.parametrize("rtype", MEDIA_REPLY_TYPES)
def test_a_media_reply_frees_the_state_and_closes_the_stream(rtype):
    channel = _channel()
    _streamed(channel)
    sent = _collect(channel)
    _stub_media_senders(channel)

    channel.send(Reply(rtype, "media"), _context())

    assert REQ_ID not in channel._stream_states, (
        f"a {rtype} reply must not leave its stream state behind -- _stream_states "
        "grows by one accumulated answer per media reply for the life of the process"
    )
    finishes = _finishes(sent)
    assert len(finishes) == 1, f"the stream must be closed exactly once, got {sent}"
    assert finishes[0]["cmd"] == "aibot_respond_msg"
    assert finishes[0]["headers"]["req_id"] == REQ_ID
    assert finishes[0]["body"]["stream"] == {
        "id": STREAM_ID, "finish": True, "content": STREAMED,
    }, "the close packet has to reuse the open stream and keep what was streamed"


def test_the_state_is_freed_even_when_the_media_send_raises():
    channel = _channel()
    _streamed(channel)
    sent = _collect(channel)

    def boom(*args, **kwargs):
        raise RuntimeError("upload failed")

    channel._send_image = boom

    with pytest.raises(RuntimeError):
        channel.send(Reply(ReplyType.IMAGE, "media"), _context())

    assert REQ_ID not in channel._stream_states, (
        "a failed media send must not leak the stream state either"
    )
    assert len(_finishes(sent)) == 1


def test_a_text_reply_still_closes_the_stream_with_the_streamed_content():
    channel = _channel()
    _streamed(channel)
    sent = _collect(channel)

    channel.send(Reply(ReplyType.TEXT, "final text"), _context())

    assert REQ_ID not in channel._stream_states
    finishes = _finishes(sent)
    assert len(finishes) == 1
    assert finishes[0]["body"]["stream"] == {
        "id": STREAM_ID, "finish": True, "content": STREAMED,
    }, "the text path prefers what the agent already streamed over the reply text"


def test_a_text_reply_without_a_stream_falls_back_to_the_reply_content():
    channel = _channel()
    sent = _collect(channel)

    channel.send(Reply(ReplyType.TEXT, "final text"), _context())

    finishes = _finishes(sent)
    assert len(finishes) == 1
    assert finishes[0]["body"]["stream"]["finish"] is True
    assert finishes[0]["body"]["stream"]["content"] == "final text"
    assert len(finishes[0]["body"]["stream"]["id"]) == 16, "a fresh stream id is minted"


@pytest.mark.parametrize("reply", [Reply(ReplyType.TEXT, STREAMED), Reply(ReplyType.IMAGE, "media")])
def test_stream_close_keeps_deltas_after_message_end(reply):
    channel = _channel()
    sent = _collect(channel)
    _stub_media_senders(channel)
    event = channel._make_stream_callback(REQ_ID)
    notice = "\n\n[The reply was cut short.]"
    event({"type": "message_update", "data": {"delta": STREAMED}})
    event({"type": "message_end", "data": {}})
    event({"type": "message_update", "data": {"delta": notice}})

    channel.send(reply, _context())

    assert [p["body"]["stream"]["content"] for p in _finishes(sent)] == [STREAMED + notice]


def test_a_file_reply_with_a_caption_closes_the_stream_only_once():
    channel = _channel()
    _streamed(channel)
    sent = _collect(channel)
    _stub_media_senders(channel)

    reply = Reply(ReplyType.FILE, "media")
    reply.text_content = "the report"
    channel.send(reply, _context())

    finishes = _finishes(sent)
    assert len(finishes) == 1, f"the caption already closed the stream, got {sent}"
    assert finishes[0]["body"]["stream"]["content"] == STREAMED


def test_a_media_reply_with_nothing_streamed_sends_no_empty_bubble():
    channel = _channel()
    _streamed(channel, content="")
    sent = _collect(channel)
    _stub_media_senders(channel)

    channel.send(Reply(ReplyType.IMAGE, "media"), _context())

    assert REQ_ID not in channel._stream_states
    assert _finishes(sent) == []


def _final_text(mode, reply, committed="", current=""):
    """What the user is left with once ``reply`` ends a turn that streamed this."""
    channel = _channel()
    channel.mode = mode
    context = _context()
    if mode == "webhook":
        channel._callback_streams = {}
        channel._callback_lock = threading.RLock()
        channel._schedule_text_finish = lambda stream_id: None
        context["msg"].stream_id = STREAM_ID
        state = channel._callback_get_or_create_state(STREAM_ID)
        state.update(committed=committed, current=current)
        channel.send(reply, context)
        return state["committed"]
    _streamed(channel, content=committed)
    channel._stream_states[REQ_ID]["current"] = current
    sent = _collect(channel)
    channel.send(reply, context)
    finishes = _finishes(sent)
    assert len(finishes) == 1, f"the stream must be closed exactly once, got {sent}"
    return finishes[0]["body"]["stream"]["content"]


@pytest.mark.parametrize("mode", ["websocket", "webhook"])
@pytest.mark.parametrize("rtype", [ReplyType.ERROR, ReplyType.INFO])
@pytest.mark.parametrize("committed, current, expected", [
    ("Let me check.\n\n---\n\n", "", "Let me check.\n\n---\n\nno balance"),
    ("", "The answer is", "The answer is\n\nno balance"),
    ("", "", "no balance"),
], ids=["after a tool step", "in the middle of the answer", "before any text"])
def test_an_error_is_shown_after_the_streamed_text(mode, rtype, committed, current, expected):
    assert _final_text(mode, Reply(rtype, "no balance"), committed, current) == expected
