# -*- coding: utf-8 -*-
import asyncio
import io
import os
import threading
import time

import requests
import web
from wechatpy.crypto import WeChatCrypto
from wechatpy.exceptions import WeChatClientException
from collections import defaultdict

from bridge.context import *
from bridge.reply import *
from channel.chat_channel import ChatChannel
from channel.wechatmp.common import *
from channel.wechatmp.wechatmp_client import WechatMPClient
from common.log import logger
from common.media_download import download_bytes
from common.singleton import singleton
from common.utils import split_string_by_utf8_length, remove_markdown_symbol
from config import conf

try:
    from voice.audio_convert import any_to_mp3, split_audio
except ImportError as e:
    logger.debug("import voice.audio_convert failed, voice features will not be supported: {}".format(e))

# ``imghdr`` left the standard library in Python 3.13 (PEP 594), and this
# project supports 3.13 (pyproject allows >=3.7, the v2.1.1 release notes
# advertise "Python 3.13 support", and CI runs the suite on 3.13). Importing it
# here meant the whole channel could not be loaded -- `channel_factory` imports
# this module to build `WechatMPChannel` -- so detect the type locally instead.
# Signatures the WeChat material API accepts, plus webp/`imghdr` parity.
_IMAGE_SIGNATURES = (
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"BM", "bmp"),
)
_MAX_REMOTE_MEDIA_BYTES = 10 * 1024 * 1024
_MAX_REMOTE_MEDIA_SECONDS = 60


def _download_remote_media(url, media_type):
    """Bound a remote download before handing it to the WeChat upload API."""
    try:
        return io.BytesIO(download_bytes(
            url, _MAX_REMOTE_MEDIA_BYTES, timeout=(5, 30), max_seconds=_MAX_REMOTE_MEDIA_SECONDS,
        ))
    except (requests.RequestException, OSError, ValueError) as exc:
        logger.warning("[wechatmp] {} download failed: {}".format(media_type, type(exc).__name__))
        return None


def _local_media_stream(storage):
    """Open a local ``file://`` payload for upload, or pass a stream through.

    ``ChatChannel`` hands a locally produced media reply over as
    ``Reply(type, "file://" + path)`` (channel/chat_channel.py), and every other
    channel reads that content as a path. This channel read it as an already
    open handle, so ``.seek`` raised ``AttributeError`` before the upload.
    """
    if not isinstance(storage, str):
        return storage
    path = storage[len("file://"):] if storage.startswith("file://") else storage
    with open(path, "rb") as f:
        return io.BytesIO(f.read())


def _sniff_image_type(storage) -> str:
    """Image type of an open binary stream: "png", "jpeg", "gif", "bmp", "webp".

    Stands in for ``imghdr.what``, including leaving the stream position where
    it was found so the same object can be handed to the upload call afterwards.
    ``"png"`` is the last resort rather than ``None``: the callers build
    ``"<receiver>-<msg_id>.<type>"`` and ``"image/<type>"`` from this value, so
    an unidentified payload used to raise ``TypeError`` (str + None) before the
    upload was attempted.
    """
    position = storage.tell()
    try:
        head = storage.read(16)
    finally:
        storage.seek(position)
    for signature, image_type in _IMAGE_SIGNATURES:
        if head.startswith(signature):
            return image_type
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    logger.debug("[wechatmp] unrecognised image signature {}, uploading as png".format(head))
    return "png"


# If using SSL, uncomment the following lines, and modify the certificate path.
# from cheroot.server import HTTPServer
# from cheroot.ssl.builtin import BuiltinSSLAdapter
# HTTPServer.ssl_adapter = BuiltinSSLAdapter(
#         certificate='/ssl/cert.pem',
#         private_key='/ssl/cert.key')


