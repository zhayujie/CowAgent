"""A lone WeCom-app image must reach the agent with the user's next text.

``Query.POST`` (channel/wechatcom/wechatcomapp_channel.py) used to produce an
image as ``ContextType.IMAGE``. ``ChatChannel`` only stores that in
``memory.USER_IMAGE_CACHE``, which agent mode never reads, so the image was
never downloaded and the follow-up question reached the agent without it.
wechat_kf, qq, weixin, wecom_bot and others cache the image in ``file_cache``
and attach it to the next text; this checks wechatcom_app does the same.
"""

import os
import tempfile
import types
import unittest
from unittest.mock import patch

from bridge.context import ContextType
from channel.file_cache import get_file_cache
from channel.wechatcom import wechatcomapp_channel as channel_module

IMG_XML = """<xml><ToUserName>corp</ToUserName><FromUserName>alice</FromUserName>
<CreateTime>1700000000</CreateTime><MsgType>image</MsgType><PicUrl>http://x/p.png</PicUrl>
<MediaId>MEDIA1</MediaId><MsgId>111</MsgId><AgentID>1</AgentID></xml>"""
TXT_XML = """<xml><ToUserName>corp</ToUserName><FromUserName>alice</FromUserName>
<CreateTime>1700000001</CreateTime><MsgType>text</MsgType><Content>what is in this picture?</Content>
<MsgId>112</MsgId><AgentID>1</AgentID></xml>"""


class _Response:
    status_code = 200
    headers = {}
    content = b"\x89PNG"

    def iter_content(self, *args, **kwargs):
        return iter([self.content])

    def close(self):
        pass


class _Channel:
    def __init__(self):
        self.client = types.SimpleNamespace(
            media=types.SimpleNamespace(download=lambda media_id: _Response())
        )
        self.crypto = None
        self.produced = []

    def _compose_context(self, ctype, content, **kwargs):
        return types.SimpleNamespace(type=ctype, content=content)

    def produce(self, context):
        self.produced.append(context)


class WeComAppImageReachesAgentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.channel = _Channel()
        get_file_cache().clear("alice")
        self.addCleanup(get_file_cache().clear, "alice")

    def _post(self, xml):
        self.channel.crypto = types.SimpleNamespace(decrypt_message=lambda *a: xml)
        params = types.SimpleNamespace(msg_signature="s", timestamp="1", nonce="n")
        tmp_path = self.tmp.name + os.sep
        with patch.object(channel_module, "WechatComAppChannel", lambda: self.channel), \
                patch.object(channel_module.web, "input", lambda: params), \
                patch.object(channel_module.web, "data", lambda: b""), \
                patch("channel.wechatcom.wechatcomapp_message.TmpDir") as tmp_dir:
            tmp_dir.return_value.path.return_value = tmp_path
            return channel_module.Query().POST()

    def test_lone_image_is_attached_to_next_text(self):
        self.assertEqual(self._post(IMG_XML), "success")
        self.assertEqual(self.channel.produced, [])
        image_path = os.path.join(self.tmp.name, "MEDIA1.png")
        self.assertTrue(os.path.exists(image_path))

        self._post(TXT_XML)
        self.assertEqual(len(self.channel.produced), 1)
        context = self.channel.produced[0]
        self.assertEqual(context.type, ContextType.TEXT)
        self.assertIn(f"[图片: {image_path}]", context.content)
        self.assertEqual(get_file_cache().get("alice"), [])


if __name__ == "__main__":
    unittest.main()
