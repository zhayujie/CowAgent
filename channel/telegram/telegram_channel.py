"""
Telegram channel via Bot API (long polling mode).

Features:
- Single chat & group chat (text / photo / voice / video / document)
- Group trigger: @mention or reply-to-bot (configurable)
- /cancel fast-path matches Web channel behaviour
- Auto-register bot commands menu on startup (mirrors Web slash menu)
- Optional HTTP/SOCKS5 proxy support for restricted networks

Implementation note:
    python-telegram-bot is async-first. We run the bot inside a dedicated
    thread with its own asyncio loop so the rest of cow (which is sync)
    stays untouched. Inbound updates are dispatched onto cow's existing
    sync ChatChannel.produce() pipeline; outbound send() schedules
    coroutines back onto that loop via asyncio.run_coroutine_threadsafe.
"""

import asyncio
import concurrent.futures
import copy
import os
import re
import threading
from urllib.parse import urlparse

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel, check_prefix
from channel.chat_message import safe_filename
from channel.telegram.telegram_markdown import CAPTION_LIMIT, to_telegram_html
from channel.telegram.telegram_message import TelegramMessage
from common import state_dir
from common.expired_dict import ExpiredDict
from common.log import logger
from common.markdown_fence import split_markdown
from common.media_download import MAX_FILE_BYTES, download_to_file, remove_download
from common.singleton import singleton
from config import conf

# send() runs on the shared reply thread; a stalled download must not block it.
_MAX_REMOTE_FILE_SECONDS = 300

# Bot command menu, aligned with Web slash commands.
# Top-level commands only; sub-commands are entered with a space (e.g. "/skill list").
TELEGRAM_BOT_COMMANDS = [
    ("help", "Show command help"),
    ("status", "Show running status"),
    ("context", "View/clear conversation context (sub: clear)"),
    ("tasks", "List scheduled tasks for this chat"),
    ("skill", "Manage skills (list/search/install/...)"),
    ("memory", "Manage memory (sub: dream)"),
    ("knowledge", "Manage knowledge base (list/on/off)"),
    ("config", "Show current config"),
    ("cancel", "Cancel running agent task"),
    ("steer", "Guide the running agent task"),
    ("logs", "Show recent logs"),
    ("version", "Show version"),
]