@singleton
class WechatMPChannel(ChatChannel):
    def __init__(self, passive_reply=True):
        super().__init__()
        self.passive_reply = passive_reply
        self.NOT_SUPPORT_REPLYTYPE = []
        self._http_server = None
        appid = conf().get("wechatmp_app_id")
        secret = conf().get("wechatmp_app_secret")
        token = conf().get("wechatmp_token")
        aes_key = conf().get("wechatmp_aes_key")
        self.client = WechatMPClient(appid, secret)
        self.crypto = None
        if aes_key:
            self.crypto = WeChatCrypto(token, aes_key, appid)
        if self.passive_reply:
            # Cache the reply to the user's first message
            self.cache_dict = defaultdict(list)
            # Record whether the current message is being processed
            self.running = set()
            # Count the request from wechat official server by message_id
            self.request_cnt = dict()
            # The permanent media need to be deleted to avoid media number limit
            self.delete_media_loop = asyncio.new_event_loop()
            t = threading.Thread(target=self.start_loop, args=(self.delete_media_loop,))
            t.setDaemon(True)
            t.start()

    def startup(self):
        if self.passive_reply:
            urls = ("/wx", "channel.wechatmp.passive_reply.Query")
        else:
            urls = ("/wx", "channel.wechatmp.active_reply.Query")
        app = web.application(urls, globals(), autoreload=False)
        port = conf().get("wechatmp_port", 8080)
        func = app.wsgifunc()
        func = web.httpserver.LogMiddleware(func)
        server = web.httpserver.WSGIServer(("0.0.0.0", port), func)
        self._http_server = server
        try:
            server.start()
        except (KeyboardInterrupt, SystemExit):
            server.stop()

    def stop(self):
        if self._http_server:
            try:
                self._http_server.stop()
                logger.info("[wechatmp] HTTP server stopped")
            except Exception as e:
                logger.warning(f"[wechatmp] Error stopping HTTP server: {e}")
            self._http_server = None

    def start_loop(self, loop):
        asyncio.set_event_loop(loop)
        loop.run_forever()

    async def delete_media(self, media_id):
        logger.debug("[wechatmp] permanent media {} will be deleted in 10s".format(media_id))
        await asyncio.sleep(10)
        self.client.material.delete(media_id)
        logger.info("[wechatmp] permanent media {} has been deleted".format(media_id))

    def send(self, reply: Reply, context: Context):
        receiver = context["receiver"]
        if reply.type == ReplyType.FILE:
            # An Official Account cannot push a file, but the agent's answer
            # rides along in text_content (AgentBridge._create_file_reply) and
            # would otherwise be dropped with it.
            logger.warning("[wechatmp] file replies are not supported, receiver {}: {}".format(receiver, reply.content))
            text_content = getattr(reply, "text_content", None)
            if text_content:
                self.send(Reply(ReplyType.TEXT, text_content), context)
                reply.text_content = None
            return
        if self.passive_reply:
            if reply.type == ReplyType.TEXT or reply.type == ReplyType.INFO or reply.type == ReplyType.ERROR:
                reply_text = remove_markdown_symbol(reply.content)
                logger.info("[wechatmp] text cached, receiver {}\n{}".format(receiver, reply_text))
                self.cache_dict[receiver].append(("text", reply_text))
            elif reply.type == ReplyType.VOICE:
                owned = []
                try:
                    voice_file_path = reply.content
                    owned.append(voice_file_path)
                    duration, files = split_audio(voice_file_path, 60 * 1000)
                    if len(files) > 1:
                        logger.info("[wechatmp] voice too long {}s > 60s , split into {} parts".format(duration / 1000.0, len(files)))
                    owned += files

                    for path in files:
                        # support: <2M, <60s, mp3/wma/wav/amr
                        try:
                            with open(path, "rb") as f:
                                response = self.client.material.add("voice", f)
                                logger.debug("[wechatmp] upload voice response: {}".format(response))
                                f_size = os.fstat(f.fileno()).st_size
                                time.sleep(1.0 + 2 * f_size / 1024 / 1024)
                                # todo check media_id
                        except WeChatClientException as e:
                            logger.error("[wechatmp] upload voice failed: {}".format(e))
                            return
                        media_id = response["media_id"]
                        logger.info("[wechatmp] voice uploaded, receiver {}, media_id {}".format(receiver, media_id))
                        self.cache_dict[receiver].append(("voice", media_id))
                except ImportError as e:
                    logger.error("[wechatmp] voice conversion failed: {}".format(e))
                    logger.error("[wechatmp] please install pydub: pip install pydub")
                    return
                finally:
                    for path in owned:
                        try:
                            os.remove(path)
                        except OSError:
                            pass

            elif reply.type == ReplyType.IMAGE_URL:  # 从网络下载图片
                img_url = reply.content
                image_storage = io.BytesIO()
                if img_url.startswith("file://") or os.path.isfile(img_url):
                    # Local file produced by the agent (e.g. a generated image)
                    local_path = img_url[len("file://"):] if img_url.startswith("file://") else img_url
                    with open(local_path, "rb") as f:
                        image_storage.write(f.read())
                else:
                    image_storage = _download_remote_media(img_url, "image")
                    if image_storage is None:
                        return
                image_storage.seek(0)
                image_type = _sniff_image_type(image_storage)
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + image_type
                content_type = "image/" + image_type
                try:
                    response = self.client.material.add("image", (filename, image_storage, content_type))
                    logger.debug("[wechatmp] upload image response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload image failed: {}".format(e))
                    return
                media_id = response["media_id"]
                logger.info("[wechatmp] image uploaded, receiver {}, media_id {}".format(receiver, media_id))
                self.cache_dict[receiver].append(("image", media_id))
            elif reply.type == ReplyType.IMAGE:  # 从文件读取图片
                image_storage = reply.content
                image_storage.seek(0)
                image_type = _sniff_image_type(image_storage)
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + image_type
                content_type = "image/" + image_type
                try:
                    response = self.client.material.add("image", (filename, image_storage, content_type))
                    logger.debug("[wechatmp] upload image response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload image failed: {}".format(e))
                    return
                media_id = response["media_id"]
                logger.info("[wechatmp] image uploaded, receiver {}, media_id {}".format(receiver, media_id))
                self.cache_dict[receiver].append(("image", media_id))
            elif reply.type == ReplyType.VIDEO_URL:  # 从网络下载视频
                video_url = reply.content
                video_storage = _download_remote_media(video_url, "video")
                if video_storage is None:
                    return
                video_type = 'mp4'
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + video_type
                content_type = "video/" + video_type
                try:
                    response = self.client.material.add("video", (filename, video_storage, content_type))
                    logger.debug("[wechatmp] upload video response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload video failed: {}".format(e))
                    return
                media_id = response["media_id"]
                logger.info("[wechatmp] video uploaded, receiver {}, media_id {}".format(receiver, media_id))
                self.cache_dict[receiver].append(("video", media_id))

            elif reply.type == ReplyType.VIDEO:  # 从文件读取视频
                video_storage = _local_media_stream(reply.content)
                video_storage.seek(0)
                video_type = 'mp4'
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + video_type
                content_type = "video/" + video_type
                try:
                    response = self.client.material.add("video", (filename, video_storage, content_type))
                    logger.debug("[wechatmp] upload video response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload video failed: {}".format(e))
                    return
                media_id = response["media_id"]
                logger.info("[wechatmp] video uploaded, receiver {}, media_id {}".format(receiver, media_id))
                self.cache_dict[receiver].append(("video", media_id))

        else:
            if reply.type == ReplyType.TEXT or reply.type == ReplyType.INFO or reply.type == ReplyType.ERROR:
                reply_text = reply.content
                texts = split_string_by_utf8_length(reply_text, MAX_UTF8_LEN)
                if len(texts) > 1:
                    logger.info("[wechatmp] text too long, split into {} parts".format(len(texts)))
                rejected = 0
                reason = ""
                for i, text in enumerate(texts):
                    try:
                        self.client.message.send_text(receiver, text)
                    except Exception as e:
                        rejected += 1
                        reason = str(e)
                        logger.error(
                            "[wechatmp] Failed to send text part {}/{}: {}".format(
                                i + 1, len(texts), e))
                    if i != len(texts) - 1:
                        time.sleep(0.5)  # 休眠0.5秒，防止发送过快乱序
                logger.info("[wechatmp] Do send text to {}: {}".format(receiver, reply_text))
                if rejected:
                    # A partial delivery is only logged: `ChatChannel._send`
                    # retries a raising `send()` from the first part, which
                    # would repeat every part that already went out. Only a
                    # total failure is worth that retry. (Same rule as
                    # `weixin_channel._send_text`.)
                    summary = ("[wechatmp] {}/{} text part(s) rejected for {}: {}"
                               .format(rejected, len(texts), receiver, reason))
                    if rejected == len(texts):
                        raise RuntimeError(summary)
                    logger.error(summary)
            elif reply.type == ReplyType.VOICE:
                owned = []
                try:
                    file_path = reply.content
                    owned.append(file_path)
                    file_name = os.path.basename(file_path)
                    file_type = os.path.splitext(file_name)[1]
                    if file_type == ".mp3":
                        file_type = "audio/mpeg"
                    elif file_type == ".amr":
                        file_type = "audio/amr"
                    else:
                        mp3_file = os.path.splitext(file_path)[0] + ".mp3"
                        owned.append(mp3_file)
                        any_to_mp3(file_path, mp3_file)
                        file_path = mp3_file
                        file_name = os.path.basename(file_path)
                        file_type = "audio/mpeg"
                    logger.info("[wechatmp] file_name: {}, file_type: {} ".format(file_name, file_type))
                    media_ids = []
                    duration, files = split_audio(file_path, 60 * 1000)
                    if len(files) > 1:
                        logger.info("[wechatmp] voice too long {}s > 60s , split into {} parts".format(duration / 1000.0, len(files)))
                    owned += files
                    for path in files:
                        # support: <2M, <60s, AMR\MP3
                        with open(path, "rb") as f:
                            response = self.client.media.upload("voice", (os.path.basename(path), f, file_type))
                        logger.debug("[wechatcom] upload voice response: {}".format(response))
                        media_ids.append(response["media_id"])
                except ImportError as e:
                    logger.error("[wechatmp] voice conversion failed: {}".format(e))
                    logger.error("[wechatmp] please install pydub: pip install pydub")
                    raise
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload voice failed: {}".format(e))
                    raise
                finally:
                    for path in owned:
                        try:
                            os.remove(path)
                        except OSError:
                            pass

                for media_id in media_ids:
                    self.client.message.send_voice(receiver, media_id)
                    time.sleep(1)
                logger.info("[wechatmp] Do send voice to {}".format(receiver))
            elif reply.type == ReplyType.IMAGE_URL:  # 从网络下载图片
                img_url = reply.content
                image_storage = io.BytesIO()
                if img_url.startswith("file://") or os.path.isfile(img_url):
                    # Local file produced by the agent (e.g. a generated image)
                    local_path = img_url[len("file://"):] if img_url.startswith("file://") else img_url
                    with open(local_path, "rb") as f:
                        image_storage.write(f.read())
                else:
                    image_storage = _download_remote_media(img_url, "image")
                    if image_storage is None:
                        raise RuntimeError("[wechatmp] image download failed")
                image_storage.seek(0)
                image_type = _sniff_image_type(image_storage)
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + image_type
                content_type = "image/" + image_type
                try:
                    response = self.client.media.upload("image", (filename, image_storage, content_type))
                    logger.debug("[wechatmp] upload image response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload image failed: {}".format(e))
                    raise
                self.client.message.send_image(receiver, response["media_id"])
                logger.info("[wechatmp] Do send image to {}".format(receiver))
            elif reply.type == ReplyType.IMAGE:  # 从文件读取图片
                image_storage = reply.content
                image_storage.seek(0)
                image_type = _sniff_image_type(image_storage)
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + image_type
                content_type = "image/" + image_type
                try:
                    response = self.client.media.upload("image", (filename, image_storage, content_type))
                    logger.debug("[wechatmp] upload image response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload image failed: {}".format(e))
                    raise
                self.client.message.send_image(receiver, response["media_id"])
                logger.info("[wechatmp] Do send image to {}".format(receiver))
            elif reply.type == ReplyType.VIDEO_URL:  # 从网络下载视频
                video_url = reply.content
                video_storage = _download_remote_media(video_url, "video")
                if video_storage is None:
                    raise RuntimeError("[wechatmp] video download failed")
                video_type = 'mp4'
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + video_type
                content_type = "video/" + video_type
                try:
                    response = self.client.media.upload("video", (filename, video_storage, content_type))
                    logger.debug("[wechatmp] upload video response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload video failed: {}".format(e))
                    raise
                self.client.message.send_video(receiver, response["media_id"])
                logger.info("[wechatmp] Do send video to {}".format(receiver))
            elif reply.type == ReplyType.VIDEO:  # 从文件读取视频
                video_storage = _local_media_stream(reply.content)
                video_storage.seek(0)
                video_type = 'mp4'
                filename = receiver + "-" + str(context["msg"].msg_id) + "." + video_type
                content_type = "video/" + video_type
                try:
                    response = self.client.media.upload("video", (filename, video_storage, content_type))
                    logger.debug("[wechatmp] upload video response: {}".format(response))
                except WeChatClientException as e:
                    logger.error("[wechatmp] upload video failed: {}".format(e))
                    raise
                self.client.message.send_video(receiver, response["media_id"])
                logger.info("[wechatmp] Do send video to {}".format(receiver))
        return

    def _passive_reply_key(self, session_id, context):
        # passive_reply keys by openid; the callbacks get the queue key, which
        # is "<agent_id>::<openid>" for a non-default Agent.
        msg = context.get("msg")
        from_user = getattr(msg, "from_user_id", None)
        return from_user or session_id

    def _release_passive_claim(self, context, session_id):
        # Called when produce answers without queueing, so no done-callback will
        # release the claim and passive_reply would ignore the user forever.
        if self.passive_reply:
            self.running.discard(self._passive_reply_key(session_id, context))

    def _success_callback(self, session_id, context, **kwargs):  # 线程异常结束时的回调函数
        logger.debug("[wechatmp] Success to generate reply, msgId={}".format(context["msg"].msg_id))
        self._release_passive_claim(context, session_id)

    def _discard_cached_reply(self, key):
        """Drop one user's cached reply and delete any media it uploaded."""
        for reply_type, content in self.cache_dict.pop(key, []):
            if reply_type != "text" and content:
                asyncio.run_coroutine_threadsafe(
                    self.delete_media(content), self.delete_media_loop
                )

    def _fail_callback(self, session_id, exception, context, **kwargs):  # 线程异常结束时的回调函数
        logger.exception("[wechatmp] Fail to generate reply to user, msgId={}, exception={}".format(context["msg"].msg_id, exception))
        if self.passive_reply:
            key = self._passive_reply_key(session_id, context)
            if key in self.cache_dict:
                # A leftover entry would make the user's next message drain this
                # stale reply instead of starting a new task.
                logger.warning("[wechatmp] Undrained reply cached for {}, dropping".format(key))
                self._discard_cached_reply(key)
            self.running.discard(key)
