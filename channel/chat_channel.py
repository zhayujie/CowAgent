import copy
import os
import re
import threading
import time
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from contextlib import contextmanager
from queue import Empty
from typing import Optional

from bridge.context import *
from bridge.reply import *
from channel.channel import Channel
from common.dequeue import Dequeue
from common import memory
from agent.routing import AgentUnavailableError
from common.i18n import t as _t
from common.markdown_fence import replace_fenced_blocks
from agent.guest import contacts
from common.runtime_identity import RuntimeIdentity, use_identity
from plugins import *

try:
    from voice.audio_convert import any_to_wav
except Exception:
    pass

handler_pool = ThreadPoolExecutor(max_workers=8)  # 处理消息的线程池


# Who started each run in progress, by (agent, session); None for the owner's
# own front ends.
_run_starters: dict = {}
_run_starters_lock = threading.Lock()


@contextmanager
def _running_for(context):
    key = (context.get("agent_id") or "", context.get("session_id"))
    access = context.get("access")
    entry = [access.sender_id if access is not None else None]
    with _run_starters_lock:
        _run_starters.setdefault(key, []).append(entry)
    try:
        yield
    finally:
        with _run_starters_lock:
            entries = _run_starters.get(key, [])
            for index, item in enumerate(entries):
                if item is entry:
                    del entries[index]
                    break
            if not entries:
                _run_starters.pop(key, None)


def _is_approver(member, approval: dict) -> bool:
    """Whether this person is an approver of the approval's task."""
    from agent import members
    from agent.task import store as st

    if member is None or not approval.get("task_id"):
        return False
    task = st.get_task_store().get_task(approval["task_id"])
    return task is not None and members.may_approve(member, task)


def _started_every_run(agent_id, session_id, sender_id) -> bool:
    with _run_starters_lock:
        entries = _run_starters.get((agent_id or "", session_id), [])
        return bool(sender_id and entries) and all(entry[0] == sender_id for entry in entries)


class DeliveryUncertainError(RuntimeError):
    """The receiver may already have the reply. Do not send it again."""


# A bare URL in running text ends at whitespace or CJK/fullwidth/Arabic
# punctuation. CJK replies put no space after a URL, so a plain [^\s]+ run
# swallows the following punctuation and any later URL into one match. The
# punctuation is listed explicitly: whole Unicode blocks (\u3000-\u303f,
# \uff00-\uffef) also hold letters and digits that are valid in file names
# (fullwidth digits, halfwidth katakana, the iteration mark U+3005).
_BARE_URL_CHARS = r'[^\s\u3001\u3002\u3008-\u3011\u201c\u201d\u2026\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f\u060c\u061b]'

# What follows the file extension of a media URL is part of it: a query string
# (a signed URL fails without it), a fragment, a CDN suffix (a.jpg!small,
# a.png/revision/latest), or more of the query when the extension is inside it
# (/_next/image?url=%2Fa.png&w=640). ASCII only, as CJK text can follow a URL
# without a space, and without the punctuation that ends a sentence.
_URL_SUFFIX = r'(?:[?#&%!@~/][A-Za-z0-9\-._~:/?#@!$&+,;=%]*(?<![.,:;!?#@~/]))?'

# The file extension in a link's path tells what it is, whatever syntax it is in.
_MEDIA_TYPES = {
    '.jpg': 'image', '.jpeg': 'image', '.png': 'image', '.gif': 'image', '.webp': 'image',
    '.mp4': 'video', '.avi': 'video', '.mov': 'video', '.wmv': 'video', '.flv': 'video',
}

# An inline code span on one line: a backtick run closed by the next run of the
# same length.
_CODE_SPAN = re.compile(r'(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)')
_ONLY_LINKS = re.compile(r'\s*https?://\S+(?:\s+https?://\S+)*\s*')


def _without_code(text: str) -> str:
    """*text* less its code blocks and inline code: a picture or video written
    in code ("use `![logo](url)`") is an example, not media to send. Code that
    holds nothing but links stays, as that is how a link is given to copy."""
    def links(code):
        return code if _ONLY_LINKS.fullmatch(code) else " "

    text = replace_fenced_blocks(text, lambda info, code, block: links(code))
    return _CODE_SPAN.sub(lambda m: links(m.group(2)), text)


