"""عميل LM Studio المحلي — واجهة OpenAI المتوافقة (chat/completions وmodels).

لا يستخدم هذا الملف أي اتصال خارج الجهاز: العنوان الافتراضي هو خادم LM Studio
على 127.0.0.1. كل المنطق هنا مستقل عن GTK وقابل للاختبار دون واجهة.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

DEFAULT_BASE_URL = "http://127.0.0.1:1234/v1"
CONNECT_ERROR = (
    "تعذّر الاتصال بـ LM Studio. شغّل الخادم من داخل LM Studio "
    "(Developer ← Start Server) وتأكد من العنوان."
)


class LLMError(RuntimeError):
    """خطأ في الاتصال أو في رد الخادم."""

    def __init__(self, message: str, *, status: int = 0, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def normalize_base_url(raw: str) -> str:
    """ينظّف عنوان الخادم ويضيف /v1 إن لم يكن موجوداً."""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return DEFAULT_BASE_URL
    if "://" not in text:
        text = "http://" + text
    parsed = urllib.parse.urlsplit(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return DEFAULT_BASE_URL
    path = parsed.path.rstrip("/")
    if not path.endswith("/v1"):
        path = f"{path}/v1" if path else "/v1"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict = field(default_factory=dict)

    def as_openai(self) -> dict:
        return {
            "id": self.id,
            "type": "function",
            "function": {
                "name": self.name,
                "arguments": json.dumps(self.arguments, ensure_ascii=False),
            },
        }


@dataclass
class ChatReply:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""


class LLMClient:
    """عميل بسيط لواجهة LM Studio المحلية."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = "",
        *,
        timeout: float = 180.0,
    ) -> None:
        self.base_url = normalize_base_url(base_url)
        self.model = (model or "").strip()
        self.timeout = timeout

    # ------------------------------------------------------------------
    def _request(self, method: str, path: str, payload: dict | None = None, *, timeout: float | None = None) -> dict:
        url = f"{self.base_url}{path}"
        data = None
        headers = {"Accept": "application/json", "User-Agent": "Kai/5.0"}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", "replace")[:600]
            except Exception:  # noqa: BLE001
                pass
            raise LLMError(
                f"رفض الخادم الطلب ({exc.code}). {body}".strip(),
                status=exc.code,
                body=body,
            ) from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                raise LLMError("انتهت مهلة انتظار LM Studio. جرّب نموذجاً أصغر أو ارفع المهلة.") from exc
            raise LLMError(CONNECT_ERROR) from exc
        except TimeoutError as exc:
            raise LLMError("انتهت مهلة انتظار LM Studio.") from exc
        except OSError as exc:
            raise LLMError(f"تعذّر الوصول إلى LM Studio: {exc}") from exc
        try:
            data_obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise LLMError("رد غير صالح من الخادم (ليس JSON).") from exc
        if not isinstance(data_obj, dict):
            raise LLMError("رد غير متوقع من الخادم.")
        return data_obj

    # ------------------------------------------------------------------
    def list_models(self) -> list[str]:
        data = self._request("GET", "/models", timeout=15)
        items = data.get("data")
        models: list[str] = []
        for item in items or []:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                models.append(item["id"])
        return models

    def resolve_model(self) -> str:
        if self.model:
            return self.model
        models = self.list_models()
        if not models:
            raise LLMError("لا يوجد نموذج محمّل في LM Studio. حمّل نموذجاً ثم أعد المحاولة.")
        return models[0]

    # ------------------------------------------------------------------
    def chat(
        self,
        messages: list[dict],
        *,
        tools: list[dict] | None = None,
        temperature: float = 0.3,
        max_tokens: int = 1200,
        timeout: float | None = None,
    ) -> ChatReply:
        model = self.resolve_model()
        payload = {
            "model": model,
            "messages": messages,
            "temperature": max(0.0, min(2.0, float(temperature))),
            "max_tokens": max(64, min(4096, int(max_tokens))),
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        data = self._request("POST", "/chat/completions", payload, timeout=timeout)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMError("لم يعُد الخادم بأي رد.")
        choice = choices[0] if isinstance(choices[0], dict) else {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content")
        if not isinstance(content, str):
            content = "" if content is None else str(content)
        calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls")
        for index, item in enumerate(raw_calls or []):
            if not isinstance(item, dict):
                continue
            function = item.get("function") if isinstance(item.get("function"), dict) else {}
            name = function.get("name")
            if not isinstance(name, str) or not name:
                continue
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                text = arguments.strip()
                if text:
                    try:
                        arguments = json.loads(text)
                    except ValueError:
                        arguments = {"input": text}
                else:
                    arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            calls.append(
                ToolCall(
                    id=str(item.get("id") or f"call-{index}"),
                    name=name,
                    arguments=arguments,
                )
            )
        finish = choice.get("finish_reason")
        return ChatReply(
            content=content,
            tool_calls=calls,
            finish_reason=finish if isinstance(finish, str) else "",
        )


def quick_status(base_url: str, model: str = "") -> tuple[bool, str]:
    """فحص سريع للاتصال — يعيد (متصل، رسالة/اسم النموذج)."""
    client = LLMClient(base_url, model, timeout=10)
    try:
        models = client.list_models()
    except LLMError as exc:
        return False, str(exc)
    if not models:
        return False, "الخادم يعمل لكن لا يوجد نموذج محمّل."
    if model and model not in models:
        return False, f"النموذج «{model}» غير موجود. المتاح: " + ", ".join(models[:5])
    return True, model or models[0]
