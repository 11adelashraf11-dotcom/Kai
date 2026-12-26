"""معالجة النصوص العربية: الأرقام والتواريخ والعملات، النطق، اللهجات، التلخيص."""

from __future__ import annotations

import re
from datetime import datetime

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")

MONTHS_AR = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
]
WEEKDAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

ORDINALS = [
    "", "الأول", "الثاني", "الثالث", "الرابع", "الخامس", "السادس", "السابع",
    "الثامن", "التاسع", "العاشر", "الحادي عشر", "الثاني عشر", "الثالث عشر",
    "الرابع عشر", "الخامس عشر", "السادس عشر", "السابع عشر", "الثامن عشر",
    "التاسع عشر", "العشرون", "الحادي والعشرون", "الثاني والعشرون",
    "الثالث والعشرون", "الرابع والعشرون", "الخامس والعشرون", "السادس والعشرون",
    "السابع والعشرون", "الثامن والعشرون", "التاسع والعشرون", "الثلاثون",
    "الحادي والثلاثون",
]

_ONES = [
    "صفر", "واحد", "اثنان", "ثلاثة", "أربعة", "خمسة", "ستة", "سبعة", "ثمانية", "تسعة",
    "عشرة", "أحد عشر", "اثنا عشر", "ثلاثة عشر", "أربعة عشر", "خمسة عشر",
    "ستة عشر", "سبعة عشر", "ثمانية عشر", "تسعة عشر",
]
_TENS = ["", "عشرة", "عشرون", "ثلاثون", "أربعون", "خمسون", "ستون", "سبعون", "ثمانون", "تسعون"]
_HUNDREDS = ["", "مئة", "مئتان", "ثلاثمئة", "أربعمئة", "خمسمئة", "ستمئة", "سبعمئة", "ثمانمئة", "تسعمئة"]

_CURRENCIES = {
    "ر.س": ("ريال", "هللة"),
    "ريال": ("ريال", "هللة"),
    "sar": ("ريال", "هللة"),
    "usd": ("دولار", "سنت"),
    "$": ("دولار", "سنت"),
    "دولار": ("دولار", "سنت"),
    "€": ("يورو", "سنت"),
    "يورو": ("يورو", "سنت"),
    "aed": ("درهم", "فلس"),
    "درهم": ("درهم", "فلس"),
    "egp": ("جنيه", "قرش"),
    "جنيه": ("جنيه", "قرش"),
    "kwd": ("دينار", "فلس"),
    "دينار": ("دينار", "فلس"),
    "try": ("ليرة", "قرش"),
    "ليرة": ("ليرة", "قرش"),
}

DIALECT_MAP = {
    "eg": {
        "الآن": "دلوقتي", "ماذا": "إيه", "كيف": "إزاي", "لماذا": "ليه",
        "هذا": "ده", "هذه": "دي", "نعم": "أيوه", "أريد": "عايز",
        "جيد": "كويس", "كثير": "كتير", "أيضاً": "كمان", "فقط": "بس",
        "حسناً": "طيب", "جميل": "حلو", "ماء": "مية", "طعام": "أكل",
    },
    "gulf": {
        "الآن": "الحين", "ماذا": "وش", "لماذا": "ليش", "أريد": "أبي",
        "جيد": "زين", "كثير": "وايد", "أيضاً": "بعد", "فقط": "بس",
        "حسناً": "زين", "جميل": "حلو", "ماء": "ماي", "طعام": "أكل",
    },
    "levant": {
        "الآن": "هلأ", "ماذا": "شو", "لماذا": "ليش", "أريد": "بدي",
        "جيد": "منيح", "كثير": "كتير", "أيضاً": "كمان", "فقط": "بس",
        "حسناً": "طيب", "جميل": "حلو",
    },
    "maghreb": {
        "الآن": "دابا", "ماذا": "شنو", "كيف": "كيفاش", "لماذا": "علاش",
        "أريد": "بغيت", "جيد": "مزيان", "كثير": "بزاف", "أيضاً": "حتى",
        "فقط": "غير", "حسناً": "واخا", "جميل": "زوين", "ماء": "ما",
    },
}

_STOPWORDS = {
    "في", "من", "على", "إلى", "عن", "مع", "هذا", "هذه", "ذلك", "التي", "الذي",
    "أن", "إن", "كان", "كانت", "هو", "هي", "هم", "ما", "لا", "و", "أو", "ثم",
    "قد", "كل", "بعض", "بعد", "قبل", "حتى", "بين", "عند", "لدى", "كما",
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "is", "are",
}


# ----------------------------------------------------------------------
# أدوات عامة
# ----------------------------------------------------------------------
def normalize_digits(text: str) -> str:
    return text.translate(AR_DIGITS)


def _join_arabic(parts: list[str]) -> str:
    return " و".join(part for part in parts if part)


