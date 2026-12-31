import hmac
import io
import os
import re
import sys
from typing import Optional
from urllib.parse import urlparse
from common.log import logger
from common.markdown_fence import transform_outside_fences
from common.moved_paths import rebase_moved_path
from common.deployment import is_desktop

def fsize(file):
    if isinstance(file, io.BytesIO):
        return file.getbuffer().nbytes
    elif isinstance(file, str):
        return os.path.getsize(file)
    elif hasattr(file, "seek") and hasattr(file, "tell"):
        pos = file.tell()
        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(pos)
        return size
    else:
        raise TypeError("Unsupported type")


def flatten_to_rgb(img):
    """Convert a PIL image to RGB for JPEG, with transparent areas on white rather than black."""
    from PIL import Image
    if img.mode in ("I", "I;16"):
        # 16-bit grayscale: scale it to 8 bits, or the conversion below clips it to white.
        img = img.point(lambda v: v / 256)
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        img = Image.new("RGB", rgba.size, "white")
        img.paste(rgba, mask=rgba)
        return img
    return img.convert("RGB")


def compress_imgfile(file, max_size):
    if fsize(file) <= max_size:
        return file
    from PIL import Image, ImageOps
    file.seek(0)
    img = Image.open(file)
    rgb_image = flatten_to_rgb(ImageOps.exif_transpose(img))
    quality = 95
    min_quality = 10
    while True:
        out_buf = io.BytesIO()
        rgb_image.save(out_buf, "JPEG", quality=quality)
        if fsize(out_buf) <= max_size or quality <= min_quality:
            # Stop at min_quality: further decrements would pass an invalid
            # quality (<1) to PIL and the loop would otherwise never terminate
            # for images that cannot be compressed below max_size.
            return out_buf
        quality -= 5


def split_string_by_utf8_length(string, max_length, max_split=0):
    if max_length <= 0:
        raise ValueError("max_length must be positive")
    encoded = string.encode("utf-8")
    start, end = 0, 0
    result = []
    while end < len(encoded):
        if max_split > 0 and len(result) >= max_split:
            result.append(encoded[start:].decode("utf-8"))
            break
        end = min(start + max_length, len(encoded))
        # 如果当前字节不是 UTF-8 编码的开始字节，则向前查找直到找到开始字节为止
        while end < len(encoded) and (encoded[end] & 0b11000000) == 0b10000000:
            end -= 1
        if end == start:
            raise ValueError("max_length cannot fit the next UTF-8 character")
        result.append(encoded[start:end].decode("utf-8"))
        start = end
    return result


def get_path_suffix(path):
    # Local filenames may legitimately contain URL query/fragment characters.
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path):
        path = urlparse(path).path
    return os.path.splitext(path)[-1].lstrip('.')


def convert_webp_to_png(webp_image):
    from PIL import Image
    try:
        webp_image.seek(0)
        img = Image.open(webp_image).convert("RGBA")
        png_image = io.BytesIO()
        img.save(png_image, format="PNG")
        png_image.seek(0)
        return png_image
    except Exception as e:
        logger.error(f"Failed to convert WEBP to PNG: {e}")
        raise


# An inline code span on one line (a backtick run closed by the next run of the
# same length), a ** or a line break.
_BOLD_TOKEN = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)|\*\*|\n")


def remove_markdown_symbol(text: str):
    # 移除markdown格式，目前先移除**
    # Code blocks and inline code keep their **, as in {**a, **b} or **kwargs.
    if not text:
        return text
    return transform_outside_fences(text, _remove_bold)


def _remove_bold(text: str) -> str:
    # As in Markdown, ** opens bold only before a non-space character and
    # closes it only after one, so the operator in "2 ** 10" is not taken for
    # bold, and a closing ** pairs with the nearest opening ** before it. Pairs
    # are only looked for within one line.
    paired, stars, openers = set(), [], []  # stars: each ** of the line
    for token in _BOLD_TOKEN.finditer(text):
        start = token.start()
        if token.group(1):  # inline code
            continue
        if token.group() == "\n":
            if openers:  # a ** after a colon may still close one of them
                _pair_after_colon(text, stars, paired)
            stars.clear()
            openers.clear()
            continue
        stars.append(start)
        can_close = start > 0 and not text[start - 1].isspace()
        can_open = start + 2 < len(text) and not text[start + 2].isspace()
        if can_close and openers and openers[-1] + 2 < start:  # and not empty
            paired.update((openers.pop(), start))
        elif can_open:
            openers.append(start)
    if openers:
        _pair_after_colon(text, stars, paired)
    # Drop the ** of each pair.
    parts, last = [], 0
    for start in sorted(paired):
        parts.append(text[last:start])
        last = start + 2
    return "".join(parts) + text[last:]


