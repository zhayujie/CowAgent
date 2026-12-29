"""Slack's escaped text must reach the agent after mention stripping."""
import pytest

from channel.file_cache import FileCache
from channel.slack import slack_channel as mod


@pytest.mark.parametrize("is_group", [True, False])
@pytest.mark.parametrize("mimetype", [None, "text/plain", "image/png"])
def test_inbound_text_and_captions_decode_slack_entities(monkeypatch, is_group, mimetype):
    monkeypatch.setattr(mod, "conf", lambda: {"slack_group_trigger": "all"})
    monkeypatch.setattr("channel.file_cache.get_file_cache", lambda: FileCache())
    monkeypatch.setattr("agent.team_addressing.stamp_speaker_from_channel", lambda *args: None)
    cls = mod.SlackChannel.__wrapped__
    ch = cls.__new__(cls)
    ch.bot_user_id = "UBOT"
    ch._received_msgs = {}
    ch._bot_threads = {}
    ch._compose_context = lambda ctype, content, **kwargs: mod.Context(ctype, content, kwargs)
    handled = []
    ch.produce = handled.append
    path = "/tmp/code&amp;lt;.txt"
    ch._download_file = lambda url, name: path

    text = (
        "a &lt; b &amp;&amp; b &gt; c; `&lt;tag&gt;`; &lt;@UBOT&gt; &lt;@U123&gt;; "
        "&amp;lt; &amp;gt; &amp;amp; &quot; &#60;"
    )
    expected = "a < b && b > c; `<tag>`; <@UBOT> <@U123>; &lt; &gt; &amp; &quot; &#60;"
    event = {"type": "message", "user": "U123", "channel": "C1" if is_group else "D1",
             "channel_type": "channel" if is_group else "im", "ts": "1.1",
             "text": "<@UBOT> " + text if is_group else text}
    if mimetype:
        event["subtype"] = "file_share"
        event["files"] = [{"mimetype": mimetype, "name": "code.txt",
                           "url_private": "https://files.slack.test/code"}]
        tag = "image" if mimetype.startswith("image/") else "file"
        expected += f"\n[{tag}: {path}]"

    ch._handle_message_event(event)

    assert len(handled) == 1
    assert handled[0].content == expected
    assert handled[0]["msg"].is_group is is_group
