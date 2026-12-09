"""Per-app Feishu memory grants and private chat settings."""

import re


# Keep the stored key so existing grants and derived session IDs survive.
OWNER_IDS = "feishu_owner_open_ids"
LEGACY_OWNER_ID = "feishu_owner_open_id"
LEGACY_SHARE_MEMORY = "feishu_share_workspace_memory"
MEMORY_MODE = "feishu_private_memory_mode"
PRIVATE_CHAT_ENABLED = "feishu_private_chat_enabled"
INSTANCE_ONLY_KEYS = (OWNER_IDS, MEMORY_MODE, PRIVATE_CHAT_ENABLED)
DEFAULT_MEMORY_MODE = "owner_workspace"
MEMORY_MODES = (DEFAULT_MEMORY_MODE, "per_user", "shared")


def _is_open_id(value):
    return isinstance(value, str) and re.fullmatch(r"ou_[A-Za-z0-9_-]+", value) is not None


def parse_owner_ids(value):
    """Accept a JSON list or comma/whitespace-delimited form input."""
    if isinstance(value, str):
        value = [item for item in re.split(r"[,，\s]+", value) if item]
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not _is_open_id(item.strip())
        for item in value
    ):
        raise ValueError("Feishu memory grants require Open IDs starting with ou_")
    return list(dict.fromkeys(item.strip() for item in value))


def owner_ids(settings):
    try:
        return parse_owner_ids(settings.get(OWNER_IDS, []))
    except ValueError:
        return []


def memory_mode(settings):
    value = settings.get(MEMORY_MODE)
    return value if value in MEMORY_MODES else DEFAULT_MEMORY_MODE


def reset_replaced_app_settings(previous, updates):
    """Prevent an edited App ID from carrying over the old bot's trust."""
    if "feishu_app_id" not in updates or updates["feishu_app_id"] == previous.get("feishu_app_id"):
        return
    if OWNER_IDS not in updates or updates[OWNER_IDS] == owner_ids(previous):
        updates[OWNER_IDS] = []
    if MEMORY_MODE not in updates or updates[MEMORY_MODE] == "shared":
        updates[MEMORY_MODE] = DEFAULT_MEMORY_MODE
