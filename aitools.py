"""أدوات المساعد المحلي: فتح الملفات وتشغيل الوسائط والتحكم في تطبيق Kai.

الوحدة مستقلة عن GTK بالكامل: تنفّذ الأدوات وتعيد نتائج منظمة. الواجهة تمرّر
دوالاً اختيارية (النطق، تبديل الصفحة، تحديث الواجهة) عند الحاجة.
"""

from __future__ import annotations

import json
import mimetypes
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import audio
import paths
import voicepack
from config import (
    ALL_LANGUAGE_CODES,
    DIALECT_CODES,
    STYLE_CODES,
    THEME_CODES,
    Config,
)

MAX_READ_BYTES = 2 * 1024 * 1024
MAX_READ_CHARS = 12000
MAX_READ_CHARS_LIMIT = 40000
MAX_LIST_ENTRIES = 200
MAX_SEARCH_RESULTS = 40
MAX_SEARCH_DIRS = 4000
MAX_SEARCH_DEPTH = 6
MAX_SPEAK_CHARS = 4000

PAGE_IDS = {
    "visual": "الرئيسية",
    "agent": "الوكيل",
    "hub": "التواصل",
    "greeting": "التحية",
    "voice": "الأصوات",
    "reminders": "التذكيرات",
    "settings": "الإعدادات",
}

# امتدادات لا تُفتح مباشرة لأنها قد تُنفّذ تعليمات على الجهاز.
BLOCKED_OPEN_SUFFIXES = {
    ".desktop", ".appimage", ".run", ".sh", ".bash", ".zsh", ".fish",
    ".bat", ".cmd", ".exe", ".msi", ".bin", ".jar", ".py", ".pyw", ".rb",
}

AUDIO_SUFFIXES = {
    ".wav", ".flac", ".ogg", ".oga", ".opus", ".mp3", ".m4a", ".aac", ".wma",
}
VIDEO_SUFFIXES = {
    ".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".mpg", ".mpeg", ".ts",
}

# المجلدات الثقيلة التي لا يُستحسن البحث داخلها افتراضياً.
SEARCH_SKIP_DIRS = {
    ".cache", ".git", ".hg", ".svn", "node_modules", "__pycache__",
    "venv", ".venv", "site-packages", ".local/share/Trash",
}


class ToolError(RuntimeError):
    """خطأ مفهوم يمكن عرضه للمستخدم."""


@dataclass
class ToolResult:
    ok: bool
    summary: str
    data: dict = field(default_factory=dict)

    def payload(self) -> dict:
        if self.ok:
            return {"ok": True, "result": self.data or self.summary}
        return {"ok": False, "error": self.summary}

    def as_json(self) -> str:
        return json.dumps(self.payload(), ensure_ascii=False)


# ======================================================================
# مخطط الأدوات (OpenAI function calling)
# ======================================================================
def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required or [],
                "additionalProperties": False,
            },
        },
    }


_PATH_PROP = {
    "type": "string",
    "description": "مسار مطلق للملف أو المجلد، ويمكن استخدام ~ للمجلد الرئيسي.",
}

