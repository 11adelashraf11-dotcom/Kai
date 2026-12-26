#!/usr/bin/env python3
"""اختبارات مركز التواصل (Kai Hub) — موفّرات وهمية بلا شبكة خارجية."""

from __future__ import annotations

import copy
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# بيئة معزولة قبل استيراد أي وحدة تقرأ المسارات
_BASE = Path(tempfile.mkdtemp(prefix="kai-hub-test-"))
os.environ["KAI_DATA_HOME"] = str(_BASE / "data")
os.environ["KAI_CONFIG_DIR"] = str(_BASE / "config")
os.environ["XDG_RUNTIME_DIR"] = str(_BASE / "run")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import paths  # noqa: E402
import security  # noqa: E402
from config import Config  # noqa: E402
from hub import Hub  # noqa: E402
from hub.models import InboundMessage  # noqa: E402
from hub.policy import (  # noqa: E402
    AuditLog,
    RateLimiter,
    is_allowed,
    normalize_target,
)
from hub.providers.evolution import EvolutionProvider  # noqa: E402
from hub.providers.hermes import HermesProvider  # noqa: E402
from hub.providers.mastodon import MastodonProvider  # noqa: E402
from hub.providers.telegram import TelegramProvider  # noqa: E402
from hub.store import InboxStore  # noqa: E402

paths.ensure_dirs()

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILURES.append(name)


