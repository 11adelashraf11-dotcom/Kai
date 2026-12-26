"""إدارة إعدادات Kai المحفوظة في ~/.config/kai/config.json."""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, time as dt_time
from pathlib import Path

import paths
import scenes
import security
import voicepack

DEFAULT_TEXT = "أهلاً بعودتك يا {name}! أتمنى لك يوماً جميلاً مليئاً بالنجاح."

# اللغات المدعومة في XTTS v2 (الرمز، الاسم بالعربية)
LANGUAGES: list[tuple[str, str]] = [
    ("ar", "العربية"),
    ("en", "الإنجليزية"),
    ("fr", "الفرنسية"),
    ("de", "الألمانية"),
    ("es", "الإسبانية"),
    ("it", "الإيطالية"),
    ("pt", "البرتغالية"),
    ("ru", "الروسية"),
    ("tr", "التركية"),
    ("nl", "الهولندية"),
    ("pl", "البولندية"),
    ("cs", "التشيكية"),
    ("hu", "الهنغارية"),
    ("ko", "الكورية"),
    ("ja", "اليابانية"),
    ("zh-cn", "الصينية"),
    ("hi", "الهندية"),
]
LANGUAGE_CODES = [code for code, _name in LANGUAGES]
LANGUAGE_NAMES = [name for _code, name in LANGUAGES]

ALL_LANGUAGES: list[tuple[str, str]] = [("auto", "اكتشاف تلقائي")] + LANGUAGES
ALL_LANGUAGE_CODES = [code for code, _name in ALL_LANGUAGES]
ALL_LANGUAGE_NAMES = [name for _code, name in ALL_LANGUAGES]

DIALECTS: list[tuple[str, str]] = [
    ("msa", "الفصحى"),
    ("eg", "المصرية"),
    ("gulf", "الخليجية"),
    ("levant", "الشامية"),
    ("maghreb", "المغاربية"),
]
DIALECT_CODES = [code for code, _name in DIALECTS]
DIALECT_NAMES = [name for _code, name in DIALECTS]

STYLES: list[tuple[str, str]] = [
    ("neutral", "طبيعي"),
    ("calm", "هادئ"),
    ("warm", "دافئ"),
    ("formal", "رسمي"),
    ("enthusiastic", "حماسي"),
]
STYLE_CODES = [code for code, _name in STYLES]
STYLE_NAMES = [name for _code, name in STYLES]

THEMES: list[tuple[str, str]] = [
    ("system", "حسب النظام"),
    ("auto", "تلقائي حسب الوقت"),
    ("light", "فاتح"),
    ("dark", "داكن"),
]
THEME_CODES = [code for code, _name in THEMES]
THEME_NAMES = [name for _code, name in THEMES]

DEFAULT_VARIANTS: dict[str, str] = {
    "morning": "صباح الخير يا {name}! أتمنى لك يوماً جميلاً ومليئاً بالنجاح.",
    "afternoon": "مساء الخير يا {name}! أتمنى أن يكون يومك يسير على ما يرام.",
    "evening": "مساء الخير يا {name}! حان وقت الاسترخاء والراحة.",
    "night": "تصبح على خير يا {name}. أحلاماً سعيدة.",
    "resume": "أهلاً بعودتك يا {name}. أتمنى أن تكون بخير.",
    "reminder": "مرحباً يا {name}، اشتقت إليك. أتمنى أن تكون بخير وأن تعتني بنفسك.",
    "task_done": "أحسنت يا {name}! تم إنجاز المهمة بنجاح.",
    "occasion_ramadan": "رمضان كريم يا {name}! أتمنى لك شهراً مليئاً بالخير والبركة.",
    "occasion_eid_fitr": "عيد فطر مبارك يا {name}! كل عام وأنت بخير.",
    "occasion_eid_adha": "عيد أضحى مبارك يا {name}! كل عام وأنت بخير.",
    "occasion_new_year": "سنة جديدة سعيدة يا {name}! أتمنى لك عاماً مليئاً بالنجاح.",
}

