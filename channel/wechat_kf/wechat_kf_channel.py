# -*- coding=utf-8 -*-
"""
WeChat Customer Service (微信客服) channel for CoW.

Differences from `channel/wechatcom/` (企微自建应用):
    1. Audience: external WeChat users (not internal members).
    2. Receiver fields: `external_userid` + `open_kfid` instead of a single
       member `userid`.
    3. Inbound flow: callback only delivers an event token, the actual
       message bodies must be pulled via `cgi-bin/kf/sync_msg` with a
       persistent cursor. See `wechat_kf_cursor_store.py`.
    4. Outbound flow: messages are sent via `cgi-bin/kf/send_msg` (each
       request must specify both `touser` and `open_kfid`); wechatpy has
       no native helper, so we call the HTTP endpoint directly.
"""
import io
import os
import threading
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Optional
from urllib.parse import urlparse

import requests
import web
from wechatpy.enterprise import WeChatClient
from wechatpy.enterprise.crypto import WeChatCrypto
from wechatpy.enterprise.exceptions import InvalidCorpIdException
from wechatpy.exceptions import InvalidSignatureException, WeChatClientException

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel
from channel.file_cache import get_file_cache
from channel.wechat_kf.wechat_kf_cursor_store import Checkpoint, CursorStore
from channel.wechat_kf.wechat_kf_message import WechatKfMessage
from common.log import logger
from common.media_download import download_bytes
from common.singleton import singleton
from common.utils import (
    compress_imgfile,
    fsize,
    remove_markdown_symbol,
    scrub_secrets,
    split_string_by_utf8_length,
)
from config import conf

try:
    from voice.audio_convert import any_to_amr, split_audio
except ImportError as e:  # voice features optional
    logger.debug(
        "[wechat_kf] import voice.audio_convert failed, voice will be disabled: {}".format(e)
    )

MAX_UTF8_LEN = 2048
KF_API_BASE = "https://qyapi.weixin.qq.com/cgi-bin/kf"
SYNC_MSG_LIMIT = 1000
_MAX_REMOTE_IMAGE_BYTES = 20 * 1024 * 1024
_MAX_REMOTE_VIDEO_BYTES = 10 * 1024 * 1024
_MAX_REMOTE_FILE_BYTES = 20 * 1024 * 1024
_MAX_REMOTE_MEDIA_SECONDS = 60

