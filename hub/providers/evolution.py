"""موفّر WhatsApp عبر Evolution API (Apache-2.0 + شرط إشعار)."""

from __future__ import annotations

import time

from hub.models import InboundMessage, ProviderStatus, SendResult
from hub.policy import normalize_target
from hub.providers.base import Provider, ProviderError, request_json


class EvolutionProvider(Provider):
    id = "whatsapp"
    name = "WhatsApp (Evolution API)"

    def __init__(self, config) -> None:
        self.config = config

    # ------------------------------------------------------------------
    def configured(self) -> bool:
        return bool(
            self.config.evolution_enabled
            and self.config.evolution_base_url
            and self.config.evolution_api_key
            and self.config.evolution_instance
        )

    def _base(self) -> str:
        return str(self.config.evolution_base_url or "").rstrip("/")

    def _headers(self) -> dict:
        return {"apikey": str(self.config.evolution_api_key or "")}

    def _url(self, path: str) -> str:
        return f"{self._base()}{path}"

    # ------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        if not self.config.evolution_enabled:
            return ProviderStatus(self.id, False, "معطّل", "فعّل WhatsApp من صفحة التواصل.")
        if not self.configured():
            return ProviderStatus(
                self.id, False, "غير مهيّأ",
                "أدخل عنوان Evolution API ومفتاح API واسم النسخة.",
            )
        try:
            data = request_json(
                self._url(f"/instance/connectionState/{self.config.evolution_instance}"),
                headers=self._headers(),
                timeout=8,
            )
        except ProviderError as exc:
            return ProviderStatus(self.id, False, "تعذّر الاتصال", str(exc))
        instance = data.get("instance") if isinstance(data.get("instance"), dict) else {}
        state = str(instance.get("state") or data.get("state") or "").lower()
        labels = {
            "open": "متصل",
            "connecting": "جارٍ الاتصال",
            "close": "غير متصل",
            "closed": "غير متصل",
        }
        ok = state == "open"
        label = labels.get(state, "حالة غير معروفة" if state else "لا توجد حالة")
        detail = f"النسخة: {self.config.evolution_instance}"
        if state:
            detail += f" · الحالة: {state}"
        return ProviderStatus(self.id, ok, label, detail, {"state": state})

    # ------------------------------------------------------------------
    def send(self, text: str, target: str) -> SendResult:
        number = normalize_target(self.id, target)
        if not number:
            return SendResult(False, self.id, target, error="رقم WhatsApp غير صالح.")
        if not self.configured():
            return SendResult(
                False, self.id, number,
                error="Evolution API غير مهيّأ. أضف العنوان والمفتاح واسم النسخة.",
            )
        try:
            data = request_json(
                self._url(f"/message/sendText/{self.config.evolution_instance}"),
                method="POST",
                headers=self._headers(),
                payload={"number": number, "text": str(text or "")},
                timeout=25,
            )
        except ProviderError as exc:
            return SendResult(False, self.id, number, error=str(exc), detail=exc.body)
        if data.get("error"):
            return SendResult(False, self.id, number, error=str(data["error"])[:300])
        key = data.get("key") if isinstance(data.get("key"), dict) else {}
        message_id = str(key.get("id") or data.get("messageId") or data.get("id") or "")
        return SendResult(True, self.id, number, message_id=message_id, detail="أُرسلت الرسالة.")

    # ------------------------------------------------------------------
    def set_webhook(self, url: str, token: str) -> tuple[bool, str]:
        if not self.configured():
            return False, "Evolution API غير مهيّأ."
        payload = {
            "webhook": {
                "enabled": True,
                "url": url,
                "byEvents": False,
                "base64": False,
                "events": ["MESSAGES_UPSERT", "CONNECTION_UPDATE"],
                "headers": {"X-Kai-Token": token},
            }
        }
        try:
            request_json(
                self._url(f"/webhook/set/{self.config.evolution_instance}"),
                method="POST",
                headers=self._headers(),
                payload=payload,
                timeout=15,
            )
        except ProviderError as exc:
            return False, str(exc)
        return True, "سُجّل ويبهوك Evolution. الرسائل الجديدة ستظهر في صندوق الوارد."

    # ------------------------------------------------------------------
    def fetch_instances(self) -> list[dict]:
        if not self._base() or not self.config.evolution_api_key:
            return []
        try:
            data = request_json(
                self._url("/instance/fetchInstances"),
                headers=self._headers(),
                timeout=10,
                allow_list=True,
            )
        except ProviderError:
            return []
        items = data if isinstance(data, list) else data.get("instances") or data.get("data") or []
        return [item for item in items if isinstance(item, dict)]

    # ------------------------------------------------------------------
    def parse_webhook(self, payload: dict) -> list[InboundMessage]:
        event = str(payload.get("event", "")).strip().lower().replace("_", ".")
        if event not in ("messages.upsert", "messages.upsert.", ""):
            return []
        raw_items = payload.get("data")
        items = raw_items if isinstance(raw_items, list) else [raw_items]
        messages: list[InboundMessage] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            key = item.get("key") if isinstance(item.get("key"), dict) else {}
            if key.get("fromMe"):
                continue
            remote = str(key.get("remoteJid") or "")
            if not remote:
                continue
            body = item.get("message") if isinstance(item.get("message"), dict) else {}
            text = body.get("conversation")
            if not isinstance(text, str):
                extended = body.get("extendedTextMessage")
                text = extended.get("text") if isinstance(extended, dict) else ""
            if not isinstance(text, str) or not text.strip():
                image = body.get("imageMessage")
                if isinstance(image, dict):
                    text = str(image.get("caption") or "[صورة]")
                else:
                    continue
            message_id = str(key.get("id") or "") or f"wa-{time.time_ns()}"
            sender = str(item.get("pushName") or remote.split("@", 1)[0])
            messages.append(
                InboundMessage(
                    id=f"whatsapp:{message_id}",
                    provider=self.id,
                    sender=sender,
                    text=text,
                    target=normalize_target(self.id, remote),
                )
            )
        return messages
