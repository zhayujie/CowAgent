"""A QQ guild channel message keeps the bot's @-mention in its content, so it
has to be removed before the text reaches prefix matching and the agent."""

from bridge.context import ContextType
from channel.qq.qq_message import QQMessage

BOT_ID = "11586990140073229091"


def _guild_event(content, mentions):
    return {
        "id": "msg-1",
        "channel_id": "chan-1",
        "guild_id": "guild-1",
        "author": {"id": "user-1", "username": "alice"},
        "content": content,
        "mentions": mentions,
    }


def test_bot_mention_is_removed_from_guild_message():
    event = _guild_event(
        f"<@!{BOT_ID}> #help",
        [{"id": BOT_ID, "username": "cow", "bot": True}],
    )

    msg = QQMessage(event, "AT_MESSAGE_CREATE")

    assert msg.ctype == ContextType.TEXT
    assert msg.content == "#help"


def test_other_users_mentions_are_kept():
    event = _guild_event(
        f"<@!{BOT_ID}> say hi to <@!42>",
        [
            {"id": BOT_ID, "username": "cow", "bot": True},
            {"id": "42", "username": "bob", "bot": False},
        ],
    )

    msg = QQMessage(event, "AT_MESSAGE_CREATE")

    assert msg.content == "say hi to <@!42>"


def test_group_message_content_is_unchanged():
    event = {
        "id": "msg-2",
        "group_openid": "group-1",
        "author": {"member_openid": "member-1"},
        "content": " hello <@!42>",
    }

    msg = QQMessage(event, "GROUP_AT_MESSAGE_CREATE")

    assert msg.content == "hello <@!42>"
