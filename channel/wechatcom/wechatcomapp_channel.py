# -*- coding=utf-8 -*-
import io
import os
import time
from urllib.parse import urlparse

import web
from wechatpy.enterprise import parse_message
from wechatpy.enterprise.crypto import WeChatCrypto
from wechatpy.enterprise.exceptions import InvalidCorpIdException
from wechatpy.exceptions import InvalidSignatureException, WeChatClientException

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel
from channel.file_cache import get_file_cache
from channel.wechatcom.wechatcomapp_client import WechatComAppClient
from channel.wechatcom.wechatcomapp_message import WechatComAppMessage
from common.i18n import t as _t
from common.log import logger
from common.media_download import MAX_FILE_BYTES, MAX_IMAGE_BYTES, download_bytes, download_to_file, remove_download
from common.singleton import singleton
from common import state_dir
from common.utils import compress_imgfile, fsize, split_string_by_utf8_length, convert_webp_to_png, remove_markdown_symbol
from config import conf
from voice.audio_convert import any_to_amr, split_audio

MAX_UTF8_LEN = 2048

# Total wall-clock budgets for remote downloads; the socket timeout alone does
# not stop a server that keeps trickling bytes.
_MAX_REMOTE_IMAGE_SECONDS = 60
_MAX_REMOTE_FILE_SECONDS = 300


