"""A lone Official Account (wechatmp) image must reach the agent with the next text.

Both callback handlers (channel/wechatmp/active_reply.py and passive_reply.py)
produced an image as ``ContextType.IMAGE``. ``ChatChannel`` only stores that in
``memory.USER_IMAGE_CACHE``, which agent mode never reads, so the image was
never downloaded and the follow-up question reached the agent without it.
Same problem as the WeCom app channel (#4941).
"""

import os
import tempfile
import types
import unittest
from unittest.mock import patch

from bridge.context import ContextType
from channel.file_cache import get_file_cache
from channel.wechatmp import active_reply, passive_reply

IMG_XML = b"""<xml><ToUserName>gh_mp</ToUserName><FromUserName>bob</FromUserName>
<CreateTime>1700000000</CreateTime><MsgType>image</MsgType><PicUrl>http://x/p.png</PicUrl>
<MediaId>MEDIA2</MediaId><MsgId>211</MsgId></xml>"""
TXT_XML = b"""<xml><ToUserName>gh_mp</ToUserName><FromUserName>bob</FromUserName>
<CreateTime>1700000001</CreateTime><MsgType>text</MsgType><Content>what is in this picture?</Content>
<MsgId>212</MsgId></xml>"""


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
        self.running = set()
        self.cache_dict = {}
        self.request_cnt = {}

    def _compose_context(self, ctype, content, **kwargs):
        return types.SimpleNamespace(type=ctype, content=content)

    def produce(self, context):
        self.produced.append(context)


class _Base:
    module = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.channel = _Channel()
        get_file_cache().clear("bob")
        self.addCleanup(get_file_cache().clear, "bob")

    def _post(self, xml):
        args = types.SimpleNamespace(get=lambda key, default=None: default)
        with patch.object(self.module, "WechatMPChannel", lambda: self.channel), \
                patch.object(self.module, "verify_server", lambda a: None), \
                patch.object(self.module.web, "input", lambda: args), \
                patch.object(self.module.web, "data", lambda: xml), \
                patch.object(self.module.web, "ctx", types.SimpleNamespace(env={})), \
                patch("channel.wechatmp.wechatmp_message.TmpDir") as tmp_dir:
            tmp_dir.return_value.path.return_value = self.tmp.name + os.sep
            return self.module.Query().POST()

    def test_lone_image_is_attached_to_next_text(self):
        self._post(IMG_XML)
        self.assertEqual(self.channel.produced, [])
        image_path = os.path.join(self.tmp.name, "MEDIA2.png")
        self.assertTrue(os.path.exists(image_path))

        # passive mode waits on channel.running; let the text turn finish at once
        self.channel.running.discard("bob")
        with patch.object(self.channel, "produce", self._produce_and_finish):
            self._post(TXT_XML)
        self.assertEqual(len(self.channel.produced), 1)
        context = self.channel.produced[0]
        self.assertEqual(context.type, ContextType.TEXT)
        self.assertIn(f"[图片: {image_path}]", context.content)
        self.assertEqual(get_file_cache().get("bob"), [])

    def _produce_and_finish(self, context):
        self.channel.produced.append(context)
        self.channel.running.discard("bob")
        self.channel.cache_dict["bob"] = []


class ActiveReplyImageTest(_Base, unittest.TestCase):
    module = active_reply


class PassiveReplyImageTest(_Base, unittest.TestCase):
    module = passive_reply


if __name__ == "__main__":
    unittest.main()