# ----------------------------------------------------------------------
# خادم HTTP وهمي
# ----------------------------------------------------------------------
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args) -> None:
        return

    def _handle(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.server.records.append(  # type: ignore[attr-defined]
            {
                "method": self.command,
                "path": parsed.path,
                "query": parsed.query,
                "headers": dict(self.headers),
                "body": body,
            }
        )
        route = self.server.routes.get((self.command, parsed.path))  # type: ignore[attr-defined]
        if route is None:
            status, payload = 404, {"error": "not found"}
        else:
            status, payload = route
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    do_GET = _handle
    do_POST = _handle


class MockHTTP:
    def __init__(self) -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.routes = {}  # type: ignore[attr-defined]
        self.httpd.records = []  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    @property
    def records(self) -> list[dict]:
        return self.httpd.records  # type: ignore[attr-defined]

    def route(self, method: str, path: str, status: int, payload) -> None:
        self.httpd.routes[(method, path)] = (status, payload)  # type: ignore[attr-defined]

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def post_json(url: str, payload, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


# ----------------------------------------------------------------------
print("== التشفير والسياسة ==")
encrypted = security.encrypt_text("سرّ-اختبار-123")
check("تشفير النص", encrypted.startswith(security.SECRET_PREFIX), encrypted[:12])
check("فك تشفير النص", security.decrypt_text(encrypted) == "سرّ-اختبار-123")
check("تمييز السرّ المشفّر", security.is_encrypted_text(encrypted))
check("إخفاء السرّ", security.mask_secret("abcdef123").startswith("•") and "abcdef" not in security.mask_secret("abcdef123"))

check("تطبيع رقم واتساب", normalize_target("whatsapp", "+20 123 456 7890") == "201234567890")
check("رفض رقم واتساب قصير", normalize_target("whatsapp", "+123") == "")
check("تطبيع Telegram", normalize_target("telegram", "123456789") == "123456789")
check("رفض حقن Telegram", normalize_target("telegram", "123/../../etc") == "")
check("رفض سطر جديد في Hermes", normalize_target("hermes", "telegram\n123") == "")
check("تطبيع Mastodon", normalize_target("mastodon", "anything") == "self")
check(
    "قائمة السماح تقبل الرقم الدولي",
    is_allowed("whatsapp", "+201234567890", ["whatsapp:+201234567890"]),
)
check(
    "قائمة السماح ترفض غير المدرَج",
    not is_allowed("telegram", "999999", ["telegram:123456"]),
)
check("Mastodon يحتاج إذناً صريحاً", not is_allowed("mastodon", "self", []))
check("Mastodon بإذن صريح", is_allowed("mastodon", "self", ["mastodon"]))

rate = RateLimiter(_BASE / "rate.json", limit=2)
check("أول رسالة ضمن الحدّ", rate.check("whatsapp")[0])
check("ثاني رسالة ضمن الحدّ", rate.check("whatsapp")[0])
allowed, retry = rate.check("whatsapp")
check("ثالث رسالة مرفوضة", not allowed and retry > 0, f"retry={retry}")
check("حدّ مستقل لكل مزوّد", rate.check("telegram")[0])

audit = AuditLog(_BASE / "audit.jsonl")
audit.append(
    provider="whatsapp",
    action="send",
    target="+201234567890",
    ok=True,
    text="محتوى سرّي يجب ألا يُحفظ",
)
tail = audit.tail(1)
check("سجل التدقيق يكتب", len(tail) == 1 and tail[0]["ok"] is True)
check("سجل التدقيق لا يحفظ النص", "محتوى سرّي" not in json.dumps(tail, ensure_ascii=False))
check("سجل التدقيق يخفي الوجهة", bool(tail) and tail[0]["target"] == "•••7890", str(tail[0]["target"]) if tail else "")
audit.append(
    provider="whatsapp",
    action="send",
    target="+201234567890",
    ok=False,
    text="نص سري للغاية",
    detail="رفض الخادم: نص سري للغاية",
)
tail = audit.tail(1)
check(
    "سجل التدقيق ينقّي النص من تفاصيل الخطأ",
    "نص سري" not in json.dumps(tail, ensure_ascii=False),
    str(tail[0].get("detail", "")) if tail else "",
)

inbox = InboxStore(_BASE / "inbox.json", limit=20)
message = InboundMessage(
    id="test:1", provider="telegram", sender="tester", text="مرحباً", target="123"
)
check("إضافة رسالة للوارد", inbox.append(message))
check("منع تكرار الرسالة", not inbox.append(message))
check("قراءة الوارد", len(inbox.messages()) == 1 and inbox.messages()[0].text == "مرحباً")
check("عدّ غير المقروء", inbox.unread_count() == 1)
check("تعليم الكل كمقروء", inbox.mark_all_read() == 1 and inbox.unread_count() == 0)
inbox.clear()
check("مسح الوارد", inbox.messages() == [])

# ----------------------------------------------------------------------
print("== حفظ الإعدادات والأسرار ==")
cfg = Config.load()
cfg.hub_enabled = True
cfg.hub_allowlist = ["whatsapp:+201234567890", "telegram:123456789", "mastodon"]
cfg.hub_rate_limit = 12
cfg.hub_webhook_token = "hook-token-secret"
cfg.evolution_enabled = True
cfg.telegram_enabled = True
cfg.mastodon_enabled = True
cfg.evolution_api_key = "EVO_SECRET_123"
cfg.telegram_token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ"
cfg.mastodon_token = "MASTO_SECRET_456"
cfg.hermes_enabled = True
cfg.save()
raw_config = paths.CONFIG_FILE.read_text(encoding="utf-8")
check("الأسرار مشفّرة في ملف الإعدادات", "enc:v1:" in raw_config)
check("لا يظهر مفتاح Evolution واضحاً", "EVO_SECRET_123" not in raw_config)
check("لا يظهر رمز Telegram واضحاً", "ABCDEFGHIJKLMNOPQRSTUVWXYZ" not in raw_config)
cfg = Config.load()
check("فك تشفير مفتاح Evolution", cfg.evolution_api_key == "EVO_SECRET_123")
check("فك تشفير رمز Telegram", cfg.telegram_token.startswith("123456:"))
check("قائمة السماح محفوظة", cfg.hub_allowlist == ["whatsapp:+201234567890", "telegram:123456789", "mastodon"])
check("قيمة افتراضية لسياسة Mastodon", cfg.hub_mastodon_visibility == "unlisted")
cfg.hub_webhook_public_url = "https://kai.example.com"
cfg.save()
cfg = Config.load()
check("عنوان الويبهوك العام محفوظ", cfg.hub_webhook_public_url == "https://kai.example.com")
check(
    "استخدام العنوان العام في الويبهوك",
    Hub(cfg).webhook_url()
    == "https://kai.example.com/webhook/evolution?token=hook-token-secret",
    Hub(cfg).webhook_url(),
)
cfg.hub_webhook_public_url = ""
cfg.save()

# ----------------------------------------------------------------------
print("== Evolution API (WhatsApp) ==")
mock = MockHTTP()
mock.route("GET", "/instance/connectionState/kai", 200, {"instance": {"state": "open"}})
mock.route(
    "POST", "/message/sendText/kai", 201,
    {"key": {"id": "WA-MSG-1", "remoteJid": "201234567890@s.whatsapp.net"}},
)
mock.route("POST", "/webhook/set/kai", 200, {"webhook": {"enabled": True}})
mock.route(
    "GET", "/instance/fetchInstances", 200,
    [{"name": "kai", "connectionStatus": "open"}],
)
cfg.evolution_base_url = mock.base
cfg.evolution_instance = "kai"
evolution = EvolutionProvider(cfg)
status = evolution.status()
check("حالة Evolution متصلة", status.ok and status.label == "متصل", status.detail)
send = evolution.send("مرحباً من Kai", "+20 123 456 7890")
check("إرسال Evolution", send.ok and send.message_id == "WA-MSG-1", send.error)
check(
    "طلب Evolution يحمل مفتاح API",
    any(
        value == "EVO_SECRET_123"
        for record in mock.records
        for key, value in record["headers"].items()
        if key.lower() == "apikey"
    ),
)
check("جلب نسخ Evolution", len(evolution.fetch_instances()) == 1)
ok, detail = evolution.set_webhook("http://127.0.0.1:9/hook", "token")
check("تسجيل ويبهوك Evolution", ok, detail)

cfg.hub_webhook_enabled = True
cfg.hub_webhook_public_url = "https://kai.example.com"
hub_reg = Hub(cfg)
ok, detail = hub_reg.register_evolution_webhook()
check("تسجيل الويبهوك دون خادم محلي", ok, detail)
hook_body = json.loads(mock.records[-1]["body"].decode("utf-8"))
check(
    "إرسال عنوان الويبهوك العام إلى Evolution",
    hook_body["webhook"]["url"]
    == "https://kai.example.com/webhook/evolution?token=hook-token-secret",
    str(hook_body),
)
check("رفض وجهة Hermes تشبه خياراً", normalize_target("hermes", "--help") == "")
original_port = cfg.hub_webhook_port
probe = socket.socket()
probe.bind(("127.0.0.1", 0))
closed_port = probe.getsockname()[1]
probe.close()
cfg.hub_webhook_public_url = ""
cfg.hub_webhook_port = closed_port
ok, detail = Hub(cfg).register_evolution_webhook()
check(
    "رفض تسجيل ويبهوك بلا خادم مستمع",
    not ok and "العامل" in detail,
    detail,
)
cfg.hub_webhook_port = original_port

payload = {
    "event": "messages.upsert",
    "data": {
        "key": {
            "remoteJid": "201999999999@s.whatsapp.net",
            "fromMe": False,
            "id": "IN-1",
        },
        "pushName": "زائر",
        "message": {"conversation": "رسالة واردة"},
    },
}
parsed = evolution.parse_webhook(payload)
check(
    "تحليل ويبهوك Evolution",
    len(parsed) == 1 and parsed[0].text == "رسالة واردة" and parsed[0].target == "201999999999",
)
payload["data"]["key"]["fromMe"] = True
check("تجاهل رسائل النفس", evolution.parse_webhook(payload) == [])

# ----------------------------------------------------------------------
print("== Telegram ==")
mock.route(
    "GET", f"/bot{cfg.telegram_token}/getMe", 200,
    {"ok": True, "result": {"id": 1, "username": "kai_test_bot"}},
)
mock.route(
    "POST", f"/bot{cfg.telegram_token}/sendMessage", 200,
    {"ok": True, "result": {"message_id": 77}},
)
mock.route(
    "POST", f"/bot{cfg.telegram_token}/getUpdates", 200,
    {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {
                    "message_id": 5,
                    "chat": {"id": 123456789, "title": "Kai"},
                    "from": {"username": "tester", "first_name": "Tester"},
                    "text": "مرحباً تيليجرام",
                },
            }
        ],
    },
)
os.environ["KAI_TELEGRAM_API_BASE"] = mock.base
telegram = TelegramProvider(cfg)
tg_status = telegram.status()
check("حالة Telegram متصلة", tg_status.ok and "@kai_test_bot" in tg_status.detail)
tg_send = telegram.send("اختبار", "123456789")
check("إرسال Telegram", tg_send.ok and tg_send.message_id == "77", tg_send.error)
updates = telegram.get_updates(0)
parsed_tg = telegram.parse_update(updates[0]) if updates else None
check(
    "استقبال Telegram",
    parsed_tg is not None and parsed_tg.text == "مرحباً تيليجرام",
)
bad_cfg = copy.copy(cfg)
bad_cfg.telegram_token = "bad token"
check("رفض رمز Telegram غير صالح", not TelegramProvider(bad_cfg).configured())

