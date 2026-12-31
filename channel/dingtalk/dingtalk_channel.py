"""
钉钉通道接入

@author huiwen
@Date 2023/11/28
"""
import copy
import json
# -*- coding=utf-8 -*-
import logging
import os
import time
from types import SimpleNamespace
from urllib.parse import unquote, urlparse

import requests

import dingtalk_stream
from dingtalk_stream import AckMessage
from dingtalk_stream.card_replier import AICardReplier
from dingtalk_stream.card_replier import AICardStatus
from dingtalk_stream.card_replier import CardReplier

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel
from channel.chat_message import safe_filename
from common import state_dir
from common.media_download import MAX_FILE_BYTES, MediaTooLargeError, download_to_file, remove_download
from channel.dingtalk.dingtalk_message import DingTalkMessage
from channel.dingtalk.dingtalk_stream_card import (
    DingTalkCardStreamer,
    sanitize_dingtalk_markdown,
)
from common.expired_dict import ExpiredDict
from common.log import logger
from common.media_duration import get_video_duration_ms
from common.singleton import singleton
from common.time_check import time_checker
from config import conf

_MAX_REMOTE_FILE_SECONDS = 300


def _markdown_preview_title(markdown: str, limit: int = 30) -> str:
    """Plain-text title for a webhook markdown message.

    DingTalk requires a non-empty title; it is only shown in the conversation
    list preview, not inside the bubble, so use the first line of the reply.
    """
    for line in (markdown or "").splitlines():
        text = line.strip().strip("#>*-_`|").strip()
        if text:
            return text[:limit]
    return "CowAgent"


class CustomAICardReplier(CardReplier):
    def __init__(self, dingtalk_client, incoming_message):
        super(AICardReplier, self).__init__(dingtalk_client, incoming_message)

    def start(
            self,
            card_template_id: str,
            card_data: dict,
            recipients: list = None,
            support_forward: bool = True,
    ) -> str:
        """
        AI卡片的创建接口
        :param support_forward:
        :param recipients:
        :param card_template_id:
        :param card_data:
        :return:
        """
        card_data_with_status = copy.deepcopy(card_data)
        card_data_with_status["flowStatus"] = AICardStatus.PROCESSING
        return self.create_and_send_card(
            card_template_id,
            card_data_with_status,
            at_sender=True,
            at_all=False,
            recipients=recipients,
            support_forward=support_forward,
        )


# 对 AICardReplier 进行猴子补丁
AICardReplier.start = CustomAICardReplier.start


def _check(func):
    def wrapper(self, cmsg: DingTalkMessage):
        msgId = cmsg.msg_id
        if msgId in self.receivedMsgs:
            logger.info("DingTalk message {} already received, ignore".format(msgId))
            return
        self.receivedMsgs[msgId] = True
        create_time = cmsg.create_time  # 消息时间戳（毫秒，见 process() 的 /1000 换算）
        if conf().get("hot_reload") == True and int(create_time) / 1000 < time.time() - 60:  # 跳过1分钟前的历史消息
            logger.debug("[DingTalk] History message {} skipped".format(msgId))
            return
        if cmsg.my_msg and not cmsg.is_group:
            logger.debug("[DingTalk] My message {} skipped".format(msgId))
            return
        try:
            return func(self, cmsg)
        except Exception:
            # process() returns an error ack, so allow DingTalk to redeliver.
            self.receivedMsgs.pop(msgId, None)
            raise

    return wrapper


