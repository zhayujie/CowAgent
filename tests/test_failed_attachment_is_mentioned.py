# encoding:utf-8
"""The agent is told when an attachment sent along with text cannot be downloaded.

Weixin, QQ, DingTalk and WeCom Bot passed on the text alone, so the agent answered
"summarise this" without knowing that there was a file.
"""
from types import SimpleNamespace

import pytest

from bridge.context import ContextType
from channel.dingtalk import dingtalk_message
from channel.qq import qq_message
from channel.wecom_bot import wecom_bot_message
from channel.weixin import weixin_message


@pytest.fixture(autouse=True)
def downloads(monkeypatch, tmp_path):
    """Every download works unless its URL, download code or CDN parameter says "lost"."""

    def fetch(source):
        if "lost" in source:
            raise OSError("download refused")
        return b"data"

    for module in (qq_message, wecom_bot_message, weixin_message):
        monkeypatch.setattr(module, "_get_tmp_dir", lambda: str(tmp_path))
    monkeypatch.setattr(dingtalk_message.state_dir, "tmp_dir", lambda: tmp_path)
    monkeypatch.setattr(qq_message, "download_to_file", lambda url, *args, **kwargs: fetch(url))
    monkeypatch.setattr(wecom_bot_message, "_decrypt_media", lambda url, aeskey: fetch(url))
    monkeypatch.setattr(weixin_message, "download_media_from_cdn",
                        lambda base_url, param, aes_key, save_path: fetch(param))
    monkeypatch.setattr(dingtalk_message, "download_image_file",
                        lambda url, tmp_dir: None if "lost" in url else f"{tmp_dir}/{url}.png")
    return tmp_path


def _weixin(media, quoted=False):
    text = {"type": weixin_message.ITEM_TEXT, "text_item": {"text": "summarise this"}}
    if quoted:
        items = [dict(text, ref_msg={"message_item": media})]
    else:
        items = [text, media]
    return weixin_message.WeixinMessage({"message_id": "m1", "item_list": items})


def _weixin_media(kind, key, **info):
    return {"type": kind, key: dict(info, media={"encrypt_query_param": "lost", "aes_key": "00" * 16})}


def _qq(text, *attachments):
    event = {
        "id": "m1", "author": {"user_openid": "u1"}, "content": text,
        "attachments": [{"url": f"https://qq.test/{url}", "content_type": content_type, "filename": name}
                        for url, content_type, name in attachments],
    }
    return qq_message.QQMessage(event, "C2C_MESSAGE_CREATE")


def _dingtalk(text, *download_codes):
    event = SimpleNamespace(
        message_id="m1", message_type="richText", conversation_id="c1", conversation_type="1",
        conversation_title="", sender_id="u1", sender_staff_id="u1", chatbot_user_id="b1",
        robot_code="r1", create_at=0, image_content=None, rich_text_content=object(),
        get_image_list=lambda: list(download_codes), get_text_list=lambda: [text],
    )
    handler = SimpleNamespace(get_image_download_url=lambda download_code: download_code)
    return dingtalk_message.DingTalkMessage(event, handler)


def _wecom(*urls):
    items = [{"msgtype": "text", "text": {"content": "compare these"}}]
    items += [{"msgtype": "image", "image": {"url": url, "aeskey": "k"}} for url in urls]
    return wecom_bot_message.WecomBotMessage({"msgid": "m1", "msgtype": "mixed", "mixed": {"msg_item": items}})


@pytest.mark.parametrize("quoted", [False, True], ids=["sent", "quoted"])
@pytest.mark.parametrize("media, marker", [
    (_weixin_media(weixin_message.ITEM_FILE, "file_item", file_name="report.pdf"), "[文件下载失败: report.pdf]"),
    (_weixin_media(weixin_message.ITEM_IMAGE, "image_item"), "[图片下载失败]"),
    (_weixin_media(weixin_message.ITEM_VIDEO, "video_item"), "[视频下载失败]"),
    (dict(_weixin_media(weixin_message.ITEM_IMAGE, "image_item"), file_item=None), "[图片下载失败]"),
], ids=["file", "image", "video", "null file_item"])
def test_weixin(media, marker, quoted):
    msg = _weixin(media, quoted)

    assert msg.ctype == ContextType.TEXT
    assert msg.content == f"summarise this\n{marker}"


def test_qq_names_the_missing_file_next_to_the_others(downloads):
    msg = _qq("compare these", ("a", "file", "a.pdf"), ("lost", "file", "big.pdf"))

    assert msg.content.split("\n") == [
        "compare these", f"[文件: {downloads / 'qq_m1_0_a.pdf'}]", "[文件下载失败: big.pdf]"]


def test_qq_attachments_without_text():
    msg = _qq("", ("lost", "image/png", ""), ("lost", "video/mp4", ""), ("lost", "voice", ""))

    assert msg.content.split("\n") == ["[图片下载失败]", "[视频下载失败]", "[语音下载失败]"]


def test_dingtalk(downloads):
    msg = _dingtalk("compare these", "a", "lost")

    assert msg.ctype == ContextType.TEXT
    assert msg.content.split("\n") == ["compare these", f"[图片: {downloads}/a.png]", "[图片下载失败]"]


def test_wecom_bot(downloads):
    msg = _wecom("lost", "b")

    assert msg.content.split("\n") == [
        "compare these", "[图片下载失败]", f"[图片: {downloads / 'wecom_m1_2.png'}]"]