TOOL_SPECS: list[dict] = [
    _tool(
        "open_path",
        "افتح ملفاً أو مجلداً على الجهاز بالتطبيق الافتراضي. استخدمه لفتح مستند أو صورة أو مجلد. "
        "لا يفتح الملفات التنفيذية أو سكربتات التشغيل لأسباب أمنية.",
        {"path": _PATH_PROP},
        ["path"],
    ),
    _tool(
        "read_text",
        "اقرأ محتوى ملف نصي (txt، md، csv، json، سجلّات، كود…) وأعد أول جزء منه. "
        "استخدمه عندما يطلب المستخدم قراءة أو تلخيص محتوى ملف.",
        {
            "path": _PATH_PROP,
            "max_chars": {
                "type": "integer",
                "description": "أقصى عدد أحرف تُعاد (افتراضي 12000).",
                "minimum": 500,
                "maximum": MAX_READ_CHARS_LIMIT,
            },
        },
        ["path"],
    ),
    _tool(
        "list_directory",
        "اعرض محتويات مجلد على الجهاز (الأسماء والأنواع والأحجام).",
        {"path": _PATH_PROP},
        ["path"],
    ),
    _tool(
        "search_files",
        "ابحث عن ملفات أو مجلدات بالاسم داخل مجلد. ابحث في المجلد الرئيسي افتراضياً.",
        {
            "query": {"type": "string", "description": "جزء من اسم الملف المطلوب."},
            "root": {
                "type": "string",
                "description": "المجلد الذي يبدأ منه البحث (افتراضي ~).",
            },
        },
        ["query"],
    ),
    _tool(
        "play_media",
        "شغّل ملف صوت أو فيديو من الجهاز. ملفات الصوت تُشغَّل داخل Kai، "
        "والفيديو في مشغّل النظام الافتراضي.",
        {
            "path": _PATH_PROP,
            "volume": {
                "type": "integer",
                "description": "مستوى الصوت 0–100 (اختياري).",
                "minimum": 0,
                "maximum": 100,
            },
        },
        ["path"],
    ),
    _tool(
        "stop_playback",
        "أوقف تشغيل الوسائط أو تحية الدخول الجارية الآن.",
        {},
    ),
    _tool(
        "open_url",
        "افتح رابط ويب (http أو https) في المتصفح الافتراضي.",
        {"url": {"type": "string", "description": "رابط يبدأ بـ http:// أو https://"}},
        ["url"],
    ),
    _tool(
        "app_status",
        "اعرض حالة تطبيق Kai: اللغة، الصوت النشط، السرعة، الصوت، المظهر، "
        "التحية، المجسم، والأصوات المفتوحة المتاحة. استخدمه قبل تغيير إعداد.",
        {},
    ),
    _tool(
        "app_speak",
        "انطق نصاً الآن بصوت المستخدم المستنسخ داخل التطبيق.",
        {
            "text": {
                "type": "string",
                "description": "النص المطلوب نطقه (حتى 4000 حرف).",
            }
        },
        ["text"],
    ),
    _tool(
        "app_play_greeting",
        "شغّل تحية الدخول المحفوظة بصوت المستخدم.",
        {},
    ),
    _tool(
        "app_open_page",
        "انتقل إلى صفحة داخل التطبيق. الصفحات: greeting، voice، reminders، "
        "assistant، visual، settings، ai.",
        {
            "page": {
                "type": "string",
                "enum": sorted(PAGE_IDS),
                "description": "معرّف الصفحة.",
            }
        },
        ["page"],
    ),
    _tool(
        "app_set",
        "غيّر إعداداً في التطبيق. المفاتيح المدعومة: language، dialect، style، theme، "
        "speed، pitch، volume، greeting_text، user_name، quiet_mode، quiet_start، "
        "quiet_end، visual_source، visual_shape، visual_sensitivity، autostart، "
        "diacritize، numbers_in_words، summary_city، summary_weather.",
        {
            "key": {"type": "string", "description": "اسم الإعداد."},
            "value": {
                "type": "string",
                "description": "القيمة الجديدة (النصوص والأرقام والقيم المنطقية تُمرّر كنص).",
            },
        },
        ["key", "value"],
    ),
    _tool(
        "app_select_voice",
        "اختر صوتاً بديلاً مفتوحاً للعربية أو الإنجليزية، أو عطّله بالقيمة الفارغة. "
        "يجب أن يكون الصوت منزّلاً. اعرف المعرّفات من app_status.",
        {
            "language": {"type": "string", "enum": ["ar", "en"]},
            "voice_id": {
                "type": "string",
                "description": "معرّف الصوت مثل ar_msa_voca، أو \"\" لتعطيل الصوت البديل.",
            },
        },
        ["language", "voice_id"],
    ),
    _tool(
        "app_add_reminder",
        "أضف تذكيراً في وقت محدد. الوقت بصيغة 24 ساعة HH:MM.",
        {
            "text": {"type": "string", "description": "نص التذكير."},
            "time": {"type": "string", "description": "الوقت HH:MM."},
            "title": {"type": "string", "description": "عنوان قصير (اختياري)."},
            "days": {
                "type": "array",
                "items": {"type": "integer", "minimum": 0, "maximum": 6},
                "description": "أيام التكرار 0=الاثنين … 6=الأحد. اتركه فارغاً لكل يوم.",
            },
        },
        ["text", "time"],
    ),
    _tool(
        "app_generate_greeting",
        "أعد توليد تحية الدخول بصوت المستخدم بعد تغيير نصها أو إعداداتها.",
        {},
    ),
]

