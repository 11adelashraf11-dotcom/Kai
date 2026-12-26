"""مخزن صندوق الوارد — JSON ذرّي مع قفل بين العمليات."""

from __future__ import annotations

import fcntl
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

import paths
from hub.models import InboundMessage


@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


class InboxStore:
    def __init__(self, path: Path | None = None, limit: int = 200) -> None:
        self.path = Path(path or paths.HUB_INBOX_FILE)
        self.limit = max(20, min(1000, int(limit)))
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._thread_lock = threading.Lock()

    # ------------------------------------------------------------------
    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("messages") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict) and item.get("id")]

    def _write(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name(self.path.name + ".tmp")
        temp.write_text(
            json.dumps({"version": 1, "messages": items[-self.limit :]}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, self.path)

    # ------------------------------------------------------------------
    def append(self, message: InboundMessage) -> bool:
        """يضيف رسالة ويعيد False إن كانت مكرّرة."""
        item = message.as_dict()
        with self._thread_lock, _locked(self._lock_path):
            items = self._read()
            if any(str(existing.get("id")) == message.id for existing in items):
                return False
            items.append(item)
            self._write(items)
        return True

    def messages(self, limit: int = 100, *, newest_first: bool = True) -> list[InboundMessage]:
        with _locked(self._lock_path):
            items = self._read()
        if newest_first:
            items = list(reversed(items))
        result: list[InboundMessage] = []
        for item in items[: max(1, min(1000, int(limit)))]:
            try:
                result.append(InboundMessage.from_dict(item))
            except (TypeError, ValueError):
                continue
        return result

    def mark_all_read(self) -> int:
        with self._thread_lock, _locked(self._lock_path):
            items = self._read()
            changed = 0
            for item in items:
                if item.get("unread", True):
                    item["unread"] = False
                    changed += 1
            if changed:
                self._write(items)
            return changed

    def unread_count(self) -> int:
        with _locked(self._lock_path):
            items = self._read()
        return sum(1 for item in items if item.get("unread", True))

    def clear(self) -> None:
        with self._thread_lock, _locked(self._lock_path):
            self._write([])


class JsonState:
    """ملف حالة صغير (مثل offset تيليجرام) مع كتابة ذرّية."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock_path = self.path.with_name(self.path.name + ".lock")

    def load(self) -> dict:
        with _locked(self._lock_path):
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
        return data if isinstance(data, dict) else {}

    def save(self, data: dict) -> None:
        with _locked(self._lock_path):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            os.replace(temp, self.path)