# 抽象类, 它包含了与消息通道无关的通用处理逻辑
class ChatChannel(Channel):
    name = None  # 登录的用户名
    user_id = None  # 登录的用户id

    def __init__(self):
        super().__init__()
        # Instance-level attributes so each channel subclass has its own
        # independent session queue and lock. Previously these were class-level,
        # which caused contexts from one channel (e.g. Feishu) to be consumed
        # by another channel's consume() thread (e.g. Web), leading to errors
        # like "No request_id found in context".
        self.futures = {}
        self.sessions = {}
        self.lock = threading.Lock()
        _thread = threading.Thread(target=self.consume)
        _thread.setDaemon(True)
        _thread.start()

    # 根据消息构造context，消息内容相关的触发项写在这里
    def _compose_context(self, ctype: ContextType, content, **kwargs):
        context = Context(ctype, content)
        context.kwargs = kwargs
        if "channel_type" not in context:
            context["channel_type"] = self.channel_type
        # Multi-instance routing + team: stamp the bound Agent, instance id and
        # teammates so the router/bridge treat this as a bound (and possibly
        # team) conversation. All empty on a legacy single-instance channel.
        self.stamp_instance_context(context)
        if "origin_ctype" not in context:
            context["origin_ctype"] = ctype
        # context首次传入时，receiver是None，根据类型设置receiver
        first_in = "receiver" not in context
        # 群名匹配过程，设置session_id和receiver
        if first_in:  # context首次传入时，receiver是None，根据类型设置receiver
            config = conf()
            cmsg = context["msg"]
            user_data = conf().get_user_data(cmsg.from_user_id)
            context["openai_api_key"] = user_data.get("openai_api_key")
            context["gpt_model"] = user_data.get("gpt_model")
            if context.get("isgroup", False):
                group_name = cmsg.other_user_nickname
                group_id = cmsg.other_user_id

                group_name_white_list = config.get("group_name_white_list", [])
                group_name_keyword_white_list = config.get("group_name_keyword_white_list", [])
                if any(
                    [
                        group_name in group_name_white_list,
                        "ALL_GROUP" in group_name_white_list,
                        check_contain(group_name, group_name_keyword_white_list),
                    ]
                ):
                    # Check global group_shared_session config first
                    group_shared_session = conf().get("group_shared_session", False)
                    if group_shared_session:
                        # All users in the group share the same session
                        session_id = group_id
                    else:
                        # Check group-specific whitelist (legacy behavior)
                        group_chat_in_one_session = conf().get("group_chat_in_one_session", [])
                        # Person and group: the bare person id is also their
                        # private chat (DingTalk), which must stay out of the group.
                        session_id = f"{cmsg.actual_user_id}:{group_id}"
                        if any(
                            [
                                group_name in group_chat_in_one_session,
                                "ALL_GROUP" in group_chat_in_one_session,
                            ]
                        ):
                            session_id = group_id
                else:
                    logger.debug(f"No need reply, groupName not in whitelist, group_name={group_name}")
                    return None
                context["session_id"] = session_id
                context["receiver"] = group_id
            else:
                context["session_id"] = cmsg.other_user_id
                context["receiver"] = cmsg.other_user_id
            e_context = PluginManager().emit_event(EventContext(Event.ON_RECEIVE_MESSAGE, {"channel": self, "context": context}))
            context = e_context["context"]
            if e_context.is_pass() or context is None:
                return context
            if cmsg.from_user_id == self.user_id and not config.get("trigger_by_self", True):
                logger.debug("[chat_channel]self message skipped")
                return None

        # 消息内容匹配过程，并处理content
        if ctype == ContextType.TEXT:
            if first_in and "」\n- - - - - - -" in content:  # 初次匹配 过滤引用消息
                logger.debug(content)
                logger.debug("[chat_channel]reference query skipped")
                return None

            nick_name_black_list = conf().get("nick_name_black_list", [])
            if context.get("isgroup", False):  # 群聊
                # 校验关键字
                match_prefix = check_prefix(content, conf().get("group_chat_prefix"))
                match_contain = check_contain(content, conf().get("group_chat_keyword"))
                flag = False
                if context["msg"].to_user_id != context["msg"].actual_user_id:
                    if match_prefix is not None or match_contain is not None:
                        flag = True
                        if match_prefix:
                            content = content.replace(match_prefix, "", 1).strip()
                    if context["msg"].is_at:
                        nick_name = context["msg"].actual_user_nickname
                        if nick_name and nick_name in nick_name_black_list:
                            # 黑名单过滤
                            logger.warning(f"[chat_channel] Nickname {nick_name} in blacklist, ignore")
                            return None

                        logger.info("[chat_channel]receive group at")
                        if not conf().get("group_at_off", False):
                            flag = True
                        self.name = self.name if self.name is not None else ""  # 部分渠道self.name可能没有赋值
                        pattern = f"@{re.escape(self.name)}(\u2005|\u0020)"
                        subtract_res = re.sub(pattern, r"", content)
                        if isinstance(context["msg"].at_list, list):
                            for at in context["msg"].at_list:
                                pattern = f"@{re.escape(at)}(\u2005|\u0020)"
                                subtract_res = re.sub(pattern, r"", subtract_res)
                        if subtract_res == content and context["msg"].self_display_name:
                            # 前缀移除后没有变化，使用群昵称再次移除
                            pattern = f"@{re.escape(context['msg'].self_display_name)}(\u2005|\u0020)"
                            subtract_res = re.sub(pattern, r"", content)
                        content = subtract_res
                if not flag:
                    if context["origin_ctype"] == ContextType.VOICE:
                        logger.info("[chat_channel]receive group voice, but checkprefix didn't match")
                    return None
            else:  # 单聊
                nick_name = context["msg"].from_user_nickname
                if nick_name and nick_name in nick_name_black_list:
                    # 黑名单过滤
                    logger.warning(f"[chat_channel] Nickname '{nick_name}' in blacklist, ignore")
                    return None

                # An empty or null list means no prefix is required; the web
                # channel already adds none to the message in that case.
                match_prefix = check_prefix(content, conf().get("single_chat_prefix") or [""])
                if match_prefix is not None:  # 判断如果匹配到自定义前缀，则返回过滤掉前缀+空格后的内容
                    content = content.replace(match_prefix, "", 1).strip()
                elif context["origin_ctype"] == ContextType.VOICE:  # 如果源消息是私聊的语音消息，允许不匹配前缀，放宽条件
                    pass
                else:
                    logger.info("[chat_channel]receive single chat msg, but checkprefix didn't match")
                    return None
            content = content.strip()
            img_match_prefix = check_prefix(content, conf().get("image_create_prefix",[""]))
            if img_match_prefix:
                content = content.replace(img_match_prefix, "", 1)
                context.type = ContextType.IMAGE_CREATE
            else:
                context.type = ContextType.TEXT
            context.content = content.strip()
            if "desire_rtype" not in context and conf().get("always_reply_voice") and ReplyType.VOICE not in self.NOT_SUPPORT_REPLYTYPE:
                context["desire_rtype"] = ReplyType.VOICE
        elif context.type == ContextType.VOICE:
            # Voice input replies with voice when either voice_reply_voice
            # (mirror voice) or the global always_reply_voice toggle is on.
            if (
                "desire_rtype" not in context
                and (conf().get("voice_reply_voice") or conf().get("always_reply_voice"))
                and ReplyType.VOICE not in self.NOT_SUPPORT_REPLYTYPE
            ):
                context["desire_rtype"] = ReplyType.VOICE
        return context

    def _handle(self, context: Context):
        if context is None or not context.content:
            return
        # The single point where an inbound message is bound to an identity.
        # Everything below reads it from the ambient context instead of being
        # handed a workspace path.
        if "resolved_access" in context:
            # Already resolved, and counted, by produce().
            access = context["resolved_access"]
            del context["resolved_access"]
        else:
            access = contacts.resolve(context, self)
        context["access"] = access
        # Task numbers the turn's tools touch.
        context["task_refs"] = set()
        with use_identity(self._identity_for(context)), contacts.use_access(access):
            logger.debug("[chat_channel] handling context: {}".format(context))
            # reply的构建步骤
            with _running_for(context):
                reply = self._generate_reply(context)

            logger.debug("[chat_channel] decorating reply: {}".format(reply))

            # reply的包装步骤
            if reply and reply.content:
                reply = self._decorate_reply(context, reply)

                # Looked up first: a channel may send the reply differently
                # when buttons are to go under it.
                reminders = self._pending_reminders(context, reply)
                if reminders:
                    context["approval_reminders"] = reminders

                # reply的发送步骤
                self._send_reply(context, reply)
                self._remind_approvals(context, reminders)

    def _pending_reminders(self, context: Context, reply: Reply) -> list:
        """The pending approvals this reply is about."""
        access = context.get("access")
        channel_type = context.get("channel_type") or ""
        # The console adds its own blocks under its replies.
        if (channel_type in ("", "web", "task", "terminal", "openai_api", "agent")
                or context.get("is_task") or context.get("is_scheduled_task")
                or (access is not None and (access.reply is not None or access.role == contacts.GUEST))):
            return []
        try:
            from agent.task import reminder

            texts = [
                reply.content if reply.type == ReplyType.TEXT else context.get("voice_reply_text"),
                context.content if context.type == ContextType.TEXT else "",
                getattr(context.get("msg"), "quoted_content", ""),
            ]
            return reminder.pending_for_reply(
                texts, context.get("task_refs") or (), channel_type,
                str(context.get("receiver") or ""), str(context.get("instance_id") or ""))
        except Exception as e:
            logger.warning(f"[chat_channel] Approval reminder failed: {e}")
            return []

    def _remind_approvals(self, context: Context, reminders: list) -> None:
        """Put the buttons of each pending approval under the reply."""
        if not reminders:
            return
        try:
            from agent.task import reminder
            from agent.task.origin import origin_from_context

            attach = getattr(self, "attach_approval", None)
            sender = getattr(self, "send_approval_card", None)
            for approval, task, place in reminders:
                if attach and attach(context, approval, task):
                    continue
                # Quote what was just asked, and do not mention anyone again.
                place = dict(place, quote=origin_from_context(context).get("quote"), mentions=[])
                if sender and sender(approval, task, place, brief=True):
                    continue
                plain = Context(ContextType.TEXT, context.content, kwargs=dict(context.kwargs))
                plain["feishu_streamed"] = False
                self._send(Reply(ReplyType.TEXT, reminder.reply_line(approval, task)), plain)
        except Exception as e:
            logger.warning(f"[chat_channel] Approval reminder failed: {e}")

    def _identity_for(self, context: Context) -> RuntimeIdentity:
        """Resolve who this message is for.

        ``produce`` already routed the context, so the agent is read back here
        rather than resolved twice. Without this the bridge would serve the
        bound Agent while workspace paths still resolved to the default one.
        """
        return RuntimeIdentity(
            agent_id=context.get("agent_id"),
            session_id=context.get("session_id"),
        )

    def _plugin_info(self, context: Context) -> dict:
        return {
            "channel_type": context.get("channel_type") or getattr(self, "channel_type", None),
            "session_id": context.get("session_id"),
            "is_group": bool(context.get("isgroup", False)),
            "context": context,
        }

    def _generate_reply(self, context: Context, reply: Reply = Reply()) -> Reply:
        # Before any plugin or command: guests must not reach the owner's.
        access = context.get("access")
        if access is not None:
            if access.reply is not None:
                return Reply(ReplyType.TEXT, access.reply)
            if access.role == contacts.BLOCKED:
                logger.info(f"[chat_channel] {access.sender_id or 'An unknown sender'} is not an admin of "
                            f"{access.instance_id}, which only answers its admins; message ignored")
                return Reply()
            if access.role == contacts.GUEST:
                if context.type != ContextType.TEXT:
                    logger.info(f"[chat_channel] Guest {access.sender_id} on {access.instance_id} sent a "
                                f"{context.type.name} message; guests can only send text, ignored")
                    return Reply()
                return contacts.answer_as_guest(context, access) or Reply()
        if context.type == ContextType.TEXT and isinstance(context.content, str):
            from agent import plugin
            handled = plugin.on_message(context.content, **self._plugin_info(context))
            if handled["reply"] is not None:
                return Reply(ReplyType.TEXT, handled["reply"])
            context.content = handled["text"]
        e_context = PluginManager().emit_event(
            EventContext(
                Event.ON_HANDLE_CONTEXT,
                {"channel": self, "context": context, "reply": reply},
            )
        )
        reply = e_context["reply"]
        if not e_context.is_pass():
            logger.debug("[chat_channel] type={}, content={}".format(context.type, context.content))
            if context.type == ContextType.TEXT or context.type == ContextType.IMAGE_CREATE:  # 文字和图片消息
                context["channel"] = e_context["channel"]
                reply = (self._forward_task_reply(context)
                         or super().build_reply_content(context.content, context))
            elif context.type == ContextType.VOICE:  # 语音消息
                cmsg = context["msg"]
                cmsg.prepare()
                file_path = context.content
                wav_path = os.path.splitext(file_path)[0] + ".wav"
                try:
                    any_to_wav(file_path, wav_path)
                except Exception as e:  # 转换失败，直接使用mp3，对于某些api，mp3也可以识别
                    logger.warning("[chat_channel]any to wav error, use raw path. " + str(e))
                    # pydub creates wav_path before ffmpeg runs, so keep it for cleanup.
                    stt_path = file_path
                else:
                    stt_path = wav_path
                # 语音识别
                reply = self._safe_voice_to_text(stt_path)
                if reply is None:
                    reply = Reply(ReplyType.ERROR, "语音识别失败，请重试或发送文字消息")
                try:
                    if reply.type == ReplyType.TEXT:
                        new_context = self._compose_context(ContextType.TEXT, reply.content, **context.kwargs)
                        if not new_context:
                            return
                        # A channel's own _compose_context may derive another
                        # session id; the transcript belongs to the conversation
                        # the voice message was queued under.
                        if context.get("session_id"):
                            new_context["session_id"] = context["session_id"]
                        voice_url = self._keep_recording(file_path, stt_path, new_context)
                        if voice_url:
                            new_context["voice_url"] = voice_url
                finally:
                    # Remove each temp file independently so one failure doesn't skip the other.
                    for path in {file_path, wav_path}:
                        try:
                            os.remove(path)
                        except Exception:
                            pass

                if reply.type == ReplyType.TEXT:
                    reply = self._generate_reply(new_context)
            elif context.type == ContextType.IMAGE:  # 图片消息，当前仅做下载保存到本地的逻辑
                memory.USER_IMAGE_CACHE[context["session_id"]] = {
                    "path": context.content,
                    "msg": context.get("msg")
                }
            elif context.type == ContextType.SHARING:  # 分享信息，当前无默认逻辑
                pass
            elif context.type == ContextType.FUNCTION or context.type == ContextType.FILE:  # 文件消息及函数调用等，当前无默认逻辑
                pass
            else:
                logger.warning("[chat_channel] unknown context type: {}".format(context.type))
                return
        return reply

    @staticmethod
    def _keep_recording(path, decoded_path, context) -> str:
        """Keep a voice message for playback in the conversation; "" when it cannot be."""
        try:
            from bridge.bridge import Bridge
            from voice import recordings
            agent_id = Bridge().get_agent_bridge().route_context(context)
            return recordings.keep(path, decoded_path, agent_id)
        except Exception as e:
            logger.warning(f"[chat_channel] could not keep the voice message: {e}")
            return ""

    def _safe_text_to_voice(self, text):
        """Synthesise ``text`` into a voice Reply, or ``None`` when TTS is unusable.

        ``build_text_to_voice`` is not failure-safe: an unknown vendor raises
        from the voice factory and custom vendors answer ERROR when their
        endpoint/model is misconfigured. Unprotected, the exception reaches
        ``_fail_callback`` (log only) and the user loses the turn, and the
        ERROR Reply replaces the answer with a generic error.
        ``_safe_voice_to_text`` guards the STT side of the same turn; TTS
        should too.
        """
        try:
            voice_reply = super().build_text_to_voice(text)
        except Exception as e:
            logger.warning("[chat_channel] build_text_to_voice error, fallback to text: " + str(e))
            return None
        if voice_reply is None or voice_reply.type != ReplyType.VOICE:
            bad_type = getattr(voice_reply, "type", None)
            logger.warning("[chat_channel] build_text_to_voice returned {}, fallback to text".format(bad_type))
            return None
        return voice_reply

    def _safe_voice_to_text(self, wav_path):
        """Transcribe ``wav_path`` into a Reply, or ``None`` when STT is unusable.

        ``build_voice_to_text`` is not failure-safe either: an unknown vendor
        raises from the voice factory, several vendors (edge, elevenlabs)
        answer ``None`` because their ``voiceToText`` is an unimplemented
        no-op, and a vendor network error escapes. Unprotected, the exception
        reached ``_fail_callback`` (log only) and the user lost the turn, and a
        ``None`` answer crashed on ``reply.type``. ``_safe_text_to_voice``
        guards the TTS side of the same turn; this guards its sibling.
        """
        try:
            reply = super().build_voice_to_text(wav_path)
        except Exception as e:
            logger.warning("[chat_channel] build_voice_to_text error: " + str(e))
            return None
        if reply is None:
            logger.warning("[chat_channel] build_voice_to_text returned None")
            return None
        return reply

    def _decorate_reply(self, context: Context, reply: Reply) -> Reply:
        if reply and reply.type:
            from agent import plugin
            reply = plugin.render_reply(reply, **self._plugin_info(context))
            e_context = PluginManager().emit_event(
                EventContext(
                    Event.ON_DECORATE_REPLY,
                    {"channel": self, "context": context, "reply": reply},
                )
            )
            reply = e_context["reply"]
            desire_rtype = context.get("desire_rtype")
            if not e_context.is_pass() and reply and reply.type:
                if reply.type in self.NOT_SUPPORT_REPLYTYPE:
                    unsupported_type = reply.type
                    logger.error("[chat_channel]reply type not support: " + str(unsupported_type))
                    reply.type = ReplyType.ERROR
                    reply.content = _t("不支持发送的消息类型: ", "Unsupported message type: ") + str(unsupported_type)

                if reply.type == ReplyType.TEXT:
                    reply_text = reply.content
                    if desire_rtype == ReplyType.VOICE and ReplyType.VOICE not in self.NOT_SUPPORT_REPLYTYPE:
                        voice_reply = self._safe_text_to_voice(reply.content)
                        if voice_reply is not None:
                            # Preserve original text for the "text-then-voice" pattern in _send_reply.
                            context["voice_reply_text"] = reply.content
                            return self._decorate_reply(context, voice_reply)
                        # TTS unusable: fall through so the answer is still
                        # delivered as text instead of losing the turn.
                    if context.get("isgroup", False):
                        if not context.get("no_need_at", False):
                            reply_text = "@" + context["msg"].actual_user_nickname + "\n" + reply_text.strip()
                        reply_text = conf().get("group_chat_reply_prefix", "") + reply_text + conf().get("group_chat_reply_suffix", "")
                    else:
                        reply_text = conf().get("single_chat_reply_prefix", "") + reply_text + conf().get("single_chat_reply_suffix", "")
                    reply.content = reply_text
                elif reply.type == ReplyType.ERROR or reply.type == ReplyType.INFO:
                    reply.content = "[" + str(reply.type) + "]\n" + reply.content
                elif reply.type == ReplyType.IMAGE_URL or reply.type == ReplyType.VOICE or reply.type == ReplyType.IMAGE or reply.type == ReplyType.FILE or reply.type == ReplyType.VIDEO or reply.type == ReplyType.VIDEO_URL:
                    pass
                else:
                    logger.error("[chat_channel] unknown reply type: {}".format(reply.type))
                    return
            if reply and desire_rtype and desire_rtype != reply.type and reply.type not in [ReplyType.ERROR, ReplyType.INFO]:
                logger.warning("[chat_channel] desire_rtype: {}, but reply type: {}".format(context.get("desire_rtype"), reply.type))
            return reply

    def _send_reply(self, context: Context, reply: Reply):
        if reply and reply.type:
            e_context = PluginManager().emit_event(
                EventContext(
                    Event.ON_SEND_REPLY,
                    {"channel": self, "context": context, "reply": reply},
                )
            )
            reply = e_context["reply"]
            if not e_context.is_pass() and reply and reply.type:
                logger.debug("[chat_channel] sending reply: {}, context: {}".format(reply, context))
                
                # 如果是文本回复，尝试提取并发送图片
                # Web channel renders images/videos inline via renderMarkdown,
                # so skip the extract-and-send step to avoid duplicate media.
                # A guest's text never names host files: its files come as replies.
                access = context.get("access")
                is_guest = access is not None and access.role == contacts.GUEST
                if reply.type == ReplyType.TEXT and context.get("channel_type") != "web" and not is_guest:
                    self._extract_and_send_images(reply, context)
                elif reply.type == ReplyType.TEXT:
                    self._send(reply, context)
                # 如果是图片回复但带有文本内容，先发文本再发图片
                elif reply.type == ReplyType.IMAGE_URL and hasattr(reply, 'text_content') and reply.text_content:
                    # 先发送文本
                    text_reply = Reply(ReplyType.TEXT, reply.text_content)
                    self._send(text_reply, context)
                    # 短暂延迟后发送图片
                    time.sleep(0.3)
                    # The caption is already out; DingTalk and QQ would send it again.
                    image_reply = copy.copy(reply)
                    image_reply.text_content = None
                    self._send(image_reply, context)
                # Send text bubble before voice, unless channel already streamed
                # the text (feishu) or natively renders STT under the voice (wechatcom).
                elif reply.type == ReplyType.VOICE and context.get("voice_reply_text") \
                        and not context.get("feishu_streamed") \
                        and context.get("channel_type") not in ("wechatcom_app",):
                    text_reply = Reply(ReplyType.TEXT, context.get("voice_reply_text"))
                    self._send(text_reply, context)
                    time.sleep(0.3)
                    self._send(reply, context)
                else:
                    self._send(reply, context)

                # One agent turn can produce several files (e.g. a web page plus
                # a document). Only the first rides in `reply`; the rest follow
                # as their own messages so none are silently dropped.
                for extra in getattr(reply, "extra_replies", None) or []:
                    time.sleep(0.3)
                    logger.debug("[chat_channel] sending extra reply: {}".format(extra))
                    self._send(extra, context)

    def _extract_and_send_images(self, reply: Reply, context: Context):
        """
        从文本回复中提取图片/视频URL并单独发送
        支持格式：[图片: /path/to/image.png], [视频: /path/to/video.mp4], ![](url), <img src="url">
        最多发送5个媒体文件
        """
        content = _without_code(reply.content)
        media_items = []  # [(url, type), ...]
        
        # 正则提取各种格式的媒体URL
        patterns = [
            (r'\[图片:\s*([^\]]+)\]', 'image'),   # [图片: /path/to/image.png]
            (r'\[视频:\s*([^\]]+)\]', 'video'),   # [视频: /path/to/video.mp4]
            (r'!\[.*?\]\(([^\)]+)\)', 'image'),   # ![alt](url) - 默认图片
            (r'<img[^>]+src=["\']([^"\']+)["\']', 'image'),  # <img src="url">
            (r'<video[^>]+src=["\']([^"\']+)["\']', 'video'),  # <video src="url">
            (rf'https?://{_BARE_URL_CHARS}+\.(?:jpg|jpeg|png|gif|webp){_URL_SUFFIX}', 'image'),  # 直接的图片URL
            (rf'https?://{_BARE_URL_CHARS}+\.(?:mp4|avi|mov|wmv|flv){_URL_SUFFIX}', 'video'),  # 直接的视频URL
        ]
        
        for pattern, media_type in patterns:
            matches = re.findall(pattern, content, re.IGNORECASE)
            for match in matches:
                # Markdown has no video syntax: ![](clip.mp4) is a video, not an image.
                ext = os.path.splitext(re.split(r'[?#]', match)[0])[1].lower()
                media_items.append((match, _MEDIA_TYPES.get(ext, media_type)))
        
        # 去重（保持顺序）并限制最多5个
        # By URL and type: ![](play?file=clip.mp4&t=1) matches as an image and as a video.
        media_items = list(dict.fromkeys(media_items))[:5]
        
        if media_items:
            logger.info(f"[chat_channel] Extracted {len(media_items)} media item(s) from reply")
            
            # Send text first (the frontend will embed video players via renderMarkdown).
            logger.info(f"[chat_channel] Sending text content before media: {reply.content[:100]}...")
            self._send(reply, context)
            logger.info(f"[chat_channel] Text sent, now sending {len(media_items)} media item(s)")
            
            for i, (url, media_type) in enumerate(media_items):
                try:
                    # Determine whether it is a remote URL or a local file.
                    if url.startswith(('http://', 'https://')):
                        if media_type == 'video':
                            media_reply = Reply(ReplyType.VIDEO_URL, url)
                            media_reply.file_name = os.path.basename(re.split(r'[?#]', url)[0])
                        else:
                            media_reply = Reply(ReplyType.IMAGE_URL, url)
                    elif os.path.exists(url):
                        if media_type == 'video':
                            media_reply = Reply(ReplyType.VIDEO, f"file://{url}")
                            media_reply.file_name = os.path.basename(url)
                        else:
                            media_reply = Reply(ReplyType.IMAGE_URL, f"file://{url}")
                    else:
                        logger.warning(f"[chat_channel] Media file not found or invalid URL: {url}")
                        continue
                    
                    if i > 0:
                        time.sleep(0.5)
                    self._send(media_reply, context)
                    logger.info(f"[chat_channel] Sent {media_type} {i+1}/{len(media_items)}: {url[:50]}...")
                    
                except Exception as e:
                    logger.error(f"[chat_channel] Failed to send {media_type} {url}: {e}")
        else:
            # 没有媒体文件，正常发送文本
                self._send(reply, context)

    def _send(self, reply: Reply, context: Context, retry_cnt=0):
        try:
            self.send(reply, context)
        except Exception as e:
            logger.error("[chat_channel] sendMsg error: {}".format(str(e)))
            if isinstance(e, (NotImplementedError, DeliveryUncertainError)):
                return
            logger.exception(e)
            if retry_cnt < 2:
                time.sleep(3 + 3 * retry_cnt)
                self._send(reply, context, retry_cnt + 1)

    def _success_callback(self, session_id, **kwargs):  # 线程正常结束时的回调函数
        logger.debug("Worker return success, session_id = {}".format(session_id))

    def _release_claim(self, context: Context, session_id: str) -> None:
        """Release the "a task is in flight for this conversation" marker.
        
        Normally cleared by the Future done-callback. Paths that answer without
        queueing (/cancel, /steer, a disabled agent) create no Future, and on a
        passive-reply channel a stale marker would ignore the user from then on.
        No-op for channels without such a marker.
        """
        release = getattr(self, "_release_passive_claim", None)
        if callable(release):
            release(context, session_id)

    def _fail_callback(self, session_id, exception, **kwargs):  # 线程异常结束时的回调函数
        logger.exception("Worker return exception: {}".format(exception))

    def _thread_pool_callback(self, session_id, **kwargs):
        def func(worker: Future):
            try:
                worker_exception = worker.exception()
                if worker_exception:
                    self._fail_callback(session_id, exception=worker_exception, **kwargs)
                else:
                    self._success_callback(session_id, **kwargs)
            except CancelledError:
                logger.info("Worker cancelled, session_id = {}".format(session_id))
            except Exception as e:
                logger.exception("Worker raise exception: {}".format(e))
            with self.lock:
                self.sessions[session_id][1].release()

        return func

    # Chat commands that must bypass the per-session serial queue,
    # otherwise /cancel would queue behind the task it tries to cancel.
    # Use /cancel (not /stop) to avoid colliding with `cow stop` CLI.
    _BYPASS_QUEUE_COMMANDS = ("/cancel",)

    def produce(self, context: Context):
        self.prepare_project_context(context)
        session_id = context["session_id"]
        try:
            from bridge.bridge import Bridge
            agent_bridge = Bridge().get_agent_bridge()
            agent_id = agent_bridge.route_context(context)
            queue_key = agent_bridge._cancel_key(
                agent_id, session_id, agent_bridge.agent_registry.default_agent_id
            )
        except AgentUnavailableError as e:
            # This conversation is bound to an agent that is off. Answering it
            # with the default agent would silently swap persona and memory, so
            # say so instead.
            logger.warning(f"[chat_channel] {e}")
            self._send_reply(context, Reply(
                ReplyType.TEXT,
                _t("该助手当前已停用，请联系管理员。",
                   "This assistant is currently disabled. Please contact an administrator."),
            ))
            self._release_claim(context, session_id)
            return
        except Exception as e:
            logger.warning(f"[chat_channel] Agent route failed, using default: {e}")
            agent_id = None
            queue_key = session_id

        # Fast path: /cancel must not enter the queue.
        if context.type == ContextType.TEXT and context.content:
            if self._handle_chat_command(context, session_id):
                self._release_claim(context, session_id)
                return

        with self.lock:
            if queue_key not in self.sessions:
                self.sessions[queue_key] = [
                    Dequeue(),
                    threading.BoundedSemaphore(conf().get("concurrency_in_session", 1)),
                ]
            if context.type == ContextType.TEXT and context.content.startswith("#"):
                self.sessions[queue_key][0].putleft(context)  # 优先处理管理命令
            else:
                self.sessions[queue_key][0].put(context)

    def _forward_task_reply(self, context: Context) -> Optional[Reply]:
        """The receipt for a reply quoting a task's notice that went to the
        task, or None when the agent should answer. Called after the access
        checks in ``_generate_reply``, so guests never get here."""
        quoted = str(getattr(context.get("msg"), "quoted_content", "") or "")
        if context.type != ContextType.TEXT or not quoted:
            return None
        try:
            from agent.members import member_of
            from agent.task.commands import try_forward
            from agent.task.overview import conversation_of

            text = try_forward(context.content, conversation_of(context),
                               quoted=quoted, member=member_of(context))
        except Exception as e:
            logger.warning(f"[chat_channel] Passing the reply to its task failed: {e}")
            return None
        return Reply(ReplyType.TEXT, text) if text else None

    def _handle_chat_command(self, context: Context, session_id: str) -> bool:
        """Act on /cancel, /steer or an approval reply without queueing it, as
        far as the sender may; False leaves the message to the normal path."""
        stripped = context.content.strip().lower()
        cancel = stripped in self._BYPASS_QUEUE_COMMANDS
        steer = bool(re.match(r"^/steer(?:\s|$)", stripped))
        if not (cancel or steer or self._is_approval_reply(context)):
            return False
        access = contacts.resolve(context, self)
        context["resolved_access"] = access
        scope = contacts.control_scope(access)
        if scope == contacts.CONTROL_NONE:
            return False
        if not (cancel or steer):
            may_decide = None
            if scope == contacts.CONTROL_OWN:
                def may_decide(approval):
                    return (contacts.started_by(approval.get("origin"), access)
                            or _is_approver(contacts.member_behind(context, self), approval))
            return self._handle_approval_reply(context, may_decide)
        if scope == contacts.CONTROL_OWN and not _started_every_run(
                context.get("agent_id"), session_id, access.sender_id):
            self._send_reply(context, Reply(ReplyType.TEXT, _t(
                "只有管理员或任务发起人可以执行这个操作。",
                "Only an admin or whoever started the task can do this.")))
        elif cancel:
            self._handle_cancel_command(context, session_id)
        else:
            instruction = context.content.strip()[len("/steer"):].strip()
            self._handle_steer_command(context, session_id, instruction)
        return True

    def may_cancel_runs(self, sender_id: str, is_group: bool, agent_id: str, session_id: str) -> bool:
        """For a channel that handles /cancel itself instead of through produce()."""
        access = contacts.access_of(self.channel_type, getattr(self, "instance_id", ""), str(sender_id), is_group)
        scope = contacts.control_scope(access)
        if scope == contacts.CONTROL_OWN:
            return _started_every_run(agent_id, session_id, access.sender_id)
        return scope == contacts.CONTROL_ANY

    def _is_approval_reply(self, context: Context) -> bool:
        try:
            from agent.task.commands import is_decision
            return is_decision(context.content, str(getattr(context.get("msg"), "quoted_content", "") or ""))
        except Exception as e:
            logger.warning(f"[chat_channel] Approval reply check failed: {e}")
            return False

    def _handle_approval_reply(self, context: Context, may_decide=None) -> bool:
        """Settle an approval answered by chat ("通过 5"); True when handled."""
        try:
            from agent.task.commands import try_handle
            is_group = bool(context.get("isgroup", False))
            text = try_handle(
                context.content,
                context.get("channel_type") or "",
                str(context.get("receiver") or ""),
                quoted=str(getattr(context.get("msg"), "quoted_content", "") or ""),
                member=contacts.member_behind(context, self),
                is_group=is_group,
                may_decide=may_decide,
            )
        except Exception as e:
            logger.warning(f"[chat_channel] Approval reply check failed: {e}")
            return False
        if text is None:
            return False
        self._send_reply(context, Reply(ReplyType.TEXT, text))
        return True

    def _handle_cancel_command(self, context: Context, session_id: str) -> None:
        """Cancel any in-flight agent run for *session_id* and reply inline.

        Runs synchronously on the caller's thread. Reply is sent through
        _send_reply so plugins (e.g. logging) still observe it.
        """
        try:
            from agent.protocol import get_cancel_registry
            from bridge.reply import Reply, ReplyType

            from bridge.bridge import Bridge
            agent_bridge = Bridge().get_agent_bridge()
            agent_id = agent_bridge.route_context(context)
            scoped_session_id = agent_bridge._cancel_key(
                agent_id, session_id, agent_bridge.agent_registry.default_agent_id
            )
            cancelled = get_cancel_registry().cancel_session(scoped_session_id)
            text = (
                _t("🛑 已中止", "🛑 Cancelled")
                if cancelled > 0
                else _t("当前没有可中止的任务。", "Nothing to cancel.")
            )
            logger.info(
                f"[chat_channel] /cancel fast-path: session={session_id}, cancelled={cancelled}"
            )
            self._send_reply(context, Reply(ReplyType.TEXT, text))
        except Exception as e:
            logger.warning(f"[chat_channel] /cancel fast-path failed: {e}")

    def _handle_steer_command(
        self,
        context: Context,
        session_id: str,
        instruction: str,
    ) -> None:
        """Send explicit guidance to the active run without queueing it."""
        try:
            from agent.protocol import SteerStatus
            from bridge.bridge import Bridge

            agent_bridge = Bridge().get_agent_bridge()
            result = agent_bridge.steer_session(
                session_id, instruction, agent_bridge.route_context(context)
            )
            messages = {
                SteerStatus.ACCEPTED: _t(
                    "↪️ 已引导当前任务。", "↪️ Active task redirected."
                ),
                SteerStatus.INACTIVE: _t(
                    "当前没有可引导的任务。", "No active task to steer."
                ),
                SteerStatus.CLOSING: _t(
                    "当前任务已结束，无法再引导。", "The active task is already finishing."
                ),
                SteerStatus.AMBIGUOUS: _t(
                    "当前会话有多个任务在运行，无法确定引导目标。",
                    "Multiple tasks are active in this session; the steering target is ambiguous.",
                ),
                SteerStatus.FULL: _t(
                    "引导指令过多，请等待当前任务处理后再试。",
                    "Too many steering updates are pending; try again after the agent processes them.",
                ),
                SteerStatus.INVALID: _t(
                    "用法：/steer <引导指令>", "Usage: /steer <instruction>"
                ),
            }
            text = messages[result.status]
            logger.info(
                f"[chat_channel] /steer fast-path: session={session_id}, "
                f"status={result.status.value}"
            )
            self._send_reply(context, Reply(ReplyType.TEXT, text))
        except Exception as e:
            logger.warning(f"[chat_channel] /steer fast-path failed: {e}")

    # 消费者函数，单独线程，用于从消息队列中取出消息并处理
    def consume(self):
        while True:
            with self.lock:
                session_ids = list(self.sessions.keys())
            for session_id in session_ids:
                # This is the only consumer this channel instance ever gets, so
                # an exception raised while looking at one session must not
                # escape: it would end the loop and stop message handling for
                # good, leaving the queues filling up behind a bot that looks
                # alive and stays silent. Log it and go on to the next session.
                try:
                    self._consume_session(session_id)
                except Exception as e:
                    logger.error(f"[chat_channel] consume session {session_id} failed: {e}")
            time.sleep(0.2)

    def _consume_session(self, session_id):
        """Dispatch one pending context of *session_id*, or retire the session."""
        with self.lock:
            context_queue, semaphore = self.sessions[session_id]
        if not semaphore.acquire(blocking=False):  # 等线程处理完毕才能删除
            return
        if not context_queue.empty():
            # A recall may have removed the last item since empty(). Take
            # from the current queue under the same lock as cancel_message
            # so we never race its drain and requeue, or wait for a refill.
            try:
                with self.lock:
                    context = self.sessions[session_id][0].get_nowait()
            except Empty:
                semaphore.release()
                return
            logger.debug("[chat_channel] consume context: {}".format(context))
            try:
                future: Future = handler_pool.submit(self._handle, context)
            except Exception:
                # The done callback is what releases the slot; without a future it never runs.
                semaphore.release()
                raise
            future.add_done_callback(self._thread_pool_callback(session_id, context=context))
            with self.lock:
                if session_id not in self.futures:
                    self.futures[session_id] = []
                self.futures[session_id].append(future)
        elif semaphore._initial_value == semaphore._value + 1:  # 除了当前，没有任务再申请到信号量，说明所有任务都处理完毕
            with self.lock:
                # The empty() check above ran without the lock, so produce()
                # may have filed a message since then (cancel_session() may
                # also have swapped in a new queue). Retiring the session now
                # would drop that message unanswered; dispatch it next tick.
                refilled = not self.sessions[session_id][0].empty()
                # futures[session_id] only exists once a context was submitted,
                # so a session that never got one has no entry here.
                pending = [t for t in self.futures.get(session_id, []) if not t.done()]
                if refilled:
                    pass
                elif pending:
                    # Tasks are still running, so keep the session and let the
                    # next tick look again instead of dropping their handles.
                    self.futures[session_id] = pending
                    logger.warning(
                        f"[chat_channel] session {session_id} still has {len(pending)} "
                        f"running task(s), keeping it queued"
                    )
                else:
                    self.futures.pop(session_id, None)
                    del self.sessions[session_id]
            if refilled or pending:
                semaphore.release()
        else:
            semaphore.release()

    def _queue_key(self, session_id: str, agent_id: str = None) -> str:
        """Return the key produce() filed this session's queue under.

        Session ids are only unique within one Agent, so produce() namespaces
        them; a cancel that searches with the bare id finds no queue and leaves
        the queued messages running under an Agent the caller just reset.
        """
        try:
            from bridge.bridge import Bridge
            return Bridge().get_agent_bridge().scoped_session_key(session_id, agent_id)
        except Exception as e:
            logger.warning(
                "[chat_channel] Agent scope unavailable for {}, cancelling by bare id: {}".format(
                    session_id, e)
            )
            return session_id

    def cancel_message(self, session_id: str, message_id: str, agent_id: str = None):
        """Cancel one channel message without disturbing later queued work.

        Queued contexts are matched by their original channel message ID. An
        in-flight agent run is cancelled through the per-request token that the
        channel placed on the context before dispatch. ``agent_id`` is the Agent
        produce() routed the turn to, which decides where the queue is filed.
        """
        removed = 0
        queue_key = self._queue_key(session_id, agent_id)
        with self.lock:
            session = self.sessions.get(queue_key)
            if session is not None:
                context_queue = session[0]
                kept = []
                for _ in range(context_queue.qsize()):
                    context = context_queue.get_nowait()
                    context_queue.task_done()
                    message = context.get("msg") if context is not None else None
                    # Channels key a message by its msg_id; the web channel's
                    # handle for a turn (what its Stop button sends) is the
                    # request_id on the context.
                    if (
                        getattr(message, "msg_id", None) == message_id
                        or (context is not None and context.get("request_id") == message_id)
                    ):
                        removed += 1
                    else:
                        kept.append(context)
                for context in kept:
                    context_queue.put(context)

        from agent.protocol import get_cancel_registry

        active = get_cancel_registry().cancel_request(message_id)
        logger.info(
            "[chat_channel] message recall: session=%s, message=%s, queued=%s, active=%s",
            session_id,
            message_id,
            removed,
            active,
        )
        return removed, active

    @staticmethod
    def _cancel_futures(futures):
        # Call outside self.lock: cancelling a pending future runs its done
        # callback right here, and that callback takes self.lock.
        for future in futures:
            future.cancel()

    # 取消session_id对应的所有任务，只能取消排队的消息和已提交线程池但未执行的任务
    def cancel_session(self, session_id, agent_id: str = None):
        queue_key = self._queue_key(session_id, agent_id)
        pending = []
        with self.lock:
            if queue_key in self.sessions:
                # futures[queue_key] is only created in consume() when a task is
                # dispatched, so it may be absent if cancel happens right after
                # produce() but before the first dispatch. Default to [].
                pending = list(self.futures.get(queue_key, []))
                cnt = self.sessions[queue_key][0].qsize()
                if cnt > 0:
                    logger.info("Cancel {} messages in session {}".format(cnt, session_id))
                self.sessions[queue_key][0] = Dequeue()
        self._cancel_futures(pending)

    def cancel_all_session(self):
        pending = []
        with self.lock:
            for session_id in self.sessions:
                pending.extend(self.futures.get(session_id, []))
                cnt = self.sessions[session_id][0].qsize()
                if cnt > 0:
                    logger.info("Cancel {} messages in session {}".format(cnt, session_id))
                self.sessions[session_id][0] = Dequeue()
        self._cancel_futures(pending)


def check_prefix(content, prefix_list):
    if not prefix_list:
        return None
    for prefix in prefix_list:
        if content.startswith(prefix):
            return prefix
    return None


def check_contain(content, keyword_list):
    if not keyword_list:
        return None
    for ky in keyword_list:
        if content.find(ky) != -1:
            return True
    return None