def _under_1000(number: int) -> str:
    if number <= 0:
        return ""
    if number < 20:
        return _ONES[number]
    hundreds, rest = divmod(number, 100)
    parts = []
    if hundreds:
        parts.append(_HUNDREDS[hundreds])
    if rest:
        if rest < 20:
            parts.append(_ONES[rest])
        else:
            tens, ones = divmod(rest, 10)
            if ones:
                parts.append(_ONES[ones] + " و" + _TENS[tens])
            else:
                parts.append(_TENS[tens])
    return _join_arabic(parts)


def number_to_arabic(number: int) -> str:
    """تحويل عدد صحيح إلى كلمات عربية (تقريب نحوي مقبول للنطق)."""
    if number == 0:
        return "صفر"
    if number < 0:
        return "سالب " + number_to_arabic(-number)

    groups = []
    value = number
    units = [
        (1_000_000_000, "مليار", "ملياران", "مليارات", "مليار"),
        (1_000_000, "مليون", "مليونان", "ملايين", "مليون"),
        (1_000, "ألف", "ألفان", "آلاف", "ألف"),
    ]
    for divisor, singular, dual, plural, accusative in units:
        count, value = divmod(value, divisor)
        if not count:
            continue
        if count == 1:
            groups.append(singular)
        elif count == 2:
            groups.append(dual)
        elif 3 <= count <= 10:
            groups.append(f"{number_to_arabic(count)} {plural}")
        else:
            groups.append(f"{number_to_arabic(count)} {accusative}")

    if value:
        groups.append(_under_1000(value))
    return _join_arabic(groups)


def _decimal_words(raw: str) -> str:
    if "." not in raw and "," not in raw:
        return ""
    fraction = re.split(r"[.,]", raw, maxsplit=1)[1]
    fraction = re.sub(r"\D", "", fraction)[:2].ljust(2, "0")
    value = int(fraction)
    return number_to_arabic(value) if value else ""


def expand_currency(text: str) -> str:
    pattern = re.compile(
        r"(\d+(?:[.,]\d{1,2})?)\s*(ر\.س|ريال|SAR|USD|دولار|\$|€|يورو|AED|درهم|EGP|جنيه|KWD|دينار|TRY|ليرة)",
        re.IGNORECASE,
    )

    def replace(match: re.Match) -> str:
        raw, symbol = match.group(1), match.group(2)
        major, minor = _CURRENCIES.get(symbol.lower(), _CURRENCIES.get(symbol, ("ريال", "هللة")))
        whole = int(float(raw.replace(",", ".")))
        result = f"{number_to_arabic(whole)} {major}"
        fraction = _decimal_words(raw)
        if fraction:
            result += f" و{fraction} {minor}"
        return result

    return pattern.sub(replace, text)


def expand_dates(text: str) -> str:
    def iso(match: re.Match) -> str:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return match.group(0)
        return f"{ORDINALS[day]} من {MONTHS_AR[month - 1]} عام {number_to_arabic(year)}"

    def dmy(match: re.Match) -> str:
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        if not (1 <= month <= 12 and 1 <= day <= 31):
            return match.group(0)
        return f"{ORDINALS[day]} من {MONTHS_AR[month - 1]} عام {number_to_arabic(year)}"

    text = re.sub(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", iso, text)
    text = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", dmy, text)
    return text


def expand_numbers(text: str) -> str:
    return re.sub(r"\d+", lambda m: number_to_arabic(int(m.group(0))), text)


def apply_pronunciation(text: str, entries: list[dict]) -> str:
    for entry in entries:
        source = str(entry.get("from", "")).strip()
        target = str(entry.get("to", "")).strip()
        if not source:
            continue
        pattern = re.compile(
            r"(?<![\w\u0600-\u06FF])" + re.escape(source) + r"(?![\w\u0600-\u06FF])"
        )
        text = pattern.sub(target, text)
    return text


def apply_dialect(text: str, dialect: str) -> str:
    mapping = DIALECT_MAP.get(dialect)
    if not mapping:
        return text
    for source, target in mapping.items():
        pattern = re.compile(
            r"(?<![\w\u0600-\u06FF])" + re.escape(source) + r"(?![\w\u0600-\u06FF])"
        )
        text = pattern.sub(target, text)
    return text


def add_pauses(text: str) -> str:
    text = text.replace("[pause]", "، ").replace("|", "، ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "، ", text)
    return text.strip()


def detect_language(text: str) -> str:
    sample = text[:800]
    arabic = len(re.findall(r"[\u0600-\u06FF]", sample))
    korean = len(re.findall(r"[\uac00-\ud7af]", sample))
    japanese = len(re.findall(r"[\u3040-\u30ff]", sample))
    chinese = len(re.findall(r"[\u4e00-\u9fff]", sample))
    cyrillic = len(re.findall(r"[\u0400-\u04ff]", sample))
    devanagari = len(re.findall(r"[\u0900-\u097f]", sample))
    letters = len(re.findall(r"[^\W\d_]", sample, re.UNICODE)) or 1
    if arabic / letters > 0.18:
        return "ar"
    if korean / letters > 0.2:
        return "ko"
    if japanese / letters > 0.2:
        return "ja"
    if chinese / letters > 0.25:
        return "zh-cn"
    if cyrillic / letters > 0.3:
        return "ru"
    if devanagari / letters > 0.3:
        return "hi"
    return "en"


def prepare(text: str, config, *, name: str | None = None) -> str:
    """خط أنابيب تجهيز النص قبل إرساله لمحرك الصوت."""
    user_name = (name if name is not None else getattr(config, "user_name", "")) or "صديقي"
    text = text.replace("{name}", user_name).replace("[name]", user_name)
    text = text.replace("{date}", arabic_date(datetime.now()))
    text = text.replace("{time}", datetime.now().strftime("%H:%M"))
    text = normalize_digits(text)
    text = expand_dates(text)
    text = expand_currency(text)
    if getattr(config, "numbers_in_words", True):
        text = expand_numbers(text)
    text = apply_pronunciation(text, getattr(config, "pronunciation", []) or [])
    text = apply_dialect(text, getattr(config, "dialect", "msa"))
    text = add_pauses(text)
    return text.strip()


def diacritize(text: str) -> str:
    """تشكيل اختياري عبر Mishkal إن كان مثبتاً (داخل بيئة المحرك)."""
    try:
        from mishkal.tashkeel import TashkeelClass  # type: ignore

        return TashkeelClass().tashkeel(text)
    except Exception:
        return text


# ----------------------------------------------------------------------
# التلخيص الاستخلاصي
# ----------------------------------------------------------------------
def _words(text: str) -> list[str]:
    return re.findall(r"[\w\u0600-\u06FF]+", text.lower())


def summarize(text: str, max_sentences: int = 4) -> str:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?؟।])\s+|\n+", text) if s.strip()]
    if len(sentences) <= max_sentences:
        return text.strip()
    frequencies: dict[str, int] = {}
    for sentence in sentences:
        for word in _words(sentence):
            if len(word) < 3 or word in _STOPWORDS:
                continue
            frequencies[word] = frequencies.get(word, 0) + 1
    if not frequencies:
        return " ".join(sentences[:max_sentences])
    scored = []
    for index, sentence in enumerate(sentences):
        words = [w for w in _words(sentence) if w not in _STOPWORDS]
        if not words:
            score = 0.0
        else:
            score = sum(frequencies.get(w, 0) for w in words) / (len(words) ** 0.7)
        scored.append((score, index, sentence))
    chosen = sorted(sorted(scored, key=lambda item: item[0], reverse=True)[:max_sentences], key=lambda item: item[1])
    return " ".join(item[2] for item in chosen)