DEFAULT_OCCASIONS: list[dict] = [
    {"id": "ramadan", "name": "رمضان", "kind": "hijri", "month": 9, "day": 1, "days": 30,
     "variant": "occasion_ramadan", "enabled": True},
    {"id": "eid_fitr", "name": "عيد الفطر", "kind": "hijri", "month": 10, "day": 1, "days": 1,
     "variant": "occasion_eid_fitr", "enabled": True},
    {"id": "eid_adha", "name": "عيد الأضحى", "kind": "hijri", "month": 12, "day": 10, "days": 4,
     "variant": "occasion_eid_adha", "enabled": True},
    {"id": "new_year", "name": "رأس السنة", "kind": "gregorian", "month": 1, "day": 1, "days": 1,
     "variant": "occasion_new_year", "enabled": True},
]

DEFAULT_REMINDER = "حان وقت شرب الماء يا {name}، لا تنسَ العناية بنفسك."
DEFAULT_ALARM = "صباح الخير يا {name}! حان وقت الاستيقاظ."
DEFAULT_AWAY = "مرحباً يا {name}، مضى وقت طويل. أتمنى أن تكون بخير."


def current_voice_stamp() -> str:
    return paths.stamp(paths.REFERENCE_WAV)


def _bool(value, default: bool) -> bool:
    return bool(value) if isinstance(value, bool) else default


