"""موفّر Telegram Bot API — إرسال واستقبال اختياري عبر الشبكة."""

from __future__ import annotations

import os
import re

from hub.models import InboundMessage, ProviderStatus, SendResult
from hub.policy import normalize_target
from hub.providers.base import Provider, ProviderError, request_json


class TelegramProvider(Provider):
    id = "telegram"
    name = "Telegram"

    def __init__(self, config) -> None:
        self.config = config
        self.base = os.environ.get("KAI_TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/")

    # ------------------------------------------------------------------
    def _token(self) -> str:
        token = str(self.config.telegram_token or "").strip()
        if not re.fullmatch(r"[0-9]{4,}:[A-Za-z0-9_-]{20,}", token):
            return ""
        return token

    def configured(self) -> bool:
        return bool(self.config.telegram_enabled and self._token())

    def _url(self, method: str) -> str:
        return f"{self.base}/bot{self._token()}/{method}"

    # ------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        if not self.config.telegram_enabled:
            return ProviderStatus(self.id, False, "معطّل", "فعّل Telegram من صفحة التواصل.")
        if not self.configured():
            return ProviderStatus(self.id, False, "غير مهيّأ", "أدخل رمز البوت من BotFather.")
        try:
            data = request_json(self._url("getMe"), timeout=10)
        except ProviderError as exc:
            return ProviderStatus(self.id, False, "تعذّر الاتصال", str(exc))
        if not data.get("ok"):
            return ProviderStatus(
                self.id, False, "رمز غير صالح",
                str(data.get("description") or "رفض Telegram الطلب.")[:300],
            )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        username = str(result.get("username") or "")
        return ProviderStatus(
            self.id, True, "متصل",
            f"@{username}" if username else "البوت متصل",
            {"username": username, "id": result.get("id")},
        )

    # ------------------------------------------------------------------
    def send(self, text: str, target: str) -> SendResult:
        chat_id = normalize_target(self.id, target)
        if not chat_id:
            return SendResult(False, self.id, target, error="معرّف محادثة Telegram غير صالح.")
        if not self.configured():
            return SendResult(False, self.id, chat_id, error="Telegram غير مهيّأ.")
        try:
            data = request_json(
                self._url("sendMessage"),
                method="POST",
                payload={
                    "chat_id": chat_id,
                    "text": str(text or ""),
                    "disable_web_page_preview": True,
                },
                timeout=25,
            )
        except ProviderError as exc:
            return SendResult(False, self.id, chat_id, error=str(exc))
        if not data.get("ok"):
            return SendResult(
                False, self.id, chat_id,
                error=str(data.get("description") or "فشل إرسال Telegram.")[:300],
            )
        result = data.get("result") if isinstance(data.get("result"), dict) else {}
        return SendResult(
            True, self.id, chat_id,
            message_id=str(result.get("message_id") or ""),
            detail="أُرسلت رسالة Telegram.",
        )

    # ------------------------------------------------------------------
    def get_updates(self, offset: int = 0) -> list[dict]:
        if not self.configured():
            return []
        try:
            data = request_json(
                self._url("getUpdates"),
                method="POST",
                payload={
                    "offset": int(offset),
                    "timeout": 0,
                    "limit": 20,
                    "allowed_updates": ["message"],
                },
                timeout=15,
            )
        except ProviderError:
            return []
        result = data.get("result")
        return [item for item in result if isinstance(item, dict)] if isinstance(result, list) else []

    def parse_update(self, update: dict) -> InboundMessage | None:
        if not isinstance(update, dict):
            return None
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        chat_id = str(chat.get("id") or "")
        if not chat_id:
            return None
        sender_info = message.get("from") if isinstance(message.get("from"), dict) else {}
        sender = str(
            sender_info.get("username")
            or " ".join(
                part for part in (sender_info.get("first_name"), sender_info.get("last_name")) if part
            )
            or chat.get("title")
            or chat_id
        )
        text = message.get("text")
        if not isinstance(text, str):
            text = message.get("caption") if isinstance(message.get("caption"), str) else ""
        if not text.strip():
            return None
        message_id = str(message.get("message_id") or "")
        return InboundMessage(
            id=f"telegram:{chat_id}:{message_id}",
            provider=self.id,
            sender=sender,
            text=text,
            target=chat_id,
        )

    def targets(self) -> list[str]:
        return []
