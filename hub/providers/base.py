"""أساس موفّري التواصل: HTTP محدود، أخطاء عربية، وواجهة موحّدة."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from hub.models import ProviderStatus, SendResult


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict | None = None,
    timeout: float = 15.0,
    max_bytes: int = 2_000_000,
    allow_list: bool = False,
) -> dict | list:
    parsed = urllib.parse.urlsplit(str(url or ""))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ProviderError("عنوان الخدمة غير صالح. استخدم http:// أو https://.")
    data = None
    request_headers = {
        "Accept": "application/json",
        "User-Agent": "Kai-Hub/1.0",
        **(headers or {}),
    }
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    host = (parsed.hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    else:
        opener = urllib.request.build_opener()
    try:
        with opener.open(request, timeout=max(1.0, float(timeout))) as response:
            final = urllib.parse.urlsplit(response.geturl())
            if final.scheme not in ("http", "https"):
                raise ProviderError("أعاد الخادم تحويلاً غير آمن.")
            raw = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:800]
        except Exception:  # noqa: BLE001
            pass
        raise ProviderError(
            f"رفض الخادم الطلب ({exc.code}).", status=exc.code, body=body
        ) from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError):
            raise ProviderError("انتهت مهلة الاتصال بالخدمة.") from exc
        raise ProviderError(f"تعذّر الاتصال بالخدمة: {reason}") from exc
    except TimeoutError as exc:
        raise ProviderError("انتهت مهلة الاتصال بالخدمة.") from exc
    except OSError as exc:
        raise ProviderError(f"تعذّر الوصول إلى الخدمة: {exc}") from exc
    if len(raw) > max_bytes:
        raise ProviderError("رد الخدمة أكبر من الحدّ المسموح.")
    try:
        data_obj = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProviderError("رد غير صالح من الخدمة (ليس JSON).") from exc
    if isinstance(data_obj, dict):
        return data_obj
    if allow_list and isinstance(data_obj, list):
        return data_obj
    raise ProviderError("رد غير متوقع من الخدمة.")


class Provider:
    id = ""
    name = ""

    def status(self) -> ProviderStatus:
        raise NotImplementedError

    def send(self, text: str, target: str) -> SendResult:
        raise NotImplementedError

    def targets(self) -> list[str]:
        return []

    def configured(self) -> bool:
        return False