TOOL_NAMES = {spec["function"]["name"] for spec in TOOL_SPECS}

SETTING_LABELS = {
    "language": "اللغة",
    "dialect": "اللهجة",
    "style": "الأسلوب",
    "theme": "المظهر",
    "speed": "سرعة الصوت",
    "pitch": "طبقة الصوت",
    "volume": "مستوى الصوت",
    "visual_sensitivity": "حساسية المجسم",
    "greeting_text": "نص التحية",
    "user_name": "اسم المستخدم",
    "quiet_mode": "الوضع الهادئ",
    "autostart": "التشغيل التلقائي",
    "diacritize": "التشكيل",
    "numbers_in_words": "الأرقام بالكلمات",
    "quiet_start": "بداية الوضع الهادئ",
    "quiet_end": "نهاية الوضع الهادئ",
    "visual_source": "مصدر المجسم",
    "visual_shape": "شكل المجسم",
    "summary_city": "مدينة الطقس",
    "summary_weather": "طقس الملخص",
}

VALUE_LABELS = {
    "ar": "العربية",
    "en": "الإنجليزية",
    "output": "السماعات",
    "input": "الميكروفون",
    "core": "نواة كونية",
    "crystal": "بلورة",
    "sphere": "كرة",
    "ring": "حلقة",
}


def _display_value(value) -> str:
    if isinstance(value, bool):
        return "مفعّل" if value else "متوقف"
    text = str(value)
    return VALUE_LABELS.get(text, text)

# أدوات لها أثر خارجي تستحق تأكيداً قبل التنفيذ.
SENSITIVE_TOOLS = {
    "open_path", "play_media", "open_url", "app_set", "app_select_voice",
    "app_add_reminder", "app_generate_greeting", "app_speak",
}


def is_sensitive(name: str, arguments: dict | None = None) -> bool:
    if name in SENSITIVE_TOOLS:
        return True
    return False


def summarize_call(name: str, arguments: dict) -> str:
    """سطر عربي مختصر يصف الأداة قبل تنفيذها (للتأكيد والسجل)."""
    args = arguments or {}
    if name == "open_path":
        return f"فتح: {args.get('path', '')}"
    if name == "read_text":
        return f"قراءة ملف: {args.get('path', '')}"
    if name == "list_directory":
        return f"عرض مجلد: {args.get('path', '')}"
    if name == "search_files":
        return f"بحث عن «{args.get('query', '')}» في {args.get('root') or '~'}"
    if name == "play_media":
        return f"تشغيل وسائط: {args.get('path', '')}"
    if name == "stop_playback":
        return "إيقاف التشغيل"
    if name == "open_url":
        return f"فتح رابط: {args.get('url', '')}"
    if name == "app_status":
        return "قراءة حالة التطبيق"
    if name == "app_speak":
        text = str(args.get("text", ""))
        return "نطق: " + (text[:60] + "…" if len(text) > 60 else text)
    if name == "app_play_greeting":
        return "تشغيل تحية الدخول"
    if name == "app_open_page":
        return f"الانتقال إلى صفحة: {PAGE_IDS.get(str(args.get('page', '')), args.get('page', ''))}"
    if name == "app_set":
        label = SETTING_LABELS.get(str(args.get("key", "")), str(args.get("key", "")))
        return f"تغيير {label} إلى {_display_value(args.get('value', ''))}"
    if name == "app_select_voice":
        target = args.get("voice_id") or "بدون صوت بديل"
        language = "العربية" if args.get("language") == "ar" else "الإنجليزية"
        return f"اختيار الصوت ({language}): {target}"
    if name == "app_add_reminder":
        return f"إضافة تذكير «{args.get('text', '')}» الساعة {args.get('time', '')}"
    if name == "app_generate_greeting":
        return "إعادة توليد التحية"
    return f"تنفيذ {name}"


# ======================================================================
# مساعدات
# ======================================================================
def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on", "نعم", "تشغيل"):
        return True
    if text in ("false", "0", "no", "off", "لا", "إيقاف"):
        return False
    raise ToolError("القيمة ليست منطقية (true/false).")


