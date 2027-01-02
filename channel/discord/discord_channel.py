"""
Discord channel via the Gateway (WebSocket) using discord.py.

Features:
- Direct message & guild channel chat (text / image / file)
- Guild trigger: @mention or reply-to-bot (configurable)
- /cancel fast-path matches Web channel behaviour
- Gateway long connection: no public IP / callback URL required, works behind NAT

Implementation note:
    discord.py is async-first. We run the client inside a dedicated thread
    with its own asyncio loop so the rest of cow (which is sync) stays
    untouched. Inbound messages are dispatched onto cow's existing sync
    ChatChannel.produce() pipeline; outbound send() schedules coroutines
    back onto that loop via asyncio.run_coroutine_threadsafe.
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
from channel.discord.discord_message import DiscordMessage
from common import state_dir
from common.expired_dict import ExpiredDict
from common.log import logger
from common.markdown_fence import split_markdown
from common.media_download import MAX_FILE_BYTES, MAX_IMAGE_BYTES, download_to_file, remove_download
from common.singleton import singleton
from config import conf

# send() runs on the shared reply thread; a stalled download must not block it.
_MAX_REMOTE_FILE_SECONDS = 300

# Discord caps a single message at 2000 chars; split conservatively below.
DISCORD_MSG_LIMIT = 1900


@singleton
class DiscordChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = []

    def __init__(self):
        super().__init__()
        self.bot_token = ""
        self.bot_user_id = ""  # used to strip @mention and ignore self messages
        self.bot_username = ""
        self._client = None
        self._loop = None
        self._loop_thread = None
        self._stop_event = threading.Event()
        # Idempotent dedup; guard against rare duplicate dispatch
        self._received_msgs = ExpiredDict(60 * 60 * 1)

        # Disable group whitelist / prefix checks (we handle triggering ourselves
        # in _should_reply_in_guild), aligned with telegram / slack channels.
        conf()["group_name_white_list"] = ["ALL_GROUP"]
        conf()["single_chat_prefix"] = [""]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def startup(self):
        self.bot_token = self.cfg("discord_token", "")
        if not self.bot_token:
            err = "[Discord] discord_token is required"
            logger.error(err)
            self.report_startup_error(err)
            return

        try:
            import discord
        except ImportError:
            err = (
                "[Discord] discord.py is not installed. "
                "Run: pip install discord.py"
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
                self._loop.run_until_complete(self._async_main(discord))
            except Exception as e:
                logger.error(f"[Discord] event loop crashed: {e}", exc_info=True)
                self.report_startup_error(str(e))
            finally:
                try:
                    self._loop.close()
                except Exception:
                    pass
                logger.info("[Discord] event loop exited")

        self._loop_thread = threading.Thread(target=_run_loop, daemon=True, name="discord-loop")
        self._loop_thread.start()
        # Block startup() until the loop thread exits, matching other channels'
        # behaviour (startup is a blocking call).
        self._loop_thread.join()

    async def _async_main(self, discord):
        """Build the discord client, register handlers, and connect to the Gateway."""
        # message_content is a privileged intent; it must be enabled in the
        # Developer Portal (Bot -> Privileged Gateway Intents) to read text.
        intents = discord.Intents.default()
        intents.message_content = True
        client = discord.Client(intents=intents)
        self._client = client

        channel = self

        @client.event
        async def on_ready():
            channel.bot_user_id = str(client.user.id)
            channel.bot_username = client.user.name or ""
            channel.name = channel.bot_user_id  # ChatChannel uses self.name to strip @-mention
            logger.info(f"[Discord] Bot logged in as {client.user} (id={client.user.id})")
            channel.report_startup_success()
            logger.info("[Discord] ✅ Discord bot ready, listening for messages")

        @client.event
        async def on_message(message):
            await channel._on_message(message)

        # Connect to the Gateway; discord.py auto-reconnects on transient errors.
        logger.info("[Discord] Connecting to Gateway...")

        # client.start() handles login + Gateway connection and runs until
        # close(); it is the standard entrypoint across discord.py versions.
        runner_task = asyncio.create_task(client.start(self.bot_token))

        # Block until stop()
        try:
            while not self._stop_event.is_set():
                if runner_task.done():
                    # Surface a startup/connection failure (e.g. bad token)
                    exc = runner_task.exception()
                    if exc:
                        logger.error(f"[Discord] client stopped: {exc}", exc_info=exc)
                        self.report_startup_error(str(exc))
                    break
                await asyncio.sleep(0.5)
        finally:
            try:
                if not client.is_closed():
                    await client.close()
            except Exception as e:
                logger.warning(f"[Discord] shutdown error: {e}")

    def stop(self):
        logger.info("[Discord] stop() called")
        self._stop_event.set()
        if self._loop_thread and self._loop_thread.is_alive():
            try:
                self._loop_thread.join(timeout=10)
            except Exception:
                pass
        logger.info("[Discord] stop() completed")

    # ------------------------------------------------------------------
    # Inbound: discord message -> ChatMessage -> ChatChannel.produce
    # ------------------------------------------------------------------

    async def _on_message(self, message):
        """Discord message entry: parse -> build ChatMessage -> produce()."""
        try:
            # Ignore our own messages and other bots. self._client.user may be
            # None until on_ready completes, so guard against that.
            if self._client and self._client.user and message.author.id == self._client.user.id:
                return
            if message.author.bot:
                return

            # Idempotent dedup
            msg_uid = f"{message.channel.id}:{message.id}"
            if self._received_msgs.get(msg_uid):
                return
            self._received_msgs[msg_uid] = True

            # guild is None for DMs
            is_group = message.guild is not None

            # Guild trigger gate (silently drop if not triggered)
            if is_group and not self._should_reply_in_guild(message):
                logger.debug("[Discord] guild message not triggered (need @mention or reply), skip")
                return

            # Parse message type + download attachments if needed, one entry per attachment.
            attachments = message.attachments or []
            parsed = [await self._parse_message(message, i) for i in range(len(attachments or [None]))]
            failed = [f"[file download failed: {att.filename or att.id}]"
                      for att, item in zip(attachments, parsed) if item[0] is None]
            parsed = [item for item in parsed if item[0] is not None]
            if not parsed and failed and (message.content or "").strip():
                # The question still gets an answer when no file could be loaded.
                parsed = [(ContextType.TEXT, message.content.strip(), "")]
            ctype, content, caption = parsed[0] if parsed else (None, None, "")
            if ctype is None:
                logger.debug(f"[Discord] unsupported message type, skip. msg_id={message.id}")
                return

            # Strip the bot mention from guild text/caption
            if is_group:
                if ctype == ContextType.TEXT and content:
                    content = self._strip_at_mention(content)
                if caption:
                    caption = self._strip_at_mention(caption)

            dc_msg = DiscordMessage(
                message,
                is_group=is_group,
                bot_user_id=self.bot_user_id,
                ctype=ctype,
                content=content,
            )
            dc_msg.is_at = is_group  # if we reached here in a guild, bot is mentioned/replied

            from channel.file_cache import get_file_cache
            file_cache = get_file_cache()
            session_id = self._compute_session_id(message, is_group)

            # Media + caption together: treat as a complete query and bypass the cache
            if ctype in (ContextType.IMAGE, ContextType.FILE) and caption:
                refs = [f"[{'image' if t == ContextType.IMAGE else 'file'}: {path}]" for t, path, _ in parsed]
                merged_text = "\n".join([caption] + refs)
                dc_msg.ctype = ContextType.TEXT
                dc_msg.content = merged_text
                ctype = ContextType.TEXT
                logger.info(f"[Discord] Media+caption merged for session {session_id}")
                # fallthrough to the TEXT branch below

            elif ctype in (ContextType.IMAGE, ContextType.FILE):
                for t, path, _ in parsed:
                    file_cache.add(session_id, path, file_type="image" if t == ContextType.IMAGE else "file")
                logger.info(f"[Discord] {len(parsed)} file(s) cached for session {session_id}, waiting for query...")
                return

            if ctype == ContextType.TEXT:
                # Fast-path: /cancel mirrors Web channel behaviour
                if (content or "").strip().lower() in ("/cancel", "cancel") \
                        and self._may_cancel_here(message.author.id, is_group, session_id):
                    await self._do_cancel(session_id, message)
                    return

                if failed:
                    dc_msg.content = "\n".join([dc_msg.content or ""] + failed)

                cached_files = file_cache.get(session_id)
                if cached_files:
                    refs = []
                    for fi in cached_files:
                        ftype = fi["type"]
                        tag = ftype if ftype in ("image", "video") else "file"
                        refs.append(f"[{tag}: {fi['path']}]")
                    dc_msg.content = (dc_msg.content or "") + "\n" + "\n".join(refs)
                    file_cache.clear(session_id)
                    logger.info(f"[Discord] Attached {len(cached_files)} cached file(s) to query")

            context = self._compose_context(
                dc_msg.ctype,
                dc_msg.content,
                isgroup=is_group,
                msg=dc_msg,
                # Replies use Discord's reply mechanism, no manual @mention needed
                no_need_at=True,
            )
            if context:
                context["session_id"] = session_id
                context["receiver"] = str(message.channel.id)
                context["discord_channel_id"] = message.channel.id
                context["discord_reply_to_msg_id"] = message.id if is_group else None
                from agent.team_addressing import stamp_speaker_from_channel
                stamp_speaker_from_channel(self, context, dc_msg.content)
                self.produce(context)
            logger.debug(f"[Discord] received: type={ctype}, content={str(dc_msg.content)[:80]}")

        except Exception as e:
            logger.error(f"[Discord] _on_message error: {e}", exc_info=True)

    def _may_cancel_here(self, sender_id, is_group: bool, session_id: str) -> bool:
        try:
            from bridge.bridge import Bridge
            agent_id = Bridge().get_agent_bridge().agent_router.resolve(
                explicit_agent_id=getattr(self, "bound_agent_id", "") or None,
            )
            return self.may_cancel_runs(sender_id, is_group, agent_id, session_id)
        except Exception as e:
            logger.warning(f"[chat_channel] /cancel access check failed: {e}")
            return False

    async def _do_cancel(self, session_id: str, message):
        """Fast-path: /cancel calls cancel_session directly without going through agent."""
        try:
            from agent.protocol import get_cancel_registry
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
            await message.channel.send(text)
            logger.info(f"[Discord] /cancel session={session_id}, cancelled={cancelled}")
        except Exception as e:
            logger.error(f"[Discord] /cancel error: {e}", exc_info=True)

    async def _parse_message(self, message, index: int = 0):
        """Parse a discord message and return (ctype, content, caption).

        ``index`` selects which of the attachments to parse.

        - content is text for ContextType.TEXT, otherwise the local file path
        - caption is the optional text accompanying an attachment; empty for plain text
        """
        text = (message.content or "").strip()
        attachments = message.attachments or []

        if attachments:
            # One attachment per call; caption is the accompanying message text
            att = attachments[index]
            content_type = (att.content_type or "").lower()
            name = att.filename or str(att.id)
            is_image = content_type.startswith("image/") or name.lower().endswith(
                (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")
            )
            # attachment.save() buffers the whole body, so check the reported size first.
            limit = MAX_IMAGE_BYTES if is_image else MAX_FILE_BYTES
            size = getattr(att, "size", None)
            if isinstance(size, int) and size > limit:
                logger.warning(f"[Discord] attachment {name} is {size} bytes, over the {limit} limit; skipped")
                return (None, None, "")
            path = await self._download_attachment(att, name)
            if not path:
                return (None, None, "")
            if is_image:
                return (ContextType.IMAGE, path, text)
            return (ContextType.FILE, path, text)

        if text:
            return (ContextType.TEXT, text, "")

        return (None, None, "")

    async def _download_attachment(self, attachment, name: str):
        """Download a discord attachment into the local tmp dir; return path or None."""
        try:
            tmp_dir = DiscordMessage.get_tmp_dir()
            safe_name = re.sub(r"[^\w.\-]", "_", name)
            # Prefix with attachment id to avoid name collisions
            local_path = os.path.join(tmp_dir, f"{attachment.id}_{safe_name}")
            await attachment.save(local_path)
            logger.debug(f"[Discord] downloaded {name} -> {local_path}")
            return local_path
        except Exception as e:
            logger.error(f"[Discord] download_attachment failed ({name}): {e}")
            return None

    # ------------------------------------------------------------------
    # Guild trigger logic
    # ------------------------------------------------------------------

    def _should_reply_in_guild(self, message) -> bool:
        """Decide whether to reply to a guild channel message based on configuration."""
        mode = conf().get("discord_group_trigger", "mention_or_reply")
        if mode == "all":
            return True

        # self._client.user may be None until on_ready completes
        if not self._client or not self._client.user:
            return False

        # 1) Mentioned (direct @bot, not @everyone / @role)
        if self._client.user in message.mentions:
            return True

        # 2) Reply to a bot message
        if mode == "mention_or_reply":
            ref = message.reference
            resolved = getattr(ref, "resolved", None) if ref else None
            if resolved and getattr(resolved, "author", None):
                if resolved.author.id == self._client.user.id:
                    return True

        return False

    def _strip_at_mention(self, content: str) -> str:
        """Strip <@BOT_ID> / <@!BOT_ID> from guild text."""
        if not content or not self.bot_user_id:
            return content
        pattern = re.compile(r"<@!?" + re.escape(self.bot_user_id) + r">")
        return pattern.sub("", content).strip()

    @staticmethod
    def _compute_session_id(message, is_group: bool) -> str:
        channel_id = message.channel.id
        user_id = message.author.id
        if is_group:
            if conf().get("group_shared_session", True):
                return f"discord_channel_{channel_id}"
            return f"discord_channel_{channel_id}_{user_id}"
        return f"discord_user_{user_id}"

    # ------------------------------------------------------------------
    # Override _compose_context: skip the parent's group whitelist/at checks
    # (already handled via _should_reply_in_guild). Same idea as telegram / slack.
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
    # Outbound: ChatChannel.send -> Discord Gateway/REST
    # ------------------------------------------------------------------

    def send(self, reply: Reply, context: Context):
        """Called from cow's sync main thread; marshal the coroutine onto the loop thread."""
        if self._loop is None or self._client is None:
            # Raise rather than return: a scheduled push routes through this same
            # send(), and the scheduler treats a silent return as "delivered" and
            # deletes a one-time task.
            raise RuntimeError("[Discord] client not ready, cannot send")

        channel_id = context.get("discord_channel_id")
        if channel_id is None:
            # A scheduled push has no inbound event, so it only carries
            # `receiver` -- see `agent/task/origin.delivery_context`. Our own
            # inbound handler records the same id there as a string.
            receiver = str(context.get("receiver") or "").strip()
            channel_id = int(receiver) if receiver.isdigit() else None
        if channel_id is None:
            raise RuntimeError(
                "[Discord] no channel to send to: discord_channel_id/receiver both empty"
            )

        progress = {"sent": False}
        downloaded = None
        try:
            if reply.type in (ReplyType.VOICE, ReplyType.FILE, ReplyType.VIDEO) \
                    and isinstance(reply.content, str) \
                    and reply.content.startswith(("http://", "https://")):
                reply, downloaded = self._download_file_reply(reply)
            future = asyncio.run_coroutine_threadsafe(
                self._async_send(reply, channel_id, progress,
                                 reply_to=context.get("discord_reply_to_msg_id")),
                self._loop,
            )
            future.result(timeout=180)
        except concurrent.futures.TimeoutError:
            # The send may still finish on the loop, so a retry could post it twice.
            logger.error(f"[Discord] send timed out, not retrying (channel={channel_id})")
        except Exception as e:
            logger.error(f"[Discord] send failed: {e}", exc_info=True)
            # chat_channel._send retries the whole reply: only worth it when nothing went out.
            if not progress["sent"]:
                raise
        finally:
            remove_download(downloaded)

    def _download_file_reply(self, reply: Reply):
        """Fetch a remote file reply so it can be uploaded like a local one.

        A file reply may carry an http(s) URL instead of a local path.
        Returns ``(local_reply, temp_path)``.
        """
        url_path = urlparse(reply.content).path
        path = state_dir.tmp_file("discord_file", os.path.splitext(url_path)[1] or ".bin")
        download_to_file(reply.content, path, MAX_FILE_BYTES, timeout=60,
                         max_seconds=_MAX_REMOTE_FILE_SECONDS, guarded=True)
        local = copy.copy(reply)
        local.content = "file://" + path
        # The published URL's last segment is a random hash, not the user's file name.
        local.file_name = getattr(reply, "file_name", "") or os.path.basename(url_path)
        return local, path

    async def _async_send(self, reply: Reply, channel_id, progress: dict = None, reply_to=None):
        import discord

        progress = {} if progress is None else progress
        channel = self._client.get_channel(channel_id)
        if channel is None:
            # Not in cache (e.g. DM channel); fetch it explicitly
            channel = await self._client.fetch_channel(channel_id)

        # In a server channel, answer as a reply to the message that asked, so
        # it is clear whose question it is; a deleted message must not fail it.
        ref = {}
        if reply_to and self._can_reply(channel):
            ref["reference"] = discord.MessageReference(
                message_id=reply_to, channel_id=channel_id, fail_if_not_exists=False
            )

        rtype = reply.type
        content = reply.content

        if rtype in (ReplyType.TEXT, ReplyType.INFO, ReplyType.ERROR):
            text = str(content) if content is not None else ""
            if not text:
                return
            await self._send_text(channel, text, progress, **ref)

        elif rtype == ReplyType.IMAGE:
            # Already a local BytesIO; send it directly
            content.seek(0)
            await channel.send(file=discord.File(content, filename="image.png"), **ref)

        elif rtype == ReplyType.IMAGE_URL:
            url = str(content)
            if url.startswith("file://"):
                local = url[7:]
                await channel.send(file=discord.File(local), **ref)
            else:
                # Post the URL as text; Discord will unfurl it as an image preview
                await channel.send(url, **ref)

        elif rtype in (ReplyType.VOICE, ReplyType.FILE, ReplyType.VIDEO):
            local = content[7:] if isinstance(content, str) and content.startswith("file://") else content
            caption = getattr(reply, "text_content", None) or None
            file_name = getattr(reply, "file_name", None) or None
            # Text over the message limit fails the upload itself, so it
            # follows the file as messages of its own.
            overflow = None
            if caption and len(caption) > DISCORD_MSG_LIMIT:
                caption, overflow = None, caption
            await channel.send(content=caption, file=discord.File(local, filename=file_name), **ref)
            progress["sent"] = True
            if overflow:
                await self._send_text(channel, overflow, progress, **ref)

        else:
            # Fallback: send as plain text
            await channel.send(str(content), **ref)

        logger.info(f"[Discord] sent reply (type={rtype}, channel={channel_id})")

    @staticmethod
    def _can_reply(channel) -> bool:
        # Discord rejects the whole message (403) if a bot without this
        # permission references another one, so fall back to a plain send.
        try:
            return channel.permissions_for(channel.guild.me).read_message_history
        except Exception:
            return False

    @staticmethod
    async def _send_text(channel, text: str, progress: dict, **ref):
        for chunk in split_markdown(text, DISCORD_MSG_LIMIT):
            await channel.send(chunk, **ref)
            progress["sent"] = True
