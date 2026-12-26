"""One-shot, direct OpenAI Responses media inputs for GPT-6.3 Astra."""
import base64
import json
import math
import re
import subprocess
from contextlib import contextmanager
from pathlib import Path

import requests

from common.log import logger
from models.openai import responses_adapter
from models.openai.openai_http_client import OpenAIHTTPError

# A local cap before base64/multipart expansion, below both API limits.
_MAX_BYTES = 20 * 1024 * 1024
_MP4_BRANDS = {b"isom", b"iso2", b"mp41", b"mp42", b"avc1"}
_AUDIO_TYPES = {"wav": "audio/wav", "ogg": "audio/ogg", "mp3": "audio/mpeg"}


def read_media(path, kind):
    """Check the container and tracks, not just a sender-provided extension."""
    path = Path(path)
    try:
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= _MAX_BYTES:
            return None
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-protocol_whitelist", "file",
             "-format_whitelist", "wav,ogg,mp3,mov", "-show_entries",
             "format=format_name,duration:stream=codec_type,channels,sample_rate",
             "-of", "json", str(path.absolute())],
            capture_output=True, timeout=5, check=True,
        )
        info = json.loads(probe.stdout)
        fmt = info["format"]["format_name"].split(",")[0]
        tracks = info["streams"]
        duration = float(info["format"]["duration"])
        if not math.isfinite(duration) or duration <= 0:
            return None
        if kind == "audio":
            if fmt not in _AUDIO_TYPES or len(tracks) != 1 or tracks[0]["codec_type"] != "audio":
                return None
            rate, channels = int(tracks[0]["sample_rate"]), int(tracks[0]["channels"])
            # Estimate PCM16 size before submission. The API checks the actual decoded size.
            if (rate <= 0 or channels <= 0 or duration > 1200
                    or duration * rate * channels * 2 > 64 * 1024 * 1024):
                return None
            mime = _AUDIO_TYPES[fmt]
        elif kind == "video" and fmt == "mov" and any(t["codec_type"] == "video" for t in tracks):
            mime = "video/mp4"
        else:
            return None
        with path.open("rb") as f:
            data = f.read(_MAX_BYTES + 1)
        if not data or len(data) > _MAX_BYTES:
            return None
        if kind == "video" and (data[4:8] != b"ftyp" or data[8:12] not in _MP4_BRANDS):
            return None
        return mime, data
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


@contextmanager
def _uploaded_video(client, api_key, timeout, data):
    url = client.api_base + "/files"
    headers = client._build_headers(api_key, None, url)
    headers.pop("Content-Type", None)
    request_timeout = timeout or client.timeout
    options = dict(headers=headers, proxies=client.proxies, allow_redirects=False)
    # Expiry covers an interrupted upload, lost response or failed DELETE.
    upload = requests.post(
        url, files={"file": ("video.mp4", data, "video/mp4")},
        data={"purpose": "user_data", "expires_after[anchor]": "created_at",
              "expires_after[seconds]": "3600"},
        timeout=request_timeout, **options,
    )
    if not 200 <= upload.status_code < 300:
        raise ValueError("Video upload failed")
    file_id = upload.json()["id"]
    if not re.fullmatch(r"file-[A-Za-z0-9_-]+", file_id):
        raise ValueError("Invalid upload response")
    try:
        yield file_id
    finally:
        try:
            deleted = requests.delete(f"{url}/{file_id}", timeout=request_timeout, **options)
            deleted.raise_for_status()
            if deleted.json().get("deleted") is not True:
                raise ValueError("Deletion not confirmed")
        except (requests.RequestException, ValueError, AttributeError):
            logger.warning("[OpenAI] Video cleanup unconfirmed, relying on file expiry")


def media_completion(client, model, history, media, kind, prompt, api_key, timeout):
    mime, data = media
    payload = responses_adapter.build_responses_payload(model=model, messages=history)

    def complete(part):
        payload["input"].append({"role": "user", "content": [
            part, {"type": "input_text", "text": prompt or "Respond to this audio message."},
        ]})
        response = client.responses(api_key=api_key, timeout=timeout, allow_redirects=False, **payload)
        if response.get("status") != "completed":
            raise ValueError("Incomplete media response")
        result = responses_adapter.responses_to_chat_completion(response)
        text = result["choices"][0]["message"]["content"]
        if not text or not text.strip():
            raise ValueError("Empty media response")
        return text

    if kind == "video":
        with _uploaded_video(client, api_key, timeout, data) as file_id:
            payload["tools"] = [{"type": "video_read", "execution": "server"}]
            return complete({"type": "input_video_reference", "execution": "server", "file_id": file_id})
    try:
        encoded = base64.b64encode(data).decode("ascii")
        return complete({"type": "input_audio", "audio_url": f"data:{mime};base64,{encoded}"})
    except OpenAIHTTPError as exc:
        # Only an explicit rejection is safe to reroute. A timeout might
        # already have generated a reply, so never retry it through ASR.
        error = exc.body.get("error") if isinstance(exc.body, dict) else None
        if exc.status_code == 415:
            return None
        if exc.status_code in (400, 422) and isinstance(error, dict) and error.get("code") in (
            "unsupported_audio", "invalid_audio", "audio_too_large", "unsupported_audio_format",
        ):
            return None
        raise
