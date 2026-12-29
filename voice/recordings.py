# encoding:utf-8

"""
The voice messages users recorded, kept so a conversation can play them back.

A recording sits in its Agent's upload folder, like the ones the web console
receives, and is served from there. It goes when its conversation is deleted,
when it gets old, or when the folder's recordings outgrow the size cap.
"""

import os
import random
import shutil
import threading
import time
from typing import Iterable, Optional
from urllib.parse import parse_qs, urlparse

from common.log import logger

PREFIX = "voice_input_"
MAX_AGE_SECONDS = 30 * 24 * 3600
MAX_TOTAL_BYTES = 500 * 1024 * 1024
_PRUNE_INTERVAL_SECONDS = 6 * 3600

# What browsers and phones play. Chat apps also send silk and amr, which they don't.
_PLAYABLE = (".webm", ".ogg", ".mp4", ".m4a", ".mp3", ".wav")

_prune_lock = threading.Lock()
_pruned_at = {}


def recordings_dir(agent_id: Optional[str] = None) -> str:
    from agent.registry import get_agent_registry
    path = os.path.join(get_agent_registry().get(agent_id).workspace, "tmp")
    os.makedirs(path, exist_ok=True)
    return path


def new_name(ext: str) -> str:
    return f"{PREFIX}{time.strftime('%Y%m%d%H%M%S')}_{random.randint(0, 999999):06d}{ext}"


def url_for(name: str, agent_id: Optional[str] = None) -> str:
    return f"/uploads/{name}" + (f"?agent_id={agent_id}" if agent_id else "")


def _playable_ext(path: str) -> Optional[str]:
    """The extension to keep a recording under, or None when players don't take it."""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".opus", ".oga"):
        ext = ".ogg"
    return ext if ext in _PLAYABLE else None


def keep(source: str, wav: Optional[str] = None, agent_id: Optional[str] = None) -> str:
    """Move a voice message into the Agent's recordings and return its URL.

    ``wav`` is its decoded copy, kept instead when the original's format does
    not play in a browser. Returns "" when neither can be kept.
    """
    try:
        for path in (source, wav):
            ext = _playable_ext(path) if path and os.path.isfile(path) else None
            if not ext or not os.path.getsize(path):
                continue
            folder = recordings_dir(agent_id)
            name = new_name(ext)
            shutil.move(path, os.path.join(folder, name))
            # Its age counts from when it was kept, not from the source's mtime.
            os.utime(os.path.join(folder, name))
            prune(folder)
            return url_for(name, agent_id)
    except Exception as e:
        logger.warning(f"[Voice] Could not keep the recording: {e}")
    return ""


def resolve(url, agent_id: Optional[str] = None) -> Optional[str]:
    """The file behind a recording's URL, or None unless it is a recording that exists.

    ``agent_id`` applies when the URL names no Agent. The URL may come from a
    client, so only a recording's own name inside the folder is accepted.
    """
    if not isinstance(url, str) or not url:
        return None
    try:
        parsed = urlparse(url)
        prefix, _, name = parsed.path.rpartition("/")
        if prefix != "/uploads" or not name.startswith(PREFIX) or name != os.path.basename(name):
            return None
        owner = (parse_qs(parsed.query).get("agent_id") or [None])[0] or agent_id
        path = os.path.join(recordings_dir(owner), name)
        return path if os.path.isfile(path) and not os.path.islink(path) else None
    except Exception as e:
        logger.debug(f"[Voice] Not a recording: {e}")
        return None


def accept(url, agent_id: Optional[str] = None) -> str:
    """The URL to store for a recording a client sent with a message, or "".

    Rebuilt from the file found among this Agent's recordings, so nothing else
    a client puts into the URL is kept.
    """
    path = urlparse(url).path if isinstance(url, str) else ""
    return url_for(os.path.basename(path), agent_id) if resolve(path, agent_id) else ""


def remove(urls: Iterable[str], agent_id: Optional[str] = None) -> None:
    for url in urls:
        path = resolve(url, agent_id)
        if not path:
            continue
        try:
            os.remove(path)
        except OSError as e:
            logger.warning(f"[Voice] Could not delete a recording: {e}")


def prune(folder: str, force: bool = False) -> int:
    """Delete recordings past the age limit, then the oldest ones over the size cap.

    Runs at most every few hours per folder unless forced, so every new
    recording can call it.
    """
    now = time.time()
    with _prune_lock:
        if not force and now - _pruned_at.get(folder, 0) < _PRUNE_INTERVAL_SECONDS:
            return 0
        _pruned_at[folder] = now
    kept = []
    removed = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(PREFIX) and entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    kept.append((stat.st_mtime, stat.st_size, entry.path))
    except OSError:
        return 0
    total = sum(size for _, size, _ in kept)
    for mtime, size, path in sorted(kept):
        if now - mtime <= MAX_AGE_SECONDS and total <= MAX_TOTAL_BYTES:
            break
        try:
            os.remove(path)
        except OSError:
            continue
        total -= size
        removed += 1
    if removed:
        logger.info(f"[Voice] Removed {removed} old recording(s) from {folder}")
    return removed


def prune_all() -> None:
    """Prune every Agent's folder, at startup."""
    try:
        from agent.registry import get_agent_registry
        for profile in get_agent_registry().list():
            prune(os.path.join(profile.workspace, "tmp"), force=True)
    except Exception as e:
        logger.warning(f"[Voice] Recording cleanup failed: {e}")