def _int(value, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def _float(value, default: float, low: float, high: float) -> float:
    try:
        return max(low, min(high, float(value)))
    except (TypeError, ValueError):
        return default


def _text(value, default: str, max_len: int = 2000) -> str:
    return value[:max_len] if isinstance(value, str) else default


def _url(value, default: str) -> str:
    if not isinstance(value, str):
        return default
    text = value.strip().rstrip("/")
    if not text or len(text) > 500:
        return default
    if not text.startswith(("http://", "https://")):
        return default
    return text


def _slug(value, default: str, max_len: int = 80) -> str:
    if not isinstance(value, str):
        return default
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("._-")
    return text[:max_len] or default


def _string_list(value, *, max_items: int = 200, max_len: int = 300) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or len(text) > max_len:
            continue
        if text not in result:
            result.append(text)
        if len(result) >= max_items:
            break
    return result


def _time_text(value, default: str) -> str:
    if not isinstance(value, str):
        return default
    try:
        datetime.strptime(value, "%H:%M")
        return value
    except ValueError:
        return default


def parse_time(value: str) -> dt_time:
    try:
        hour, minute = value.split(":", 1)
        return dt_time(int(hour) % 24, int(minute) % 60)
    except (ValueError, AttributeError):
        return dt_time(0, 0)


class Config:
    """إعدادات التطبيق مع كتابة ذرّية آمنة وتوافق مع الإصدار الأول."""

    def __init__(self) -> None:
        self.text: str = DEFAULT_TEXT
        self.language: str = "auto"
        self.autostart: bool = True
        self.delay_seconds: int = 4
        self.volume: int = 80
        self.voice_ref: str = "voices/reference.wav"
        self.user_name: str = ""
        self.text_rendered: str = ""
        self.language_rendered: str = ""
        self.voice_stamp: str = ""
        self.greeting_updated: str = ""

        # الصوت والنطق
        self.dialect: str = "msa"
        self.style: str = "neutral"
        self.speed: float = 1.0
        self.pitch: float = 0.0
        self.diacritize: bool = False
        self.numbers_in_words: bool = True
        # الأصوات البديلة المفتوحة ("" = استخدام استنساخ صوت المستخدم)
        self.open_voice_ar: str = ""
        self.open_voice_en: str = ""
        self.open_voice_rendered: str = ""
        self.quiet_mode: bool = False
        self.quiet_start: str = "22:00"
        self.quiet_end: str = "07:00"
        self.pronunciation: list[dict] = []

        # المظهر
        self.theme: str = "system"
        self.logo_path: str = ""

        # المجسم الصوتي
        self.visual_source: str = "output"
        self.visual_shape: str = "core"
        self.visual_sensitivity: float = 1.0
        self.visual_quality: str = "balanced"
        self.visual_speed: float = 1.0

        # وكيل Kai الدائم (كلمة التنبيه والأوامر الصوتية)
        self.wake_enabled: bool = True
        self.wake_word: str = "كاي"
        self.wake_stop_word: str = "توقف"
        self.wake_timeout: int = 25
        self.wake_ai: bool = True
        self.wake_speak: bool = True
        self.wake_chime: bool = True
        self.wake_autostart: bool = True
        self.wake_source: str = "input"

        # الواجهة
        self.ui_sidebar_visible: bool = True
        self.ui_compact_hud: bool = False
        self.onboarding_done: bool = False
        self.onboarding_version: int = 1

        # المساعد المحلي (LM Studio أو Hermes Proxy)
        self.llm_provider: str = "lmstudio"  # lmstudio | hermes
        self.llm_base_url: str = "http://127.0.0.1:1234/v1"
        self.llm_model: str = ""
        self.llm_confirm: bool = True
        self.llm_speak: bool = False
        self.llm_voice: bool = False

        # مركز التواصل والتكاملات (Kai Hub)
        self.hub_enabled: bool = True
        self.hub_allowlist: list[str] = []
        self.hub_rate_limit: int = 12  # رسالة/دقيقة
        self.hub_webhook_enabled: bool = False
        self.hub_webhook_port: int = 8765
        self.hub_webhook_public_url: str = ""
        self.hub_webhook_token: str = ""
        self.hub_mastodon_visibility: str = "unlisted"
        self.hub_inbox_limit: int = 200

        # Hermes Agent / Proxy
        self.hermes_enabled: bool = True
        self.hermes_bin: str = ""
        self.hermes_proxy_port: int = 8645
        self.hermes_proxy_autostart: bool = False

        # Evolution API (WhatsApp)
        self.evolution_enabled: bool = False
        self.evolution_base_url: str = "http://127.0.0.1:8080"
        self.evolution_api_key: str = ""
        self.evolution_instance: str = "kai"

        # Telegram Bot API
        self.telegram_enabled: bool = False
        self.telegram_token: str = ""

        # Mastodon
        self.mastodon_enabled: bool = False
        self.mastodon_base_url: str = ""
        self.mastodon_token: str = ""

        # التحيات المتغيرة
        self.use_time_variants: bool = True
        self.variants: dict[str, str] = dict(DEFAULT_VARIANTS)
        self.occasions: list[dict] = [dict(item) for item in DEFAULT_OCCASIONS]
        self.custom_occasions: list[dict] = []
        self.unlock_greeting: bool = True
        self.resume_greeting: bool = True
        self.reminder_if_away: bool = False
        self.away_days: int = 3

        # التذكيرات والأحداث
        self.reminders: list[dict] = []
        self.rules: list[dict] = []
        self.event_task_done: bool = True

        # الملخص والمساعد
        self.summary_weather: bool = False
        self.summary_city: str = ""
        self.summary_latitude: float = 0.0
        self.summary_longitude: float = 0.0
        self.summary_calendar_command: str = ""
        self.summary_unread_command: str = ""
        self.learn_preferences: bool = True
        self.usage: dict = {"hours": {}, "styles": {}, "plays": 0}

        # الخصوصية
        self.encrypt_data: bool = False

    # ------------------------------------------------------------------
    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        try:
            raw = json.loads(paths.CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cfg
        if not isinstance(raw, dict):
            return cfg

        cfg.text = _text(raw.get("text"), cfg.text, paths.MAX_TEXT_LENGTH)

        language = raw.get("language")
        if isinstance(language, str) and language in ALL_LANGUAGE_CODES:
            cfg.language = language

        cfg.autostart = _bool(raw.get("autostart"), cfg.autostart)
        cfg.delay_seconds = _int(raw.get("delay_seconds"), cfg.delay_seconds, 0, 300)
        cfg.volume = _int(raw.get("volume"), cfg.volume, 0, 100)

        voice_ref = raw.get("voice_ref")
        if isinstance(voice_ref, str) and voice_ref.strip():
            cfg.voice_ref = voice_ref

        cfg.user_name = _text(raw.get("user_name"), cfg.user_name, 80)

        for attr in ("text_rendered", "language_rendered", "voice_stamp", "greeting_updated"):
            value = raw.get(attr)
            if isinstance(value, str):
                setattr(cfg, attr, value)

        dialect = raw.get("dialect")
        if dialect in DIALECT_CODES:
            cfg.dialect = dialect
        style = raw.get("style")
        if style in STYLE_CODES:
            cfg.style = style
        theme = raw.get("theme")
        if theme in THEME_CODES:
            cfg.theme = theme

        cfg.speed = _float(raw.get("speed"), cfg.speed, 0.6, 1.5)
        cfg.pitch = _float(raw.get("pitch"), cfg.pitch, -6.0, 6.0)
        cfg.diacritize = _bool(raw.get("diacritize"), cfg.diacritize)
        cfg.numbers_in_words = _bool(raw.get("numbers_in_words"), cfg.numbers_in_words)
        cfg.quiet_mode = _bool(raw.get("quiet_mode"), cfg.quiet_mode)
        cfg.quiet_start = _time_text(raw.get("quiet_start"), cfg.quiet_start)
        cfg.quiet_end = _time_text(raw.get("quiet_end"), cfg.quiet_end)
        cfg.logo_path = _text(raw.get("logo_path"), cfg.logo_path, 500)

        for key in ("open_voice_ar", "open_voice_en"):
            value = raw.get(key)
            if isinstance(value, str) and (not value or voicepack.get_voice(value)):
                setattr(cfg, key, value)
        rendered = raw.get("open_voice_rendered")
        if isinstance(rendered, str):
            cfg.open_voice_rendered = rendered

        if raw.get("visual_source") in ("output", "input"):
            cfg.visual_source = raw["visual_source"]
        cfg.visual_shape = scenes.normalize_scene(raw.get("visual_shape")) if raw.get("visual_shape") else cfg.visual_shape
        cfg.visual_sensitivity = _float(raw.get("visual_sensitivity"), cfg.visual_sensitivity, 0.5, 3.0)
        if raw.get("visual_quality") in ("high", "balanced", "low"):
            cfg.visual_quality = raw["visual_quality"]
        cfg.visual_speed = _float(raw.get("visual_speed"), cfg.visual_speed, 0.4, 2.5)

        cfg.wake_enabled = _bool(raw.get("wake_enabled"), cfg.wake_enabled)
        cfg.wake_word = _text(raw.get("wake_word"), cfg.wake_word, 60).strip() or "كاي"
        cfg.wake_stop_word = _text(raw.get("wake_stop_word"), cfg.wake_stop_word, 60).strip() or "توقف"
        cfg.wake_timeout = _int(raw.get("wake_timeout"), cfg.wake_timeout, 5, 120)
        cfg.wake_ai = _bool(raw.get("wake_ai"), cfg.wake_ai)
        cfg.wake_speak = _bool(raw.get("wake_speak"), cfg.wake_speak)
        cfg.wake_chime = _bool(raw.get("wake_chime"), cfg.wake_chime)
        cfg.wake_autostart = _bool(raw.get("wake_autostart"), cfg.wake_autostart)
        if raw.get("wake_source") in ("input", "output"):
            cfg.wake_source = raw["wake_source"]
        cfg.ui_sidebar_visible = _bool(raw.get("ui_sidebar_visible"), cfg.ui_sidebar_visible)
        cfg.ui_compact_hud = _bool(raw.get("ui_compact_hud"), cfg.ui_compact_hud)
        cfg.onboarding_done = _bool(raw.get("onboarding_done"), cfg.onboarding_done)
        cfg.onboarding_version = _int(
            raw.get("onboarding_version"), cfg.onboarding_version, 0, 99
        )

        base_url = raw.get("llm_base_url")
        if isinstance(base_url, str):
            text = base_url.strip().rstrip("/")
            if text.startswith(("http://", "https://")) and len(text) <= 300:
                cfg.llm_base_url = text
        cfg.llm_model = _text(raw.get("llm_model"), cfg.llm_model, 200).strip()
        if raw.get("llm_provider") in ("lmstudio", "hermes"):
            cfg.llm_provider = raw["llm_provider"]
        cfg.llm_confirm = _bool(raw.get("llm_confirm"), cfg.llm_confirm)
        cfg.llm_speak = _bool(raw.get("llm_speak"), cfg.llm_speak)
        cfg.llm_voice = _bool(raw.get("llm_voice"), cfg.llm_voice)

        # Kai Hub
        cfg.hub_enabled = _bool(raw.get("hub_enabled"), cfg.hub_enabled)
        cfg.hub_allowlist = _string_list(raw.get("hub_allowlist"))
        cfg.hub_rate_limit = _int(raw.get("hub_rate_limit"), cfg.hub_rate_limit, 1, 120)
        cfg.hub_webhook_enabled = _bool(
            raw.get("hub_webhook_enabled"), cfg.hub_webhook_enabled
        )
        cfg.hub_webhook_port = _int(
            raw.get("hub_webhook_port"), cfg.hub_webhook_port, 1024, 65535
        )
        cfg.hub_webhook_public_url = _url(
            raw.get("hub_webhook_public_url"), cfg.hub_webhook_public_url
        )
        cfg.hub_webhook_token = security.decrypt_text(raw.get("hub_webhook_token"))
        if raw.get("hub_mastodon_visibility") in ("public", "unlisted", "private", "direct"):
            cfg.hub_mastodon_visibility = raw["hub_mastodon_visibility"]
        cfg.hub_inbox_limit = _int(raw.get("hub_inbox_limit"), cfg.hub_inbox_limit, 20, 1000)

        cfg.hermes_enabled = _bool(raw.get("hermes_enabled"), cfg.hermes_enabled)
        cfg.hermes_bin = _text(raw.get("hermes_bin"), cfg.hermes_bin, 500).strip()
        cfg.hermes_proxy_port = _int(
            raw.get("hermes_proxy_port"), cfg.hermes_proxy_port, 1024, 65535
        )
        cfg.hermes_proxy_autostart = _bool(
            raw.get("hermes_proxy_autostart"), cfg.hermes_proxy_autostart
        )

        cfg.evolution_enabled = _bool(
            raw.get("evolution_enabled"), cfg.evolution_enabled
        )
        cfg.evolution_base_url = _url(
            raw.get("evolution_base_url"), cfg.evolution_base_url
        )
        cfg.evolution_api_key = security.decrypt_text(raw.get("evolution_api_key"))
        cfg.evolution_instance = _slug(
            raw.get("evolution_instance"), cfg.evolution_instance, 80
        )

        cfg.telegram_enabled = _bool(raw.get("telegram_enabled"), cfg.telegram_enabled)
        cfg.telegram_token = security.decrypt_text(raw.get("telegram_token"))

        cfg.mastodon_enabled = _bool(raw.get("mastodon_enabled"), cfg.mastodon_enabled)
        cfg.mastodon_base_url = _url(
            raw.get("mastodon_base_url"), cfg.mastodon_base_url
        )
        cfg.mastodon_token = security.decrypt_text(raw.get("mastodon_token"))

        pronunciation = raw.get("pronunciation")
        if isinstance(pronunciation, list):
            for item in pronunciation:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("from"), str)
                    and isinstance(item.get("to"), str)
                    and item["from"].strip()
                ):
                    cfg.pronunciation.append(
                        {"from": item["from"].strip()[:80], "to": item["to"].strip()[:120]}
                    )

        cfg.use_time_variants = _bool(raw.get("use_time_variants"), cfg.use_time_variants)
        variants = raw.get("variants")
        if isinstance(variants, dict):
            for key, value in variants.items():
                if isinstance(key, str) and isinstance(value, str):
                    cfg.variants[key[:60]] = value[:1500]

        occasions = raw.get("occasions")
        if isinstance(occasions, list) and occasions:
            loaded = []
            for item in occasions:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    loaded.append(item)
            if loaded:
                cfg.occasions = loaded
        custom = raw.get("custom_occasions")
        if isinstance(custom, list):
            for item in custom:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    cfg.custom_occasions.append(item)

        cfg.unlock_greeting = _bool(raw.get("unlock_greeting"), cfg.unlock_greeting)
        cfg.resume_greeting = _bool(raw.get("resume_greeting"), cfg.resume_greeting)
        cfg.reminder_if_away = _bool(raw.get("reminder_if_away"), cfg.reminder_if_away)
        cfg.away_days = _int(raw.get("away_days"), cfg.away_days, 1, 365)
        cfg.event_task_done = _bool(raw.get("event_task_done"), cfg.event_task_done)

        reminders = raw.get("reminders")
        if isinstance(reminders, list):
            for item in reminders:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    cfg.reminders.append(item)
        rules = raw.get("rules")
        if isinstance(rules, list):
            for item in rules:
                if isinstance(item, dict):
                    cfg.rules.append(item)

        cfg.summary_weather = _bool(raw.get("summary_weather"), cfg.summary_weather)
        cfg.summary_city = _text(raw.get("summary_city"), cfg.summary_city, 100)
        cfg.summary_latitude = _float(raw.get("summary_latitude"), cfg.summary_latitude, -90, 90)
        cfg.summary_longitude = _float(raw.get("summary_longitude"), cfg.summary_longitude, -180, 180)
        cfg.summary_calendar_command = _text(
            raw.get("summary_calendar_command"), cfg.summary_calendar_command, 300
        )
        cfg.summary_unread_command = _text(
            raw.get("summary_unread_command"), cfg.summary_unread_command, 300
        )
        cfg.learn_preferences = _bool(raw.get("learn_preferences"), cfg.learn_preferences)
        usage = raw.get("usage")
        if isinstance(usage, dict):
            cfg.usage = usage

        cfg.encrypt_data = _bool(raw.get("encrypt_data"), cfg.encrypt_data)

        return cfg

    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": 2,
            "text": self.text,
            "language": self.language,
            "autostart": self.autostart,
            "delay_seconds": self.delay_seconds,
            "volume": self.volume,
            "voice_ref": self.voice_ref,
            "user_name": self.user_name,
            "text_rendered": self.text_rendered,
            "language_rendered": self.language_rendered,
            "voice_stamp": self.voice_stamp,
            "greeting_updated": self.greeting_updated,
            "dialect": self.dialect,
            "style": self.style,
            "speed": self.speed,
            "pitch": self.pitch,
            "diacritize": self.diacritize,
            "numbers_in_words": self.numbers_in_words,
            "quiet_mode": self.quiet_mode,
            "quiet_start": self.quiet_start,
            "quiet_end": self.quiet_end,
            "open_voice_ar": self.open_voice_ar,
            "open_voice_en": self.open_voice_en,
            "open_voice_rendered": self.open_voice_rendered,
            "visual_source": self.visual_source,
            "visual_shape": self.visual_shape,
            "visual_sensitivity": self.visual_sensitivity,
            "visual_quality": self.visual_quality,
            "visual_speed": self.visual_speed,
            "wake_enabled": self.wake_enabled,
            "wake_word": self.wake_word,
            "wake_stop_word": self.wake_stop_word,
            "wake_timeout": self.wake_timeout,
            "wake_ai": self.wake_ai,
            "wake_speak": self.wake_speak,
            "wake_chime": self.wake_chime,
            "wake_autostart": self.wake_autostart,
            "wake_source": self.wake_source,
            "ui_sidebar_visible": self.ui_sidebar_visible,
            "ui_compact_hud": self.ui_compact_hud,
            "onboarding_done": self.onboarding_done,
            "onboarding_version": self.onboarding_version,
            "llm_provider": self.llm_provider,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "llm_confirm": self.llm_confirm,
            "llm_speak": self.llm_speak,
            "llm_voice": self.llm_voice,
            "hub_enabled": self.hub_enabled,
            "hub_allowlist": self.hub_allowlist,
            "hub_rate_limit": self.hub_rate_limit,
            "hub_webhook_enabled": self.hub_webhook_enabled,
            "hub_webhook_port": self.hub_webhook_port,
            "hub_webhook_public_url": self.hub_webhook_public_url,
            "hub_webhook_token": security.encrypt_text(self.hub_webhook_token),
            "hub_mastodon_visibility": self.hub_mastodon_visibility,
            "hub_inbox_limit": self.hub_inbox_limit,
            "hermes_enabled": self.hermes_enabled,
            "hermes_bin": self.hermes_bin,
            "hermes_proxy_port": self.hermes_proxy_port,
            "hermes_proxy_autostart": self.hermes_proxy_autostart,
            "evolution_enabled": self.evolution_enabled,
            "evolution_base_url": self.evolution_base_url,
            "evolution_api_key": security.encrypt_text(self.evolution_api_key),
            "evolution_instance": self.evolution_instance,
            "telegram_enabled": self.telegram_enabled,
            "telegram_token": security.encrypt_text(self.telegram_token),
            "mastodon_enabled": self.mastodon_enabled,
            "mastodon_base_url": self.mastodon_base_url,
            "mastodon_token": security.encrypt_text(self.mastodon_token),
            "pronunciation": self.pronunciation,
            "theme": self.theme,
            "logo_path": self.logo_path,
            "use_time_variants": self.use_time_variants,
            "variants": self.variants,
            "occasions": self.occasions,
            "custom_occasions": self.custom_occasions,
            "unlock_greeting": self.unlock_greeting,
            "resume_greeting": self.resume_greeting,
            "reminder_if_away": self.reminder_if_away,
            "away_days": self.away_days,
            "reminders": self.reminders,
            "rules": self.rules,
            "event_task_done": self.event_task_done,
            "summary_weather": self.summary_weather,
            "summary_city": self.summary_city,
            "summary_latitude": self.summary_latitude,
            "summary_longitude": self.summary_longitude,
            "summary_calendar_command": self.summary_calendar_command,
            "summary_unread_command": self.summary_unread_command,
            "learn_preferences": self.learn_preferences,
            "usage": self.usage,
            "encrypt_data": self.encrypt_data,
        }

    def save(self) -> None:
        paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        target = paths.CONFIG_FILE
        tmp = target.with_name(target.name + ".tmp")
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        tmp.write_text(payload + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)

    # ------------------------------------------------------------------
    def reference_path(self) -> Path:
        return paths.data_path(self.voice_ref)

    def has_voice(self) -> bool:
        path = self.reference_path()
        return paths.exists(path) and (
            (path.stat().st_size if path.exists() else paths.encrypted_path(path).stat().st_size) > 44
        )

    def mark_rendered(
        self,
        text: str,
        language: str,
        *,
        voice_stamp: str | None = None,
        open_voice: str = "",
    ) -> None:
        self.text_rendered = text
        self.language_rendered = language
        self.voice_stamp = current_voice_stamp() if voice_stamp is None else voice_stamp
        self.open_voice_rendered = open_voice
        self.greeting_updated = datetime.now().isoformat(timespec="seconds")

    def greeting_is_current(self) -> bool:
        if not paths.exists(paths.GREETING_WAV):
            return False
        if (
            self.text.strip() != self.text_rendered.strip()
            or self.language != self.language_rendered
        ):
            return False
        active = voicepack.pick_voice(
            self.text_rendered, self.language, self.open_voice_ar, self.open_voice_en
        )
        if active != self.open_voice_rendered:
            return False
        if active:
            # التحية مولّدة بصوت بديل: لا أهمية لطابع تسجيل المستخدم.
            return True
        return self.voice_stamp == current_voice_stamp()

    # ------------------------------------------------------------------
    def variant_text(self, key: str) -> str:
        return self.variants.get(key, DEFAULT_VARIANTS.get(key, ""))

    def quiet_now(self, now: datetime | None = None) -> bool:
        if not self.quiet_mode:
            return False
        now = now or datetime.now()
        start = parse_time(self.quiet_start)
        end = parse_time(self.quiet_end)
        current = now.time()
        if start <= end:
            return start <= current < end
        return current >= start or current < end

    def effective_volume(self, now: datetime | None = None) -> int:
        if self.quiet_now(now):
            return max(0, min(self.volume, 35))
        return max(0, min(100, self.volume))

    def record_usage(self, style: str) -> None:
        if not self.learn_preferences:
            return
        hour = str(datetime.now().hour)
        hours = self.usage.setdefault("hours", {})
        hours[hour] = int(hours.get(hour, 0)) + 1
        styles = self.usage.setdefault("styles", {})
        styles[style] = int(styles.get(style, 0)) + 1
        self.usage["plays"] = int(self.usage.get("plays", 0)) + 1

    def preferred_style(self) -> str:
        styles = self.usage.get("styles") if isinstance(self.usage, dict) else None
        if not isinstance(styles, dict) or not styles:
            return self.style
        try:
            return max(styles, key=lambda key: int(styles[key]))
        except (TypeError, ValueError):
            return self.style