def _pair_after_colon(text: str, stars: list, paired: set) -> None:
    # Models also write "**Note: **text", with the space inside the bold. So
    # once a line is paired, a ** left over after a colon and spaces or tabs
    # closes the nearest leftover ** before it that can open.
    openers = []
    for start in stars:
        if start in paired:
            continue
        before = start
        while before > 0 and text[before - 1] in " \t":
            before -= 1
        if openers and before > 0 and text[before - 1] in ":：":
            paired.update((openers.pop(), start))
        elif start + 2 < len(text) and not text[start + 2].isspace():
            openers.append(start)


def expand_path(path: str) -> str:
    """
    Expand user path with proper Windows support.
    
    On Windows, os.path.expanduser('~') may not work properly in some shells (like PowerShell).
    This function provides a more robust path expansion.
    
    Args:
        path: Path string that may contain ~
        
    Returns:
        Expanded absolute path
    """
    if not path:
        return path
    
    # Try standard expansion first
    expanded = os.path.expanduser(path)
    
    # If expansion didn't work (path still starts with ~), use HOME or USERPROFILE
    if expanded.startswith('~'):
        import platform
        if platform.system() == 'Windows':
            # On Windows, try USERPROFILE first, then HOME
            home = os.environ.get('USERPROFILE') or os.environ.get('HOME')
        else:
            # On Unix-like systems, use HOME
            home = os.environ.get('HOME')
        
        if home:
            # Replace ~ with home directory
            if path == '~':
                expanded = home
            elif path.startswith('~/') or path.startswith('~\\'):
                expanded = os.path.join(home, path[2:])
    
    return rebase_moved_path(expanded)


def constant_time_equals(left: str, right: str) -> bool:
    """Timing-safe string comparison that answers False instead of raising.

    ``hmac.compare_digest`` raises on non-ASCII ``str``, so request-supplied
    values are compared as UTF-8 bytes; ``surrogatepass`` also covers the lone
    surrogates JSON and query strings can carry.
    """
    return hmac.compare_digest(
        left.encode("utf-8", "surrogatepass"),
        right.encode("utf-8", "surrogatepass"),
    )


def is_cloud_deployment() -> bool:
    if os.environ.get("CLOUD_DEPLOYMENT_ID"):
        return True
    try:
        from config import conf
        if conf().get("cloud_deployment_id"):
            return True
    except Exception:
        pass
    return False


# Above this value a reported memory limit means "unlimited" rather than a real
# cap (the kernel exposes a near-64-bit sentinel when no limit is set).
_NO_MEMORY_LIMIT_THRESHOLD = 1 << 53


def _read_int_file(path: str):
    try:
        with open(path, "r") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def _read_stat_file(path: str) -> dict:
    """Parse a whitespace-separated ``key value`` file into {key: int}."""
    stats = {}
    try:
        with open(path, "r") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        stats[parts[0]] = int(parts[1])
                    except ValueError:
                        continue
    except OSError:
        pass
    return stats


def memory_headroom_mb():
    """MB of additional memory a new child process can claim, or None.

    Returns None when the runtime enforces no memory limit — the normal case for
    a plain install, where the caller should skip any budget check.

    Only unreclaimable memory (anonymous pages, unevictable pages, kernel slab)
    counts as used. Page cache is deliberately excluded: it grows to fill the
    whole limit and is dropped on demand, so counting it would make the headroom
    look permanently exhausted.
    """
    # Unified hierarchy (cgroup v2).
    limit = _read_int_file("/sys/fs/cgroup/memory.max")
    if limit is not None:
        stats = _read_stat_file("/sys/fs/cgroup/memory.stat")
        used = (
            stats.get("anon", 0)
            + stats.get("unevictable", 0)
            + stats.get("slab_unreclaimable", 0)
        )
    else:
        # Legacy hierarchy (cgroup v1).
        limit = _read_int_file("/sys/fs/cgroup/memory/memory.limit_in_bytes")
        if limit is None:
            return None
        stats = _read_stat_file("/sys/fs/cgroup/memory/memory.stat")
        used = stats.get("total_rss", stats.get("rss", 0))

    if limit >= _NO_MEMORY_LIMIT_THRESHOLD:
        return None
    return max(0.0, (limit - used) / (1024 * 1024))


def apply_cloud_user(headers: dict) -> dict:
    """
    Tag *headers* with the console user driving this request, when there is one.

    Read through sys.modules so purely local runs, where the cloud client is
    never imported, stay untouched.
    """
    module = sys.modules.get("common.cloud_client")
    user_id = module.current_user_id() if module else None
    if user_id:
        headers["X-User-Id"] = user_id
    return headers