# ----------------------------------------------------------------------
print("== Mastodon ==")
mock.route(
    "GET", "/api/v1/accounts/verify_credentials", 200,
    {"acct": "yassa", "display_name": "ياسا", "url": "https://mastodon.test/@yassa"},
)
mock.route(
    "POST", "/api/v1/statuses", 200,
    {"id": "STATUS-1", "url": "https://mastodon.test/@yassa/1"},
)
mock.route(
    "GET", "/api/v1/notifications", 200,
    [
        {
            "id": "NOTIF-1",
            "type": "mention",
            "account": {"acct": "friend"},
            "status": {"id": "S-2", "content": "<p>مرحباً <b>Kai</b></p>"},
        }
    ],
)
cfg.mastodon_base_url = mock.base
mastodon = MastodonProvider(cfg)
masto_status = mastodon.status()
check("حالة Mastodon متصلة", masto_status.ok and "yassa" in masto_status.detail)
masto_send = mastodon.send("منشور تجريبي", "self")
check("نشر Mastodon", masto_send.ok and masto_send.message_id == "STATUS-1", masto_send.error)
notifications = mastodon.notifications()
parsed_masto = mastodon.parse_notification(notifications[0]) if notifications else None
check(
    "إشعار Mastodon كنص نظيف",
    parsed_masto is not None and parsed_masto.text == "مرحباً Kai",
)