@singleton
class TelegramChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = []

    def __init__(self):
        super().__init__()
        self.bot_token = ""
        self.bot_username = ""  # used for @-mention matching
        self._bot = None
        self._application = None
        self._loop = None
        self._loop_thread = None
        self._stop_event = threading.Event()
        # Idempotent dedup; TG occasionally redelivers the same update on flaky networks
        self._received_msgs = ExpiredDict(60 * 60 * 1)

        # Disable group whitelist / prefix checks (we handle triggering ourselves
        # in _should_reply_in_group), aligned with feishu / wecom_bot channels.
        conf()["group_name_white_list"] = ["ALL_GROUP"]
        conf()["single_chat_prefix"] = [""]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def startup(self):
        self.bot_token = self.cfg("telegram_token", "")
        if not self.bot_token:
            err = "[Telegram] telegram_token is required"
            logger.error(err)
            self.report_startup_error(err)
            return

        try:
            from telegram.ext import (
                Application,
                MessageHandler,
                CommandHandler,
                filters,
            )
        except ImportError:
            err = (
                "[Telegram] python-telegram-bot is not installed. "
                "Run: pip install python-telegram-bot"
            )
            logger.error(err)
            self.report_startup_error(err)
            return

        # Run the asyncio event loop in a dedicated thread so the sync cow body
        # is untouched.
        self._loop = asyncio.new_event_loop()

        def _run_loop():
            asyncio.set_event_loop(self._loop)
            try:
                self._loop.run_until_complete(self._async_main(Application, MessageHandler, CommandHandler, filters))
            except Exception as e:
                logger.error(f"[Telegram] event loop crashed: {e}", exc_info=True)
                self.report_startup_error(str(e))
            finally:
                try:
                    self._loop.close()
                except Exception:
                    pass
                logger.info("[Telegram] event loop exited")

        self._loop_thread = threading.Thread(target=_run_loop, daemon=True, name="telegram-loop")
        self._loop_thread.start()
        # Block startup() until the loop thread exits, matching other channels'
        # behaviour (startup is a blocking call).
        self._loop_thread.join()

    async def _async_main(self, Application, MessageHandler, CommandHandler, filters):
        """Build Application, register handlers, and run polling."""
        builder = Application.builder().token(self.bot_token)

        # Proxy: prefer telegram_proxy config, fall back to HTTPS_PROXY env var
        proxy_url = conf().get("telegram_proxy", "") or os.environ.get("HTTPS_PROXY", "")
        if proxy_url:
            try:
                builder = builder.proxy(proxy_url).get_updates_proxy(proxy_url)
                logger.info(f"[Telegram] using proxy: {proxy_url}")
            except Exception as e:
                logger.warning(f"[Telegram] proxy config failed, fallback to direct: {e}")

        # Media uploads (photo/voice/video/document) over a proxy can be slow,
        # bump read/write/connect/pool timeouts.
        builder = (
            builder
            .read_timeout(60)
            .write_timeout(120)
            .connect_timeout(30)
            .pool_timeout(30)
        )

        application = builder.build()
        self._application = application
        self._bot = application.bot

        # Fetch our own username (needed for @-mention matching in groups)
        try:
            me = await self._bot.get_me()
            self.bot_username = me.username or ""
            self.name = self.bot_username  # ChatChannel uses self.name to strip @-mention
            logger.info(f"[Telegram] Bot logged in as @{self.bot_username} (id={me.id})")
        except Exception as e:
            err = f"[Telegram] get_me failed: {e}"
            logger.error(err)
            self.report_startup_error(err)
            return

        # Register the command menu (failure is non-fatal)
        if conf().get("telegram_register_commands", True):
            try:
                from telegram import BotCommand
                cmds = [BotCommand(name, desc) for name, desc in TELEGRAM_BOT_COMMANDS]
                await self._bot.set_my_commands(cmds)
                logger.info(f"[Telegram] Registered {len(cmds)} bot commands")
            except Exception as e:
                logger.warning(f"[Telegram] set_my_commands failed: {e}")

        # Handlers:
        # 1) /cancel uses the fast-path
        application.add_handler(CommandHandler("cancel", self._on_cancel))
        # 2) Normal messages (text + media)
        application.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, self._on_message))
        # 3) Other slash commands are forwarded as plain text for the agent to handle
        application.add_handler(MessageHandler(filters.COMMAND, self._on_command_passthrough))

        # Start polling. drop_pending_updates avoids replaying backlog after restart.
        # Transient "Server disconnected" / RemoteProtocolError during get_updates
        # are common over proxies/flaky networks; PTB's network loop auto-retries,
        # so we only need to keep the noise down (see _quiet_polling_network_errors).
        self._quiet_polling_network_errors()
        logger.info("[Telegram] Starting long polling...")
        await application.initialize()
        await application.start()
        await application.updater.start_polling(
            drop_pending_updates=True,
            # Long-poll hold time on the server side; smaller value = reconnect more
            # often but each hung connection fails faster.
            timeout=30,
            # Retry forever on transient get_updates network errors instead of giving up.
            bootstrap_retries=-1,
        )
        self.report_startup_success()
        logger.info("[Telegram] ✅ Telegram bot ready, polling for updates")

        # Block until stop()
        try:
            while not self._stop_event.is_set():
                await asyncio.sleep(0.5)
        finally:
            try:
                await application.updater.stop()
                await application.stop()
                await application.shutdown()
            except Exception as e:
                logger.warning(f"[Telegram] shutdown error: {e}")

    @staticmethod
    def _quiet_polling_network_errors():
        """Downgrade PTB's noisy 'Exception happened while polling for updates' logs.

        These transient get_updates errors (RemoteProtocolError / NetworkError /
        TimedOut, typically over a proxy) are auto-retried by PTB's network loop,
        so logging the full traceback at ERROR is just noise. We attach a filter
        that drops these specific records while leaving real errors untouched.
        """
        import logging

        class _PollingNoiseFilter(logging.Filter):
            _NEEDLES = (
                "Exception happened while polling for updates",
                "Server disconnected without sending a response",
            )

            def filter(self, record: logging.LogRecord) -> bool:
                try:
                    msg = record.getMessage()
                except Exception:
                    return True
                if any(n in msg for n in self._NEEDLES):
                    # Keep a single-line breadcrumb at DEBUG, drop the traceback.
                    logger.debug(f"[Telegram] transient polling network error (auto-retrying): {msg.splitlines()[0]}")
                    return False
                return True

        noise_filter = _PollingNoiseFilter()
        for name in ("telegram.ext.Updater", "telegram.ext._updater", "telegram.ext"):
            logging.getLogger(name).addFilter(noise_filter)

    def stop(self):
        logger.info("[Telegram] stop() called")
        self._stop_event.set()
        if self._loop_thread and self._loop_thread.is_alive():
            try:
                self._loop_thread.join(timeout=10)
            except Exception:
                pass
        logger.info("[Telegram] stop() completed")

    # ------------------------------------------------------------------
    # Inbound: telegram update -> ChatMessage -> ChatChannel.produce
    # ------------------------------------------------------------------

    async def _on_cancel(self, update, _context):
        """Fast-path: /cancel calls cancel_session directly without going through agent."""
        try:
            from agent.protocol import get_cancel_registry
            session_id = self._compute_session_id(update)
            from bridge.bridge import Bridge
            agent_bridge = Bridge().get_agent_bridge()
            agent_id = agent_bridge.agent_router.resolve(
                explicit_agent_id=getattr(self, "bound_agent_id", "") or None,
            )
            scoped_session_id = agent_bridge._cancel_key(
                agent_id, session_id, agent_bridge.agent_registry.default_agent_id
            )
            cancelled = get_cancel_registry().cancel_session(scoped_session_id)
            text = "Current task cancelled." if cancelled else "No running task to cancel."
            await update.effective_message.reply_text(text)
            logger.info(f"[Telegram] /cancel session={session_id}, cancelled={cancelled}")
        except Exception as e:
            logger.error(f"[Telegram] /cancel error: {e}", exc_info=True)
            try:
                await update.effective_message.reply_text(f"⚠️ /cancel failed: {e}")
            except Exception:
                pass

    async def _on_command_passthrough(self, update, _context):
        """All non-/cancel commands fall through to plain message handling."""
        await self._on_message(update, _context)

    async def _on_message(self, update, _context):
        """Telegram update entry: parse message -> build ChatMessage -> produce()."""
        try:
            message = update.effective_message
            chat = update.effective_chat
            if not message or not chat:
                return

            # Idempotent dedup
            msg_uid = f"{chat.id}:{message.message_id}"
            if self._received_msgs.get(msg_uid):
                return
            self._received_msgs[msg_uid] = True

            is_group = chat.type in ("group", "supergroup")

            # Debug log: helpful when group messages are silently dropped
            if is_group:
                logger.debug(
                    f"[Telegram] group update received: chat_id={chat.id}, "
                    f"text={(message.text or message.caption or '')[:40]!r}, "
                    f"reply_to_bot={bool(message.reply_to_message and message.reply_to_message.from_user and message.reply_to_message.from_user.username == self.bot_username)}"
                )

            # Group trigger gate (silently drop if not triggered)
            if is_group and not self._should_reply_in_group(update):
                logger.debug(f"[Telegram] group message not triggered (need @{self.bot_username} or reply), skip")
                return

            # Parse message type + download media if needed.
            # Media messages with caption return both the local path and the caption text.
            ctype, content, caption = await self._parse_message(message)
            if ctype is None:
                logger.debug(f"[Telegram] unsupported message type, skip. msg={message}")
                return

            # Strip @bot mention for group text/caption
            if is_group and self.bot_username:
                if ctype == ContextType.TEXT and content:
                    content = self._strip_at_mention(content)
                if caption:
                    caption = self._strip_at_mention(caption)

            tg_msg = TelegramMessage(
                update,
                is_group=is_group,
                bot_username=self.bot_username,
                ctype=ctype,
                content=content,
            )
            tg_msg.is_at = is_group  # If we got here in a group, the bot is mentioned/replied

            # File cache: standalone media goes into cache, the next text query attaches them
            from channel.file_cache import get_file_cache
            file_cache = get_file_cache()
            session_id = self._compute_session_id(update)

            # Preserve provenance separately. A typed "[file: ...]" must never
            # give a sender permission to upload a local path.
            native_media = self._native_media_enabled(is_group)
            video = native_media and ctype == ContextType.FILE and (message.video or message.video_note)
            video_path = content if video and caption else None

            # Media + caption together: treat as a complete query and bypass the cache
            if ctype in (ContextType.IMAGE, ContextType.FILE) and caption:
                tag = "image" if ctype == ContextType.IMAGE else "file"
                merged_text = f"{caption}\n[{tag}: {content}]"
                tg_msg.ctype = ContextType.TEXT
                tg_msg.content = merged_text
                ctype = ContextType.TEXT
                logger.info(f"[Telegram] Media+caption merged for session {session_id}")
                # fallthrough to the TEXT branch below

            elif ctype == ContextType.IMAGE:
                file_cache.add(session_id, content, file_type="image")
                logger.info(f"[Telegram] Image cached for session {session_id}, waiting for query...")
                return
            elif ctype == ContextType.FILE:
                file_cache.add(session_id, content, file_type="file",
                               source="telegram_video" if video else None)
                logger.info(f"[Telegram] File cached for session {session_id}: {content}")
                return

            if ctype == ContextType.TEXT:
                cached_files = file_cache.pop(session_id)
                if cached_files:
                    # Mixed batches stay on the existing file path.
                    video_path = None
                    if (message.text and len(cached_files) == 1
                            and cached_files[0].get("source") == "telegram_video"):
                        video_path = cached_files[0]["path"]
                    refs = []
                    for fi in cached_files:
                        ftype = fi["type"]
                        tag = ftype if ftype in ("image", "video") else "file"
                        refs.append(f"[{tag}: {fi['path']}]")
                    tg_msg.content = (tg_msg.content or "") + "\n" + "\n".join(refs)
                    logger.info(f"[Telegram] Attached {len(cached_files)} cached file(s) to query")

            # Dispatch to cow main pipeline (reuses ChatChannel._compose_context routing)
            context = self._compose_context(
                tg_msg.ctype,
                tg_msg.content,
                isgroup=is_group,
                msg=tg_msg,
            )
            if context:
                context["session_id"] = session_id
                context["receiver"] = str(chat.id)
                if native_media and ctype == ContextType.VOICE:
                    context["audio_caption"] = caption
                elif video_path:
                    context["video_attachment"] = video_path
                context["telegram_chat_id"] = chat.id
                context["telegram_reply_to_msg_id"] = message.message_id if is_group else None
                from agent.team_addressing import stamp_speaker_from_channel
                stamp_speaker_from_channel(self, context, tg_msg.content)
                self.produce(context)
            logger.debug(f"[Telegram] received: type={ctype}, content={str(tg_msg.content)[:80]}")

        except Exception as e:
            logger.error(f"[Telegram] _on_message error: {e}", exc_info=True)

    @staticmethod
    def _native_media_enabled(is_group):
        return (not is_group and not conf().get("agent", True)
                and conf().get("open_ai_native_media") is True)

    def try_media_reply(self, context):
        if not self._native_media_enabled(context.get("isgroup")):
            return None
        if context.type == ContextType.VOICE and "audio_caption" in context:
            caption = context.kwargs.pop("audio_caption")
            if context.content == context["msg"].content:
                return self.build_media_reply(context, context.content, caption, "audio")
        if context.type == ContextType.TEXT and "video_attachment" in context:
            video = context.kwargs.pop("video_attachment")
            suffix = f"\n[file: {video}]"
            if context.content.endswith(suffix):
                prompt = context.content[:-len(suffix)].strip()
                if prompt:
                    return self.build_media_reply(context, video, prompt, "video")
        return None

    async def _parse_message(self, message):
        """Parse a telegram message and return (ctype, content, caption).

        - content is text for ContextType.TEXT, otherwise the local file path
        - caption is the optional text accompanying a media message; empty for plain text
        """
        caption = (message.caption or "").strip()

        if message.photo:
            largest = message.photo[-1]
            path = await self._download_file(largest.file_id, suffix=".jpg")
            return (ContextType.IMAGE, path, caption) if path else (None, None, "")

        if message.voice or message.audio:
            audio_obj = message.voice or message.audio
            suffix = ".ogg" if message.voice else (
                "." + (audio_obj.mime_type.split("/")[-1] if getattr(audio_obj, "mime_type", "") else "mp3")
            )
            path = await self._download_file(audio_obj.file_id, suffix=suffix)
            return (ContextType.VOICE, path, caption) if path else (None, None, "")

        if message.video or message.video_note:
            video_obj = message.video or message.video_note
            path = await self._download_file(video_obj.file_id, suffix=".mp4")
            return (ContextType.FILE, path, caption) if path else (None, None, "")

        if message.document:
            doc = message.document
            ext = ""
            if doc.file_name and "." in doc.file_name:
                ext = "." + doc.file_name.rsplit(".", 1)[-1]
            path = await self._download_file(doc.file_id, suffix=ext, original_name=doc.file_name)
            if not path:
                return (None, None, "")
            # Image-typed documents (user picked "send as file") are treated as images
            mime = (doc.mime_type or "").lower()
            if mime.startswith("image/"):
                return (ContextType.IMAGE, path, caption)
            return (ContextType.FILE, path, caption)

        if message.text:
            return (ContextType.TEXT, message.text.strip(), "")

        return (None, None, "")

    async def _download_file(self, file_id: str, suffix: str = "", original_name: str = ""):
        """Download via bot.get_file into the local tmp dir; return path or None on failure."""
        try:
            f = await self._bot.get_file(file_id)
            tmp_dir = TelegramMessage.get_tmp_dir()
            # The sender picks the document name, so it can carry a path
            # separator ("sub/dir/x.pdf") and stop being one path component;
            # reduce it first, like slack, discord and weixin do.
            original_name = safe_filename(original_name)
            # The suffix is cut from the same sender-controlled name.
            ext = safe_filename((suffix or "").lstrip("."))
            suffix = f".{ext}" if ext else ""
            base = original_name or f"{file_id}{suffix or ''}"
            # Prefix with file_id to avoid name collisions / weird chars
            safe_name = f"{file_id}_{base}" if original_name else base
            local_path = os.path.join(tmp_dir, safe_name)
            await f.download_to_drive(custom_path=local_path)
            logger.debug(f"[Telegram] downloaded file_id={file_id} -> {local_path}")
            return local_path
        except Exception as e:
            logger.error(f"[Telegram] download_file failed (file_id={file_id}): {e}")
            return None

    # ------------------------------------------------------------------
    # Group trigger logic
    # ------------------------------------------------------------------

    def _should_reply_in_group(self, update) -> bool:
        """Decide whether to reply to a group message based on configuration."""
        mode = conf().get("telegram_group_trigger", "mention_or_reply")
        if mode == "all":
            return True

        message = update.effective_message
        if not message:
            return False

        # 1) Mentioned
        if self.bot_username and self._is_mentioned(message, self.bot_username):
            return True

        # 2) Reply to a bot message
        if mode == "mention_or_reply":
            reply = message.reply_to_message
            if reply and reply.from_user and reply.from_user.username == self.bot_username:
                return True

        return False

    @staticmethod
    def _is_mentioned(message, bot_username: str) -> bool:
        """Check whether entities/caption_entities contain a @mention of the bot."""
        bot_at = "@" + bot_username.lower()
        text = (message.text or message.caption or "").lower()
        if re.search(re.escape(bot_at) + r"(?![A-Za-z0-9_])", text):
            return True
        # Also check entities strictly to support text_mention (no-username @)
        # PTB 22.x: entities is a tuple, caption_entities a list (or None) —
        # concatenating them raises TypeError and aborts the whole handler.
        for ent in list(message.entities or []) + list(message.caption_entities or []):
            if ent.type == "mention":
                src = message.text or message.caption or ""
                if src[ent.offset: ent.offset + ent.length].lower() == bot_at:
                    return True
        return False

    def _strip_at_mention(self, content: str) -> str:
        """Strip @bot_username from group text (case-insensitive)."""
        if not content or not self.bot_username:
            return content
        pattern = re.compile(r"@" + re.escape(self.bot_username) + r"(?![A-Za-z0-9_])", re.IGNORECASE)
        return pattern.sub("", content).strip()

    @staticmethod
    def _compute_session_id(update) -> str:
        chat = update.effective_chat
        user = update.effective_user
        is_group = chat.type in ("group", "supergroup")
        if is_group:
            if conf().get("group_shared_session", True):
                return f"tg_group_{chat.id}"
            return f"tg_group_{chat.id}_{user.id}"
        return f"tg_user_{user.id}"

    # ------------------------------------------------------------------
    # Override _compose_context: skip the parent's group whitelist/at checks
    # (already handled in _on_message via _should_reply_in_group). Same idea
    # as the feishu channel.
    # ------------------------------------------------------------------

    def _compose_context(self, ctype: ContextType, content, **kwargs):
        context = Context(ctype, content)
        context.kwargs = kwargs
        if "channel_type" not in context:
            context["channel_type"] = self.channel_type
        self.stamp_instance_context(context)
        if "origin_ctype" not in context:
            context["origin_ctype"] = ctype

        cmsg = context["msg"]
        if cmsg.is_group:
            if conf().get("group_shared_session", True):
                context["session_id"] = cmsg.other_user_id
            else:
                context["session_id"] = f"{cmsg.from_user_id}:{cmsg.other_user_id}"
        else:
            context["session_id"] = cmsg.from_user_id
        context["receiver"] = cmsg.other_user_id

        if ctype == ContextType.TEXT:
            img_match_prefix = check_prefix(content, conf().get("image_create_prefix"))
            if img_match_prefix:
                content = content.replace(img_match_prefix, "", 1)
                context.type = ContextType.IMAGE_CREATE
            else:
                context.type = ContextType.TEXT
            context.content = (content or "").strip()
            if "desire_rtype" not in context and conf().get("always_reply_voice"):
                context["desire_rtype"] = ReplyType.VOICE
        elif ctype == ContextType.VOICE:
            if "desire_rtype" not in context and (
                conf().get("voice_reply_voice") or conf().get("always_reply_voice")
            ):
                context["desire_rtype"] = ReplyType.VOICE

        return context

    # ------------------------------------------------------------------
    # Outbound: ChatChannel.send -> Telegram API
    # ------------------------------------------------------------------

    def is_ready_for_delivery(self) -> bool:
        """A stopped bot can still hold a reference to its event loop."""
        return self._bot is not None and self._loop is not None and self._loop.is_running()

    def send(self, reply: Reply, context: Context):
        """Called from cow's sync main thread; we marshal the coroutine onto the loop thread."""
        if not self.is_ready_for_delivery():
            raise RuntimeError("Telegram bot is not ready")

        chat_id = context.get("telegram_chat_id")
        if not chat_id:
            # Scheduled replies carry the saved chat as the generic receiver and
            # have no inbound message to copy the Telegram-specific id from.
            chat_id = context.get("receiver")
        reply_to = context.get("telegram_reply_to_msg_id")
        if not chat_id:
            raise RuntimeError("[Telegram] no chat_id to send to: telegram_chat_id/receiver both empty")

        downloaded = None
        if reply.type in (ReplyType.FILE, ReplyType.VIDEO) and isinstance(reply.content, str) \
                and reply.content.startswith(("http://", "https://")):
            reply, downloaded = self._download_file_reply(reply)

        progress = {"sent": False}
        coro = self._async_send(reply, chat_id, reply_to, progress)
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self._loop)
            # Media uploads through a proxy can be slow; let PTB's own timeouts win
            future.result(timeout=180)
        except concurrent.futures.TimeoutError:
            # The send may still finish on the loop, so a retry could post it twice.
            logger.error(f"[Telegram] send timed out, not retrying (chat_id={chat_id})")
        except Exception as e:
            logger.error(f"[Telegram] send failed: {e}", exc_info=True)
            # chat_channel._send retries the whole reply: only worth it when nothing went out.
            if not progress["sent"]:
                raise
        finally:
            remove_download(downloaded)

    def _download_file_reply(self, reply: Reply):
        """Fetch a remote file reply so it can be uploaded like a local one.

        A file reply may carry an http(s) URL instead of a local path. Returns
        ``(local_reply, temp_path)``, or raises if the download fails.
        """
        url = reply.content
        url_path = urlparse(url).path
        path = state_dir.tmp_file("telegram_file", os.path.splitext(url_path)[1] or ".bin")
        try:
            download_to_file(url, path, MAX_FILE_BYTES, timeout=60,
                             max_seconds=_MAX_REMOTE_FILE_SECONDS, guarded=True)
        except Exception as e:
            logger.error(f"[Telegram] failed to fetch remote file: {type(e).__name__}")
            remove_download(path)
            raise RuntimeError(f"[Telegram] failed to fetch remote file: {type(e).__name__}") from None
        local = copy.copy(reply)
        local.content = "file://" + path
        # The published URL's last segment is a random hash, not the user's file name.
        local.file_name = getattr(reply, "file_name", "") or os.path.basename(url_path)
        return local, path

    # Number of retries for transient network errors (proxy hiccups etc.)
    _SEND_RETRIES = 2
    _SEND_RETRY_BACKOFF = 2.0  # seconds

    async def _send_with_retry(self, send_fn, *, label: str):
        """Run a single Telegram API call with retries for transient network errors."""
        from telegram.error import BadRequest, NetworkError, TimedOut
        last_err = None
        for attempt in range(self._SEND_RETRIES + 1):
            try:
                return await send_fn()
            except BadRequest:
                # Subclasses NetworkError in PTB, but the request itself is
                # malformed: retrying only delays the failure.
                raise
            except (NetworkError, TimedOut) as e:
                last_err = e
                if attempt >= self._SEND_RETRIES:
                    break
                wait = self._SEND_RETRY_BACKOFF * (attempt + 1)
                logger.warning(
                    f"[Telegram] {label} transient error (attempt {attempt + 1}/"
                    f"{self._SEND_RETRIES + 1}): {e}; retry in {wait}s"
                )
                await asyncio.sleep(wait)
        raise last_err

    async def _send_text(self, text: str, chat_id, reply_to_msg_id, progress: dict = None):
        """Send markdown as Telegram HTML, splitting on the 4096-char cap.

        One malformed entity makes Telegram reject the whole message, so a
        rejected chunk is resent verbatim rather than dropped.
        """
        from telegram.constants import ParseMode
        from telegram.error import BadRequest

        progress = {} if progress is None else progress
        for chunk in split_markdown(text, 4000):
            rendered = to_telegram_html(chunk)
            if not rendered:
                continue
            try:
                await self._send_with_retry(
                    lambda c=rendered: self._bot.send_message(
                        chat_id=chat_id,
                        text=c,
                        parse_mode=ParseMode.HTML,
                        reply_to_message_id=reply_to_msg_id,
                        # Avoid failing the whole send if reply_to was deleted
                        allow_sending_without_reply=True,
                    ),
                    label="send_message",
                )
            except BadRequest as e:
                logger.warning(f"[Telegram] HTML rejected ({e}); resending as plain text")
                await self._send_with_retry(
                    lambda c=chunk: self._bot.send_message(
                        chat_id=chat_id,
                        text=c,
                        reply_to_message_id=reply_to_msg_id,
                        allow_sending_without_reply=True,
                    ),
                    label="send_message(plain)",
                )
            progress["sent"] = True

    async def _async_send(self, reply: Reply, chat_id, reply_to_msg_id, progress: dict = None):
        progress = {} if progress is None else progress
        rtype = reply.type
        content = reply.content

        if rtype == ReplyType.TEXT or rtype == ReplyType.INFO or rtype == ReplyType.ERROR:
            text = str(content) if content is not None else ""
            if not text:
                return
            await self._send_text(text, chat_id, reply_to_msg_id, progress)

        elif rtype == ReplyType.IMAGE:
            # Already a local BytesIO; send it directly
            content.seek(0)
            await self._send_with_retry(
                lambda: self._bot.send_photo(
                    chat_id=chat_id,
                    photo=content,
                    reply_to_message_id=reply_to_msg_id,
                    allow_sending_without_reply=True,
                ),
                label="send_photo",
            )

        elif rtype == ReplyType.IMAGE_URL:
            url = str(content)
            if url.startswith("file://"):
                local = url[7:]
                # Open inside the lambda so each retry gets a fresh stream
                async def _send_local_photo():
                    with open(local, "rb") as f:
                        return await self._bot.send_photo(
                            chat_id=chat_id, photo=f,
                            reply_to_message_id=reply_to_msg_id,
                            allow_sending_without_reply=True,
                        )
                await self._send_with_retry(_send_local_photo, label="send_photo(file)")
            else:
                await self._send_with_retry(
                    lambda: self._bot.send_photo(
                        chat_id=chat_id, photo=url,
                        reply_to_message_id=reply_to_msg_id,
                        allow_sending_without_reply=True,
                    ),
                    label="send_photo(url)",
                )

        elif rtype == ReplyType.VOICE:
            local = content[7:] if isinstance(content, str) and content.startswith("file://") else content
            async def _send_voice():
                with open(local, "rb") as f:
                    return await self._bot.send_voice(
                        chat_id=chat_id, voice=f,
                        reply_to_message_id=reply_to_msg_id,
                        allow_sending_without_reply=True,
                    )
            await self._send_with_retry(_send_voice, label="send_voice")

        elif rtype in (ReplyType.FILE, ReplyType.VIDEO):
            # Videos go through send_video, everything else through send_document
            local = content[7:] if isinstance(content, str) and content.startswith("file://") else content
            # File replies may carry an accompanying text caption
            caption = getattr(reply, "text_content", None) or None
            is_video = rtype == ReplyType.VIDEO or (isinstance(local, str) and local.lower().endswith(
                (".mp4", ".mov", ".avi", ".mkv", ".webm")
            ))

            # Captions are capped far below a message, and an oversized one
            # fails the upload itself. Anything too long follows separately.
            overflow = None
            if caption and len(caption) > CAPTION_LIMIT:
                caption, overflow = None, caption

            from telegram.constants import ParseMode
            from telegram.error import BadRequest

            file_name = getattr(reply, "file_name", None) or None

            async def _send_file(cap, mode):
                with open(local, "rb") as f:
                    if is_video:
                        return await self._bot.send_video(
                            chat_id=chat_id, video=f, caption=cap, parse_mode=mode,
                            filename=file_name,
                            reply_to_message_id=reply_to_msg_id,
                            allow_sending_without_reply=True,
                        )
                    return await self._bot.send_document(
                        chat_id=chat_id, document=f, caption=cap, parse_mode=mode,
                        filename=file_name,
                        reply_to_message_id=reply_to_msg_id,
                        allow_sending_without_reply=True,
                    )

            label = "send_video" if is_video else "send_document"
            try:
                await self._send_with_retry(
                    lambda: _send_file(to_telegram_html(caption) if caption else None, ParseMode.HTML),
                    label=label,
                )
            except BadRequest as e:
                logger.warning(f"[Telegram] caption rejected ({e}); resending file without markup")
                await self._send_with_retry(lambda: _send_file(caption, None), label=f"{label}(plain)")
            progress["sent"] = True

            if overflow:
                await self._send_text(overflow, chat_id, reply_to_msg_id, progress)

        else:
            # Fallback: send as plain text
            await self._send_with_retry(
                lambda: self._bot.send_message(
                    chat_id=chat_id, text=str(content),
                    reply_to_message_id=reply_to_msg_id,
                    allow_sending_without_reply=True,
                ),
                label="send_message(fallback)",
            )

        logger.info(f"[Telegram] sent reply (type={rtype}, chat_id={chat_id})")
