"""موفّر Mastodon عبر API الرسمي — نشر وقراءة الإشارات، بلا أتمتة جماعية."""

from __future__ import annotations

import html
import re
import urllib.parse

from hub.models import InboundMessage, ProviderStatus, SendResult
from hub.providers.base import Provider, ProviderError, request_json


def _plain(html_text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", str(html_text or ""), flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


class MastodonProvider(Provider):
    id = "mastodon"
    name = "Mastodon"

    def __init__(self, config) -> None:
        self.config = config

    # ------------------------------------------------------------------
    def configured(self) -> bool:
        return bool(
            self.config.mastodon_enabled
            and self.config.mastodon_base_url
            and self.config.mastodon_token
        )

    def _base(self) -> str:
        return str(self.config.mastodon_base_url or "").rstrip("/")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.config.mastodon_token}"}

    # ------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        if not self.config.mastodon_enabled:
            return ProviderStatus(self.id, False, "معطّل", "فعّل Mastodon من صفحة التواصل.")
        if not self.configured():
            return ProviderStatus(
                self.id, False, "غير مهيّأ",
                "أدخل عنوان الخادم ورمز الوصول من إعدادات Mastodon.",
            )
        try:
            data = request_json(
                f"{self._base()}/api/v1/accounts/verify_credentials",
                headers=self._headers(),
                timeout=10,
            )
        except ProviderError as exc:
            return ProviderStatus(self.id, False, "تعذّر الاتصال", str(exc))
        acct = str(data.get("acct") or data.get("username") or "")
        display = str(data.get("display_name") or acct)
        return ProviderStatus(
            self.id, True, "متصل",
            f"{display} (@{acct})" if acct else display,
            {"acct": acct, "url": data.get("url", "")},
        )

    # ------------------------------------------------------------------
    def send(self, text: str, target: str) -> SendResult:
        if not self.configured():
            return SendResult(False, self.id, "self", error="Mastodon غير مهيّأ.")
        body = str(text or "").strip()
        if not body:
            return SendResult(False, self.id, "self", error="نص المنشور فارغ.")
        if len(body) > 5000:
            return SendResult(False, self.id, "self", error="نص Mastodon أطول من 5000 حرف.")
        visibility = self.config.hub_mastodon_visibility
        if visibility not in ("public", "unlisted", "private", "direct"):
            visibility = "unlisted"
        try:
            data = request_json(
                f"{self._base()}/api/v1/statuses",
                method="POST",
                headers=self._headers(),
                payload={"status": body, "visibility": visibility},
                timeout=25,
            )
        except ProviderError as exc:
            return SendResult(False, self.id, "self", error=str(exc))
        return SendResult(
            True, self.id, "self",
            message_id=str(data.get("id") or ""),
            detail=str(data.get("url") or "نُشر على Mastodon."),
        )

    # ------------------------------------------------------------------
    def notifications(self, since_id: str = "") -> list[dict]:
        if not self.configured():
            return []
        query = {"limit": 20, "types[]": "mention"}
        if since_id:
            query["since_id"] = since_id
        url = f"{self._base()}/api/v1/notifications?{urllib.parse.urlencode(query)}"
        try:
            data = request_json(url, headers=self._headers(), timeout=15, allow_list=True)
        except ProviderError:
            return []
        items = data if isinstance(data, list) else data.get("notifications") or []
        return [item for item in items if isinstance(item, dict)]

    def parse_notification(self, item: dict) -> InboundMessage | None:
        if not isinstance(item, dict) or item.get("type") != "mention":
            return None
        status = item.get("status") if isinstance(item.get("status"), dict) else {}
        account = item.get("account") if isinstance(item.get("account"), dict) else {}
        content = _plain(str(status.get("content") or ""))
        if not content:
            return None
        acct = str(account.get("acct") or account.get("username") or "")
        notification_id = str(item.get("id") or "")
        return InboundMessage(
            id=f"mastodon:{notification_id or status.get('id', '')}",
            provider=self.id,
            sender=acct or "mastodon",
            text=content,
            target=f"@{acct}" if acct else "self",
        )

    def targets(self) -> list[str]:
        if not self.configured():
            return []
        try:
            data = request_json(
                f"{self._base()}/api/v1/accounts/verify_credentials",
                headers=self._headers(),
                timeout=8,
            )
        except ProviderError:
            return []
        acct = str(data.get("acct") or "")
        return [f"@{acct}"] if acct else []