@singleton
class WechatKfChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = []

    def __init__(self):
        super().__init__()
        self.corp_id = conf().get("wechat_kf_corp_id")
        self.secret = conf().get("wechat_kf_secret")
        self.token = conf().get("wechat_kf_token")
        self.aes_key = conf().get("wechat_kf_aes_key")
        self._http_server = None
        logger.info(
            "[wechat_kf] Initializing WeCom customer-service channel, corp_id: {}".format(
                self.corp_id
            )
        )
        self.crypto = WeChatCrypto(self.token, self.aes_key, self.corp_id)
        # Use the stock wechatpy WeChatClient so that the access_token is
        # cached and only refreshed when actually expired (~2h). The local
        # `WechatComAppClient` subclass has a broken background refresh
        # loop that re-fetches every 60s and a `fetch_access_token()`
        # override that may return a dict instead of a string, which
        # corrupts URLs and triggers errcode 40014.
        self.client = WeChatClient(self.corp_id, self.secret)

        # Persist sync_msg cursor under the user's home dir by default,
        # so it survives `tmp/` cleanups and cwd changes across restarts.
        cursor_path = os.path.expanduser(
            conf().get("wechat_kf_cursor_path") or "~/.wechat_kf_cursors.json"
        )
        self.cursor_store = CursorStore(cursor_path)

        # WeCom requires the callback HTTP response to return within ~5s,
        # otherwise it retries the same notification. sync_msg pulling
        # can easily exceed that, so we dispatch it to a background pool
        # and let `Query.POST` reply success immediately.
        self._callback_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="wxkf-cb"
        )
        # Per-open_kfid lock: serialize sync_msg for the same kf account
        # so that callback retries (or rapid-fire events) don't race on
        # the same cursor and produce duplicate replies.
        self._kf_locks: dict = defaultdict(threading.Lock)
        self._kf_locks_guard = threading.Lock()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def startup(self):
        urls = ("/wxkf/?", "channel.wechat_kf.wechat_kf_channel.Query")
        app = web.application(urls, globals(), autoreload=False)
        port = conf().get("wechat_kf_port", 9888)
        logger.info("[wechat_kf] WeCom customer-service channel started")
        logger.info("[wechat_kf] Listening on http://0.0.0.0:{}/wxkf/".format(port))
        func = web.httpserver.StaticMiddleware(app.wsgifunc())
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
                logger.info("[wechat_kf] HTTP server stopped")
            except Exception as e:
                logger.warning(f"[wechat_kf] Error stopping HTTP server: {e}")
            self._http_server = None
        try:
            self._callback_executor.shutdown(wait=False)
        except Exception as e:
            logger.warning(f"[wechat_kf] Error shutting down callback executor: {e}")

    # ------------------------------------------------------------------
    # Outbound — implementing the abstract `send` contract
    # ------------------------------------------------------------------
    @staticmethod
    def _read_media(path_or_url: str, max_bytes: int) -> Optional[io.BytesIO]:
        """Load media from a local ``file://`` path, or download a bounded http(s) URL.

        The agent bridge delivers local files as ``file://`` URLs (see
        ``bridge/agent_bridge.py::_create_file_reply``), which ``requests``
        cannot fetch.
        """
        try:
            if path_or_url.startswith("file://"):
                with open(path_or_url[7:], "rb") as f:
                    return io.BytesIO(f.read())
            return io.BytesIO(download_bytes(
                path_or_url, max_bytes, timeout=(5, 30), max_seconds=_MAX_REMOTE_MEDIA_SECONDS,
            ))
        except (requests.RequestException, OSError, ValueError) as e:
            logger.warning("[wechat_kf] cannot load media: {}".format(type(e).__name__))
            return None

    def send(self, reply: Reply, context: Context):
        receiver = context["receiver"]
        msg = context.kwargs.get("msg")
        external_userid = context.get("external_userid") or (msg.external_userid if msg else None)
        open_kfid = context.get("open_kfid") or (msg.open_kfid if msg else None)

        if not external_userid or not open_kfid:
            # Raise rather than return: a scheduled push has no inbound message
            # to take these from, and the scheduler reads a silent return as
            # "delivered".
            raise RuntimeError(
                "[wechat_kf] missing external_userid or open_kfid, cannot send: "
                f"external_userid={external_userid}, open_kfid={open_kfid}"
            )

        if reply.type in [ReplyType.TEXT, ReplyType.ERROR, ReplyType.INFO]:
            reply_text = remove_markdown_symbol(reply.content)
            texts = split_string_by_utf8_length(reply_text, MAX_UTF8_LEN)
            if len(texts) > 1:
                logger.info(
                    "[wechat_kf] text too long, split into {} parts".format(len(texts))
                )
            # `_post_send_msg` reports a rejection as `errcode` in the body, not
            # as an exception, so a loop that ignores it tells the caller the
            # answer went out. The scheduler reads a silent return as
            # "delivered" (see weixin_channel.send) and would then record the
            # run as successful, drop the delivery error and never retry.
            # Raises only when every part was refused; a partial delivery still
            # logs and lets the remaining parts through.
            rejected = 0
            reason = ""
            for i, text in enumerate(texts):
                resp = self._send_text(external_userid, open_kfid, text)
                if isinstance(resp, dict) and resp.get("errcode"):
                    rejected += 1
                    reason = "errcode={} errmsg={}".format(
                        resp.get("errcode"), resp.get("errmsg", ""))
                if i != len(texts) - 1:
                    time.sleep(0.5)
            if rejected == len(texts):
                raise RuntimeError(
                    "[wechat_kf] all {} text part(s) rejected for {}: {}".format(
                        len(texts), external_userid, reason))
            if rejected:
                logger.error(
                    "[wechat_kf] {}/{} text part(s) rejected for {}: {}".format(
                        rejected, len(texts), external_userid, reason))
            logger.info("[wechat_kf] Do send text to {}: {}".format(receiver, reply_text))

        elif reply.type == ReplyType.VOICE:
            file_path = reply.content
            owned = [file_path]
            try:
                amr_file = os.path.splitext(file_path)[0] + ".amr"
                owned.append(amr_file)
                any_to_amr(file_path, amr_file)
                duration, files = split_audio(amr_file, 60 * 1000)
                if len(files) > 1:
                    logger.info(
                        "[wechat_kf] voice too long {}s > 60s, split into {} parts".format(
                            duration / 1000.0, len(files)
                        )
                    )
                owned += files
                media_ids = []
                for path in files:
                    with open(path, "rb") as f:
                        response = self.client.media.upload("voice", f)
                    logger.debug("[wechat_kf] upload voice response: {}".format(response))
                    media_ids.append(response["media_id"])
            except ImportError as e:
                logger.error("[wechat_kf] voice conversion failed: {}".format(e))
                logger.error("[wechat_kf] please install pydub: pip install pydub")
                raise
            except WeChatClientException as e:
                logger.error("[wechat_kf] upload voice failed: {}".format(e))
                raise
            finally:
                for path in owned:
                    try:
                        os.remove(path)
                    except OSError:
                        pass

            for media_id in media_ids:
                self._send_voice(external_userid, open_kfid, media_id)
                time.sleep(1)
            logger.info("[wechat_kf] sendVoice={}, receiver={}".format(reply.content, receiver))

        elif reply.type == ReplyType.IMAGE_URL:
            img_url = reply.content
            image_storage = self._read_media(img_url, _MAX_REMOTE_IMAGE_BYTES)
            if image_storage is None:
                raise RuntimeError("[wechat_kf] image download failed")
            sz = fsize(image_storage)
            if sz >= 10 * 1024 * 1024:
                logger.info("[wechat_kf] image too large, compressing, sz={}".format(sz))
                image_storage = compress_imgfile(image_storage, 10 * 1024 * 1024 - 1)
            image_storage.seek(0)
            try:
                response = self.client.media.upload("image", image_storage)
            except WeChatClientException as e:
                logger.error("[wechat_kf] upload image failed: {}".format(e))
                raise
            self._send_image(external_userid, open_kfid, response["media_id"])
            logger.info("[wechat_kf] sendImage url={}, receiver={}".format(img_url, receiver))

        elif reply.type == ReplyType.IMAGE:
            image_storage = reply.content
            sz = fsize(image_storage)
            if sz >= 10 * 1024 * 1024:
                logger.info("[wechat_kf] image too large, compressing, sz={}".format(sz))
                image_storage = compress_imgfile(image_storage, 10 * 1024 * 1024 - 1)
            image_storage.seek(0)
            try:
                response = self.client.media.upload("image", image_storage)
            except WeChatClientException as e:
                logger.error("[wechat_kf] upload image failed: {}".format(e))
                raise
            self._send_image(external_userid, open_kfid, response["media_id"])
            logger.info("[wechat_kf] sendImage, receiver={}".format(receiver))

        # VIDEO is how ChatChannel hands over a locally generated video
        # (channel/chat_channel.py: Reply(ReplyType.VIDEO, "file://" + path)),
        # VIDEO_URL a remote one. `_read_media` takes both: it reads file://
        # paths from disk and size-caps http(s) downloads.
        elif reply.type in (ReplyType.VIDEO_URL, ReplyType.VIDEO):
            video_url = reply.content
            video_storage = self._read_media(video_url, _MAX_REMOTE_VIDEO_BYTES)
            if video_storage is None:
                raise RuntimeError("[wechat_kf] video download failed")
            try:
                response = self.client.media.upload("video", video_storage)
            except WeChatClientException as e:
                logger.error("[wechat_kf] upload video failed: {}".format(e))
                raise
            self._send_video(external_userid, open_kfid, response["media_id"])
            logger.info("[wechat_kf] sendVideo url={}, receiver={}".format(video_url, receiver))

        elif reply.type == ReplyType.FILE:
            file_path = reply.content
            # The agent bridge may attach a summary of the file
            # (bridge/agent_bridge.py::_create_file_reply); deliver it as a
            # text bubble so the user sees the description, not just a file.
            text_content = getattr(reply, "text_content", "") or ""
            if text_content:
                # As a text reply, which splits one over the 2048-byte limit. Through
                # _send, so a rejected text does not hold back the file.
                self._send(Reply(ReplyType.TEXT, text_content), context)
                # Clear after delivery so a retry of file upload does not duplicate the text.
                reply.text_content = None
                time.sleep(0.3)
            local_path = file_path[7:] if file_path.startswith("file://") else file_path
            is_remote = local_path.startswith(("http://", "https://"))
            name = getattr(reply, "file_name", "") or os.path.basename(
                urlparse(local_path).path if is_remote else local_path) or "file"
            try:
                if is_remote:
                    storage = self._read_media(local_path, _MAX_REMOTE_FILE_BYTES)
                    if storage is None:
                        raise RuntimeError("[wechat_kf] file download failed")
                    data = storage.getvalue()
                else:
                    with open(local_path, "rb") as f:
                        data = f.read()
                response = self.client.media.upload("file", (name, data))
            except (OSError, WeChatClientException) as e:
                logger.error("[wechat_kf] upload file failed: {}".format(e))
                raise
            self._send_file(external_userid, open_kfid, response["media_id"])
            logger.info("[wechat_kf] sendFile={}, receiver={}".format(file_path, receiver))

        else:
            logger.warning("[wechat_kf] unsupported reply type: {}".format(reply.type))

    # ------------------------------------------------------------------
    # Inbound — pull messages by cursor
    # ------------------------------------------------------------------
    def _get_kf_lock(self, open_kfid: str) -> threading.Lock:
        with self._kf_locks_guard:
            return self._kf_locks[open_kfid]

    def submit_callback(self, token: str, open_kfid: str):
        """
        Async entry point used by the HTTP handler. Submits the actual
        sync_msg pulling to a background thread so the callback response
        can return within WeCom's 5s deadline.
        """
        try:
            self._callback_executor.submit(self._run_callback, token, open_kfid)
        except RuntimeError as e:
            # Executor may be shut down during process exit; fall back
            # to inline execution so we don't silently drop the event.
            logger.warning(f"[wechat_kf] executor unavailable, run inline: {e}")
            self._run_callback(token, open_kfid)

    def _run_callback(self, token: str, open_kfid: str):
        # Block on the per-kfid lock so retried callbacks queue up
        # behind the in-flight one. The queued worker will then call
        # sync_msg with the (already advanced) cursor, which is cheap
        # when there is nothing new and still picks up any messages
        # that arrived after the previous worker's last pull.
        lock = self._get_kf_lock(open_kfid)
        with lock:
            try:
                self.consume_callback(token, open_kfid)
            except Exception as e:
                logger.exception(f"[wechat_kf] consume_callback error: {e}")

    def consume_callback(self, token: str, open_kfid: str):
        """
        Called from the HTTP `Query.POST` handler whenever WeCom notifies
        us that there are new messages for `open_kfid`. Pulls all new
        messages via sync_msg and feeds them into `produce()`.
        """
        existing_cursor = self.cursor_store.get(open_kfid)

        msgs, next_cursor = self._pull_messages(token, open_kfid, existing_cursor)
        if not msgs:
            if next_cursor != existing_cursor:
                self.cursor_store.set(open_kfid, next_cursor)
            return
        file_cache = get_file_cache()
        for raw in msgs:
            try:
                kf_msg = WechatKfMessage(msg=raw, client=self.client)
            except NotImplementedError as e:
                logger.debug("[wechat_kf] {}".format(e))
                continue

            session_id = kf_msg.from_user_id

            # Cache lone images/files and wait for the user's follow-up
            # text. Agent mode never reads memory.USER_IMAGE_CACHE, so
            # without this the attachment is effectively lost.
            if kf_msg.ctype in (ContextType.IMAGE, ContextType.FILE):
                ftype = "image" if kf_msg.ctype == ContextType.IMAGE else "file"
                try:
                    kf_msg.prepare()  # download to local tmp path
                    # prepare() swallows a failed download; never hand the agent a missing path.
                    if not kf_msg.content or not os.path.exists(kf_msg.content):
                        raise FileNotFoundError(kf_msg.content or "<empty path>")
                    file_cache.add(session_id, kf_msg.content, file_type=ftype)
                    logger.info(
                        "[wechat_kf] {} cached for session {}: {}".format(
                            ftype, session_id, kf_msg.content
                        )
                    )
                except Exception as e:
                    logger.warning(f"[wechat_kf] cache {ftype} failed: {e}")
                continue

            # On a text turn, attach any pending images/files as references
            # so the downstream agent can pick them up via the text content.
            # Paths are already under agent_workspace/tmp (see
            # WechatKfMessage._get_tmp_dir), so a relative ref also works.
            clear_cached_files = False
            if kf_msg.ctype == ContextType.TEXT:
                cached_files = file_cache.get(session_id)
                if cached_files:
                    refs = []
                    for fi in cached_files:
                        ftype, fpath = fi["type"], fi["path"]
                        if ftype == "image":
                            refs.append(f"[图片: {fpath}]")
                        else:
                            refs.append(f"[文件: {fpath}]")
                    kf_msg.content = kf_msg.content + "\n" + "\n".join(refs)
                    clear_cached_files = True

            context = self._compose_context(
                kf_msg.ctype,
                kf_msg.content,
                isgroup=False,
                msg=kf_msg,
            )
            if context:
                self.produce(context)
                if clear_cached_files:
                    file_cache.clear(session_id)
            time.sleep(0.05)  # tiny gap between messages of the same batch
        # A failed produce() must leave the cursor unchanged so the next
        # callback can retry the batch instead of silently losing messages.
        if next_cursor != existing_cursor:
            self.cursor_store.set(open_kfid, next_cursor)

    def _pull_messages(self, token: str, open_kfid: str, checkpoint: Optional[Checkpoint]) -> tuple:
        """
        Pull raw messages and return a checkpoint to commit after delivery.

        Without a cursor WeCom replays up to 14 days of messages, so the first
        sync drains that history instead of flooding users with auto-replies.
        """
        first_sync = not checkpoint
        if first_sync:
            checkpoint = {"cursor": "", "skip_through": int(time.time())}
            self.cursor_store.set(open_kfid, checkpoint)

        # A partial drain can still have days of history ahead of it. Keep
        # the original cutoff across callbacks and process restarts.
        bootstrap = isinstance(checkpoint, dict)
        cursor = checkpoint["cursor"] if bootstrap else checkpoint
        skip_through = checkpoint["skip_through"] if bootstrap else None
        collected = []
        skipped = 0
        last_cursor = checkpoint
        while True:
            data = self._call_sync_msg(token, open_kfid, cursor)
            if data is None and first_sync:
                # Retry a transient failure once while the original callback
                # is still active. New messages can now share a history page.
                first_sync = False
                continue
            if data is None:
                break
            for item in data.get("msg_list") or []:
                if first_sync or (bootstrap and (item.get("send_time") or 0) <= skip_through):
                    skipped += 1
                    continue
                # Only consume messages from external users; ignore replies
                # generated by our own kf account, otherwise we would loop
                # back into ourselves.
                if not item.get("external_userid"):
                    continue
                if item.get("msgtype") in ("text", "image", "voice", "file"):
                    collected.append(item)
            cursor_after = data.get("next_cursor") or ""
            if cursor_after:
                if bootstrap and data.get("has_more"):
                    last_cursor = {"cursor": cursor_after, "skip_through": skip_through}
                    # Only pages with nothing to deliver are safe to commit early.
                    if not collected:
                        self.cursor_store.set(open_kfid, last_cursor)
                else:
                    last_cursor = cursor_after
            if not data.get("has_more"):
                break
            if not cursor_after or cursor_after == cursor:
                break
            cursor = cursor_after

        if bootstrap:
            logger.info(
                "[wechat_kf] first-start bootstrap {} for open_kfid={}, skipped {} historical messages".format(
                    "interrupted" if isinstance(last_cursor, dict) else "finished", open_kfid, skipped
                )
            )
        if collected:
            collected = _dedup_image_text_pair(collected)
        logger.info(
            "[wechat_kf] pulled {} messages for open_kfid={}".format(len(collected), open_kfid)
        )
        return collected, last_cursor

    def _call_sync_msg(self, token: str, open_kfid: str, cursor: str) -> Optional[dict]:
        # `client.access_token` is the cached string property; do not use
        # `fetch_access_token()` here — wechatpy returns the raw response
        # dict from that call, which corrupts the query string.
        url = f"{KF_API_BASE}/sync_msg?access_token={self.client.access_token}"
        payload = {
            "token": token,
            "open_kfid": open_kfid,
            "limit": SYNC_MSG_LIMIT,
        }
        if cursor:
            payload["cursor"] = cursor
        try:
            resp = requests.post(url, json=payload, timeout=10).json()
        except Exception as e:
            logger.error(f"[wechat_kf] sync_msg request failed: {scrub_secrets(e)}")
            return None

        if resp.get("errcode") != 0:
            logger.error(
                f"[wechat_kf] sync_msg errcode={resp.get('errcode')}, "
                f"errmsg={resp.get('errmsg')}, open_kfid={open_kfid}"
            )
            return None
        return resp

    def contact_profile(self, external_id: str, kind: str) -> Optional[dict]:
        """A customer's WeChat nickname and avatar (kf/customer/batchget)."""
        if kind != "user":
            return None
        url = f"{KF_API_BASE}/customer/batchget?access_token={self.client.access_token}"
        resp = requests.post(url, json={"external_userid_list": [external_id]}, timeout=10).json()
        customers = resp.get("customer_list") or [] if resp.get("errcode") == 0 else []
        if not customers:
            return None
        return {"name": customers[0].get("nickname") or "", "avatar": customers[0].get("avatar") or ""}

    # ------------------------------------------------------------------
    # Outbound HTTP wrappers (kf/send_msg)
    # ------------------------------------------------------------------
    def _post_send_msg(self, payload: dict) -> dict:
        url = f"{KF_API_BASE}/send_msg?access_token={self.client.access_token}"
        try:
            resp = requests.post(url, json=payload, timeout=10).json()
        except Exception as e:
            logger.error(f"[wechat_kf] send_msg request failed: {scrub_secrets(e)}")
            return {"errcode": -1, "errmsg": scrub_secrets(e)}
        if resp.get("errcode") != 0:
            logger.error(f"[wechat_kf] send_msg failed, payload={payload}, resp={resp}")
        return resp

    def _send_text(self, external_userid: str, open_kfid: str, content: str) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "text",
            "text": {"content": content},
        })

    def _send_image(self, external_userid: str, open_kfid: str, media_id: str) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "image",
            "image": {"media_id": media_id},
        })

    def _send_voice(self, external_userid: str, open_kfid: str, media_id: str) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "voice",
            "voice": {"media_id": media_id},
        })

    def _send_video(self, external_userid: str, open_kfid: str, media_id: str) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "video",
            "video": {"media_id": media_id},
        })

    def _send_file(self, external_userid: str, open_kfid: str, media_id: str) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "file",
            "file": {"media_id": media_id},
        })

    def _send_link(self, external_userid: str, open_kfid: str, link_data: dict) -> dict:
        return self._post_send_msg({
            "touser": external_userid,
            "open_kfid": open_kfid,
            "msgtype": "link",
            "link": link_data,
        })


