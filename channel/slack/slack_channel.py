"""
Slack channel via Bolt for Python (Socket Mode).

Features:
- Direct message & channel chat (text / image / file)
- Channel trigger: @mention or reply in a thread the bot is in (configurable)
- /cancel fast-path matches Web channel behaviour
- Socket Mode: no public IP / callback URL required, works behind NAT

Implementation note:
    slack_bolt's SocketModeHandler is blocking and runs its own background
    threads. We start it in a dedicated thread so the rest of cow (sync) stays
    untouched. Inbound events are dispatched onto cow's existing sync
    ChatChannel.produce() pipeline; outbound send() calls the Slack Web API
    client directly (it is sync-safe).
"""

import os
import re
import threading
import uuid
from urllib.parse import urlparse

from bridge.context import Context, ContextType
from bridge.reply import Reply, ReplyType
from channel.chat_channel import ChatChannel, check_prefix
from channel.slack.slack_message import SlackMessage
from common import state_dir
from common.expired_dict import ExpiredDict
from common.log import logger
from common.markdown_fence import split_markdown
from common.media_download import MAX_FILE_BYTES, download_to_file, remove_download
from common.singleton import singleton
from config import conf

# send() runs on the shared reply thread; a stalled download must not block it.
_MAX_REMOTE_FILE_SECONDS = 300


# `message` event subtypes that carry something a user typed or shared; every other subtype
# (bot_message, message_changed/deleted, channel_join/leave/topic/purpose/name, pinned_item, ...)
# is Slack bookkeeping and must not be answered as a prompt.
_USER_MESSAGE_SUBTYPES = (None, "file_share", "thread_broadcast", "me_message")

# Slack's own <...> syntax: user, channel and special mentions, dates and links.
_SLACK_TOKEN_RE = re.compile(
    r"(<(?:@[UW][A-Z0-9]+|#C[A-Z0-9]+|!(?:here|channel|everyone|subteam\^|date\^)"
    r"|https?://|mailto:)[^<>\n]*>)"
)
# A quote marker, already escaped, at the start of a line.
_ESCAPED_QUOTE_RE = re.compile(r"^[ \t]*(?:&gt;)+", re.M)