@singleton
class DingTalkChanel(ChatChannel, dingtalk_stream.ChatbotHandler):
    NOT_SUPPORT_REPLYTYPE = []

    dingtalk_client_id = conf().get('dingtalk_client_id')
    dingtalk_client_secret = conf().get('dingtalk_client_secret')

    def setup_logger(self):
        # Suppress verbose logs from dingtalk_stream SDK
        logging.getLogger("dingtalk_stream").setLevel(logging.WARNING)
        return logging.getLogger("DingTalk")

    def __init__(self):
        super().__init__()
        super(dingtalk_stream.ChatbotHandler, self).__init__()
        self.logger = self.setup_logger()
        # 历史消息id暂存，用于幂等控制
        self.receivedMsgs = ExpiredDict(conf().get("expires_in_seconds", 3600))
        self._stream_client = None
        self._running = False
        self._event_loop = None
        # Consecutive reconnect failures, driving exponential backoff so a bad
        # proxy env or a rejecting gateway doesn't flood the log.
        self._reconnect_fails = 0
        _secret = self.dingtalk_client_secret or ""
        logger.debug("[DingTalk] client_id={}, client_secret_masked={}".format(
            self.dingtalk_client_id,
            ("***" + _secret[-4:]) if len(_secret) > 4 else "***"))
        # 无需群校验和前缀
        conf()["group_name_white_list"] = ["ALL_GROUP"]
        # 单聊无需前缀
        conf()["single_chat_prefix"] = [""]
        # Access token cache
        self._access_token = None
        self._access_token_expires_at = 0
        # Robot code cache (extracted from incoming messages)
        self._robot_code = None

    def _open_connection(self, client):
        """
        Open a DingTalk stream connection directly, bypassing SDK's internal error-swallowing.
        Returns (connection_dict, error_str). On success error_str is empty; on failure
        connection_dict is None and error_str contains a human-readable message.
        """
        try:
            resp = requests.post(
                "https://api.dingtalk.com/v1.0/gateway/connections/open",
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                json={
                    "clientId": client.credential.client_id,
                    "clientSecret": client.credential.client_secret,
                    "subscriptions": [{"type": "CALLBACK",
                                       "topic": dingtalk_stream.chatbot.ChatbotMessage.TOPIC}],
                    "ua": "dingtalk-sdk-python/cow",
                    "localIp": "",
                },
                timeout=10,
            )
            body = resp.json()
            if not resp.ok:
                code = body.get("code", resp.status_code)
                message = body.get("message", resp.reason)
                return None, f"open connection failed: [{code}] {message}"
            return body, ""
        except Exception as e:
            return None, f"open connection failed: {e}"

    def startup(self):
        import asyncio
        self.dingtalk_client_id = self.cfg('dingtalk_client_id')
        self.dingtalk_client_secret = self.cfg('dingtalk_client_secret')
        self._running = True
        credential = dingtalk_stream.Credential(self.dingtalk_client_id, self.dingtalk_client_secret)
        client = dingtalk_stream.DingTalkStreamClient(credential)
        self._stream_client = client
        client.register_callback_handler(dingtalk_stream.chatbot.ChatbotMessage.TOPIC, self)
        logger.info("[DingTalk] ✅ Stream client initialized, ready to receive messages")

        # Run the connection loop ourselves instead of delegating to client.start(),
        # so we can get detailed error messages and respond to stop() quickly.
        import urllib.parse as _urlparse
        import websockets as _ws
        import json as _json
        client.pre_start()
        _first_connect = True
        while self._running:
            # Open connection using our own request so we get detailed error info.
            connection, err_msg = self._open_connection(client)

            if connection is None:
                if _first_connect:
                    logger.warning(f"[DingTalk] {err_msg}")
                    self.report_startup_error(err_msg)
                    _first_connect = False
                else:
                    logger.warning(f"[DingTalk] {err_msg}, retrying in 10s...")

                # Interruptible sleep: checks _running every 100ms.
                for _ in range(100):
                    if not self._running:
                        break
                    time.sleep(0.1)
                continue

            if _first_connect:
                logger.info("[DingTalk] ✅ Connected to DingTalk stream")
                self.report_startup_success()
                _first_connect = False
            elif getattr(self, "_reconnect_fails", 0) == 0:
                # Only announce a reconnect once the previous session actually
                # ran (backoff counter cleared). During a tight failure storm
                # the connection "opens" then immediately errors, so logging
                # here every loop just doubled the noise.
                logger.info("[DingTalk] Reconnected to DingTalk stream")

            # Run the WebSocket session in an asyncio loop.
            uri = '%s?ticket=%s' % (
                connection['endpoint'],
                _urlparse.quote_plus(connection['ticket'])
            )
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._event_loop = loop
            try:
                # DingTalk's stream gateway is a direct connection: never route
                # it through an OS/env SOCKS proxy. websockets >=13 auto-detects
                # ALL_PROXY/all_proxy and then fails hard with "python-socks is
                # required" when that extra isn't installed, so explicitly opt
                # out of proxying. Older websockets has no `proxy` kwarg and
                # never proxied, so fall back gracefully.
                connect_kwargs = {}
                try:
                    import inspect as _inspect
                    if "proxy" in _inspect.signature(_ws.connect).parameters:
                        connect_kwargs["proxy"] = None
                except Exception:
                    pass

                async def _session():
                    async with _ws.connect(uri, **connect_kwargs) as websocket:
                        client.websocket = websocket
                        async for raw_message in websocket:
                            json_message = _json.loads(raw_message)
                            result = await client.route_message(json_message)
                            if result == dingtalk_stream.DingTalkStreamClient.TAG_DISCONNECT:
                                break

                loop.run_until_complete(_session())
                # A clean session exit resets the backoff for the next loop.
                self._reconnect_fails = 0
            except (KeyboardInterrupt, SystemExit):
                logger.info("[DingTalk] Session loop received stop signal, exiting")
                break
            except Exception as e:
                if not self._running:
                    break
                # Exponential backoff so a persistent failure (e.g. a bad proxy
                # env, or the gateway rejecting us) doesn't spam the log a dozen
                # times a second. Caps at 60s.
                self._reconnect_fails = getattr(self, "_reconnect_fails", 0) + 1
                delay = min(60, 3 * (2 ** min(self._reconnect_fails - 1, 5)))
                # Only log the first few failures at WARNING; after that drop to
                # DEBUG to keep the console readable during an outage.
                if self._reconnect_fails <= 3:
                    logger.warning(
                        f"[DingTalk] Stream session error: {e}, reconnecting in {delay}s..."
                    )
                else:
                    logger.debug(
                        f"[DingTalk] Stream session error (#{self._reconnect_fails}): {e}, "
                        f"reconnecting in {delay}s..."
                    )
                for _ in range(int(delay * 10)):
                    if not self._running:
                        break
                    time.sleep(0.1)
            finally:
                self._event_loop = None
                try:
                    loop.close()
                except Exception:
                    pass

        logger.info("[DingTalk] Startup loop exited")

    def stop(self):
        logger.info("[DingTalk] stop() called, setting _running=False")
        self._running = False
        loop = self._event_loop
        if loop and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(loop.stop)
                logger.info("[DingTalk] Sent stop signal to event loop")
            except Exception as e:
                logger.warning(f"[DingTalk] Error stopping event loop: {e}")
        self._stream_client = None
        logger.info("[DingTalk] stop() completed")
    
    def get_access_token(self):
        """
        获取企业内部应用的 access_token
        文档: https://open.dingtalk.com/document/orgapp/obtain-orgapp-token
        """
        current_time = time.time()
        
        # 如果 token 还没过期，直接返回缓存的 token
        if self._access_token and current_time < self._access_token_expires_at:
            return self._access_token
        
        # 获取新的 access_token
        url = "https://api.dingtalk.com/v1.0/oauth2/accessToken"
        headers = {"Content-Type": "application/json"}
        data = {
            "appKey": self.dingtalk_client_id,
            "appSecret": self.dingtalk_client_secret
        }
        
        try:
            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()
            
            if response.status_code == 200 and "accessToken" in result:
                self._access_token = result["accessToken"]
                # Token 有效期为 2 小时，提前 5 分钟刷新
                self._access_token_expires_at = current_time + result.get("expireIn", 7200) - 300
                logger.info("[DingTalk] Access token refreshed successfully")
                return self._access_token
            else:
                logger.error(f"[DingTalk] Failed to get access token: {result}")
                return None
        except Exception as e:
            logger.error(f"[DingTalk] Error getting access token: {e}")
            return None
    
    def send_single_message(self, user_id: str, content: str, robot_code: str) -> bool:
        """
        Send message to single user (private chat)
        API: https://open.dingtalk.com/document/orgapp/chatbots-send-one-on-one-chat-messages-in-batches
        """
        access_token = self.get_access_token()
        if not access_token:
            logger.error("[DingTalk] Failed to send single message: Access token not available.")
            return False

        if not robot_code:
            logger.error("[DingTalk] Cannot send single message: robot_code is required")
            return False

        url = "https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend"
        headers = {
            "x-acs-dingtalk-access-token": access_token,
            "Content-Type": "application/json"
        }
        data = {
            "msgParam": json.dumps({"content": content}),
            "msgKey": "sampleText",
            "userIds": [user_id],
            "robotCode": robot_code
        }

        logger.info(f"[DingTalk] Sending single message to user {user_id} with robot_code {robot_code}")
        try:
            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()
            
            if response.status_code == 200 and result.get("processQueryKey"):
                logger.info(f"[DingTalk] Single message sent successfully to {user_id}")
                return True
            else:
                logger.error(f"[DingTalk] Failed to send single message: {result}")
                return False
        except Exception as e:
            logger.error(f"[DingTalk] Error sending single message: {e}")
            return False
    
    def send_group_message(self, conversation_id: str, content: str, robot_code: str = None):
        """
        主动发送群消息
        文档: https://open.dingtalk.com/document/orgapp/the-robot-sends-a-group-message
        
        Args:
            conversation_id: 会话ID (openConversationId)
            content: 消息内容
            robot_code: 机器人编码，默认使用 dingtalk_client_id
        """
        access_token = self.get_access_token()
        if not access_token:
            logger.error("[DingTalk] Cannot send group message: no access token")
            return False
        
        # Validate robot_code
        if not robot_code:
            logger.error("[DingTalk] Cannot send group message: robot_code is required")
            return False
        
        url = "https://api.dingtalk.com/v1.0/robot/groupMessages/send"
        headers = {
            "x-acs-dingtalk-access-token": access_token,
            "Content-Type": "application/json"
        }
        data = {
            "msgParam": json.dumps({"content": content}),
            "msgKey": "sampleText",
            "openConversationId": conversation_id,
            "robotCode": robot_code
        }
        
        try:
            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()
            
            if response.status_code == 200 and result.get("errcode", 0) == 0:
                logger.info(f"[DingTalk] Group message sent successfully to {conversation_id}")
                return True
            else:
                logger.error(f"[DingTalk] Failed to send group message: {result}")
                return False
        except Exception as e:
            logger.error(f"[DingTalk] Error sending group message: {e}")
            return False
    
    def upload_media(self, file_path: str, media_type: str = "image") -> str:
        """
        上传媒体文件到钉钉
        
        Args:
            file_path: 本地文件路径或URL
            media_type: 媒体类型 (image, video, voice, file)
        
        Returns:
            media_id，如果上传失败返回 None
        """
        access_token = self.get_access_token()
        if not access_token:
            logger.error("[DingTalk] Cannot upload media: no access token")
            return None
        
        # 处理 file:// URL
        if file_path.startswith("file://"):
            file_path = file_path[7:]
        
        # 如果是 HTTP URL，先下载（带字节上限，防止超大响应耗尽内存/磁盘）
        temp_file = None
        if file_path.startswith("http://") or file_path.startswith("https://"):
            try:
                import uuid
                # Query strings may carry tokens and characters Windows rejects
                # in file names; keep only the sanitized last path segment.
                file_name = (
                    safe_filename(unquote(os.path.basename(urlparse(file_path).path)))
                    or f"media_{uuid.uuid4()}"
                )
                # A generated unique name, not the URL's: the tmp dir also holds
                # inbound attachments, so two downloads of the same URL would
                # overwrite each other under a name taken from the URL.
                temp_file = state_dir.tmp_file("dingtalk_media", os.path.splitext(file_name)[1])
                try:
                    download_to_file(
                        file_path, temp_file, MAX_FILE_BYTES,
                        timeout=(5, 60), max_seconds=_MAX_REMOTE_FILE_SECONDS,
                        guarded=True,
                    )
                except MediaTooLargeError:
                    logger.error("[DingTalk] Remote file exceeds size limit, skipped upload")
                    return None
                file_path = temp_file
                logger.info(f"[DingTalk] Downloaded file to {file_path}")
            except Exception as e:
                logger.error(f"[DingTalk] Error downloading file: {type(e).__name__}")
                return None
        
        if not os.path.exists(file_path):
            logger.error(f"[DingTalk] File not found: {file_path}")
            return None
        
        # 上传到钉钉
        # 钉钉上传媒体文件 API: https://open.dingtalk.com/document/orgapp/upload-media-files
        url = "https://oapi.dingtalk.com/media/upload"
        params = {
            "access_token": access_token,
            "type": media_type
        }
        
        try:
            with open(file_path, "rb") as f:
                files = {"media": (os.path.basename(file_path), f)}
                response = requests.post(url, params=params, files=files, timeout=(5, 60))
                result = response.json()
                
                if result.get("errcode") == 0:
                    media_id = result.get("media_id")
                    logger.info(f"[DingTalk] Media uploaded successfully, media_id={media_id}")
                    return media_id
                else:
                    logger.error(f"[DingTalk] Failed to upload media: {result}")
                    return None
        except Exception as e:
            logger.error(f"[DingTalk] Error uploading media: {e}")
            return None
        finally:
            # A remote download belongs to this call to clean up, whatever the
            # upload did with it -- the way the weixin / wecom_bot senders do.
            if temp_file:
                remove_download(temp_file)
    
    def send_image_with_media_id(self, access_token: str, media_id: str, incoming_message, is_group: bool) -> bool:
        """
        发送图片消息（使用 media_id）
        
        Args:
            access_token: 访问令牌
            media_id: 媒体ID
            incoming_message: 钉钉消息对象
            is_group: 是否为群聊
        
        Returns:
            是否发送成功
        """
        headers = {
            "x-acs-dingtalk-access-token": access_token,
            'Content-Type': 'application/json'
        }
        
        msg_param = {
            "photoURL": media_id  # 钉钉图片消息使用 photoURL 字段
        }
        
        body = {
            "robotCode": incoming_message.robot_code,
            "msgKey": "sampleImageMsg",
            "msgParam": json.dumps(msg_param),
        }
        
        if is_group:
            # 群聊
            url = "https://api.dingtalk.com/v1.0/robot/groupMessages/send"
            body["openConversationId"] = incoming_message.conversation_id
        else:
            # 单聊
            url = "https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend"
            body["userIds"] = [incoming_message.sender_staff_id]
        
        try:
            response = requests.post(url=url, headers=headers, json=body, timeout=10)

            logger.info(f"[DingTalk] Image send result: {response.text}")

            # DingTalk reports a rejection as HTTP 200 with a non-zero errcode,
            # so the status alone calls a dropped image sent (the same contract
            # _send_file_message and _upload_media already follow).
            try:
                result = response.json()
            except Exception:
                result = {}
            
            if response.status_code == 200 and result.get("errcode", 0) == 0:
                return True
            else:
                logger.error(f"[DingTalk] Send image error: {response.text}")
                return False
        except Exception as e:
            logger.error(f"[DingTalk] Send image exception: {e}")
            return False

    def send_image_message(self, receiver: str, media_id: str, is_group: bool, robot_code: str) -> bool:
        """
        发送图片消息
        
        Args:
            receiver: 接收者ID (user_id 或 conversation_id)
            media_id: 媒体ID
            is_group: 是否为群聊
            robot_code: 机器人编码
        
        Returns:
            是否发送成功
        """
        access_token = self.get_access_token()
        if not access_token:
            logger.error("[DingTalk] Cannot send image: no access token")
            return False
        
        if not robot_code:
            logger.error("[DingTalk] Cannot send image: robot_code is required")
            return False
        
        if is_group:
            # 发送群聊图片
            url = "https://api.dingtalk.com/v1.0/robot/groupMessages/send"
            headers = {
                "x-acs-dingtalk-access-token": access_token,
                "Content-Type": "application/json"
            }
            data = {
                "msgParam": json.dumps({"mediaId": media_id}),
                "msgKey": "sampleImageMsg",
                "openConversationId": receiver,
                "robotCode": robot_code
            }
        else:
            # 发送单聊图片
            url = "https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend"
            headers = {
                "x-acs-dingtalk-access-token": access_token,
                "Content-Type": "application/json"
            }
            data = {
                "msgParam": json.dumps({"mediaId": media_id}),
                "msgKey": "sampleImageMsg",
                "userIds": [receiver],
                "robotCode": robot_code
            }
        
        try:
            response = requests.post(url, headers=headers, json=data, timeout=10)
            result = response.json()
            
            # DingTalk rejects with HTTP 200 and a non-zero errcode in the body,
            # so the status alone reports a dropped image as sent.
            if response.status_code == 200 and result.get("errcode", 0) == 0:
                logger.info("[DingTalk] Image message sent successfully")
                return True
            else:
                logger.error(f"[DingTalk] Failed to send image message: {result}")
                return False
        except Exception as e:
            logger.error(f"[DingTalk] Error sending image message: {e}")
            return False
    
    def get_image_download_url(self, download_code: str) -> str:
        """
        获取图片下载地址
        返回一个特殊的 URL 格式：dingtalk://download/{robot_code}:{download_code}
        后续会在 download_image_file 中使用新版 API 下载
        """
        # 获取 robot_code
        if not hasattr(self, '_robot_code_cache'):
            self._robot_code_cache = None
        
        robot_code = self._robot_code_cache
        
        if not robot_code:
            logger.error("[DingTalk] robot_code not available for image download")
            return None
        
        # 返回一个特殊的 URL，包含 robot_code 和 download_code
        logger.info(f"[DingTalk] Successfully got image download URL for code: {download_code}")
        return f"dingtalk://download/{robot_code}:{download_code}"

    async def process(self, callback: dingtalk_stream.CallbackMessage):
        try:
            incoming_message = dingtalk_stream.ChatbotMessage.from_dict(callback.data)

            # 缓存 robot_code，用于后续图片下载
            if hasattr(incoming_message, 'robot_code'):
                self._robot_code_cache = incoming_message.robot_code

            # Filter out stale messages from before channel startup (offline backlog)
            create_at = getattr(incoming_message, 'create_at', None)
            if create_at:
                msg_age_s = time.time() - int(create_at) / 1000
                if msg_age_s > 60:
                    logger.warning(f"[DingTalk] stale msg filtered (age={msg_age_s:.0f}s), "
                                   f"msg_id={getattr(incoming_message, 'message_id', 'N/A')}")
                    return AckMessage.STATUS_OK, 'OK'

            image_download_handler = self
            dingtalk_msg = DingTalkMessage(incoming_message, image_download_handler)

            if dingtalk_msg.is_group:
                self.handle_group(dingtalk_msg)
            else:
                self.handle_single(dingtalk_msg)
            return AckMessage.STATUS_OK, 'OK'
        except Exception as e:
            logger.error(f"[DingTalk] process error: {e}", exc_info=True)
            return AckMessage.STATUS_SYSTEM_EXCEPTION, 'ERROR'

    @time_checker
    @_check
    def handle_single(self, cmsg: DingTalkMessage):
        # 处理单聊消息
        if cmsg.ctype == ContextType.VOICE:
            logger.debug("[DingTalk]receive voice msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.IMAGE:
            logger.debug("[DingTalk]receive image msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.FILE:
            logger.debug("[DingTalk]receive file msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.IMAGE_CREATE:
            logger.debug("[DingTalk]receive image create msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.PATPAT:
            logger.debug("[DingTalk]receive patpat msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.TEXT:
            logger.debug("[DingTalk]receive text msg: {}".format(cmsg.content))
        else:
            logger.debug("[DingTalk]receive other msg: {}".format(cmsg.content))
        
        # 处理文件缓存逻辑
        from channel.file_cache import get_file_cache
        file_cache = get_file_cache()
        
        # 单聊的 session_id 就是 sender_id
        session_id = cmsg.from_user_id
        
        if cmsg.ctype is None:
            return

        # 如果是单张图片消息，缓存起来
        if cmsg.ctype == ContextType.IMAGE:
            if hasattr(cmsg, 'image_path') and cmsg.image_path:
                file_cache.add(session_id, cmsg.image_path, file_type='image')
                logger.info(f"[DingTalk] Image cached for session {session_id}, waiting for user query...")
            # 单张图片不直接处理，等待用户提问
            return

        # 文件消息同样先缓存，等下一条文本再交给 agent
        if cmsg.ctype == ContextType.FILE:
            file_path = getattr(cmsg, "file_path", None) or cmsg.content
            if file_path and os.path.isfile(str(file_path)):
                file_cache.add(session_id, file_path, file_type="file")
                logger.info(f"[DingTalk] File cached for session {session_id}, waiting for user query...")
            else:
                logger.warning(f"[DingTalk] File message dropped (download failed) for session {session_id}")
            return
        
        # 如果是文本消息，检查是否有缓存的文件
        if cmsg.ctype == ContextType.TEXT:
            cached_files = file_cache.get(session_id)
            if cached_files:
                # 将缓存的文件附加到文本消息中
                file_refs = []
                for file_info in cached_files:
                    file_path = file_info['path']
                    file_type = file_info['type']
                    if file_type == 'image':
                        file_refs.append(f"[图片: {file_path}]")
                    elif file_type == 'video':
                        file_refs.append(f"[视频: {file_path}]")
                    else:
                        file_refs.append(f"[文件: {file_path}]")
                
                cmsg.content = cmsg.content + "\n" + "\n".join(file_refs)
                logger.info(f"[DingTalk] Attached {len(cached_files)} cached file(s) to user query")
                # 清除缓存
                file_cache.clear(session_id)
        
        context = self._compose_context(cmsg.ctype, cmsg.content, isgroup=False, msg=cmsg)
        if context:
            from agent.team_addressing import stamp_speaker_from_channel
            stamp_speaker_from_channel(self, context, cmsg.content)
            self._maybe_attach_dingtalk_stream(context)
            self.produce(context)


    @time_checker
    @_check
    def handle_group(self, cmsg: DingTalkMessage):
        # 处理群聊消息
        if cmsg.ctype == ContextType.VOICE:
            logger.debug("[DingTalk]receive voice msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.IMAGE:
            logger.debug("[DingTalk]receive image msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.FILE:
            logger.debug("[DingTalk]receive file msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.IMAGE_CREATE:
            logger.debug("[DingTalk]receive image create msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.PATPAT:
            logger.debug("[DingTalk]receive patpat msg: {}".format(cmsg.content))
        elif cmsg.ctype == ContextType.TEXT:
            logger.debug("[DingTalk]receive text msg: {}".format(cmsg.content))
        else:
            logger.debug("[DingTalk]receive other msg: {}".format(cmsg.content))
        
        # 处理文件缓存逻辑
        from channel.file_cache import get_file_cache
        file_cache = get_file_cache()
        
        # 群聊的 session_id
        if conf().get("group_shared_session", False):
            session_id = cmsg.other_user_id  # conversation_id
        else:
            # from_user_id is the conversation id for DingTalk groups; the sender is actual_user_id
            session_id = f"{cmsg.actual_user_id}_{cmsg.other_user_id}"
        
        if cmsg.ctype is None:
            return

        # 如果是单张图片消息，缓存起来
        if cmsg.ctype == ContextType.IMAGE:
            if hasattr(cmsg, 'image_path') and cmsg.image_path:
                file_cache.add(session_id, cmsg.image_path, file_type='image')
                logger.info(f"[DingTalk] Image cached for session {session_id}, waiting for user query...")
            # 单张图片不直接处理，等待用户提问
            return

        # 文件消息同样先缓存，等下一条文本再交给 agent
        if cmsg.ctype == ContextType.FILE:
            file_path = getattr(cmsg, "file_path", None) or cmsg.content
            if file_path and os.path.isfile(str(file_path)):
                file_cache.add(session_id, file_path, file_type="file")
                logger.info(f"[DingTalk] File cached for session {session_id}, waiting for user query...")
            else:
                logger.warning(f"[DingTalk] File message dropped (download failed) for session {session_id}")
            return
        
        # 如果是文本消息，检查是否有缓存的文件
        if cmsg.ctype == ContextType.TEXT:
            cached_files = file_cache.get(session_id)
            if cached_files:
                # 将缓存的文件附加到文本消息中
                file_refs = []
                for file_info in cached_files:
                    file_path = file_info['path']
                    file_type = file_info['type']
                    if file_type == 'image':
                        file_refs.append(f"[图片: {file_path}]")
                    elif file_type == 'video':
                        file_refs.append(f"[视频: {file_path}]")
                    else:
                        file_refs.append(f"[文件: {file_path}]")
                
                cmsg.content = cmsg.content + "\n" + "\n".join(file_refs)
                logger.info(f"[DingTalk] Attached {len(cached_files)} cached file(s) to user query")
                # 清除缓存
                file_cache.clear(session_id)
        
        context = self._compose_context(cmsg.ctype, cmsg.content, isgroup=True, msg=cmsg)
        if context:
            context['no_need_at'] = True
            from agent.team_addressing import stamp_speaker_from_channel
            stamp_speaker_from_channel(self, context, cmsg.content)
            self._maybe_attach_dingtalk_stream(context)
            self.produce(context)


    def _maybe_attach_dingtalk_stream(self, context: Context):
        if not context:
            return context
        if not conf().get("dingtalk_card_enabled"):
            return context
        msg = context.get("msg")
        if msg is None or getattr(msg, "incoming_message", None) is None:
            return context
        context["on_event"] = self._make_dingtalk_stream_callback(context)
        return context

    def _make_dingtalk_stream_callback(self, context: Context):
        incoming = context["msg"].incoming_message
        is_group = bool(context.get("isgroup"))
        sender_id = getattr(incoming, "sender_staff_id", None)
        recipients = None if is_group else ([sender_id] if sender_id else None)

        def start_card():
            # No title: the AI card template omits the header row (and its
            # divider) when msgTitle is absent, so the card reads like a plain
            # markdown message.
            return self.ai_markdown_card_start(incoming, recipients=recipients)

        streamer = DingTalkCardStreamer(start_card=start_card, context=context)
        return streamer.handle_event

    def contact_user_id(self, msg) -> str:
        """A proactive private message is addressed by staff ID, not conversation ID."""
        return getattr(msg, "sender_staff_id", "") or ""

    def _scheduled_staff_id(self, receiver, context):
        from agent.guest import store

        # Prefer the selected conversation on the live bot. Older chat-created
        # tasks can still carry a staff ID from before contacts recorded it.
        instance = getattr(self, "instance_id", "") or context.get("instance_id") or "dingtalk"
        contact = store.contact_by_receiver(instance, receiver)
        if contact and contact["source"] == "dingtalk" and contact["kind"] == "user":
            if contact.get("user_id"):
                return contact["user_id"]
        return context.get("dingtalk_sender_staff_id")

    def _video_msg_param(self, media_id: str, file_path: str) -> dict:
        # duration 必填且单位是秒（仅接收方向的视频消息和 sampleAudio
        # 用毫秒）。硬编码 30 会让播放器把每条视频都当 30 秒显示；
        # ffprobe 探测实际时长（毫秒）换算成秒，取不到时保底 30。
        # 仅探测本地文件：不希望 ffprobe 绕过 upload_media 的受控
        # 下载去抓远程内容。
        duration_s = "30"
        if not file_path.lower().startswith(("http://", "https://")):
            probed_ms = get_video_duration_ms(file_path)
            if probed_ms:
                duration_s = str(max(1, round(probed_ms / 1000)))
        return {
            "duration": duration_s,
            "videoMediaId": media_id,
            "videoType": "mp4",
            "height": "400",
            "width": "600",
        }

    def _send_scheduled_media(self, reply: Reply, context: Context, robot_code: str) -> bool:
        """Send an image/file/video reply when there is no incoming message to answer."""
        is_group = context.get("isgroup", False)
        target = SimpleNamespace(
            robot_code=robot_code,
            conversation_id=context["receiver"],
            sender_staff_id=None if is_group else self._scheduled_staff_id(context["receiver"], context),
        )
        if not is_group and not target.sender_staff_id:
            logger.error("[DingTalk] Cannot send single chat scheduled media: sender_staff_id missing")
            return False

        text = getattr(reply, "text_content", None)
        if text:
            if is_group:
                self.send_group_message(target.conversation_id, text, robot_code)
            else:
                self.send_single_message(target.sender_staff_id, text, robot_code)
            # The scheduler retries a failed send with this same reply; once the
            # text is out, a retry should only redo the upload.
            reply.text_content = None

        file_path = reply.content
        if file_path.startswith("file://"):
            file_path = file_path[7:]
        if reply.type == ReplyType.IMAGE_URL:
            media_type = "image"
        elif reply.type == ReplyType.VIDEO or file_path.lower().endswith(('.mp4', '.avi', '.mov', '.wmv', '.flv')):
            media_type = "video"
        else:
            media_type = "file"

        media_id = self.upload_media(reply.content, media_type=media_type)
        access_token = self.get_access_token()
        if not media_id or not access_token:
            return False

        if media_type == "image":
            return self.send_image_with_media_id(access_token, media_id, target, is_group)
        if media_type == "video":
            msg_key, msg_param = "sampleVideo", self._video_msg_param(media_id, file_path)
        else:
            file_name = getattr(reply, "file_name", "") or os.path.basename(file_path)
            extension = os.path.splitext(file_name)[1]
            msg_key = "sampleFile"
            msg_param = {"mediaId": media_id, "fileName": file_name, "fileType": extension[1:] or "file"}
        return self._send_file_message(access_token, target, msg_key, msg_param, is_group)

    def send(self, reply: Reply, context: Context):
        logger.debug(f"[DingTalk] send() called with reply.type={reply.type}, content_length={len(str(reply.content))}")
        receiver = context["receiver"]
        
        # Check if msg exists (for scheduled tasks, msg might be None)
        msg = context.kwargs.get('msg')
        if msg is None:
            # 定时任务场景：使用主动发送 API
            is_group = context.get("isgroup", False)
            logger.info(f"[DingTalk] Sending scheduled task message to {receiver} (is_group={is_group})")
            
            # 使用缓存的 robot_code 或配置的值
            robot_code = self._robot_code or self.cfg("dingtalk_robot_code")
            logger.info(f"[DingTalk] Using robot_code: {robot_code}, cached: {self._robot_code}, config: {self.cfg('dingtalk_robot_code')}")
            
            if not robot_code:
                raise RuntimeError("DingTalk scheduled message requires a robot code")
            
            # Images/files/videos must be uploaded first, not sent as text
            if reply.type in (ReplyType.IMAGE_URL, ReplyType.FILE, ReplyType.VIDEO):
                success = self._send_scheduled_media(reply, context, robot_code)
            # 根据是否群聊选择不同的 API
            elif is_group:
                success = self.send_group_message(receiver, reply.content, robot_code)
            else:
                sender_staff_id = self._scheduled_staff_id(receiver, context)
                if not sender_staff_id:
                    raise RuntimeError("DingTalk staff ID unavailable. Ask this contact to message the bot first.")
                
                logger.info(f"[DingTalk] Sending single message to staff_id: {sender_staff_id}")
                success = self.send_single_message(sender_staff_id, reply.content, robot_code)
            
            if not success:
                raise RuntimeError("DingTalk scheduled message could not be sent")
            return
        
        # 从正常消息中提取并缓存 robot_code
        if hasattr(msg, 'robot_code'):
            robot_code = msg.robot_code
            if robot_code and robot_code != self._robot_code:
                self._robot_code = robot_code
                logger.debug(f"[DingTalk] Cached robot_code: {robot_code}")
        
        isgroup = msg.is_group
        incoming_message = msg.incoming_message
        robot_code = self._robot_code or self.cfg("dingtalk_robot_code")
        
        # 处理图片和视频发送
        if reply.type == ReplyType.IMAGE_URL:
            logger.info(f"[DingTalk] Sending image: {reply.content}")
            
            # 如果有附加的文本内容，先发送文本
            if hasattr(reply, 'text_content') and reply.text_content:
                self.reply_text(reply.text_content, incoming_message)
                import time
                time.sleep(0.3)  # 短暂延迟，确保文本先到达
            
            media_id = self.upload_media(reply.content, media_type="image")
            if media_id:
                # 使用主动发送 API 发送图片
                access_token = self.get_access_token()
                if access_token:
                    success = self.send_image_with_media_id(
                        access_token,
                        media_id,
                        incoming_message,
                        isgroup
                    )
                    if not success:
                        logger.error("[DingTalk] Failed to send image message")
                        self.reply_text("抱歉，图片发送失败", incoming_message)
                else:
                    logger.error("[DingTalk] Cannot get access token")
                    self.reply_text("抱歉，图片发送失败（无法获取token）", incoming_message)
            else:
                logger.error("[DingTalk] Failed to upload image")
                self.reply_text("抱歉，图片上传失败", incoming_message)
            return
        
        elif reply.type in (ReplyType.FILE, ReplyType.VIDEO):
            # 如果有附加的文本内容，先发送文本
            if hasattr(reply, 'text_content') and reply.text_content:
                self.reply_text(reply.text_content, incoming_message)
                import time
                time.sleep(0.3)  # 短暂延迟，确保文本先到达
            
            # 判断是否为视频文件
            file_path = reply.content
            if file_path.startswith("file://"):
                file_path = file_path[7:]
            
            # ReplyType.VIDEO 已说明内容就是视频，不能只靠扩展名判断：
            # 生成的临时文件名可能没有已知的视频后缀。
            is_video = reply.type == ReplyType.VIDEO or file_path.lower().endswith(
                ('.mp4', '.avi', '.mov', '.wmv', '.flv'))
            
            access_token = self.get_access_token()
            if not access_token:
                logger.error("[DingTalk] Cannot get access token")
                self.reply_text("抱歉，文件发送失败（无法获取token）", incoming_message)
                return
            
            if is_video:
                logger.info(f"[DingTalk] Sending video: {reply.content}")
                media_id = self.upload_media(reply.content, media_type="video")
                if media_id:
                    # 发送视频消息
                    msg_param = self._video_msg_param(media_id, file_path)
                    success = self._send_file_message(
                        access_token,
                        incoming_message,
                        "sampleVideo",
                        msg_param,
                        isgroup
                    )
                    if not success:
                        self.reply_text("抱歉，视频发送失败", incoming_message)
                else:
                    logger.error("[DingTalk] Failed to upload video")
                    self.reply_text("抱歉，视频上传失败", incoming_message)
            else:
                # 其他文件类型
                logger.info(f"[DingTalk] Sending file: {reply.content}")
                media_id = self.upload_media(reply.content, media_type="file")
                if media_id:
                    file_name = getattr(reply, "file_name", "") or os.path.basename(file_path)
                    file_base, file_extension = os.path.splitext(file_name)
                    msg_param = {
                        "mediaId": media_id,
                        "fileName": file_name,
                        "fileType": file_extension[1:] if file_extension else "file"
                    }
                    success = self._send_file_message(
                        access_token,
                        incoming_message,
                        "sampleFile",
                        msg_param,
                        isgroup
                    )
                    if not success:
                        self.reply_text("抱歉，文件发送失败", incoming_message)
                else:
                    logger.error("[DingTalk] Failed to upload file")
                    self.reply_text("抱歉，文件上传失败", incoming_message)
            return
        
        # Native sampleAudio. Upload only accepts ogg/amr, so convert TTS mp3/wav to amr.
        elif reply.type == ReplyType.VOICE:
            logger.info(f"[DingTalk] Sending voice: {reply.content}")
            access_token = self.get_access_token()
            if not access_token:
                logger.error("[DingTalk] Cannot get access token for voice")
                self.reply_text("抱歉，语音发送失败（无法获取token）", incoming_message)
                return

            voice_path = reply.content
            if voice_path.startswith("file://"):
                voice_path = voice_path[7:]

            amr_path = voice_path
            duration_ms = 0
            # The amr this send creates is ours to clean up; the TTS source
            # beside it belongs to voice synthesis and is left in place, the
            # way the weixin / wecom_bot senders leave a local source alone.
            temp_files = []
            try:
                if not voice_path.lower().endswith((".amr", ".ogg")):
                    try:
                        from voice.audio_convert import any_to_amr
                        amr_path = os.path.splitext(voice_path)[0] + ".amr"
                        # Register before converting: pydub opens the target
                        # file before it spawns ffmpeg, so a conversion that
                        # dies partway leaves a half-written amr behind too.
                        temp_files.append(amr_path)
                        duration_ms = int(any_to_amr(voice_path, amr_path) or 0)
                    except Exception as e:
                        logger.error(f"[DingTalk] Failed to convert voice to amr: {e}")
                        self.reply_text("抱歉，语音转码失败", incoming_message)
                        return

                media_id = self.upload_media(amr_path, media_type="voice")
                if not media_id:
                    logger.error("[DingTalk] Failed to upload voice media")
                    self.reply_text("抱歉，语音上传失败", incoming_message)
                    return

                msg_param = {
                    "mediaId": media_id,
                    "duration": str(duration_ms or 1000),
                }
                success = self._send_file_message(
                    access_token, incoming_message, "sampleAudio", msg_param, isgroup
                )
                if not success:
                    self.reply_text("抱歉，语音发送失败", incoming_message)
            finally:
                for path in temp_files:
                    remove_download(path)
            return

        # 处理文本消息
        elif reply.type == ReplyType.TEXT:
            if context.get("dingtalk_streamed"):
                logger.debug("[DingTalk] streaming already delivered text reply, skipping send()")
                return
            logger.info(f"[DingTalk] Sending text message, length={len(reply.content)}")
            # If the streaming card failed (typically missing card permission),
            # the one-shot card API would fail the same way, so use the webhook.
            if conf().get("dingtalk_card_enabled") and not context.get("dingtalk_stream_failed"):
                logger.info("[Dingtalk] sendMsg={}, receiver={}".format(reply, receiver))
                def reply_with_text():
                    self.reply_text(reply.content, incoming_message)
                def reply_with_at_text():
                    self.reply_text("📢 您有一条新的消息，请查看。", incoming_message)
                def reply_with_ai_markdown():
                    button_list, markdown_content = self.generate_button_markdown_content(context, reply)
                    self.reply_ai_markdown_button(incoming_message, markdown_content, button_list, "", "📌 内容由AI生成", "",[incoming_message.sender_staff_id])

                if reply.type in [ReplyType.IMAGE_URL, ReplyType.IMAGE, ReplyType.TEXT]:
                    if isgroup:
                        reply_with_ai_markdown()
                        reply_with_at_text()
                    else:
                        reply_with_ai_markdown()
                else:
                    # 暂不支持其它类型消息回复
                    reply_with_text()
            else:
                self._reply_markdown_or_text(reply.content, incoming_message)
            return

        # ERROR carries a failed turn from the bridge and INFO carries godcmd and
        # plugin answers; both reach send() through ChatChannel._send_reply's last
        # else, so without this branch the user got silence instead of the message.
        elif reply.type in (ReplyType.ERROR, ReplyType.INFO):
            text = str(reply.content) if reply.content is not None else ""
            if not text:
                logger.warning(f"[DingTalk] Empty {reply.type} reply, nothing to send")
                return
            logger.info(f"[DingTalk] Sending {reply.type} reply as text, length={len(text)}")
            self._reply_markdown_or_text(text, incoming_message)
            return

        else:
            # In-memory IMAGE, VIDEO_URL and the WeChat-only card types need an
            # upload or a payload this channel does not implement. Log them: a
            # silent return leaves no trace of why nothing arrived.
            logger.warning(f"[DingTalk] Unsupported reply type: {reply.type}, not sent")
            return

    def _reply_markdown_or_text(self, content: str, incoming_message) -> None:
        """Reply through the session webhook as a markdown message.

        This needs no card permission. DingTalk answers HTTP 200 with a
        non-zero ``errcode`` on rejection (the SDK only checks the HTTP
        status), so inspect the body and fall back to plain text on failure.
        """
        markdown = sanitize_dingtalk_markdown(content)
        title = _markdown_preview_title(markdown)
        try:
            result = self.reply_markdown(title, markdown, incoming_message)
        except Exception as e:
            logger.warning(f"[DingTalk] markdown reply raised {e}, falling back to text")
            result = None
        if isinstance(result, dict) and result.get("errcode", 0) == 0:
            return
        logger.warning(f"[DingTalk] markdown reply rejected: {result}, falling back to text")
        self.reply_text(content, incoming_message)

    def _send_file_message(self, access_token: str, incoming_message, msg_key: str, msg_param: dict, is_group: bool) -> bool:
        """
        发送文件/视频消息的通用方法
        
        Args:
            access_token: 访问令牌
            incoming_message: 钉钉消息对象
            msg_key: 消息类型 (sampleFile, sampleVideo, sampleAudio)
            msg_param: 消息参数
            is_group: 是否为群聊
        
        Returns:
            是否发送成功
        """
        headers = {
            "x-acs-dingtalk-access-token": access_token,
            'Content-Type': 'application/json'
        }
        
        body = {
            "robotCode": incoming_message.robot_code,
            "msgKey": msg_key,
            "msgParam": json.dumps(msg_param),
        }
        
        if is_group:
            # 群聊
            url = "https://api.dingtalk.com/v1.0/robot/groupMessages/send"
            body["openConversationId"] = incoming_message.conversation_id
        else:
            # 单聊
            url = "https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend"
            body["userIds"] = [incoming_message.sender_staff_id]
        
        try:
            response = requests.post(url=url, headers=headers, json=body, timeout=10)

            logger.info(f"[DingTalk] File send result: {response.text}")

            # DingTalk reports a rejection as HTTP 200 with a non-zero errcode.
            try:
                result = response.json()
            except Exception:
                result = {}

            if response.status_code == 200 and result.get("errcode", 0) == 0:
                return True
            else:
                logger.error(f"[DingTalk] Send file error: {response.text}")
                return False
        except Exception as e:
            logger.error(f"[DingTalk] Send file exception: {e}")
            return False

    def generate_button_markdown_content(self, context, reply):
        image_url = context.kwargs.get("image_url")
        promptEn = context.kwargs.get("promptEn")
        reply_text = reply.content
        button_list = []
        markdown_content = f"""
{reply.content}
                                """
        if image_url is not None and promptEn is not None:
            button_list = [
                {"text": "查看原图", "url": image_url, "iosUrl": image_url, "color": "blue"}
            ]
            markdown_content = f"""
{promptEn}

!["图片"]({image_url})

{reply_text}

                                """
        logger.debug(f"[Dingtalk] generate_button_markdown_content, button_list={button_list} , markdown_content={markdown_content}")

        return button_list, markdown_content