def _deployment_id() -> str:
    """Server-side deployment id, or '' when unset."""
    dep = os.environ.get("CLOUD_DEPLOYMENT_ID", "")
    if dep:
        return dep
    try:
        from config import conf
        return conf().get("cloud_deployment_id", "") or ""
    except Exception:
        return ""


def get_client_source() -> str:
    """Coarse runtime origin, for stats only. First match wins."""
    if _deployment_id():
        return "cloud"
    explicit = (os.environ.get("COW_CLIENT_SOURCE") or "").strip()
    if explicit:
        return explicit
    if is_desktop():
        return "desktop"
    return "open-source"


def _client_os() -> str:
    """Coarse OS family (mac / windows / linux), for stats only."""
    p = sys.platform
    if p.startswith("darwin"):
        return "mac"
    if p.startswith("win"):
        return "windows"
    if p.startswith("linux"):
        return "linux"
    return p or ""


def set_agent_run_id(run_id: Optional[str]):
    """Set the ambient run id. Kept for callers that only need the run id and
    do not carry a full RuntimeIdentity; it writes the single source of truth,
    ``RuntimeIdentity.run_id``, so this value and the identity never diverge.

    Returns a token accepted by ``clear_agent_run_id``.
    """
    from common.runtime_identity import current_identity, _current

    value = str(run_id).strip() if run_id is not None and str(run_id).strip() else None
    return _current.set(current_identity().derive(run_id=value))


def clear_agent_run_id(token) -> None:
    from common.runtime_identity import _current

    try:
        _current.reset(token)
    except Exception:
        pass


def current_agent_run_id() -> Optional[str]:
    """Current run id: the ambient ``RuntimeIdentity`` first, else the value
    passed to a child process via the COW_AGENT_RUN_ID env var.

    One source of truth: subagents and delegated work set the run id through
    ``RuntimeIdentity`` (via ``identity_scope``), and this reads the same field
    so the id carried on state paths matches the one tagged onto outbound
    requests via the ``X-Agent-Run-Id`` header.
    """
    from common.runtime_identity import current_identity

    return (
        current_identity().run_id
        or (os.environ.get("COW_AGENT_RUN_ID") or "").strip()
        or None
    )


def apply_client_source(headers: dict) -> dict:
    """Tag headers with the runtime origin (and deployment id when set)."""
    headers["X-Client-Source"] = get_client_source()
    os_family = _client_os()
    if os_family:
        headers["X-Client-OS"] = os_family
    version = (os.environ.get("COW_CLIENT_VERSION") or "").strip()
    if version:
        headers["X-Client-Version"] = version
    run_id = current_agent_run_id()
    if run_id:
        headers["X-Agent-Run-Id"] = run_id
    dep = _deployment_id()
    if dep:
        headers["X-Deployment-Id"] = dep
    return headers


def get_cloud_headers(api_key: str) -> dict:
    """
    Build standard headers for LinkAI API requests,
    including client_id when available.
    """
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    try:
        from linkai import LinkAIClient
        client_id = LinkAIClient.fetch_client_id()
        if client_id:
            headers["X-Client-Id"] = client_id
    except Exception:
        pass
    apply_client_source(headers)
    return apply_cloud_user(headers)


_TAIL_CHUNK_BYTES = 8192


def tail_lines(path, limit, end_offset=None):
    """Return the last *limit* lines of *path*, without reading the whole file.

    Lines keep their trailing newline (the last one may have none).
    An optional byte offset limits replay to an already captured file boundary.
    """
    if limit <= 0:
        return []
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        remaining = f.tell()
        if end_offset is not None:
            remaining = min(remaining, end_offset)
        blocks = []
        newlines = 0
        while remaining > 0 and newlines <= limit:
            read_size = min(_TAIL_CHUNK_BYTES, remaining)
            remaining -= read_size
            f.seek(remaining)
            block = f.read(read_size)
            newlines += block.count(b"\n")
            blocks.append(block)
        data = b"".join(reversed(blocks))
    return [
        line.decode("utf-8", errors="replace")
        for line in data.splitlines(keepends=True)[-limit:]
    ]


# requests quotes the full URL, query included, in the exceptions it raises.
_SECRET_QUERY_RE = re.compile(
    r"((?:access_token|refresh_token|api_key|apikey|client_secret|client_id"
    r"|app_secret|app_key|secret|token|password)=)[^&\s\"')\]]+",
    re.IGNORECASE,
)


def scrub_secrets(text) -> str:
    """Mask credential query values in *text* before it is logged or shown."""
    return _SECRET_QUERY_RE.sub(r"\1***", str(text))


def image_mime(data: bytes, default: str = "") -> str:
    """The MIME type of the image ``data`` starts with, else ``default``.
    A file's name can't be trusted: chat apps save JPEGs as ``.png``, and
    model APIs refuse a type that doesn't match the bytes."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return default
