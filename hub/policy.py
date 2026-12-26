"""سياسة الإرسال: قائمة سماح، حدّ معدل، وتدقيق — بلا اعتماد على GTK."""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
from pathlib import Path

import paths


def normalize_target(provider: str, target: str) -> str:
    """يُطبّع وجهة الإرسال ويمنع الحقن أو العناوين الغريبة."""
    text = str(target or "").strip()
    if not text or len(text) > 300:
        return ""
    if provider == "whatsapp":
        text = text.split("@", 1)[0]
        digits = re.sub(r"\D", "", text)
        return digits if 7 <= len(digits) <= 20 else ""
    if provider == "telegram":
        if text.startswith("@"):
            return text.lower() if re.fullmatch(r"@[A-Za-z0-9_]{3,64}", text) else ""
        if re.fullmatch(r"-?\d{3,32}", text):
            return text
        return ""
    if provider == "hermes":
        if text.startswith("-") or re.search(r"[\s\x00-\x1f]", text):
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_.:@#+\-]{1,200}", text):
            return ""
        return text
    if provider == "mastodon":
        return "self"
    return ""


def mask_target(provider: str, target: str) -> str:
    text = normalize_target(provider, target) or str(target or "")
    if not text:
        return ""
    if provider == "whatsapp":
        return "•••" + text[-4:]
    if len(text) <= 6:
        return text[:2] + "•" * max(0, len(text) - 2)
    return text[:3] + "…" + text[-3:]


def _entry_allows(provider: str, target: str, entry: str) -> bool:
    raw = str(entry or "").strip()
    if not raw:
        return False
    if ":" in raw:
        prefix, _, rest = raw.partition(":")
        if prefix.strip().lower() != provider:
            return False
        return normalize_target(provider, rest) == target
    return normalize_target(provider, raw) == target


def is_allowed(provider: str, target: str, allowlist: list[str]) -> bool:
    """يتطلب قائمة سماح صريحة. لا يوجد إرسال مفتوح افتراضياً."""
    clean = normalize_target(provider, target)
    if not clean:
        return False
    if provider == "mastodon":
        return any(
            str(item).strip().lower() in ("mastodon", "mastodon:self")
            for item in (allowlist or [])
        )
    return any(_entry_allows(provider, clean, item) for item in (allowlist or []))


def allowlist_hint() -> str:
    return (
        "أضف وجهة صريحة لكل مرسل إليه، مثل: whatsapp:+201234567890 "
        "أو telegram:123456789 أو hermes:telegram:123456789. "
        "لنشر Mastodon أضف mastodon."
    )


class RateLimiter:
    """حدّ رسائل لكل مزوّد في نافذة زمنية، محفوظ على القرص."""

    def __init__(self, path: Path | None = None, limit: int = 12, window: float = 60.0) -> None:
        self.path = Path(path or paths.HUB_RATE_FILE)
        self.limit = max(1, min(120, int(limit)))
        self.window = max(10.0, float(window))

    def _lock_path(self) -> Path:
        return self.path.with_name(self.path.name + ".lock")

    def check(self, provider: str) -> tuple[bool, float]:
        now = time.time()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._lock_path()
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with lock_path.open("a+", encoding="utf-8") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                stamps = data.get(provider)
                stamps = [float(item) for item in stamps if isinstance(item, (int, float))] if isinstance(stamps, list) else []
                stamps = [stamp for stamp in stamps if now - stamp < self.window]
                if len(stamps) >= self.limit:
                    retry = max(0.0, self.window - (now - min(stamps)))
                    return False, round(retry, 1)
                stamps.append(now)
                data[provider] = stamps[-self.limit :]
                temp = self.path.with_name(self.path.name + ".tmp")
                temp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
                try:
                    os.chmod(temp, 0o600)
                except OSError:
                    pass
                os.replace(temp, self.path)
                return True, 0.0
        except OSError:
            # لا نُعطّل الإرسال بسبب تعذّر كتابة ملف الحدّ؛ التدقيق يبقى فعالاً.
            return True, 0.0


class AuditLog:
    """سجل تدقيق لا يحفظ نص الرسالة، فقط طولها ونتيجة الإرسال."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or paths.HUB_AUDIT_FILE)

    def append(
        self,
        *,
        provider: str,
        action: str,
        target: str,
        ok: bool,
        text: str = "",
        detail: str = "",
    ) -> None:
        body = str(text or "")
        safe_detail = str(detail or "")[:500]
        # رسائل الأخطاء قد تعيد جزءاً من نص الرسالة؛ ننقّي أي اقتباس حرفي.
        for needle in {body, body[:120]}:
            if needle and needle in safe_detail:
                safe_detail = safe_detail.replace(needle, "…")
        record = {
            "ts": time.time(),
            "provider": str(provider or "")[:40],
            "action": str(action or "")[:40],
            "target": mask_target(provider, target),
            "ok": bool(ok),
            "chars": len(body),
            "detail": safe_detail,
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        except OSError:
            pass

    def tail(self, limit: int = 30) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                result.append(item)
        return result