def _dedup_image_text_pair(messages: list) -> list:
    """
    A WeChat user often sends an image immediately followed by a text
    question (e.g. "what's in this picture?"). Only when the batch is
    exactly that 2-message image+text pair within a 5s window do we
    collapse it into a single [image, text] turn. Otherwise return
    every message so rapid-fire texts/images are all processed —
    cursor freshness is already guaranteed by sync_msg.
    """
    if not messages:
        return []

    if len(messages) == 2:
        a, b = messages
        types = {a["msgtype"], b["msgtype"]}
        if types == {"image", "text"} and abs(a["send_time"] - b["send_time"]) <= 5:
            img = a if a["msgtype"] == "image" else b
            txt = b if a["msgtype"] == "image" else a
            return [img, txt]

    return messages


# ----------------------------------------------------------------------
# HTTP handlers (web.py)
# ----------------------------------------------------------------------
class Query:
    def GET(self):
        channel = WechatKfChannel()
        params = web.input()
        logger.info("[wechat_kf] verify params: {}".format(params))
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
        channel = WechatKfChannel()
        params = web.input()
        try:
            signature = params.msg_signature
            timestamp = params.timestamp
            nonce = params.nonce
            raw_body = web.data()
            decrypted = channel.crypto.decrypt_message(raw_body, signature, timestamp, nonce)
        except (InvalidSignatureException, InvalidCorpIdException) as e:
            logger.warning(f"[wechat_kf] invalid signature: {e}")
            raise web.Forbidden()

        # We need the Token + OpenKfId fields from the inner XML to call
        # sync_msg. wechatpy's parsed object exposes neither, so we parse
        # the raw XML directly.
        try:
            root = ET.fromstring(decrypted)
        except ET.ParseError as e:
            logger.error(f"[wechat_kf] xml parse error: {e}")
            return "success"

        msg_type = (root.findtext("MsgType") or "").strip()
        event = (root.findtext("Event") or "").strip()
        if msg_type != "event" or event != "kf_msg_or_event":
            logger.debug(
                f"[wechat_kf] ignored callback msg_type={msg_type}, event={event}"
            )
            return "success"

        token = root.findtext("Token") or ""
        open_kfid = root.findtext("OpenKfId") or ""
        if not token or not open_kfid:
            logger.warning(
                f"[wechat_kf] callback missing token or open_kfid: {decrypted}"
            )
            return "success"

        # Hand off to a background worker — WeCom requires the callback
        # to return success within ~5 seconds, otherwise it will retry
        # and we may race the same cursor window into duplicate replies.
        channel.submit_callback(token, open_kfid)
        return "success"