# ----------------------------------------------------------------------
print("== Hermes Agent ==")
fake_bin = _BASE / "bin" / "hermes"
fake_bin.parent.mkdir(parents=True, exist_ok=True)
hermes_log = _BASE / "hermes-args.log"
fake_bin.write_text(
    """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["KAI_HERMES_LOG"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps(args, ensure_ascii=False) + "\\n")
if args == ["--version"]:
    print("Hermes Agent 9.9.9-test")
elif args[:2] == ["gateway", "status"]:
    print("Gateway is not running")
elif args[:3] == ["send", "--list", "--json"]:
    print(json.dumps({"platforms": {"telegram": {"targets": ["12345"], "home": "12345"}}}))
elif args and args[0] == "send":
    data = sys.stdin.read()
    with open(os.environ["KAI_HERMES_LOG"] + ".stdin", "a", encoding="utf-8") as handle:
        handle.write(data)
    print(json.dumps({"ok": True, "message_id": "H-1"}))
elif args[:2] == ["proxy", "start"]:
    print("proxy disabled in tests")
else:
    print("unknown")
""",
    encoding="utf-8",
)
fake_bin.chmod(0o755)
os.environ["KAI_HERMES_LOG"] = str(hermes_log)
cfg.hermes_bin = str(fake_bin)
cfg.hermes_proxy_port = 9
hermes = HermesProvider(cfg)
check("اكتشاف Hermes", hermes.find_bin() == str(fake_bin))
check("إصدار Hermes", "9.9.9-test" in hermes.version())
check("وجهات Hermes", hermes.targets() == ["12345"], str(hermes.targets()))
hermes_send = hermes.send("مرحباً", "12345")
check("إرسال Hermes", hermes_send.ok and hermes_send.message_id == "H-1", hermes_send.error)
hermes_args = [
    json.loads(line)
    for line in hermes_log.read_text(encoding="utf-8").splitlines()
    if line.strip()
]
check(
    "استدعاء Hermes بالوسائط الصحيحة",
    ["send", "--to", "12345", "--json"] in hermes_args,
)
check(
    "نص Hermes يمرّ عبر stdin لا argv",
    all("مرحباً" not in json.dumps(args, ensure_ascii=False) for args in hermes_args),
)
check(
    "وصول نص Hermes إلى stdin",
    Path(str(hermes_log) + ".stdin").read_text(encoding="utf-8") == "مرحباً",
)

# ----------------------------------------------------------------------
print("== Hub: الإرسال والسياسة ==")
hub = Hub(cfg)
blocked = hub.send("whatsapp", "+201234567890", "بدون تأكيد")
check("منع الإرسال بلا تأكيد", not blocked.ok and "تأكيد" in blocked.error)
blocked = hub.send("whatsapp", "+201111111111", "غير مسموح", confirmed=True)
check("منع الإرسال خارج قائمة السماح", not blocked.ok and "قائمة السماح" in blocked.error)
blocked = hub.send("whatsapp", "+201234567890", "   ", confirmed=True)
check("منع النص الفارغ", not blocked.ok)
blocked = hub.send("unknown", "x", "نص", confirmed=True)
check("رفض مزوّد غير معروف", not blocked.ok)
success = hub.send("whatsapp", "+201234567890", "رسالة اختبار", confirmed=True)
check("إرسال WhatsApp عبر Hub", success.ok and success.message_id == "WA-MSG-1", success.error)
masto_hub = hub.send("mastodon", "self", "منشور اختبار", confirmed=True)
check("نشر Mastodon عبر Hub", masto_hub.ok and masto_hub.message_id == "STATUS-1", masto_hub.error)

