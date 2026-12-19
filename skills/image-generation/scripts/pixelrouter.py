"""Bounded text-to-image client for https://pixelrouter.ai/docs."""

import http.client
import json
import math
import os
import re
import time
import uuid
from urllib.parse import urljoin, urlsplit


def _read(host, path, headers, payload=None, timeout=30, limit=262144):
    conn = http.client.HTTPSConnection(host, timeout=timeout)
    try:
        conn.request("GET" if payload is None else "POST", path, payload, headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"Pixel Router HTTP {response.status}")
        data = response.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError("Empty or oversized response")
        return data
    finally:
        conn.close()


def _amount(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid Pixel Router price or cap")
    return value


def generate_image(prompt, *, model="auto", aspect_ratio="1:1", api_key=None):
    """Generate one image, returning its bytes, source URL and resolved model."""
    key = (api_key or os.getenv("PIXELROUTER_API_KEY", "")).strip()
    if not re.fullmatch(r"pr_(?:test_[a-f0-9]{48}|live_[a-f0-9]{64})", key):
        raise ValueError("Set PIXELROUTER_API_KEY")
    sandbox = key.startswith("pr_test_")
    cap = _amount(float(os.getenv("PIXELROUTER_MAX_USD", "0.25" if sandbox else "0")))
    if not cap or not prompt.strip():
        raise ValueError("Provide a prompt and set PIXELROUTER_MAX_USD to a positive per-image cap")
    body = dict(type="image", prompt=prompt, model=model, aspect_ratio=aspect_ratio, max_cost=cap)

    def request(path, payload=None, token=None, timeout=30):
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if token:
            headers["Idempotency-Key"] = token
        data = json.loads(
            _read("pixelrouter.ai", "/v1/" + path, headers, json.dumps(payload) if payload else None, timeout)
        )
        if data.get("sandbox") is not sandbox:
            raise ValueError("Unexpected Pixel Router account mode")
        return data

    def verify(row):
        name = row.get("model")
        price = _amount(row.get("cost_usd"))
        if (
            row.get("type") != "image"
            or not isinstance(name, str)
            or not re.fullmatch(r"[\w.-]+/[\w.-]+", name)
            or body["model"] not in ("auto", name)
            or price > body["max_cost"]
        ):
            raise ValueError("Unexpected or over-budget image")
        return price

    for _ in range(2 if model == "auto" else 1):
        quote = request("quotes", body)
        cost = verify(quote)
        body.update(model=quote["model"], max_cost=cost or min(0.000001, cap))

    receipt = "an unconfirmed submission"
    try:
        job = request("generations", body, str(uuid.uuid4()))
        prefix = "gen_" if sandbox else "live_"
        if not re.fullmatch(prefix + r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", job.get("id", "")):
            raise ValueError("Missing receipt")
        receipt = job["id"]
        deadline = time.monotonic() + 300
        while job.get("status") in ("pending", "unknown"):
            if job.get("id") != receipt:
                raise ValueError("Unexpected job")
            time.sleep(min(2, max(0, deadline - time.monotonic())))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            job = request("generations/" + receipt, timeout=min(30, remaining))
        if time.monotonic() >= deadline or job.get("id") != receipt or job.get("status") != "completed":
            raise ValueError("No completed receipt")
        verify(job)
        url = job["output"]
        if sandbox:
            url = urljoin("https://pixelrouter.ai/", url)
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.port not in (None, 443)
            or sandbox
            and (parts.netloc != "pixelrouter.ai" or not parts.path.startswith("/media/"))
        ):
            raise ValueError("Unexpected media URL")
        path = parts.path + ("?" + parts.query if parts.query else "")
        # Only the API receives the bearer token. Never follow redirects.
        raw = _read(parts.hostname, path, {}, limit=24 * 1024 * 1024)
        if not (
            raw.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")) or raw.startswith(b"RIFF") and raw[8:12] == b"WEBP"
        ):
            raise ValueError("Unsupported image format")
        return raw, url, job["model"]
    except Exception as exc:
        raise RuntimeError(f"Check Pixel Router activity for {receipt} before retrying") from exc
