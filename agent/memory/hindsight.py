"""Optional Hindsight recall and retention for one shared workspace."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import requests

from common.log import logger


class HindsightMemory:
    def __init__(self, url: str, api_key: str, retain_summaries: bool):
        self.url = url
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.retain_summaries = retain_summaries

    @classmethod
    def for_workspace(cls, workspace: Path):
        """Require an explicit workspace so other Agents never inherit this bank."""
        root = os.getenv("COW_HINDSIGHT_WORKSPACE")
        if not root:
            return None
        try:
            target = Path(root).expanduser()
            if not target.is_absolute() or target.resolve() != Path(workspace).resolve():
                return None
            base = os.getenv("COW_HINDSIGHT_URL", "").strip().rstrip("/")
            bank = os.getenv("COW_HINDSIGHT_BANK", "")
            parsed = urlsplit(base)
            if (
                not parsed.hostname
                or parsed.username is not None
                or parsed.query
                or parsed.fragment
                or parsed.scheme not in ("http", "https")
                or (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"))
                or not re.fullmatch(r"[a-zA-Z0-9_-]+", bank)
            ):
                raise ValueError
        except (ValueError, OSError, RuntimeError):
            logger.warning("[Hindsight] Invalid workspace, URL or bank. Using local memory.")
            return None
        return cls(
            f"{base}/v1/default/banks/{bank}/memories",
            os.getenv("COW_HINDSIGHT_API_KEY", ""),
            os.getenv("COW_HINDSIGHT_RETAIN") == "1",
        )

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = requests.post(
                self.url + path, json=payload, headers=self.headers, timeout=(2, 5), allow_redirects=False
            )
            if 200 <= response.status_code < 300:
                data = response.json()
                if isinstance(data, dict):
                    return data
        except (requests.RequestException, ValueError, OSError, OverflowError):
            # Exceptions can include headers or memory content.
            pass
        logger.warning("[Hindsight] Request failed. Using local memory.")
        return {}

    def retain(self, summary: str, timestamp: str):
        if self.retain_summaries:
            item = {"content": summary, "timestamp": timestamp}
            result = self._post("", {"items": [item], "async": True})
            if result and result.get("success") is not True:
                logger.warning("[Hindsight] Summary was not accepted.")

    def recall(self, query: str, limit: int, snippet_chars: int) -> list[str]:
        data = self._post("/recall", {"query": query, "max_tokens": min(4096, limit * 256)})
        hits = data.get("results")
        if not isinstance(hits, list):
            return []
        snippets = []
        for hit in hits:
            text = hit.get("text") if isinstance(hit, dict) else None
            if isinstance(text, str) and text.strip():
                snippets.append(text.strip()[:snippet_chars])
                if len(snippets) >= limit:
                    break
        return snippets