@singleton
class SlackChannel(ChatChannel):
    NOT_SUPPORT_REPLYTYPE = []

    def __init__(self):
        super().__init__()
        self.bot_token = ""
        self.app_token = ""
        self.bot_user_id = ""  # used to strip @mention and ignore self messages
        self._app = None
        self._handler = None
        self._client = None
        self._loop_thread = None
        # Idempotent dedup; Slack retries event delivery on slow ack
        self._received_msgs = ExpiredDict(60 * 60 * 1)
        # (channel, thread_ts) -> whether the bot takes part in that thread
        self._bot_threads = ExpiredDict(60 * 60 * 24)

        # Disable group whitelist / prefix checks (we handle triggering ourselves
        # in _should_reply_in_channel), aligned with telegram / feishu channels.
        conf()["group_name_white_list"] = ["ALL_GROUP"]
        conf()["single_chat_prefix"] = [""]

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def startup(self):
        self.bot_token = self.cfg("slack_bot_token", "")
        self.app_token = self.cfg("slack_app_token", "")
        if not self.bot_token or not self.app_token:
            err = "[Slack] slack_bot_token and slack_app_token are both required"
            logger.error(err)
            self.report_startup_error(err)
            return

        # Guard against the common mistake of swapping the two tokens:
        # bot token must start with xoxb-, app-level token with xapp-.
        if not self.bot_token.startswith("xoxb-") or not self.app_token.startswith("xapp-"):
            err = (
                "[Slack] token type mismatch: slack_bot_token must start with 'xoxb-' "
                "and slack_app_token must start with 'xapp-' (they look swapped)"
            )
            logger.error(err)
            self.report_startup_error(err)
            return

        try:
            from slack_bolt import App
            from slack_bolt.adapter.socket_mode import SocketModeHandler
        except ImportError:
            err = (
                "[Slack] slack_bolt is not installed. "
                "Run: pip install slack_bolt"
            )
            logger.error(err)
            self.report_startup_error(err)
            return

        try:
            self._app = App(token=self.bot_token)
            self._client = self._app.client

            # Resolve our own bot user id (needed for @mention strip / self-ignore)
            auth = self._client.auth_test()
            self.bot_user_id = auth.get("user_id", "")
            self.name = self.bot_user_id  # ChatChannel uses self.name to strip @-mention
            logger.info(f"[Slack] Bot logged in as user_id={self.bot_user_id}, team={auth.get('team')}")
        except Exception as e:
            err = f"[Slack] auth_test failed: {e}"
            logger.error(err)
            self.report_startup_error(err)
            return

        self._register_handlers()

        self._handler = SocketModeHandler(self._app, self.app_token)

        def _run():
            try:
                logger.info("[Slack] Starting Socket Mode connection...")
                self.report_startup_success()
                logger.info("[Slack] ✅ Slack bot ready, listening for events")
                self._handler.start()
            except Exception as e:
                logger.error(f"[Slack] socket mode crashed: {e}", exc_info=True)
                self.report_startup_error(str(e))
            finally:
                logger.info("[Slack] socket mode exited")

        self._loop_thread = threading.Thread(target=_run, daemon=True, name="slack-socket")
        self._loop_thread.start()
        # Block startup() until the handler thread exits, matching other channels'
        # behaviour (startup is a blocking call).
        self._loop_thread.join()

    def _register_handlers(self):
        app = self._app

        # app_mention: bot is @-mentioned in a channel
        @app.event("app_mention")
        def _on_app_mention(event, ack):
            ack()
            self._handle_event(event, is_group=True)

        # message: DMs and channel messages (including thread replies)
        @app.event("message")
        def _on_message(event, ack):
            ack()
            self._handle_message_event(event)

    def stop(self):
        logger.info("[Slack] stop() called")
        try:
            if self._handler is not None:
                self._handler.close()
        except Exception as e:
            logger.warning(f"[Slack] handler close error: {e}")
        if self._loop_thread and self._loop_thread.is_alive():
            try:
                self._loop_thread.join(timeout=10)
            except Exception:
                pass
        logger.info("[Slack] stop() completed")

    # ------------------------------------------------------------------
    # Inbound: slack event -> ChatMessage -> ChatChannel.produce
    # ------------------------------------------------------------------

    def _handle_message_event(self, event: dict):
        """Route a raw `message` event: skip bot/system noise, decide grouping."""
        try:
            logger.debug(
                f"[Slack] message event: channel_type={event.get('channel_type')}, "
                f"subtype={event.get('subtype')}, user={event.get('user')}, "
                f"ts={event.get('ts')}, thread_ts={event.get('thread_ts')}"
            )
            # Ignore bot messages (including our own), edits/deletes and workspace notices
            # (channel_join, channel_topic, pinned_item, ...): only ordinary user messages count
            if event.get("bot_id") or event.get("subtype") not in _USER_MESSAGE_SUBTYPES:
                return
            if event.get("user") == self.bot_user_id:
                return

            channel_type = event.get("channel_type", "")
            # DM (im) is single chat; channel/group is group chat. app_mention
            # already covers channel @-mentions, so for plain channel messages we
            # only react when configured / thread-following.
            is_group = channel_type in ("channel", "group", "mpim")
            if is_group:
                # app_mention handler covers explicit @bot; here we only handle
                # follow-up replies in threads the bot participates in.
                if not self._should_reply_in_channel(event):
                    return
            self._handle_event(event, is_group=is_group)
        except Exception as e:
            logger.error(f"[Slack] _handle_message_event error: {e}", exc_info=True)

    def _handle_event(self, event: dict, is_group: bool):
        """Parse event -> build SlackMessage -> produce()."""
        try:
            channel_id = event.get("channel", "")
            ts = event.get("ts", "")
            if not channel_id:
                return

            # Idempotent dedup
            msg_uid = f"{channel_id}:{ts}"
            if self._received_msgs.get(msg_uid):
                return
            self._received_msgs[msg_uid] = True
            if is_group:
                # The reply goes into this thread, so its next messages are for the bot too.
                self._bot_threads[(channel_id, event.get("thread_ts") or ts)] = True

            # Parse type + download media if needed, one entry per shared file.
            files = event.get("files") or []
            parsed = [self._parse_event(event, i) for i in range(len(files or [None]))]
            failed = [f"[file download failed: {f.get('name') or f.get('id') or 'file'}]"
                      for f, item in zip(files, parsed) if item[0] is None]
            parsed = [item for item in parsed if item[0] is not None]
            text = (event.get("text") or "").strip()
            if not parsed and failed and text:
                # The question still gets an answer when no file could be loaded.
                parsed = [(ContextType.TEXT, text, "")]
            ctype, content, caption = parsed[0] if parsed else (None, None, "")
            if ctype is None:
                logger.debug(f"[Slack] unsupported message type, skip. event={event}")
                return

            # Strip <@bot_user_id> mention from channel text
            if is_group and self.bot_user_id:
                if ctype == ContextType.TEXT and content:
                    content = self._strip_at_mention(content)
                if caption:
                    caption = self._strip_at_mention(caption)

            # Decode after stripping so escaped mention-like text stays literal.
            if ctype == ContextType.TEXT and content:
                content = self._decode_slack_entities(content)
            if caption:
                caption = self._decode_slack_entities(caption)

            slack_msg = SlackMessage(
                event,
                is_group=is_group,
                bot_user_id=self.bot_user_id,
                ctype=ctype,
                content=content,
            )
            slack_msg.is_at = is_group  # if we reached here in a channel, bot is mentioned/threaded

            from channel.file_cache import get_file_cache
            file_cache = get_file_cache()
            session_id = self._compute_session_id(event, is_group)

            # Media + caption together: treat as a complete query and bypass the cache
            if ctype in (ContextType.IMAGE, ContextType.FILE) and caption:
                refs = [f"[{'image' if t == ContextType.IMAGE else 'file'}: {path}]" for t, path, _ in parsed]
                merged_text = "\n".join([caption] + refs)
                slack_msg.ctype = ContextType.TEXT
                slack_msg.content = merged_text
                ctype = ContextType.TEXT
                logger.info(f"[Slack] Media+caption merged for session {session_id}")
                # fallthrough to the TEXT branch below

            elif ctype in (ContextType.IMAGE, ContextType.FILE):
                for t, path, _ in parsed:
                    file_cache.add(session_id, path, file_type="image" if t == ContextType.IMAGE else "file")
                logger.info(f"[Slack] {len(parsed)} file(s) cached for session {session_id}, waiting for query...")
                return

            if ctype == ContextType.TEXT:
                # Fast-path: /cancel mirrors Web channel behaviour
                if (content or "").strip().lower() in ("/cancel", "cancel") \
                        and self._may_cancel_here(event.get("user") or "", is_group, session_id):
                    self._do_cancel(session_id, channel_id, event)
                    return

                if failed:
                    slack_msg.content = "\n".join([slack_msg.content or ""] + failed)

                cached_files = file_cache.get(session_id)
                if cached_files:
                    refs = []
                    for fi in cached_files:
                        ftype = fi["type"]
                        tag = ftype if ftype in ("image", "video") else "file"
                        refs.append(f"[{tag}: {fi['path']}]")
                    slack_msg.content = (slack_msg.content or "") + "\n" + "\n".join(refs)
                    file_cache.clear(session_id)
                    logger.info(f"[Slack] Attached {len(cached_files)} cached file(s) to query")

            # Reply in the originating thread when present, else start one on this msg
            thread_ts = event.get("thread_ts") or ts

            context = self._compose_context(
                slack_msg.ctype,
                slack_msg.content,
                isgroup=is_group,
                msg=slack_msg,
                # Replies go back into the thread, no manual @mention needed
                no_need_at=True,
            )
            if context:
                context["session_id"] = session_id
                context["receiver"] = channel_id
                context["slack_channel"] = channel_id
                context["slack_thread_ts"] = thread_ts if is_group else None
                from agent.team_addressing import stamp_speaker_from_channel
                stamp_speaker_from_channel(self, context, slack_msg.content)
                self.produce(context)
            logger.debug(f"[Slack] received: type={ctype}, content={str(slack_msg.content)[:80]}")
        except Exception as e:
            logger.error(f"[Slack] _handle_event error: {e}", exc_info=True)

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

    def _do_cancel(self, session_id: str, channel_id: str, event: dict):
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
            thread_ts = event.get("thread_ts") or event.get("ts")
            self._client.chat_postMessage(channel=channel_id, text=text, thread_ts=thread_ts)
            logger.info(f"[Slack] /cancel session={session_id}, cancelled={cancelled}")
        except Exception as e:
            logger.error(f"[Slack] /cancel error: {e}", exc_info=True)

    def _parse_event(self, event: dict, index: int = 0):
        """Parse a slack event and return (ctype, content, caption).

        ``index`` selects which of the shared files to parse.

        - content is text for ContextType.TEXT, otherwise the local file path
        - caption is the optional text accompanying a file; empty for plain text
        """
        text = (event.get("text") or "").strip()
        files = event.get("files") or []

        if files:
            # One attachment per call; caption is the accompanying message text
            f = files[index]
            mimetype = (f.get("mimetype") or "").lower()
            url = f.get("url_private_download") or f.get("url_private")
            name = f.get("name") or f.get("id") or "file"
            if not url:
                return (None, None, "")
            path = self._download_file(url, name)
            if not path:
                return (None, None, "")
            if mimetype.startswith("image/"):
                return (ContextType.IMAGE, path, text)
            return (ContextType.FILE, path, text)

        if text:
            return (ContextType.TEXT, text, "")

        return (None, None, "")

    def _download_file(self, url: str, name: str):
        """Download a Slack private file (requires bot token auth) to local tmp dir."""
        safe_name = re.sub(r"[^\w.\-]", "_", name) or "file"
        # A name alone is not unique across messages or users.
        local_path = os.path.join(SlackMessage.get_tmp_dir(), f"slack_{uuid.uuid4().hex[:8]}_{safe_name}")
        try:
            download_to_file(
                url, local_path, MAX_FILE_BYTES, timeout=60,
                headers={"Authorization": f"Bearer {self.bot_token}"},
            )
            logger.debug(f"[Slack] downloaded {name} -> {local_path}")
            return local_path
        except Exception as e:
            logger.error(f"[Slack] download_file failed ({name}): {e}")
            return None

    def contact_profile(self, external_id: str, kind: str):
        """Name and avatar of a user (users:read) or a channel's name."""
        if self._client is None:
            return None
        if kind == "group":
            info = self._client.conversations_info(channel=external_id).get("channel") or {}
            return {"name": info.get("name") or ""}
        user = self._client.users_info(user=external_id).get("user") or {}
        profile = user.get("profile") or {}
        name = profile.get("display_name") or profile.get("real_name") or user.get("real_name") or ""
        return {"name": name, "avatar": profile.get("image_72") or ""}

    # ------------------------------------------------------------------
    # Channel trigger logic
    # ------------------------------------------------------------------

    def _should_reply_in_channel(self, event: dict) -> bool:
        """Decide whether to reply to a plain channel message (no @mention).

        app_mention already handles explicit @bot, so here we only deal with
        follow-up messages. `all` replies to every message; `mention_or_reply`
        replies inside threads the bot already participates in.
        """
        mode = conf().get("slack_group_trigger", "mention_or_reply")
        if mode == "all":
            return True
        if mode == "mention_only":
            return False
        # mention_or_reply: follow up only within a thread the bot is in
        thread_ts = event.get("thread_ts")
        if not thread_ts:
            return False
        if self.bot_user_id and f"<@{self.bot_user_id}>" in (event.get("text") or ""):
            return True
        # Slack names the author of the thread's first message in every reply.
        if self.bot_user_id and event.get("parent_user_id") == self.bot_user_id:
            return True
        return self._is_bot_in_thread(event.get("channel", ""), thread_ts)

    def _is_bot_in_thread(self, channel_id: str, thread_ts: str) -> bool:
        """Whether the bot wrote or was mentioned in a thread.

        Slack is asked once per thread, for the ones from before a restart; the
        bot only joins a thread later through _handle_event, which records it.
        """
        key = (channel_id, thread_ts)
        known = self._bot_threads.get(key)
        if known is not None:
            return known
        try:
            reply = self._client.conversations_replies(channel=channel_id, ts=thread_ts, limit=999)
            messages = reply.get("messages") or []
        except Exception as e:
            # E.g. a missing history scope. A thread that goes silent would be worse.
            logger.warning(f"[Slack] cannot read thread {thread_ts} of {channel_id}, replying anyway: {e}")
            return True
        mention = f"<@{self.bot_user_id}>"
        found = any(m.get("user") == self.bot_user_id or mention in (m.get("text") or "") for m in messages)
        self._bot_threads[key] = found
        return found

    def _strip_at_mention(self, content: str) -> str:
        """Strip <@BOT_USER_ID> from channel text."""
        if not content or not self.bot_user_id:
            return content
        pattern = re.compile(r"<@" + re.escape(self.bot_user_id) + r">", re.IGNORECASE)
        return pattern.sub("", content).strip()

    @staticmethod
    def _decode_slack_entities(text: str) -> str:
        """Decode only Slack's three escapes, with ampersand last for a single pass."""
        return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")

    @staticmethod
    def _encode_slack_entities(text: str) -> str:
        """Escape &, < and > so Slack shows them instead of reading them as its markup.

        Mentions and links in Slack's own <...> syntax and quote markers at the
        start of a line keep working.
        """
        parts = _SLACK_TOKEN_RE.split(text)
        for i in range(0, len(parts), 2):  # odd items are the tokens
            parts[i] = parts[i].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return _ESCAPED_QUOTE_RE.sub(lambda m: m.group().replace("&gt;", ">"), "".join(parts))

    @staticmethod
    def _compute_session_id(event: dict, is_group: bool) -> str:
        channel_id = event.get("channel", "")
        user_id = event.get("user", "")
        if is_group:
            if conf().get("group_shared_session", True):
                return f"slack_channel_{channel_id}"
            return f"slack_channel_{channel_id}_{user_id}"
        return f"slack_user_{user_id}"

    # ------------------------------------------------------------------
    # Override _compose_context: skip the parent's group whitelist/at checks
    # (already handled via _should_reply_in_channel). Same idea as telegram.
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
    # Outbound: ChatChannel.send -> Slack Web API
    # ------------------------------------------------------------------

    def send(self, reply: Reply, context: Context):
        """Called from cow's sync main thread; Slack Web client is sync-safe."""
        if self._client is None:
            # Raise rather than return: a scheduled push routes through this same
            # send(), and the scheduler treats a silent return as "delivered" and
            # deletes a one-time task.
            raise RuntimeError("[Slack] client not ready, cannot send")

        # A scheduled push has no inbound event, so it only carries `receiver`
        # -- see `agent/task/origin.delivery_context`. Our own inbound handler
        # records the same channel id under both names.
        channel_id = context.get("slack_channel") or context.get("receiver")
        thread_ts = context.get("slack_thread_ts")
        if not channel_id:
            raise RuntimeError("[Slack] no channel to send to: slack_channel/receiver both empty")

        progress = {"sent": False}
        try:
            self._do_send(reply, channel_id, thread_ts, progress)
            logger.info(f"[Slack] sent reply (type={reply.type}, channel={channel_id})")
        except Exception as e:
            logger.error(f"[Slack] send failed: {e}", exc_info=True)
            # chat_channel._send retries the whole reply: only worth it when nothing went out.
            if not progress["sent"]:
                raise

    def _do_send(self, reply: Reply, channel_id: str, thread_ts, progress: dict = None):
        progress = {} if progress is None else progress
        rtype = reply.type
        content = reply.content

        if rtype in (ReplyType.TEXT, ReplyType.INFO, ReplyType.ERROR):
            text = str(content) if content is not None else ""
            if not text:
                return
            # Slack caps a message around 40k chars; split conservatively
            for chunk in split_markdown(text, 3500):
                self._client.chat_postMessage(
                    channel=channel_id, text=self._encode_slack_entities(chunk), thread_ts=thread_ts,
                )
                progress["sent"] = True

        elif rtype == ReplyType.IMAGE:
            # Already a local BytesIO; upload it directly
            content.seek(0)
            self._client.files_upload_v2(
                channel=channel_id, file=content, filename="image.png", thread_ts=thread_ts,
            )

        elif rtype == ReplyType.IMAGE_URL:
            url = str(content)
            if url.startswith("file://"):
                local = url[7:]
                self._client.files_upload_v2(
                    channel=channel_id, file=local, thread_ts=thread_ts,
                )
            else:
                # Post the URL as text; Slack will unfurl it as an image preview
                self._client.chat_postMessage(channel=channel_id, text=url, thread_ts=thread_ts)

        elif rtype in (ReplyType.VOICE, ReplyType.FILE, ReplyType.VIDEO):
            local = content[7:] if isinstance(content, str) and content.startswith("file://") else content
            caption = self._encode_slack_entities(getattr(reply, "text_content", None) or "") or None
            file_name = getattr(reply, "file_name", None) or None
            downloaded = None
            try:
                if isinstance(local, str) and local.startswith(("http://", "https://")):
                    # A file reply may carry an http(s) URL instead of a local path.
                    url_path = urlparse(local).path
                    downloaded = state_dir.tmp_file("slack_file", os.path.splitext(url_path)[1] or ".bin")
                    download_to_file(local, downloaded, MAX_FILE_BYTES, timeout=60,
                                     max_seconds=_MAX_REMOTE_FILE_SECONDS, guarded=True)
                    # The published URL's last segment is a random hash, not the user's file name.
                    file_name = file_name or os.path.basename(url_path)
                    local = downloaded
                self._client.files_upload_v2(
                    channel=channel_id, file=local, filename=file_name,
                    initial_comment=caption, thread_ts=thread_ts,
                )
            finally:
                remove_download(downloaded)

        else:
            # Fallback: send as plain text
            self._client.chat_postMessage(
                channel=channel_id, text=self._encode_slack_entities(str(content)), thread_ts=thread_ts,
            )
