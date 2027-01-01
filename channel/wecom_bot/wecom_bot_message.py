import os
import re
import base64

from bridge.context import ContextType
from channel.chat_message import ChatMessage
from common.log import logger
from common import state_dir
from common.media_download import MAX_FILE_BYTES, download_bytes
from Crypto.Cipher import AES


MAGIC_SIGNATURES = [
    (b"%PDF", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"RIFF", ".webp"),  # RIFF....WEBP, further checked below
    (b"PK\x03\x04", ".zip"),  # zip / docx / xlsx / pptx
    (b"\x1f\x8b", ".gz"),
    (b"Rar!\x1a\x07", ".rar"),
    (b"7z\xbc\xaf\x27\x1c", ".7z"),
    (b"\x00\x00\x00", ".mp4"),  # ftyp box, further checked below
    (b"#!AMR", ".amr"),
]

OFFICE_ZIP_MARKERS = {
    b"word/": ".docx",
    b"xl/": ".xlsx",
    b"ppt/": ".pptx",
}


def _guess_ext_from_bytes(data: bytes) -> str:
    """Guess file extension from file content magic bytes."""
    if not data or len(data) < 8:
        return ""
    for sig, ext in MAGIC_SIGNATURES:
        if data[:len(sig)] == sig:
            if ext == ".webp" and data[8:12] != b"WEBP":
                continue
            if ext == ".mp4":
                if b"ftyp" not in data[4:12]:
                    continue
            if ext == ".zip":
                for marker, office_ext in OFFICE_ZIP_MARKERS.items():
                    if marker in data[:2000]:
                        return office_ext
                return ".zip"
            return ext
    return ""


def _decrypt_media(url: str, aeskey: str) -> bytes:
    """
    Download and decrypt AES-256-CBC encrypted media from wecom bot.
    Returns decrypted bytes.
    """
    key = base64.b64decode(aeskey + "=" * (-len(aeskey) % 4))
    if len(key) != 32:
        raise ValueError(f"Invalid AES key length: {len(key)}, expected 32")

    encrypted = download_bytes(url, MAX_FILE_BYTES, timeout=(5, 30))
    if not encrypted or len(encrypted) % AES.block_size:
        raise ValueError("Invalid encrypted media length")

    iv = key[:16]
    cipher = AES.new(key, AES.MODE_CBC, iv)
    decrypted = cipher.decrypt(encrypted)

    pad_len = decrypted[-1]
    if not 1 <= pad_len <= 32 or decrypted[-pad_len:] != bytes([pad_len]) * pad_len:
        raise ValueError("Invalid PKCS7 padding")
    return decrypted[:-pad_len]


def _get_tmp_dir() -> str:
    """Return the workspace tmp directory (absolute path), creating it if needed."""
    return str(state_dir.tmp_dir())


# An "@name" that opens a group message's text, or one that ends it and follows
# whitespace (unlike the end of an e-mail address or a link), with the
# whitespace around it.
_LEADING_MENTION_RE = re.compile(r"^\s*@\S+\s*")
_TRAILING_MENTION_RE = re.compile(r"(?:^|\s)@\S+\s*$")


def _strip_bot_mention(texts: list) -> list:
    """Remove the bot's @-mention from the text of a group message.

    ``texts`` are the pieces of the message's text, in order: the content of a
    text message, or the text items of a mixed one. Each comes back trimmed.

    WeCom only pushes a group message to the bot when the bot is @-mentioned in
    it, and its receive-message docs show the mention as plain text at the
    start of the message ("@RobotA hello robot"); the message carries no
    mention list or bot name. So the "@name" that opens the text is taken as
    the bot's or, when none does, one that ends it, as in a command typed
    before the mention ("/cancel @RobotA"). Any other "@" (an e-mail address,
    a link, another member's mention, a decorator) is part of what the user
    wrote and stays.
    """
    texts = list(texts)
    if texts:
        texts[0], found = _LEADING_MENTION_RE.subn("", texts[0], count=1)
        if not found:
            texts[-1] = _TRAILING_MENTION_RE.sub("", texts[-1], count=1)
    return [text.strip() for text in texts]


