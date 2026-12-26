#!/usr/bin/env python3
"""اختبارات وظيفية سريعة لوحدات Kai — بدون واجهة GTK."""

from __future__ import annotations

import json
import math
import os
import sys
import wave
from datetime import datetime, timedelta
from pathlib import Path

# بيئة معزولة قبل استيراد أي وحدة تقرأ المسارات
import tempfile

_BASE = Path(tempfile.mkdtemp(prefix="kai-func-"))
os.environ["KAI_DATA_HOME"] = str(_BASE / "data")
os.environ["KAI_CONFIG_DIR"] = str(_BASE / "config")
os.environ["XDG_RUNTIME_DIR"] = str(_BASE / "run")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import control  # noqa: E402
import paths  # noqa: E402
import rules  # noqa: E402
import security  # noqa: E402
import textproc  # noqa: E402
import voicecmd  # noqa: E402
from config import Config  # noqa: E402

paths.ensure_dirs()

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILURES.append(name)


def make_wav(path: Path, seconds: float = 2.0, freq: float = 220.0, rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        frames = bytearray()
        for index in range(int(seconds * rate)):
            value = int(12000 * math.sin(2 * math.pi * freq * index / rate))
            frames += value.to_bytes(2, "little", signed=True)
        writer.writeframes(bytes(frames))


# ----------------------------------------------------------------------
print("== الإعدادات ==")
cfg = Config.load()
cfg.user_name = "ياسا"
cfg.text = "مرحباً بك في يوم جديد"
cfg.volume = 80
cfg.quiet_mode = True
cfg.quiet_start = "22:00"
cfg.quiet_end = "07:00"
cfg.save()
cfg2 = Config.load()
check("حفظ وقراءة الإعدادات", cfg2.user_name == "ياسا" and cfg2.text == "مرحباً بك في يوم جديد")
check("الصوت الفعّال نهاراً", cfg2.effective_volume(datetime(2026, 12, 9, 12, 0)) == 80)
check("الصوت الفعّال في الوضع الهادئ", cfg2.effective_volume(datetime(2026, 12, 9, 23, 0)) == 35)
check("الوضع الهادئ يكتشف نهاية النهار", cfg2.quiet_now(datetime(2026, 12, 9, 7, 30)) is False)
check("الوضع الهادئ يكتشف الليل", cfg2.quiet_now(datetime(2026, 12, 9, 23, 30)) is True)
cfg2.record_usage("warm")
cfg2.save()
check("تسجيل الاستخدام", Config.load().usage.get("plays", 0) >= 1)

# ----------------------------------------------------------------------
print("== معالجة النص ==")
date_text = textproc.arabic_date(datetime(2026, 12, 9))
check("التاريخ العربي", "ديسمبر" in date_text and "الأربعاء" in date_text, date_text)
check("اكتشاف الإنجليزية", textproc.detect_language("Hello my friend") == "en")
check("اكتشاف العربية", textproc.detect_language("مرحباً بك اليوم") == "ar")
short = "هذه جملة قصيرة."
check("التلخيص يبقي النص القصير", textproc.summarize(short) == short)
long_text = " ".join(["الطقس جميل اليوم في المدينة. " * 3] * 8)
summary = textproc.summarize(long_text, max_sentences=3)
check("التلخيص يختصر", 0 < len(summary) < len(long_text), f"{len(summary)} من {len(long_text)}")
check("الأرقام بالعربية", textproc.number_to_arabic(12) != "" and textproc.number_to_arabic(0) != "")
hijri = textproc.gregorian_to_hijri(2026, 12, 9)
check("التقويم الهجري", all(isinstance(part, int) for part in hijri) and 1 <= hijri[1] <= 12, str(hijri))

# ----------------------------------------------------------------------
print("== القواعد والتحيات ==")
check("التحية حسب الوقت (صباح)", rules.time_variant(datetime(2026, 12, 9, 8, 0)) == "morning")
check("التحية حسب الوقت (ظهيرة)", rules.time_variant(datetime(2026, 12, 9, 13, 0)) == "afternoon")
check("التحية حسب الوقت (مساء)", rules.time_variant(datetime(2026, 12, 9, 19, 0)) == "evening")
check("التحية حسب الوقت (ليل)", rules.time_variant(datetime(2026, 12, 9, 23, 0)) == "night")

morning_wav = rules.variant_wav("morning")
make_wav(morning_wav, seconds=1.0)
chosen = rules.choose(cfg2, event="login", moment=datetime(2026, 12, 9, 8, 0))
check("اختيار تحيات الصباح", chosen["key"] == "morning" and chosen["fallback"] is False, str(chosen["key"]))
chosen_afternoon = rules.choose(cfg2, event="login", moment=datetime(2026, 12, 9, 13, 0))
check("رجوع افتراضي عند غياب التحيات", chosen_afternoon["fallback"] is True)

now = datetime.now()
cfg2.reminders = [
    {"id": "r1", "text": "اشرب الماء", "time": now.strftime("%H:%M"), "days": [], "enabled": True, "kind": "reminder"}
]
cfg2.save()
due = rules.due_reminders(cfg2, now)
check("التذكير المستحق", len(due) == 1, str(len(due)))
rules.mark_reminder_fired("r1", now)
check("عدم تكرار التذكير", len(rules.due_reminders(cfg2, now)) == 0)
today = rules.todays_reminders(cfg2, now)
check("تذكيرات اليوم", len(today) == 1)
check("تنسيق أيام الأسبوع", "كل يوم" in rules.format_days([]) and "،" in rules.format_days([0, 2]))
summary_text = rules.daily_summary(cfg2, now)
check("ملخص اليوم", "اليوم" in summary_text and "ياسا" in summary_text, summary_text[:80])

# ----------------------------------------------------------------------
print("== الأمان ==")
greeting = paths.GREETING_WAV
make_wav(greeting, seconds=1.5)
original_bytes = greeting.read_bytes()

check("تشفير الملف", security.encrypt_file(greeting) is True)
check("حذف الأصل بعد التشفير", not greeting.exists() and paths.encrypted_path(greeting).exists())
plain = security.ensure_plain(greeting)
check("فك التشفير", plain is not None and plain.read_bytes() == original_bytes, str(plain))
check(
    "صلاحيات النسخة المفكّكة 0600",
    plain is not None and oct(plain.stat().st_mode)[-3:] == "600",
)

restored = security.migrate_encryption(False)
check("إلغاء التشفير يستعيد الأصل", restored >= 1 and greeting.exists() and original_bytes == greeting.read_bytes())
check("اختفاء الملفات المشفّرة", not paths.encrypted_path(greeting).exists())

payload = security.update_manifest()
check("تحديث البصمة", payload.get("files"))
ok, issues = security.verify_manifest()
check("التحقق من البصمة", ok, "; ".join(issues[:2]))
with greeting.open("ab") as handle:
    handle.write(b"X")
ok2, issues2 = security.verify_manifest()
check("كشف التعديل", not ok2 and any("تغيّر" in item for item in issues2), "; ".join(issues2[:2]))
greeting.write_bytes(original_bytes)
security.update_manifest()
ok3, issues3 = security.verify_manifest()
check("التحقق بعد الإصلاح", ok3, "; ".join(issues3[:2]))

backup_path = _BASE / "backup.tar.gz"
security.create_backup(backup_path, "كلمة-سر-اختبار")
check("إنشاء نسخة احتياطية", backup_path.exists() and backup_path.stat().st_size > 0)
cfg_changed = Config.load()
cfg_changed.user_name = "تغير الاسم"
cfg_changed.save()
restored_count = security.restore_backup(backup_path, "كلمة-سر-اختبار")
check("استعادة النسخة الاحتياطية", restored_count >= 1)
check("عودة الإعدادات القديمة", Config.load().user_name == "ياسا", Config.load().user_name)
try:
    security.restore_backup(backup_path, "كلمة-خاطئة")
    wrong_password_ok = True
except Exception:
    wrong_password_ok = False
check("رفض كلمة مرور خاطئة", wrong_password_ok is False)

report = security.privacy_report()
check("تقرير الخصوصية", isinstance(report, list) and len(report) >= 3, f"{len(report)} بنود")

# ----------------------------------------------------------------------
print("== الأصوات المفتوحة ==")
import voicepack  # noqa: E402

check("الكتالوج يحوي أصواتاً", len(voicepack.VOICES) >= 3)
check(
    "معرّفات فريدة",
    len({voice["id"] for voice in voicepack.VOICES}) == len(voicepack.VOICES),
)
check(
    "ترخيص كل صوت مسموح",
    all(
        any(allowed in voice["license"] for allowed in voicepack.ALLOWED_LICENSES)
        for voice in voicepack.VOICES
    ),
    " · ".join(sorted({voice["license"] for voice in voicepack.VOICES})),
)
check(
    "لا تراخيص مقيدة (NC/ND)",
    all(
        not any(bad in voice["license"].upper() for bad in ("NC", "ND", "SEE URL", "NONCOMMERCIAL"))
        for voice in voicepack.VOICES
    ),
)
check(
    "لكل صوت مصدر ورابط ترخيص",
    all(
        voice.get("source") and voice.get("license_url") and voice.get("source_url")
        for voice in voicepack.VOICES
    ),
)
check("اختيار الصوت العربي", voicepack.pick_voice("مرحباً بك", "auto", "ar_msa_voca", "") == "ar_msa_voca")
check(
    "اختيار الصوت الإنجليزي",
    voicepack.pick_voice("Hello my friend", "auto", "", "en_us_norman") == "en_us_norman",
)
check(
    "لغة غير مدعومة تعني الاستنساخ",
    voicepack.pick_voice("Bonjour", "fr", "", "en_us_norman") == "",
)
check("بدون أصوات بديلة", voicepack.pick_voice("Hello", "auto", "", "") == "")
check("معرّف غير صالح لا يُختار", voicepack.pick_voice("Hello", "en", "", "غير_موجود") == "")
check("صوت غير معروف", voicepack.get_voice("غير_موجود") is None)
check("تنزيل صوت غير معروف", voicepack.is_downloaded("غير_موجود") is False)
state = voicepack.status()
check(
    "حالة المكتبة",
    isinstance(state.get("deps_missing"), list) and len(state.get("voices", [])) == len(voicepack.VOICES),
)

cfg_open = Config.load()
cfg_open.open_voice_ar = "ar_msa_voca"
cfg_open.open_voice_en = ""
cfg_open.save()
check("حفظ الصوت البديل العربي", Config.load().open_voice_ar == "ar_msa_voca")
cfg_bad = Config.load()
cfg_bad.open_voice_ar = "صوت_غير_موجود"
cfg_bad.save()
check("رفض معرّف غير صالح", Config.load().open_voice_ar == "")

cfg_greet = Config.load()
cfg_greet.text = "نص التحية"
cfg_greet.language = "auto"
cfg_greet.open_voice_ar = "ar_msa_voca"
cfg_greet.mark_rendered("نص التحية", "auto", open_voice="ar_msa_voca")
cfg_greet.save()
check("التحية الحالية بصوت بديل", cfg_greet.greeting_is_current() is True)
cfg_greet.open_voice_ar = ""
check("تغيير الصوت يبطل التحية", cfg_greet.greeting_is_current() is False)
cfg_greet.open_voice_ar = "ar_msa_voca"
cfg_greet.text = "نص جديد"
check("تغيير النص يبطل التحية", cfg_greet.greeting_is_current() is False)
cfg_greet.text = "نص التحية"
cfg_greet.open_voice_ar = ""
cfg_greet.open_voice_rendered = ""
cfg_greet.save()

# ----------------------------------------------------------------------
print("== المجسم الصوتي ==")
import array  # noqa: E402
import math  # noqa: E402

import visualizer  # noqa: E402

freqs = visualizer.band_frequencies()
check("عدد ترددات الطيف", len(freqs) == visualizer.BAND_COUNT)
check("الترددات تصاعدية", all(b > a for a, b in zip(freqs, freqs[1:])))
check("نطاقات الطيف صالحة", all(0 <= lo < hi <= visualizer.FFT_SIZE // 2 for lo, hi in visualizer.band_ranges(freqs)))
check("صمت يعطي صفراً", visualizer.analyze(b"\x00" * 2048, freqs) == (0.0, [0.0] * visualizer.BAND_COUNT))
tone = array.array(
    "h",
    [int(12000 * math.sin(2 * math.pi * 440 * i / visualizer.SAMPLE_RATE)) for i in range(1024)],
).tobytes()
tone_level, tone_bands = visualizer.analyze(tone, freqs)
peak = freqs[tone_bands.index(max(tone_bands))]
check(
    "نغمة 440 هرتز تُضيء نطاقها",
    tone_level > 0.5 and abs(peak - 440) < 300,
    f"peak={peak:.0f}Hz level={tone_level:.2f}",
)
command = visualizer.build_command("output")
check(
    "أمر قراءة الصوت",
    command is None or (command[0] in ("pw-record", "arecord") and command[-1] == "-"),
)
check(
    "المجسم الافتراضي هو النواة الكونية",
    visualizer.SHAPE_IDS[0] == "core" and "نواة كونية" in visualizer.SHAPE_NAMES[0],
)
for shape_id, builder in visualizer.SHAPES.items():
    verts, faces = builder()
    check(
        f"شكل {shape_id} صالح",
        len(verts) >= 8 and len(faces) >= 8
        and all(0 <= index < len(verts) for face in faces for index in face),
        f"{len(verts)} رأساً · {len(faces)} وجهاً",
    )

cfg_vis = Config.load()
cfg_vis.visual_source = "input"
cfg_vis.visual_shape = "ring"  # اسم قديم يجب تطبيعه
cfg_vis.visual_sensitivity = 1.7
cfg_vis.save()
loaded_vis = Config.load()
check(
    "حفظ إعدادات المجسم",
    loaded_vis.visual_source == "input"
    and loaded_vis.visual_shape == "torus"
    and abs(loaded_vis.visual_sensitivity - 1.7) < 0.01,
)
cfg_bad_vis = Config.load()
cfg_bad_vis.visual_source = "xyz"
cfg_bad_vis.visual_shape = "cube"
cfg_bad_vis.visual_sensitivity = 99.0
cfg_bad_vis.save()
rejected_vis = Config.load()
check(
    "رفض قيم المجسم غير الصالحة",
    rejected_vis.visual_source == "output"
    and rejected_vis.visual_shape == "core"
    and rejected_vis.visual_sensitivity <= 3.0,
)
cfg_reset_vis = Config.load()
cfg_reset_vis.visual_source = "output"
cfg_reset_vis.visual_shape = "core"
cfg_reset_vis.visual_sensitivity = 1.0
cfg_reset_vis.save()

# ----------------------------------------------------------------------
print("== الذكاء المحلي ==")
import aiagent  # noqa: E402
import aitools  # noqa: E402
import llm  # noqa: E402

check(
    "تطبيع عنوان LM Studio",
    llm.normalize_base_url("127.0.0.1:1234") == "http://127.0.0.1:1234/v1"
    and llm.normalize_base_url("http://localhost:1234/v1/") == "http://localhost:1234/v1"
    and llm.normalize_base_url("https://box.lan:1234/v1") == "https://box.lan:1234/v1"
    and llm.normalize_base_url("ftp://bad") == llm.DEFAULT_BASE_URL
    and llm.normalize_base_url("") == llm.DEFAULT_BASE_URL,
)
check(
    "تفكيك استدعاء أداة",
    llm.ToolCall("c1", "app_status", {"a": 1}).as_openai()["function"]["name"] == "app_status",
)
check("عدد أدوات المساعد", len(aitools.TOOL_SPECS) == 15, str(len(aitools.TOOL_SPECS)))
check(
    "الأدوات الحساسة تحتاج تأكيداً",
    aitools.is_sensitive("open_path") and not aitools.is_sensitive("app_status"),
)
check(
    "وصف الأداة بالعربية",
    "مستوى الصوت" in aitools.summarize_call("app_set", {"key": "volume", "value": 55}),
)

cfg_llm = Config.load()
cfg_llm.llm_base_url = "http://127.0.0.1:4321/v1"
cfg_llm.llm_model = "qwen-test"
cfg_llm.llm_confirm = False
cfg_llm.llm_speak = True
cfg_llm.llm_voice = True
cfg_llm.save()
loaded_llm = Config.load()
check(
    "حفظ إعدادات المساعد",
    loaded_llm.llm_base_url == "http://127.0.0.1:4321/v1"
    and loaded_llm.llm_model == "qwen-test"
    and loaded_llm.llm_confirm is False
    and loaded_llm.llm_speak is True
    and loaded_llm.llm_voice is True,
)
raw_llm = json.loads(paths.CONFIG_FILE.read_text(encoding="utf-8"))
raw_llm["llm_base_url"] = "file:///etc/passwd"
raw_llm["llm_confirm"] = "نعم"
paths.CONFIG_FILE.write_text(json.dumps(raw_llm, ensure_ascii=False), encoding="utf-8")
bad_llm = Config.load()
check(
    "رفض إعدادات المساعد غير الصالحة",
    bad_llm.llm_base_url == "http://127.0.0.1:1234/v1" and bad_llm.llm_confirm is True,
)

ai_root = _BASE / "ai-files"
ai_root.mkdir(parents=True, exist_ok=True)
text_file = ai_root / "notes.txt"
text_file.write_text("سطر عربي للقراءة\nالسطر الثاني", encoding="utf-8")
binary_file = ai_root / "image.bin"
binary_file.write_bytes(b"\x00\x01\x02\x03" * 40)
script_file = ai_root / "run.sh"
script_file.write_text("echo hi", encoding="utf-8")
nested = ai_root / "sub"
nested.mkdir(exist_ok=True)
(nested / "تقرير-اليوم.md").write_text("# تقرير", encoding="utf-8")

ai_cfg = Config()
ai_cfg.llm_confirm = True
opened: list[str] = []
refreshed: list[int] = []
executor = aitools.Executor(
    ai_cfg,
    open_page=opened.append,
    refresh=lambda: refreshed.append(1),
)

result = executor.execute("read_text", {"path": str(text_file)})
check(
    "قراءة ملف نصي",
    result.ok and "سطر عربي" in result.data.get("text", ""),
    result.summary,
)
result = executor.execute("read_text", {"path": str(binary_file)})
check("رفض قراءة ملف ثنائي", not result.ok, result.summary)
result = executor.execute("open_path", {"path": str(script_file)})
check("منع فتح السكربتات", not result.ok and "أمنية" in result.summary, result.summary)
result = executor.execute("open_path", {"path": str(ai_root / "missing")})
check("رفض فتح مسار غير موجود", not result.ok, result.summary)
result = executor.execute("list_directory", {"path": str(ai_root)})
check(
    "عرض محتويات مجلد",
    result.ok and any(item["name"] == "notes.txt" for item in result.data.get("entries", [])),
)
result = executor.execute("search_files", {"query": "تقرير", "root": str(ai_root)})
check(
    "البحث عن ملف",
    result.ok and any("تقرير" in item for item in result.data.get("results", [])),
    result.summary,
)
result = executor.execute("app_set", {"key": "speed", "value": "1.25"})
check("تغيير إعداد عبر الأداة", result.ok and ai_cfg.speed == 1.25, result.summary)
result = executor.execute("app_set", {"key": "speed", "value": "9"})
check("رفض قيمة إعداد خارج النطاق", not result.ok, result.summary)
result = executor.execute("app_set", {"key": "language", "value": "xx"})
check("رفض لغة غير معروفة", not result.ok, result.summary)
result = executor.execute("app_set", {"key": "quiet_start", "value": "25:99"})
check("رفض وقت غير صالح", not result.ok, result.summary)
result = executor.execute("app_set", {"key": "theme", "value": "dark"})
check(
    "تطبيق الإعداد يستدعي التحديث",
    result.ok and bool(refreshed) and Config.load().theme == "dark",
)
result = executor.execute("app_select_voice", {"language": "ar", "voice_id": "غير-موجود"})
check("رفض صوت غير معروف", not result.ok, result.summary)
result = executor.execute("app_open_page", {"page": "visual"})
check("فتح صفحة عبر الأداة", result.ok and opened == ["visual"], result.summary)
result = executor.execute("app_open_page", {"page": "nope"})
check("رفض صفحة غير معروفة", not result.ok, result.summary)
result = executor.execute("app_add_reminder", {"text": "اشرب الماء", "time": "8:30"})
check("رفض وقت تذكير بلا صيغة صحيحة", not result.ok, result.summary)
result = executor.execute("app_add_reminder", {"text": "اشرب الماء", "time": "08:30"})
check(
    "إضافة تذكير عبر الأداة",
    result.ok and any(item.get("time") == "08:30" for item in ai_cfg.reminders)
    and any(item.get("time") == "08:30" for item in Config.load().reminders),
    result.summary,
)
result = executor.execute("app_status", {})
check(
    "حالة التطبيق تتضمن الأصوات والصفحات",
    result.ok and result.data.get("voices") and "visual" in result.data.get("pages", {}),
)
result = executor.execute("لا-توجد", {})
check("أداة غير معروفة تُرفض", not result.ok, result.summary)


class _FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, tools=None, **_kwargs):
        self.calls.append((messages, tools))
        return self.replies.pop(0)


class _FakeExecutor:
    def __init__(self):
        self.calls = []

    def execute(self, name, arguments):
        self.calls.append((name, arguments))
        return aitools.ToolResult(True, "نُفّذت", {"ok": 1})


fake_executor = _FakeExecutor()
fake_client = _FakeClient(
    [
        llm.ChatReply(
            content="",
            tool_calls=[llm.ToolCall("call-1", "app_status", {})],
            finish_reason="tool_calls",
        ),
        llm.ChatReply(content="كل شيء جاهز."),
    ]
)
events: list[tuple[str, dict]] = []
agent = aiagent.Agent(fake_client, fake_executor, on_event=lambda kind, data: events.append((kind, data)))
answer = agent.ask("ما حالة التطبيق؟")
check(
    "حلقة المساعد تنفّذ الأداة وتصل للرد",
    answer == "كل شيء جاهز."
    and fake_executor.calls == [("app_status", {})]
    and len(agent.history) == 2,
    answer,
)
second_messages = fake_client.calls[1][0]
check(
    "نتيجة الأداة تعود إلى النموذج",
    second_messages[-1].get("role") == "tool"
    and second_messages[-1].get("tool_call_id") == "call-1",
)
check(
    "أحداث المساعد مرتبة",
    [kind for kind, _ in events] == ["thinking", "tool_start", "tool_result", "reply"],
    str([kind for kind, _ in events]),
)

denied_executor = _FakeExecutor()
denied_client = _FakeClient(
    [
        llm.ChatReply(tool_calls=[llm.ToolCall("call-2", "open_path", {"path": "/tmp/x"})]),
        llm.ChatReply(content="أُلغي الأمر."),
    ]
)
denied_agent = aiagent.Agent(denied_client, denied_executor, confirm=lambda *_: False)
denied_answer = denied_agent.ask("افتح الملف")
check(
    "رفض المستخدم يمنع تنفيذ الأداة",
    denied_answer == "أُلغي الأمر." and denied_executor.calls == [],
)
denied_tool_message = denied_client.calls[1][0][-1]
check(
    "رفض التأكيد يُبلّغ النموذج",
    denied_tool_message.get("role") == "tool" and "ألغى" in denied_tool_message.get("content", ""),
)

# ----------------------------------------------------------------------
print("== الأوامر الصوتية المحلية ==")
check("أمر الوقت", voicecmd.match_command("كم الساعة") == "time")
check("أمر صندوق الوارد", voicecmd.match_command("اقرأ الرسائل") == "inbox")
check("أمر الوارد لا يرسل", voicecmd.match_command("أرسل رسالة") != "inbox")
check("أمر التذكيرات", voicecmd.match_command("ذكرني") == "reminders")
check("أمر التوقف", voicecmd.match_command("توقف") == "stop")

# ----------------------------------------------------------------------
print("== وكيل Kai ==")
import agent as kai_agent  # noqa: E402

wake = kai_agent.wake_patterns("كاي")
check("تطبيع النص العربي", kai_agent.normalize("  يَا كَايْ!  ") == "يا كاي")
check(
    "مطابقة «يا كاي»",
    kai_agent.find_phrase("يا كاي، كم الساعة؟", wake) == (0, 1),
)
check(
    "مطابقة «كاي» في بداية الجملة",
    kai_agent.find_phrase("كاي شغّل الموسيقى", wake) == (0, 0),
)
check(
    "رفض كلمة عادية ليست تنبيهاً",
    kai_agent.find_phrase("كيف حالك اليوم", wake) is None,
)
check(
    "حذف كلمة التنبيه",
    kai_agent.strip_wake("يا كاي شغل الموسيقى", "كاي") == "شغل الموسيقى",
)
check("التعرّف على كلمة الإيقاف", kai_agent.contains_stop("كاي توقف", "توقف"))
check("لا إيقاف زائف", not kai_agent.contains_stop("كيف حالك", "توقف"))
check(
    "أنماط التنبيه تتضمّن أخطاء Vosk الشائعة",
    "ياكاي" in wake and "هياكي" in wake,
)
if paths.AGENT_STATE_FILE.exists():
    paths.AGENT_STATE_FILE.unlink()
fresh_state = kai_agent.read_state()
check(
    "الحالة الافتراضية متوقفة",
    fresh_state.get("state") == "off" and fresh_state.get("alive") is False,
)
chime = kai_agent.write_chime(paths.WAKE_CHIME)
check(
    "توليد نغمة التنبيه",
    chime is not None and chime.exists() and chime.stat().st_size > 1000,
)
check("كشف المحرّك يعيد قيمة منطقية", isinstance(kai_agent.agent_available(), bool))

dummy_agent = kai_agent.WakeAgent()
dummy_agent.set_state("idle")
dummy_agent._on_text("يا كاي", final=False)
check("الاستيقاظ على نص جزئي", dummy_agent.state == "active")
dummy_agent._on_text("يا كاي شغل الموسيقى", final=True)
check(
    "دمج النص الجزئي والنهائي دون تكرار",
    dummy_agent._buffer == "شغل الموسيقى"
    and "يا كاي" not in dummy_agent._buffer,
    dummy_agent._buffer,
)
dummy_agent._on_text("توقف", final=True)
check(
    "كلمة الإيقاف تنهي الجلسة",
    dummy_agent.state == "idle" and dummy_agent._buffer == "",
)

# ----------------------------------------------------------------------
print("== التحكم ==")
result = control.send("status")
check(
    "رسالة خطأ ودّية بدون عامل",
    result.get("ok") is False and "العامل الصوتي" in str(result.get("error", "")),
    str(result.get("error", "")),
)

print()
if FAILURES:
    print(f"فشل {len(FAILURES)} اختبار: " + ", ".join(FAILURES))
    sys.exit(1)
print("نجحت كل الاختبارات.")
sys.exit(0)
