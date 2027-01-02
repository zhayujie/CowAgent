import web
from wechatpy.crypto import WeChatCrypto
from wechatpy.exceptions import InvalidSignatureException
from wechatpy.utils import check_signature

import os

from bridge.context import ContextType
from channel.file_cache import get_file_cache
from common.log import logger
from config import conf

MAX_UTF8_LEN = 2048


class WeChatAPIException(Exception):
    pass


def verify_server(data):
    try:
        signature = data.signature
        timestamp = data.timestamp
        nonce = data.nonce
        echostr = data.get("echostr", None)
        token = conf().get("wechatmp_token")  # 请按照公众平台官网\基本配置中信息填写
        # Reject when token is empty: an empty token reduces signature verification
        # to a predictable hash over attacker-controlled values.
        if not token:
            raise web.Forbidden("wechatmp_token is not configured")
        check_signature(token, signature, timestamp, nonce)
        return echostr
    except InvalidSignatureException:
        raise web.Forbidden("Invalid signature")
    except web.Forbidden:
        raise
    except Exception as e:
        raise web.Forbidden(str(e))


def cache_lone_image(wechatmp_msg):
    """Agent mode: cache a lone image until the user's next text. Returns True if cached.

    Agent mode never reads memory.USER_IMAGE_CACHE, so an image produced as
    ContextType.IMAGE would be lost (same handling as wechat_kf / wechatcom).
    """
    if not conf().get("agent", True) or wechatmp_msg.ctype != ContextType.IMAGE:
        return False
    try:
        wechatmp_msg.prepare()  # download to local tmp path
        # prepare() swallows a failed download; never hand the agent a missing path.
        if not os.path.exists(wechatmp_msg.content):
            raise FileNotFoundError(wechatmp_msg.content)
        get_file_cache().add(wechatmp_msg.from_user_id, wechatmp_msg.content, file_type="image")
    except Exception as e:
        logger.warning(f"[wechatmp] cache image failed: {e}")
    return True


def attach_cached_files(wechatmp_msg):
    """Agent mode: append cached image/file refs to a text message. Returns True if any."""
    if not conf().get("agent", True) or wechatmp_msg.ctype != ContextType.TEXT:
        return False
    cached = get_file_cache().get(wechatmp_msg.from_user_id)
    if not cached:
        return False
    refs = [f"[图片: {f['path']}]" if f["type"] == "image" else f"[文件: {f['path']}]" for f in cached]
    wechatmp_msg.content = wechatmp_msg.content + "\n" + "\n".join(refs)
    return True