# ----------------------------------------------------------------------
# التواريخ والمناسبات
# ----------------------------------------------------------------------
def arabic_date(moment: datetime | None = None) -> str:
    moment = moment or datetime.now()
    weekday = WEEKDAYS_AR[moment.weekday()]
    return f"{weekday}، {ORDINALS[moment.day]} من {MONTHS_AR[moment.month - 1]} {moment.year}"


def gregorian_to_hijri(year: int, month: int, day: int) -> tuple[int, int, int]:
    """تحويل تقريبي (خوارزمية كويتية) إلى التقويم الهجري."""
    if month < 3:
        year -= 1
        month += 12
    a = int(year / 100)
    b = 2 - a + int(a / 4)
    jd = int(365.25 * (year + 4716)) + int(30.6001 * (month + 1)) + day + b - 1524
    length = jd - 1948440 + 10632
    n = (length - 1) // 10631
    length = length - 10631 * n + 354
    j = ((10985 - length) // 5316) * ((50 * length) // 17719) + (length // 5670) * (
        (43 * length) // 15238
    )
    length = (
        length
        - ((30 - j) // 15) * ((17719 * j) // 50)
        - (j // 16) * ((5316 * j) // 43)
        + 29
    )
    hijri_month = (24 * length) // 709
    hijri_day = length - (709 * hijri_month) // 24
    hijri_year = 30 * n + j - 30
    return hijri_year, hijri_month, hijri_day


def occasion_today(config, moment: datetime | None = None) -> dict | None:
    """يعيد المناسبة النشطة اليوم إن وُجدت."""
    moment = moment or datetime.now()
    hijri = gregorian_to_hijri(moment.year, moment.month, moment.day)
    for item in list(getattr(config, "occasions", []) or []) + list(
        getattr(config, "custom_occasions", []) or []
    ):
        if not item.get("enabled", True):
            continue
        kind = item.get("kind", "gregorian")
        try:
            month = int(item.get("month", 1))
            day = int(item.get("day", 1))
            span = max(1, int(item.get("days", 1)))
        except (TypeError, ValueError):
            continue
        if kind == "hijri":
            current = hijri
        else:
            current = (moment.year, moment.month, moment.day)
        start = (current[0], month, day)
        try:
            index = (current[0], current[1], current[2])
            # مقارنة يومية بسيطة داخل نفس الشهر/السنة
            if index[0] != start[0] or index[1] != start[1]:
                continue
            if start[2] <= index[2] < start[2] + span:
                return item
        except (IndexError, TypeError):
            continue
    return None


def ordinal(value: int) -> str:
    return ORDINALS[value] if 0 < value < len(ORDINALS) else number_to_arabic(value)
