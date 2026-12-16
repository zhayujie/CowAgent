"""What went between this device and the devices syncing with it.

Kept by the device others sync with: for each of them, when it last sent
changes here and last took changes away, and which files; and a short list
of those transfers, newest first. It only feeds the sync page, so losing the
file loses nothing else.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import List, Optional

MAX_EVENTS = 40
MAX_FILES = 3

_lock = threading.Lock()


class Activity:
    def __init__(self, path: Path):
        self.path = Path(path)

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("devices", {})
        data.setdefault("events", [])
        return data

    def _save(self, data: dict) -> None:
        from common.atomic_write import write_json_atomic

        write_json_atomic(str(self.path), data, indent=2)

    def known_head(self, device_id: str) -> Optional[bytes]:
        """The version that device last had, as far as this one saw."""
        head = self._load()["devices"].get(device_id, {}).get("head") or ""
        return head.encode("ascii") if head else None

    def record(self, device_id: str, name: str, direction: str, paths: List[str],
               head: Optional[bytes]) -> None:
        """``direction`` is "up" (that device sent changes here) or "down"."""
        now = int(time.time())
        with _lock:
            data = self._load()
            entry = data["devices"].setdefault(device_id, {})
            if head:
                entry["head"] = head.decode("ascii")
            if paths:
                entry[f"{direction}_at"] = now
                entry[f"{direction}_files"] = len(paths)
                data["events"].insert(0, {
                    "device": device_id, "name": name, "dir": direction,
                    "files": paths[:MAX_FILES], "count": len(paths), "at": now,
                })
                del data["events"][MAX_EVENTS:]
            self._save(data)

    def forget(self, device_id: str) -> None:
        with _lock:
            data = self._load()
            if data["devices"].pop(device_id, None) is not None:
                self._save(data)

    def view(self) -> dict:
        data = self._load()
        return {"devices": data["devices"], "events": data["events"]}

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