# حدّ المعدل على مستوى Hub
paths.HUB_RATE_FILE.unlink(missing_ok=True)
cfg.hub_rate_limit = 1
limited_hub = Hub(cfg)
first = limited_hub.send("whatsapp", "+201234567890", "الأولى", confirmed=True)
second = limited_hub.send("whatsapp", "+201234567890", "الثانية", confirmed=True)
check("الحدّ يسمح بالأولى", first.ok, first.error)
check("الحدّ يمنع الثانية", not second.ok and "حدّ الإرسال" in second.error, second.error)

# قبول الوارد من مرسل غير موجود في قائمة السماح (قائمة السماح للإرسال فقط)
received: list[InboundMessage] = []
cfg.hub_rate_limit = 12
cfg.save()
hub = Hub(cfg, on_inbound=received.append)
inbound = InboundMessage(
    id="wa:incoming-unlisted",
    provider="whatsapp",
    sender="غريب",
    text="أنا لست في قائمة السماح",
    target="201999999999",
)
hub._handle_inbound(inbound)
check("استقبال رسالة من غير المدرج", len(received) == 1)
check("ظهورها في الوارد", any(m.id == "wa:incoming-unlisted" for m in hub.read_inbox()))

# ----------------------------------------------------------------------
print("== ويبهوك محلي شامل ==")
cfg.hub_webhook_port = 0
cfg.hub_webhook_enabled = True
cfg.hub_webhook_token = "hook-token-secret"
cfg.telegram_enabled = False
cfg.mastodon_enabled = False
cfg.save()
hook_inbox: list[InboundMessage] = []
hub = Hub(cfg, on_inbound=hook_inbox.append)
hub.clear_inbox()
hub.start_background()
check("بدء خادم الويبهوك", hub._webhook is not None, hub.last_error)
url = hub.webhook_url()
with urllib.request.urlopen(url.replace("/webhook/evolution", "/health"), timeout=5) as response:
    health = json.loads(response.read().decode("utf-8"))
check("فحص صحة الويبهوك", response.status == 200 and health.get("ok") is True)

payload = {
    "event": "messages.upsert",
    "data": {
        "key": {
            "remoteJid": "201999999999@s.whatsapp.net",
            "fromMe": False,
            "id": "HOOK-1",
        },
        "pushName": "ويبهوك",
        "message": {"conversation": "عبر الويبهوك"},
    },
}
status_code, body = post_json(url, payload)
check("قبول ويبهوك صحيح", status_code == 200 and body.get("accepted") == 1, str(body))
check("وصول الرسالة للوارد", any(m.id == "whatsapp:HOOK-1" for m in hub.read_inbox()))
check("استدعاء on_inbound", len(hook_inbox) == 1)

status_code, body = post_json(url, payload)
check(
    "منع تكرار رسالة الويبهوك",
    status_code == 200 and hub.inbox.unread_count() == 1 and body.get("accepted") == 0,
    str(body),
)

status_code, _ = post_json(url.replace("token=hook-token-secret", "token=wrong"), payload)
check("رفض ويبهوك بدون رمز", status_code == 401)

status_code, _ = post_json(url, {"event": "messages.upsert"}, headers={"X-Kai-Token": "wrong"})
check("رفض رمز في الترويسة", status_code == 401, str(status_code))

bad_request = urllib.request.Request(
    url, data=b"{not json", headers={"Content-Type": "application/json"}, method="POST"
)
try:
    urllib.request.urlopen(bad_request, timeout=5)
    bad_code = 0
except urllib.error.HTTPError as exc:
    bad_code = exc.code
check("رفض JSON غير صالح", bad_code == 400, str(bad_code))

hub.stop()
time.sleep(0.2)
hub2 = Hub(cfg)
hub2.start_background()
check("إعادة تشغيل الويبهوك بعد الإيقاف", hub2._webhook is not None, hub2.last_error)
hub2.stop()

# ----------------------------------------------------------------------
print("== توافق الإعدادات القديمة ==")
paths.CONFIG_FILE.write_text(
    json.dumps({"user_name": "قديم", "llm_base_url": "http://127.0.0.1:1234/v1"}),
    encoding="utf-8",
)
old = Config.load()
check("إعدادات قديمة تُقرأ", old.user_name == "قديم")
check("قيم Hub الافتراضية", old.hub_enabled is True and old.hub_rate_limit == 12)
check("الويبهوك متوقف افتراضياً", old.hub_webhook_enabled is False)
check("قائمة السماح الافتراضية فارغة", old.hub_allowlist == [])
check("مزوّد الذكاء الافتراضي محلي", old.llm_provider == "lmstudio")

mock.stop()

print()
if FAILURES:
    print(f"فشل {len(FAILURES)} اختبار: " + ", ".join(FAILURES))
    sys.exit(1)
print("نجحت كل اختبارات مركز التواصل.")
sys.exit(0)