def _as_int(value, low: int, high: int) -> int:
    try:
        number = int(float(str(value).strip()))
    except (TypeError, ValueError) as exc:
        raise ToolError("القيمة يجب أن تكون رقماً صحيحاً.") from exc
    if not low <= number <= high:
        raise ToolError(f"القيمة خارج النطاق المسموح ({low}–{high}).")
    return number


def _as_float(value, low: float, high: float) -> float:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ToolError("القيمة يجب أن تكون رقماً.") from exc
    if not low <= number <= high:
        raise ToolError(f"القيمة خارج النطاق المسموح ({low}–{high}).")
    return round(number, 3)


def _clock_text(value) -> str:
    """يتحقق من وقت بصيغة HH:MM (24 ساعة) بدقة."""
    text = str(value or "").strip()
    if (
        len(text) != 5
        or text[2] != ":"
        or not text[:2].isdigit()
        or not text[3:].isdigit()
    ):
        raise ToolError("صيغة الوقت غير صحيحة. استخدم HH:MM مثل 08:30.")
    if not (0 <= int(text[:2]) <= 23 and 0 <= int(text[3:]) <= 59):
        raise ToolError("الوقت خارج النطاق (00:00–23:59).")
    return text


def resolve_path(raw: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ToolError("المسار فارغ.")
    if text.startswith("file://"):
        from urllib.parse import unquote, urlparse

        parsed = urlparse(text)
        text = unquote(parsed.path)
    path = Path(os.path.expanduser(text))
    if not path.is_absolute():
        path = Path.home() / path
    return path.resolve()


def _check_readable(path: Path) -> Path:
    if not path.exists():
        raise ToolError(f"المسار غير موجود: {path}")
    if path.is_dir():
        raise ToolError(f"هذا مجلد وليس ملفاً: {path}")
    if not os.access(path, os.R_OK):
        raise ToolError(f"لا توجد صلاحية لقراءة: {path}")
    return path


def _is_binary(data: bytes) -> bool:
    sample = data[:4096]
    if b"\x00" in sample:
        return True
    if not sample:
        return False
    control = sum(1 for byte in sample if byte < 9 or 13 < byte < 32)
    return control / len(sample) > 0.10


def _decode(data: bytes) -> str:
    for codec in ("utf-8", "cp1256"):
        try:
            return data.decode(codec)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _launch(command: list[str], label: str) -> None:
    for opener in (command, ["gio", "open", command[-1]] if command[0] == "xdg-open" else None):
        if opener is None:
            continue
        try:
            result = subprocess.run(
                opener,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return
    raise ToolError(f"تعذّر {label} — لم أجد تطبيقاً مناسباً.")


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("بايت", "ك.ب", "م.ب", "غ.ب"):
        if value < 1024 or unit == "غ.ب":
            return f"{value:.0f} {unit}" if unit == "بايت" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} بايت"


# ======================================================================
# المنفّذ
# ======================================================================
class Executor:
    """ينفّذ أدوات المساعد على جهاز المستخدم وفي تطبيق Kai."""

    def __init__(
        self,
        config: Config,
        *,
        speak=None,
        open_page=None,
        refresh=None,
        play_greeting=None,
        stop_audio=None,
        generate_greeting=None,
        add_reminder_audio=None,
        volume: int = 80,
    ) -> None:
        self.config = config
        self._speak = speak
        self._open_page = open_page
        self._refresh = refresh
        self._play_greeting = play_greeting
        self._stop_audio = stop_audio
        self._generate_greeting = generate_greeting
        self._add_reminder_audio = add_reminder_audio
        self._volume = max(0, min(100, int(volume)))
        self._media_process = None
        self._media_path: Path | None = None

    def _persist(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            raise ToolError(f"تعذّر حفظ الإعدادات: {exc}") from exc

    def set_volume(self, volume: int) -> None:
        self._volume = max(0, min(100, int(volume)))

    def set_config(self, config: Config) -> None:
        """يحدّث مرجع الإعدادات بعد استعادة النسخة الاحتياطية أو التصفير."""
        self.config = config
        self.set_volume(config.volume)

    # ------------------------------------------------------------------
    def execute(self, name: str, arguments: dict | None) -> ToolResult:
        if name not in TOOL_NAMES:
            return ToolResult(False, f"أداة غير معروفة: {name}")
        args = arguments if isinstance(arguments, dict) else {}
        try:
            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                return ToolResult(False, f"الأداة غير مفعّلة: {name}")
            return handler(**args)
        except ToolError as exc:
            return ToolResult(False, str(exc))
        except TypeError as exc:
            return ToolResult(False, f"وسائط الأداة غير صحيحة: {exc}")
        except Exception as exc:  # noqa: BLE001
            return ToolResult(False, f"فشل تنفيذ الأداة: {exc}")

    # ------------------------------------------------------------------
    # أدوات الملفات والوسائط
    # ------------------------------------------------------------------
    def _tool_open_path(self, path: str) -> ToolResult:
        target = resolve_path(path)
        if not target.exists():
            raise ToolError(f"المسار غير موجود: {target}")
        if target.is_file():
            suffix = target.suffix.lower()
            if suffix in BLOCKED_OPEN_SUFFIXES:
                raise ToolError(
                    "لأسباب أمنية لا أفتح الملفات التنفيذية أو سكربتات التشغيل مباشرة."
                )
            if os.access(target, os.X_OK):
                raise ToolError(
                    "الملف قابل للتنفيذ؛ لن أفتحه مباشرة لأسباب أمنية. افتح مجلده أو استخدم مدير الملفات."
                )
        _launch(["xdg-open", str(target)], "فتح المسار")
        kind = "المجلد" if target.is_dir() else "الملف"
        return ToolResult(True, f"فُتح {kind}: {target.name or target}", {"path": str(target)})

    def _tool_read_text(self, path: str, max_chars: int = MAX_READ_CHARS) -> ToolResult:
        target = _check_readable(resolve_path(path))
        limit = max(500, min(MAX_READ_CHARS_LIMIT, int(max_chars or MAX_READ_CHARS)))
        size = target.stat().st_size
        try:
            with target.open("rb") as handle:
                data = handle.read(MAX_READ_BYTES)
        except OSError as exc:
            raise ToolError(f"تعذّرت قراءة الملف: {exc}") from exc
        if _is_binary(data):
            raise ToolError("يبدو أن الملف غير نصي (صور أو وسائط أو ملف مضغوط).")
        text = _decode(data)
        truncated = False
        if len(text) > limit:
            text = text[:limit]
            truncated = True
        if size > MAX_READ_BYTES:
            truncated = True
        note = " (مقتطف)" if truncated else ""
        return ToolResult(
            True,
            f"قرأت {target.name}{note} — {len(text)} حرفاً من {_human_size(size)}.",
            {
                "path": str(target),
                "text": text,
                "chars": len(text),
                "size": size,
                "truncated": truncated,
            },
        )

    def _tool_list_directory(self, path: str) -> ToolResult:
        target = resolve_path(path)
        if not target.exists():
            raise ToolError(f"المسار غير موجود: {target}")
        if not target.is_dir():
            raise ToolError(f"ليس مجلداً: {target}")
        if not os.access(target, os.R_OK | os.X_OK):
            raise ToolError(f"لا توجد صلاحية لعرض: {target}")
        entries = []
        try:
            children = sorted(
                target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())
            )
        except OSError as exc:
            raise ToolError(f"تعذّر عرض المجلد: {exc}") from exc
        for child in children[:MAX_LIST_ENTRIES]:
            try:
                if child.is_dir():
                    entries.append({"name": child.name, "type": "مجلد", "size": 0})
                else:
                    entries.append(
                        {"name": child.name, "type": "ملف", "size": child.stat().st_size}
                    )
            except OSError:
                entries.append({"name": child.name, "type": "غير معروف", "size": 0})
        more = max(0, len(children) - len(entries))
        return ToolResult(
            True,
            f"المجلد {target} يحتوي {len(children)} عنصراً" + (f" (عرضت {len(entries)})" if more else "") + ".",
            {
                "path": str(target),
                "entries": entries,
                "total": len(children),
                "shown": len(entries),
                "more": more,
            },
        )

    def _tool_search_files(self, query: str, root: str = "") -> ToolResult:
        needle = str(query or "").strip().lower()
        if len(needle) < 2:
            raise ToolError("اكتب حرفين على الأقل للبحث.")
        base = resolve_path(root or "~")
        if not base.exists() or not base.is_dir():
            raise ToolError(f"مجلد البحث غير صالح: {base}")
        results: list[str] = []
        visited = 0
        base_depth = len(base.parts)
        for current, dirs, files in os.walk(base, followlinks=False):
            depth = len(Path(current).parts) - base_depth
            if depth >= MAX_SEARCH_DEPTH:
                dirs[:] = []
            dirs[:] = [
                name for name in dirs
                if not name.startswith(".") and name not in SEARCH_SKIP_DIRS
            ]
            visited += 1
            if visited > MAX_SEARCH_DIRS:
                break
            for name in files + dirs:
                if needle in name.lower():
                    results.append(str(Path(current) / name))
                    if len(results) >= MAX_SEARCH_RESULTS:
                        break
            if len(results) >= MAX_SEARCH_RESULTS:
                break
        if not results:
            return ToolResult(True, f"لم أجد نتائج لـ«{query}» داخل {base}.", {"results": []})
        return ToolResult(
            True,
            f"وجدت {len(results)} نتيجة لـ«{query}».",
            {"results": results, "truncated": len(results) >= MAX_SEARCH_RESULTS},
        )

    def _tool_play_media(self, path: str, volume: int | None = None) -> ToolResult:
        target = _check_readable(resolve_path(path))
        level = self._volume if volume is None else _as_int(volume, 0, 100)
        suffix = target.suffix.lower()
        if suffix in VIDEO_SUFFIXES:
            _launch(["xdg-open", str(target)], "تشغيل الفيديو")
            return ToolResult(True, f"بدأ تشغيل الفيديو في مشغّل النظام: {target.name}",
                              {"path": str(target), "player": "system"})

        mime, _encoding = mimetypes.guess_type(target.name)
        if suffix not in AUDIO_SUFFIXES and not (mime or "").startswith("audio/"):
            raise ToolError("الملف ليس صوتاً أو فيديو معروفاً.")
        if suffix in (".mp3", ".m4a", ".aac", ".opus", ".wma"):
            _launch(["xdg-open", str(target)], "تشغيل الصوت")
            return ToolResult(True, f"بدأ تشغيل الصوت في مشغّل النظام: {target.name}",
                              {"path": str(target), "player": "system"})

        self.stop_media()
        try:
            self._media_process = audio.play_file(target, level)
        except audio.AudioError:
            _launch(["xdg-open", str(target)], "تشغيل الصوت")
            return ToolResult(True, f"بدأ تشغيل الصوت في مشغّل النظام: {target.name}",
                              {"path": str(target), "player": "system"})
        self._media_path = target
        return ToolResult(
            True,
            f"بدأ تشغيل {target.name} بمستوى صوت {level}%.",
            {"path": str(target), "player": "kai", "volume": level},
        )

    def stop_media(self) -> None:
        audio.stop_process(self._media_process)
        self._media_process = None
        self._media_path = None

    def _tool_stop_playback(self) -> ToolResult:
        self.stop_media()
        if self._stop_audio is not None:
            self._stop_audio()
        return ToolResult(True, "أوقفت التشغيل الحالي.")

    def _tool_open_url(self, url: str) -> ToolResult:
        text = str(url or "").strip()
        if not text.startswith(("http://", "https://")):
            raise ToolError("أقبل روابط http أو https فقط.")
        from urllib.parse import urlparse

        parsed = urlparse(text)
        if not parsed.netloc:
            raise ToolError("الرابط غير صالح.")
        _launch(["xdg-open", text], "فتح الرابط")
        return ToolResult(True, f"فتحت الرابط: {parsed.netloc}", {"url": text})

    # ------------------------------------------------------------------
    # أدوات التطبيق
    # ------------------------------------------------------------------
    def _tool_app_status(self) -> ToolResult:
        cfg = self.config
        voice_status = voicepack.status()
        active = voicepack.pick_voice(
            cfg.text, cfg.language, cfg.open_voice_ar, cfg.open_voice_en
        )
        data = {
            "user_name": cfg.user_name,
            "language": cfg.language,
            "dialect": cfg.dialect,
            "style": cfg.style,
            "speed": cfg.speed,
            "pitch": cfg.pitch,
            "volume": cfg.volume,
            "theme": cfg.theme,
            "autostart": cfg.autostart,
            "quiet_mode": cfg.quiet_mode,
            "quiet_start": cfg.quiet_start,
            "quiet_end": cfg.quiet_end,
            "greeting_text": cfg.text,
            "greeting_ready": cfg.greeting_is_current(),
            "active_voice": active or "استنساخ صوت المستخدم",
            "open_voice_ar": cfg.open_voice_ar,
            "open_voice_en": cfg.open_voice_en,
            "visual_source": cfg.visual_source,
            "visual_shape": cfg.visual_shape,
            "visual_sensitivity": cfg.visual_sensitivity,
            "engine_ready": paths.engine_ready(),
            "has_reference": cfg.has_voice(),
            "voices": [
                {
                    "id": voice["id"],
                    "name": voice["name"],
                    "lang": voice["lang"],
                    "downloaded": voice["downloaded"],
                    "license": voice["license"],
                }
                for voice in voice_status["voices"]
            ],
            "reminders": [
                {"title": item.get("title", ""), "time": item.get("time", "")}
                for item in cfg.reminders[:20]
            ],
            "pages": PAGE_IDS,
        }
        ready = "جاهزة" if cfg.has_voice() and paths.engine_ready() else "تحتاج إعداداً"
        summary = (
            f"اللغة {cfg.language} · الصوت {active or 'المستنسخ'} · "
            f"السرعة {cfg.speed} · الحالة {ready}."
        )
        return ToolResult(True, summary, data)

    def _tool_app_speak(self, text: str) -> ToolResult:
        content = str(text or "").strip()
        if not content:
            raise ToolError("النص فارغ.")
        if len(content) > MAX_SPEAK_CHARS:
            content = content[:MAX_SPEAK_CHARS]
        if self._speak is None:
            raise ToolError("النطق غير متاح في هذه الواجهة.")
        self._speak(content)
        return ToolResult(True, "بدأ توليد الكلام بصوت المستخدم.", {"chars": len(content)})

    def _tool_app_play_greeting(self) -> ToolResult:
        if self._play_greeting is None:
            raise ToolError("تشغيل التحية غير متاح في هذه الواجهة.")
        if not self.config.greeting_is_current():
            raise ToolError("التحية المحفوظة قديمة أو غير مولّدة. أعد توليدها أولاً.")
        self._play_greeting()
        return ToolResult(True, "بدأ تشغيل تحية الدخول.")

    def _tool_app_open_page(self, page: str) -> ToolResult:
        page_id = str(page or "").strip()
        if page_id not in PAGE_IDS:
            raise ToolError("صفحة غير معروفة. المتاح: " + ", ".join(sorted(PAGE_IDS)))
        if self._open_page is None:
            raise ToolError("التنقل بين الصفحات غير متاح هنا.")
        self._open_page(page_id)
        return ToolResult(True, f"انتقلت إلى صفحة «{PAGE_IDS[page_id]}».", {"page": page_id})

    def _tool_app_set(self, key: str, value) -> ToolResult:
        name = str(key or "").strip()
        cfg = self.config
        changes: dict = {}

        def choice(attr: str, codes: list[str]) -> None:
            raw = str(value).strip()
            if raw not in codes:
                raise ToolError("قيمة غير صالحة. المتاح: " + ", ".join(codes))
            setattr(cfg, attr, raw)
            changes[attr] = raw

        if name == "language":
            choice("language", ALL_LANGUAGE_CODES)
        elif name == "dialect":
            choice("dialect", DIALECT_CODES)
        elif name == "style":
            choice("style", STYLE_CODES)
        elif name == "theme":
            choice("theme", THEME_CODES)
        elif name == "speed":
            cfg.speed = _as_float(value, 0.6, 1.5)
            changes["speed"] = cfg.speed
        elif name == "pitch":
            cfg.pitch = _as_float(value, -6.0, 6.0)
            changes["pitch"] = cfg.pitch
        elif name == "volume":
            cfg.volume = _as_int(value, 0, 100)
            self._volume = cfg.volume
            changes["volume"] = cfg.volume
        elif name == "visual_sensitivity":
            cfg.visual_sensitivity = _as_float(value, 0.5, 3.0)
            changes["visual_sensitivity"] = cfg.visual_sensitivity
        elif name == "greeting_text":
            text = str(value).strip()
            if len(text) < 2:
                raise ToolError("نص التحية قصير جداً.")
            cfg.text = text[: paths.MAX_TEXT_LENGTH]
            changes["greeting_text"] = "تم التحديث"
        elif name == "user_name":
            cfg.user_name = str(value).strip()[:80]
            changes["user_name"] = cfg.user_name
        elif name in ("quiet_mode", "autostart", "diacritize", "numbers_in_words"):
            setattr(cfg, name, _as_bool(value))
            changes[name] = getattr(cfg, name)
        elif name in ("quiet_start", "quiet_end"):
            text = _clock_text(value)
            setattr(cfg, name, text)
            changes[name] = text
        elif name == "visual_source":
            choice("visual_source", ["output", "input"])
        elif name == "visual_shape":
            choice("visual_shape", ["core", "crystal", "sphere", "ring"])
        elif name == "summary_city":
            cfg.summary_city = str(value).strip()[:100]
            changes["summary_city"] = cfg.summary_city
        elif name == "summary_weather":
            cfg.summary_weather = _as_bool(value)
            changes["summary_weather"] = cfg.summary_weather
        else:
            raise ToolError(
                "إعداد غير مدعوم. جرّب: language، speed، volume، theme، "
                "greeting_text، visual_shape، quiet_mode."
            )

        if not changes:
            return ToolResult(True, "لم يتغيّر شيء.")
        self._persist()
        if self._refresh is not None:
            self._refresh()
        desc = "، ".join(
            f"{SETTING_LABELS.get(item, item)}={_display_value(val)}"
            for item, val in changes.items()
        )
        return ToolResult(True, f"حُدّث الإعداد: {desc}.", {"changes": changes})

    def _tool_app_select_voice(self, language: str, voice_id: str) -> ToolResult:
        lang = str(language or "").strip().lower()
        if lang not in ("ar", "en"):
            raise ToolError("اللغة يجب أن تكون ar أو en.")
        voice = str(voice_id or "").strip()
        if voice:
            info = voicepack.get_voice(voice)
            if info is None:
                raise ToolError("معرّف الصوت غير معروف. اعرض المتاح بـ app_status.")
            if info["lang"] != lang:
                raise ToolError(f"الصوت {voice} ليس لغة {lang}.")
            if not voicepack.is_downloaded(voice):
                raise ToolError("الصوت غير منزّل. نزّله من صفحة الأصوات أولاً.")
        if lang == "ar":
            self.config.open_voice_ar = voice
        else:
            self.config.open_voice_en = voice
        self._persist()
        if self._refresh is not None:
            self._refresh()
        if not voice:
            return ToolResult(True, "عُطّل الصوت البديل.")
        return ToolResult(True, f"اختير الصوت {voice} للغة {lang}.", {"voice": voice})

    def _tool_app_add_reminder(
        self,
        text: str,
        time: str,
        title: str = "",
        days: list | None = None,
    ) -> ToolResult:
        content = str(text or "").strip()
        if not content:
            raise ToolError("نص التذكير فارغ.")
        when = _clock_text(time)
        normalized_days: list[int] = []
        if isinstance(days, list):
            for item in days:
                try:
                    day = int(item)
                except (TypeError, ValueError):
                    continue
                if 0 <= day <= 6 and day not in normalized_days:
                    normalized_days.append(day)
        payload = {
            "id": f"rem-{int(datetime.now().timestamp() * 1000)}",
            "title": (str(title or "").strip() or content[:40])[:80],
            "text": content[:500],
            "time": when,
            "kind": "reminder",
            "days": normalized_days,
            "enabled": True,
        }
        self.config.reminders.append(payload)
        self._persist()
        if self._refresh is not None:
            self._refresh()
        if self._add_reminder_audio is not None:
            self._add_reminder_audio(payload)
        return ToolResult(
            True,
            f"أُضيف التذكير «{payload['text'][:50]}» الساعة {when}.",
            {"reminder": payload},
        )

    def _tool_app_generate_greeting(self) -> ToolResult:
        if self._generate_greeting is None:
            raise ToolError("توليد التحية غير متاح هنا.")
        if not self.config.has_voice():
            raise ToolError("سجّل صوتك أولاً لتوليد التحية.")
        if not paths.engine_ready():
            raise ToolError("محرك الصوت غير مثبّت بعد.")
        self._generate_greeting()
        return ToolResult(True, "بدأ توليد تحية الدخول بصوت المستخدم.")


# ======================================================================
# واجهة مبسطة للاختبار
# ======================================================================
def execute(name: str, arguments: dict, config: Config) -> ToolResult:
    return Executor(config).execute(name, arguments)