@singleton
class WechatComAppChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = []

    def __init__(self):
        super().__init__()
        self.corp_id = conf().get("wechatcom_corp_id")
        self.secret = conf().get("wechatcomapp_secret")
        self.agent_id = conf().get("wechatcomapp_agent_id")
        self.token = conf().get("wechatcomapp_token")
        self.aes_key = conf().get("wechatcomapp_aes_key")
        self._http_server = None
        logger.info(
            "[wechatcom] Initializing WeCom app channel, corp_id: {}, agent_id: {}".format(self.corp_id, self.agent_id)
        )
        # Fail fast with a readable message when the channel is enabled but its
        # required credentials are missing. Otherwise WeChatCrypto concatenates
        # a None aes_key with a string and raises an opaque
        # "unsupported operand type(s) for +: 'NoneType' and 'str'".
        missing = [
            key
            for key, val in (
                ("wechatcom_corp_id", self.corp_id),
                ("wechatcomapp_token", self.token),
                ("wechatcomapp_aes_key", self.aes_key),
            )
            if not val
        ]
        if missing:
            raise RuntimeError(
                "[wechatcom] WeCom app channel is enabled but missing required config: "
                + ", ".join(missing)
                + ". Fill them in config.json or remove 'wechatcom_app' from channel_type."
            )
        self.crypto = WeChatCrypto(self.token, self.aes_key, self.corp_id)
        self.client = WechatComAppClient(self.corp_id, self.secret)

    def startup(self):
        # start message listener
        urls = ("/wxcomapp/?", "channel.wechatcom.wechatcomapp_channel.Query")
        app = web.application(urls, globals(), autoreload=False)
        port = conf().get("wechatcomapp_port", 9898)
        logger.info("[wechatcom] ✅ WeCom app channel started successfully")
        logger.info("[wechatcom] 📡 Listening on http://0.0.0.0:{}/wxcomapp/".format(port))
        logger.info("[wechatcom] 🤖 Ready to receive messages")
        
        # Build WSGI app with middleware (same as runsimple but without print)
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
                logger.info("[wechatcom] HTTP server stopped")
            except Exception as e:
                logger.warning(f"[wechatcom] Error stopping HTTP server: {e}")
            self._http_server = None
        # The client owns a token-refresh thread; a channel that is replaced by
        # a restart must not leave it polling for a client nobody uses.
        try:
            self.client.close()
        except Exception as e:
            logger.warning(f"[wechatcom] Error stopping the token refresher: {e}")

    def send(self, reply: Reply, context: Context):
        receiver = context["receiver"]
        if reply.type in [ReplyType.TEXT, ReplyType.ERROR, ReplyType.INFO]:
            reply_text = remove_markdown_symbol(reply.content)
            texts = split_string_by_utf8_length(reply_text, MAX_UTF8_LEN)
            if len(texts) > 1:
                logger.info("[wechatcom] text too long, split into {} parts".format(len(texts)))
            # `ChatChannel._send` retries a raising `send()` from the first part,
            # so a rejected middle part must not escape: that repeats every part
            # that already reached the user. wechatpy raises on a non-zero
            # errcode, which is exactly what used to bubble out of here.
            # A partial failure is only logged; only a total failure raises,
            # where nothing went out and the retry cannot duplicate anything.
            # weixin_channel._send_text documents the same rule.
            rejected = 0
            reason = ""
            for i, text in enumerate(texts):
                try:
                    self.client.message.send_text(self.agent_id, receiver, text)
                except Exception as e:
                    rejected += 1
                    reason = str(e)
                    logger.error(
                        "[wechatcom] failed to send text part {}/{}: {}".format(i + 1, len(texts), e))
                if i != len(texts) - 1:
                    time.sleep(0.5)  # 休眠0.5秒，防止发送过快乱序
            if rejected == len(texts):
                raise RuntimeError(
                    "[wechatcom] all {} text part(s) rejected for {}: {}".format(
                        len(texts), receiver, reason))
            if rejected:
                logger.error(
                    "[wechatcom] {}/{} text part(s) rejected for {}: {}".format(
                        rejected, len(texts), receiver, reason))
            logger.info("[wechatcom] Do send text to {}: {}".format(receiver, reply_text))
        elif reply.type == ReplyType.VOICE:
            owned = []
            try:
                media_ids = []
                file_path = reply.content
                amr_file = os.path.splitext(file_path)[0] + ".amr"
                owned += [file_path, amr_file]
                any_to_amr(file_path, amr_file)
                duration, files = split_audio(amr_file, 60 * 1000)
                if len(files) > 1:
                    logger.info("[wechatcom] voice too long {}s > 60s , split into {} parts".format(duration / 1000.0, len(files)))
                owned += files
                for path in files:
                    with open(path, "rb") as f:
                        response = self.client.media.upload("voice", f)
                    logger.debug("[wechatcom] upload voice response: {}".format(response))
                    media_ids.append(response["media_id"])
            except ImportError as e:
                logger.error("[wechatcom] voice conversion failed: {}".format(e))
                logger.error("[wechatcom] please install pydub: pip install pydub")
                return
            except WeChatClientException as e:
                logger.error("[wechatcom] upload voice failed: {}".format(e))
                raise
            finally:
                for path in owned:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            for media_id in media_ids:
                self.client.message.send_voice(self.agent_id, receiver, media_id)
                time.sleep(1)
            logger.info("[wechatcom] sendVoice={}, receiver={}".format(reply.content, receiver))
        elif reply.type == ReplyType.IMAGE_URL:  # 本地文件或从网络下载图片
            img_url = reply.content
            local_path = img_url[7:] if img_url.startswith("file://") else img_url
            if os.path.isfile(local_path):
                # An image the agent generated itself arrives as a local path, so
                # reading it is the only way it can ever reach the user; the file
                # branch below already resolves "file://" this way.
                with open(local_path, "rb") as image_file:
                    image_storage = io.BytesIO(image_file.read())
            else:
                try:
                    image_storage = io.BytesIO(download_bytes(
                        img_url, MAX_IMAGE_BYTES, timeout=60, max_seconds=_MAX_REMOTE_IMAGE_SECONDS,
                        guarded=True,
                    ))
                except Exception as e:
                    # The exception text can carry the full (possibly signed) URL.
                    logger.error(f"[wechatcom] image download failed: {type(e).__name__}")
                    raise RuntimeError(f"[wechatcom] image download failed: {type(e).__name__}") from None
            sz = fsize(image_storage)
            if sz >= 10 * 1024 * 1024:
                logger.info("[wechatcom] image too large, ready to compress, sz={}".format(sz))
                image_storage = compress_imgfile(image_storage, 10 * 1024 * 1024 - 1)
                logger.info("[wechatcom] image compressed, sz={}".format(fsize(image_storage)))
            image_storage.seek(0)
            if ".webp" in img_url:
                try:
                    image_storage = convert_webp_to_png(image_storage)
                except Exception as e:
                    logger.error(f"Failed to convert image: {e}")
                    raise
            try:
                response = self.client.media.upload("image", image_storage)
                logger.debug("[wechatcom] upload image response: {}".format(response))
            except WeChatClientException as e:
                logger.error("[wechatcom] upload image failed: {}".format(e))
                raise

            self.client.message.send_image(self.agent_id, receiver, response["media_id"])
            logger.info("[wechatcom] sendImage url={}, receiver={}".format(img_url, receiver))
        elif reply.type == ReplyType.IMAGE:  # 从文件读取图片
            image_storage = reply.content
            sz = fsize(image_storage)
            if sz >= 10 * 1024 * 1024:
                logger.info("[wechatcom] image too large, ready to compress, sz={}".format(sz))
                image_storage = compress_imgfile(image_storage, 10 * 1024 * 1024 - 1)
                logger.info("[wechatcom] image compressed, sz={}".format(fsize(image_storage)))
            image_storage.seek(0)
            try:
                response = self.client.media.upload("image", image_storage)
                logger.debug("[wechatcom] upload image response: {}".format(response))
            except WeChatClientException as e:
                logger.error("[wechatcom] upload image failed: {}".format(e))
                raise
            self.client.message.send_image(self.agent_id, receiver, response["media_id"])
            logger.info("[wechatcom] sendImage, receiver={}".format(receiver))
        elif reply.type in (ReplyType.FILE, ReplyType.VIDEO, ReplyType.VIDEO_URL):
            # A file reply keeps the agent's prose beside the attachment, and
            # nothing else sends it for us: the shared text-before-file handling
            # in ChatChannel only covers IMAGE_URL.
            text_content = getattr(reply, "text_content", None)
            if text_content:
                # As a text reply: WeCom cuts a message at 2048 bytes without an error.
                self.send(Reply(ReplyType.TEXT, text_content), context)
                # Clear after delivery so a retry of _send_file does not duplicate the text.
                reply.text_content = None
            self._send_file(reply, receiver)
        else:
            logger.warning("[wechatcom] unsupported reply type: {}, fallback to text".format(reply.type))
            self.client.message.send_text(self.agent_id, receiver, str(reply.content))

    def _resolve_media_path(self, path_or_url: str):
        """Resolve a ``file://`` path, URL or plain path to a local file.

        Returns ``(path, downloaded)``; ``downloaded`` is set only for a fetched
        temp file the caller must remove. Both are empty when unresolvable.
        """
        path = (path_or_url or "").strip()
        downloaded = ""
        if path.startswith("file://"):
            path = path[7:]
        if path.startswith(("http://", "https://")):
            try:
                ext = os.path.splitext(urlparse(path).path)[1] or ".bin"
                local = state_dir.tmp_file("wechatcom_file", ext)
                download_to_file(
                    path, local, MAX_FILE_BYTES, timeout=60, max_seconds=_MAX_REMOTE_FILE_SECONDS,
                    guarded=True,
                )
                path = local
                downloaded = local
            except Exception as e:
                logger.error("[wechatcom] failed to fetch remote file: {}".format(type(e).__name__))
                return "", ""
        if not os.path.exists(path):
            logger.error("[wechatcom] file not found: {}".format(path))
            return "", ""
        return path, downloaded

    def _send_file(self, reply: Reply, receiver: str):
        """Upload a file or video reply and hand WeCom the media id."""
        path, downloaded = self._resolve_media_path(reply.content)
        if not path:
            self.client.message.send_text(
                self.agent_id, receiver,
                _t("[文件发送失败：找不到文件]", "[File send failed: file not found]"))
            return
        is_video = (reply.type in (ReplyType.VIDEO, ReplyType.VIDEO_URL)
                    or getattr(reply, "file_type", "") == "video")
        media_type = "video" if is_video else "file"
        # The bridge stamps the document's real name on the reply; a cloud
        # URL's last segment is a random hash and would rename the user's file.
        name = getattr(reply, "file_name", "") or os.path.basename(path)
        # Nothing sweeps the managed tmp dir, so a download is removed here.
        try:
            try:
                with open(path, "rb") as f:
                    response = self.client.media.upload(media_type, (name, f.read()))
            except WeChatClientException as e:
                logger.error("[wechatcom] upload {} failed: {}".format(media_type, e))
                raise
            if is_video:
                self.client.message.send_video(self.agent_id, receiver, response["media_id"])
            else:
                self.client.message.send_file(self.agent_id, receiver, response["media_id"])
            logger.info("[wechatcom] send{}={}, receiver={}".format(media_type.capitalize(), path, receiver))
        finally:
            remove_download(downloaded)


