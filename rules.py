"""اختيار التحية المناسبة، الجدولة، التذكيرات، والأحداث."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta

import paths
import textproc

WEEKDAY_NAMES = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

VARIANT_LABELS = {
    "morning": "الصباح",
    "afternoon": "بعد الظهر",
    "evening": "المساء",
    "night": "الليل",
    "resume": "العودة من السكون",
    "reminder": "تذكير بالغياب",
    "task_done": "إنجاز مهمة",
    "occasion_ramadan": "رمضان",
    "occasion_eid_fitr": "عيد الفطر",
    "occasion_eid_adha": "عيد الأضحى",
    "occasion_new_year": "رأس السنة",
}


# ----------------------------------------------------------------------
# الحالة
# ----------------------------------------------------------------------
def load_state() -> dict:
    try:
        data = json.loads(paths.STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    paths.DATA_HOME.mkdir(parents=True, exist_ok=True)
    temp = paths.STATE_FILE.with_name(paths.STATE_FILE.name + ".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    os.replace(temp, paths.STATE_FILE)


def mark_played(key: str = "default", moment: datetime | None = None) -> None:
    state = load_state()
    now = (moment or datetime.now()).isoformat(timespec="seconds")
    state["last_played"] = now
    state["last_variant"] = key
    save_state(state)


def last_played() -> datetime | None:
    raw = load_state().get("last_played")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def days_since_last_played(now: datetime | None = None) -> int:
    last = last_played()
    if last is None:
        return 0
    return max(0, ((now or datetime.now()) - last).days)


# ----------------------------------------------------------------------
# الشبكة والقواعد
# ----------------------------------------------------------------------
_network_cache: tuple[float, str] = (0.0, "")


def current_network() -> str:
    global _network_cache
    import time

    stamp, value = _network_cache
    now = time.time()
    if now - stamp < 30 and value:
        return value
    ssid = ""
    try:
        result = subprocess.run(
            ["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"],
            capture_output=True, text=True, timeout=3,
        )
        for line in result.stdout.splitlines():
            if line.startswith("yes:"):
                ssid = line.split(":", 1)[1]
                break
        if not ssid:
            result = subprocess.run(
                ["nmcli", "-t", "-f", "NAME", "connection", "show", "--active"],
                capture_output=True, text=True, timeout=3,
            )
            lines = [line for line in result.stdout.splitlines() if line.strip()]
            if lines:
                ssid = lines[0]
    except (OSError, subprocess.SubprocessError):
        pass
    _network_cache = (now, ssid)
    return ssid


def _within_time(start: str, end: str, moment: datetime) -> bool:
    try:
        start_time = datetime.strptime(start, "%H:%M").time()
        end_time = datetime.strptime(end, "%H:%M").time()
    except (ValueError, TypeError):
        return True
    current = moment.time()
    if start_time <= end_time:
        return start_time <= current <= end_time
    return current >= start_time or current <= end_time


def _rule_matches(rule: dict, event: str, moment: datetime) -> bool:
    if not rule.get("enabled", True):
        return False
    rule_event = rule.get("event", "login")
    if rule_event not in ("any", event):
        if not (rule_event == "login" and event == "unlock"):
            return False
    days = rule.get("days")
    if isinstance(days, list) and days and moment.weekday() not in days:
        return False
    if not _within_time(rule.get("start", "00:00"), rule.get("end", "23:59"), moment):
        return False
    network = str(rule.get("network", "")).strip()
    if network and network.lower() not in current_network().lower():
        return False
    return True


def rule_for(config, event: str, moment: datetime) -> dict | None:
    for rule in getattr(config, "rules", []) or []:
        if _rule_matches(rule, event, moment):
            return rule
    return None


# ----------------------------------------------------------------------
# اختيار التحية
# ----------------------------------------------------------------------
def variant_wav(key: str) -> paths.Path:
    if key in ("", "default"):
        return paths.GREETING_WAV
    return paths.GREETINGS_DIR / f"{key}.wav"


def has_variant(key: str) -> bool:
    return paths.exists(variant_wav(key))


def time_variant(moment: datetime) -> str:
    hour = moment.hour
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def choose(config, *, event: str = "login", moment: datetime | None = None) -> dict:
    """يعيد {key, text, wav, fallback} للتحية الأنسب."""
    moment = moment or datetime.now()
    fallback = {
        "key": "default",
        "text": config.text,
        "wav": paths.GREETING_WAV,
        "fallback": True,
    }

    if event == "resume" and not getattr(config, "resume_greeting", True):
        return fallback
    if event == "unlock" and not getattr(config, "unlock_greeting", True):
        return fallback

    candidate = ""
    if event in ("resume", "reminder", "task_done", "unlock", "login"):
        rule = rule_for(config, event, moment)
        if rule and rule.get("variant"):
            candidate = str(rule["variant"])
        elif event in ("resume", "reminder", "task_done"):
            candidate = event
        else:
            occasion = textproc.occasion_today(config, moment)
            if occasion:
                candidate = str(occasion.get("variant") or "")
            if not candidate and getattr(config, "use_time_variants", True):
                candidate = time_variant(moment)
            if (
                not candidate
                and event == "login"
                and getattr(config, "reminder_if_away", False)
                and days_since_last_played(moment) >= int(getattr(config, "away_days", 3))
            ):
                candidate = "reminder"

    if not candidate:
        return fallback
    wav = variant_wav(candidate)
    if not has_variant(candidate):
        return fallback
    text = config.variant_text(candidate) or config.text
    return {"key": candidate, "text": text, "wav": wav, "fallback": False}


# ----------------------------------------------------------------------
# التذكيرات
# ----------------------------------------------------------------------
def reminder_wav(reminder_id: str) -> paths.Path:
    return paths.REMINDERS_DIR / f"{reminder_id}.wav"


def _fired_key(reminder_id: str, moment: datetime) -> str:
    return f"{reminder_id}:{moment.date().isoformat()}"


def due_reminders(config, moment: datetime | None = None) -> list[dict]:
    moment = moment or datetime.now()
    state = load_state()
    fired = state.setdefault("reminders", {})
    due = []
    for reminder in getattr(config, "reminders", []) or []:
        if not reminder.get("enabled", True):
            continue
        days = reminder.get("days")
        if isinstance(days, list) and days and moment.weekday() not in days:
            continue
        raw_time = str(reminder.get("time", ""))
        try:
            hour, minute = raw_time.split(":", 1)
            target = moment.replace(hour=int(hour) % 24, minute=int(minute) % 60, second=0, microsecond=0)
        except (ValueError, TypeError):
            continue
        delta = (moment - target).total_seconds()
        if -30 <= delta <= 90:
            key = _fired_key(str(reminder.get("id", "")), moment)
            if not fired.get(key):
                due.append(reminder)
    return due


def mark_reminder_fired(reminder_id: str, moment: datetime | None = None) -> None:
    moment = moment or datetime.now()
    state = load_state()
    fired = state.setdefault("reminders", {})
    fired[_fired_key(reminder_id, moment)] = moment.isoformat(timespec="seconds")
    # تنظيف السجل القديم
    if len(fired) > 400:
        for key in list(fired)[: len(fired) - 300]:
            fired.pop(key, None)
    save_state(state)


def todays_reminders(config, moment: datetime | None = None) -> list[dict]:
    moment = moment or datetime.now()
    result = []
    for reminder in getattr(config, "reminders", []) or []:
        if not reminder.get("enabled", True):
            continue
        days = reminder.get("days")
        if isinstance(days, list) and days and moment.weekday() not in days:
            continue
        result.append(reminder)
    result.sort(key=lambda item: str(item.get("time", "")))
    return result


def format_days(days) -> str:
    if not isinstance(days, list) or not days:
        return "كل يوم"
    if len(days) == 7:
        return "كل يوم"
    names = [WEEKDAY_NAMES[int(day)] for day in days if 0 <= int(day) < 7]
    return "، ".join(names)


# ----------------------------------------------------------------------
# ملخص اليوم
# ----------------------------------------------------------------------
def weather_text(config) -> str:
    if not getattr(config, "summary_weather", False):
        return ""
    latitude = float(getattr(config, "summary_latitude", 0.0) or 0.0)
    longitude = float(getattr(config, "summary_longitude", 0.0) or 0.0)
    if not latitude and not longitude and getattr(config, "summary_city", ""):
        try:
            import urllib.parse
            import urllib.request

            query = urllib.parse.quote(config.summary_city)
            url = f"https://geocoding-api.open-meteo.com/v1/search?name={query}&count=1&language=ar&format=json"
            with urllib.request.urlopen(url, timeout=6) as response:
                data = json.loads(response.read().decode("utf-8"))
            results = data.get("results") or []
            if results:
                latitude = float(results[0]["latitude"])
                longitude = float(results[0]["longitude"])
        except Exception:
            return ""
    if not latitude and not longitude:
        return ""
    try:
        import urllib.request

        url = (
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={latitude}&longitude={longitude}&current=temperature_2m,weather_code"
            "&timezone=auto"
        )
        with urllib.request.urlopen(url, timeout=6) as response:
            data = json.loads(response.read().decode("utf-8"))
        current = data.get("current") or {}
        temperature = current.get("temperature_2m")
        code = int(current.get("weather_code", 0))
        description = _weather_description(code)
        if temperature is not None:
            return f"درجة الحرارة الآن {textproc.number_to_arabic(int(round(float(temperature))))} درجة، والطقس {description}."
    except Exception:
        return ""
    return ""


def _weather_description(code: int) -> str:
    if code == 0:
        return "صافٍ"
    if code in (1, 2):
        return "غائم جزئياً"
    if code == 3:
        return "غائم"
    if code in (45, 48):
        return "ضبابي"
    if 51 <= code <= 57:
        return "رذاذ خفيف"
    if 61 <= code <= 67:
        return "ممطر"
    if 71 <= code <= 77:
        return "ثلجي"
    if 80 <= code <= 82:
        return "زخات مطر"
    if 95 <= code <= 99:
        return "عاصف مع رعد"
    return "متقلب"


def external_line(command: str, timeout: int = 4) -> str:
    if not command.strip():
        return ""
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=timeout
        )
        line = (result.stdout or "").strip().splitlines()
        return line[0][:160] if line else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def daily_summary(config, moment: datetime | None = None) -> str:
    moment = moment or datetime.now()
    parts = [f"صباح الخير يا {config.user_name or 'صديقي'}. اليوم {textproc.arabic_date(moment)}."]
    occasion = textproc.occasion_today(config, moment)
    if occasion:
        parts.append(f"اليوم {occasion.get('name', 'مناسبة')}.")
    reminders = todays_reminders(config, moment)
    if reminders:
        names = "، ".join(str(item.get("title") or item.get("text", ""))[:40] for item in reminders[:4])
        parts.append(f"لديك {textproc.number_to_arabic(len(reminders))} تذكير اليوم: {names}.")
    weather = weather_text(config)
    if weather:
        parts.append(weather)
    calendar = external_line(getattr(config, "summary_calendar_command", ""))
    if calendar:
        parts.append(f"من تقويمك: {calendar}.")
    unread = external_line(getattr(config, "summary_unread_command", ""))
    if unread:
        parts.append(f"رسائل غير مقروءة: {unread}.")
    if len(parts) == 1:
        parts.append("أتمنى لك يوماً سعيداً ومليئاً بالإنجاز.")
    return " ".join(parts)