class WecomBotMessage(ChatMessage):
    """Message wrapper for wecom bot (websocket long-connection mode)."""

    def __init__(self, msg_body: dict, is_group: bool = False, default_aeskey: str = ""):
        super().__init__(msg_body)
        self.msg_id = msg_body.get("msgid")
        self.create_time = msg_body.get("create_time")
        self.is_group = is_group
        # In callback (webhook) mode the media bodies carry no per-message aeskey;
        # the download url is encrypted with the bot's EncodingAESKey instead.
        self._default_aeskey = default_aeskey

        msg_type = msg_body.get("msgtype")
        from_userid = msg_body.get("from", {}).get("userid", "")
        chat_id = msg_body.get("chatid", "")
        bot_id = msg_body.get("aibotid", "")

        if msg_type == "text":
            self.ctype = ContextType.TEXT
            content = msg_body.get("text", {}).get("content", "")
            if is_group:
                content = _strip_bot_mention([content])[0]
            self.content = content

        elif msg_type == "voice":
            self.ctype = ContextType.TEXT
            self.content = msg_body.get("voice", {}).get("content", "")

        elif msg_type == "image":
            self.ctype = ContextType.IMAGE
            image_info = msg_body.get("image", {})
            image_url = image_info.get("url", "")
            aeskey = image_info.get("aeskey", "") or self._default_aeskey
            tmp_dir = _get_tmp_dir()
            image_path = os.path.join(tmp_dir, f"wecom_{self.msg_id}.png")

            try:
                data = _decrypt_media(image_url, aeskey)
                with open(image_path, "wb") as f:
                    f.write(data)
                self.content = image_path
                self.image_path = image_path
                logger.info(f"[WecomBot] Image downloaded: {image_path}")
            except Exception as e:
                logger.error(f"[WecomBot] Failed to download image: {e}")
                self.content = "[Image download failed]"
                self.image_path = None

        elif msg_type == "mixed":
            self.ctype = ContextType.TEXT
            text_parts = []
            image_refs = []
            mixed_items = msg_body.get("mixed", {}).get("msg_item", [])
            tmp_dir = _get_tmp_dir()

            for idx, item in enumerate(mixed_items):
                item_type = item.get("msgtype")
                if item_type == "text":
                    text_parts.append(item.get("text", {}).get("content", ""))
                elif item_type == "image":
                    img_info = item.get("image", {})
                    img_url = img_info.get("url", "")
                    img_aeskey = img_info.get("aeskey", "") or self._default_aeskey
                    img_path = os.path.join(tmp_dir, f"wecom_{self.msg_id}_{idx}.png")
                    try:
                        img_data = _decrypt_media(img_url, img_aeskey)
                        with open(img_path, "wb") as f:
                            f.write(img_data)
                        image_refs.append(f"[图片: {img_path}]")
                    except Exception as e:
                        logger.error(f"[WecomBot] Failed to download mixed image: {e}")
                        # Keep a marker so the agent knows something was sent.
                        image_refs.append("[图片下载失败]")

            if is_group:
                # The mention can open the first text item or end the last one.
                text_parts = _strip_bot_mention(text_parts)
            content_parts = [txt for txt in text_parts if txt] + image_refs
            self.content = "\n".join(content_parts) if content_parts else "[Mixed message]"

        elif msg_type == "file":
            self.ctype = ContextType.FILE
            file_info = msg_body.get("file", {})
            file_url = file_info.get("url", "")
            aeskey = file_info.get("aeskey", "") or self._default_aeskey
            tmp_dir = _get_tmp_dir()
            base_path = os.path.join(tmp_dir, f"wecom_{self.msg_id}")
            self.content = base_path

            def _download_file():
                try:
                    data = _decrypt_media(file_url, aeskey)
                    ext = _guess_ext_from_bytes(data)
                    final_path = base_path + ext
                    with open(final_path, "wb") as f:
                        f.write(data)
                    self.content = final_path
                    logger.info(f"[WecomBot] File downloaded: {final_path}")
                except Exception as e:
                    logger.error(f"[WecomBot] Failed to download file: {e}")
            self._prepare_fn = _download_file

        elif msg_type == "video":
            self.ctype = ContextType.FILE
            video_info = msg_body.get("video", {})
            video_url = video_info.get("url", "")
            aeskey = video_info.get("aeskey", "") or self._default_aeskey
            tmp_dir = _get_tmp_dir()
            self.content = os.path.join(tmp_dir, f"wecom_{self.msg_id}.mp4")

            def _download_video():
                try:
                    data = _decrypt_media(video_url, aeskey)
                    with open(self.content, "wb") as f:
                        f.write(data)
                    logger.info(f"[WecomBot] Video downloaded: {self.content}")
                except Exception as e:
                    logger.error(f"[WecomBot] Failed to download video: {e}")
            self._prepare_fn = _download_video

        else:
            raise NotImplementedError(f"Unsupported message type: {msg_type}")

        self.from_user_id = from_userid
        self.to_user_id = bot_id
        if is_group:
            self.other_user_id = chat_id
            self.actual_user_id = from_userid
            self.actual_user_nickname = from_userid
            # WeCom only pushes a group message once the bot has been addressed in
            # it, and the "@" was already stripped from the text above. So this is
            # the same "reached here in a group means we were mentioned" case that
            # dingtalk / discord / slack / telegram record as is_at. Without it
            # ChatChannel's group gate finds neither a configured prefix nor an
            # @-mention and returns None, so the message never reached the agent.
            self.is_at = True
        else:
            self.other_user_id = from_userid
            self.actual_user_id = from_userid