class Query:
    def GET(self):
        channel = WechatComAppChannel()
        params = web.input()
        logger.info("[wechatcom] receive params: {}".format(params))
        try:
            signature = params.msg_signature
            timestamp = params.timestamp
            nonce = params.nonce
            echostr = params.echostr
            echostr = channel.crypto.check_signature(signature, timestamp, nonce, echostr)
        except (InvalidSignatureException, InvalidCorpIdException):
            raise web.Forbidden()
        return echostr

    def POST(self):
        channel = WechatComAppChannel()
        params = web.input()
        logger.info("[wechatcom] receive params: {}".format(params))
        try:
            signature = params.msg_signature
            timestamp = params.timestamp
            nonce = params.nonce
            message = channel.crypto.decrypt_message(web.data(), signature, timestamp, nonce)
        except (InvalidSignatureException, InvalidCorpIdException):
            raise web.Forbidden()
        msg = parse_message(message)
        logger.debug("[wechatcom] receive message: {}, msg= {}".format(message, msg))
        if msg.type == "event":
            if msg.event == "subscribe":
                pass
                # reply_content = subscribe_msg()
                # if reply_content:
                #     reply = create_reply(reply_content, msg).render()
                #     res = channel.crypto.encrypt_message(reply, nonce, timestamp)
                #     return res
        else:
            try:
                wechatcom_msg = WechatComAppMessage(msg, client=channel.client)
            except NotImplementedError as e:
                logger.debug("[wechatcom] " + str(e))
                return "success"
            file_cache = get_file_cache()
            session_id = wechatcom_msg.from_user_id
            agent_mode = conf().get("agent", True)
            # Agent mode never reads memory.USER_IMAGE_CACHE, so cache a lone
            # image and attach it to the user's next text (as wechat_kf does).
            if agent_mode and wechatcom_msg.ctype == ContextType.IMAGE:
                try:
                    wechatcom_msg.prepare()  # download to local tmp path
                    # prepare() swallows a failed download; never hand the agent a missing path.
                    if not os.path.exists(wechatcom_msg.content):
                        raise FileNotFoundError(wechatcom_msg.content)
                    file_cache.add(session_id, wechatcom_msg.content, file_type="image")
                except Exception as e:
                    logger.warning(f"[wechatcom] cache image failed: {e}")
                return "success"
            cached_files = file_cache.get(session_id) if agent_mode and wechatcom_msg.ctype == ContextType.TEXT else []
            if cached_files:
                refs = [f"[图片: {f['path']}]" if f["type"] == "image" else f"[文件: {f['path']}]" for f in cached_files]
                wechatcom_msg.content = wechatcom_msg.content + "\n" + "\n".join(refs)
            context = channel._compose_context(
                wechatcom_msg.ctype,
                wechatcom_msg.content,
                isgroup=False,
                msg=wechatcom_msg,
            )
            if context:
                channel.produce(context)
                if cached_files:
                    file_cache.clear(session_id)
        return "success"
