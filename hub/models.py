"""نماذج بيانات مركز التواصل — مستقلة عن GTK وقابلة للاختبار."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clean(value, limit: int = 4000) -> str:
    text = _CONTROL.sub("", str(value or "")).strip()
    return text[:limit]


@dataclass
class SendResult:
    ok: bool
    provider: str
    target: str = ""
    message_id: str = ""
    error: str = ""
    detail: str = ""
    retry_after: float = 0.0

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "target": self.target,
            "message_id": self.message_id,
            "error": self.error,
            "detail": self.detail,
            "retry_after": self.retry_after,
        }


@dataclass
class ProviderStatus:
    provider: str
    ok: bool
    label: str
    detail: str = ""
    extra: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "provider": self.provider,
            "ok": self.ok,
            "label": self.label,
            "detail": self.detail,
            "extra": self.extra,
        }


@dataclass
class InboundMessage:
    id: str
    provider: str
    sender: str
    text: str
    target: str = ""
    timestamp: float = 0.0
    raw: dict = field(default_factory=dict)
    unread: bool = True

    def __post_init__(self) -> None:
        self.id = _clean(self.id, 200) or f"{self.provider}-{time.time_ns()}"
        self.provider = _clean(self.provider, 40) or "unknown"
        self.sender = _clean(self.sender, 200)
        self.text = _clean(self.text, 4000)
        self.target = _clean(self.target, 300)
        if not self.timestamp:
            self.timestamp = time.time()

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "provider": self.provider,
            "sender": self.sender,
            "text": self.text,
            "target": self.target,
            "timestamp": self.timestamp,
            "unread": bool(self.unread),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "InboundMessage":
        if not isinstance(data, dict):
            raise ValueError("رسالة غير صالحة")
        return cls(
            id=str(data.get("id", "")),
            provider=str(data.get("provider", "")),
            sender=str(data.get("sender", "")),
            text=str(data.get("text", "")),
            target=str(data.get("target", "")),
            timestamp=float(data.get("timestamp", 0) or 0),
            raw=data if isinstance(data.get("raw"), dict) else {},
            unread=bool(data.get("unread", True)),
        )
