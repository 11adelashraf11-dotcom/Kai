"""مسارات Kai وإعداداته المشتركة بين الواجهة والمحرك وسكربت الدخول.

Kai v6: نواة محلية بالكامل، وتكاملات تواصل اختيارية. هذه الوحدة تحافظ على التوافق مع بيانات «صوتي»
القديمة وتهاجر إليها تلقائياً مرة واحدة، حتى لا يفقد المستخدم صوته أو تحيّاته.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

APP_ID = "io.github.kai.Kai"
APP_NAME = "Kai"
APP_NAME_AR = "كاي"
APP_VERSION = "6.0.0"
APP_SLUG = "kai"
LEGACY_SLUG = "sawti"

SAMPLE_RATE = 24000
MAX_TEXT_LENGTH = 2000
MIN_REFERENCE_SECONDS = 3.0
MAX_RECORD_SECONDS = 60.0


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    if raw:
        return Path(raw).expanduser().resolve()
    return default


def _env_compat(new: str, old: str, default: Path) -> Path:
    """يقرأ متغير البيئة الجديد ثم القديم، حفاظاً على السكربتات القائمة."""
    raw = os.environ.get(new) or os.environ.get(old)
    if raw:
        return Path(raw).expanduser().resolve()
    return default


def _xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".config"


def _xdg_runtime_dir() -> Path:
    raw = os.environ.get("XDG_RUNTIME_DIR")
    if raw:
        return Path(raw).expanduser()
    return Path("/tmp") / f"kai-runtime-{os.getuid()}"


# جذر المشروع/التطبيق (المجلد الذي يحتوي app/ و assets/)
APP_HOME = _env_compat("KAI_APP_HOME", "SAWTI_APP_HOME", Path(__file__).resolve().parents[1])

# بيانات المستخدم: التسجيل، التحية، المحرك، النماذج
DATA_HOME = _env_compat(
    "KAI_DATA_HOME", "SAWTI_DATA_HOME", Path.home() / ".local" / "share" / APP_SLUG
)

CONFIG_DIR = _env_compat("KAI_CONFIG_DIR", "SAWTI_CONFIG_DIR", _xdg_config_home() / APP_SLUG)
CONFIG_FILE = CONFIG_DIR / "config.json"

AUTOSTART_FILE = _env_compat(
    "KAI_AUTOSTART_FILE", "SAWTI_AUTOSTART_FILE",
    _xdg_config_home() / "autostart" / f"{APP_SLUG}.desktop",
)
SYSTEMD_USER_DIR = _env_compat(
    "KAI_SYSTEMD_DIR", "SAWTI_SYSTEMD_DIR", _xdg_config_home() / "systemd" / "user"
)
SYSTEMD_SERVICE = SYSTEMD_USER_DIR / f"{APP_SLUG}-daemon.service"

VOICES_DIR = DATA_HOME / "voices"
VOICE_PROFILES_DIR = VOICES_DIR / "profiles"
REFERENCE_WAV = VOICES_DIR / "reference.wav"
GREETINGS_DIR = DATA_HOME / "greetings"
GREETING_WAV = DATA_HOME / "greeting.wav"
REMINDERS_DIR = DATA_HOME / "reminders"
LOG_DIR = DATA_HOME / "logs"
TMP_DIR = DATA_HOME / "tmp"
MODELS_DIR = DATA_HOME / "models"
VOSK_DIR = MODELS_DIR / "vosk"
RUNTIME_DIR = _xdg_runtime_dir() / APP_SLUG
VAULT_DIR = RUNTIME_DIR / "vault"
VENV_DIR = _env_compat("KAI_VENV", "SAWTI_VENV", DATA_HOME / "venv")
ENGINE_MARKER = DATA_HOME / ".engine-ready"
XTTS_MARKER = MODELS_DIR / ".xtts-ready"

STATE_FILE = DATA_HOME / "state.json"
MANIFEST_FILE = DATA_HOME / "manifest.json"
KEY_FILE = CONFIG_DIR / "secret.key"
CONTROL_SOCKET = RUNTIME_DIR / "control.sock"
DAEMON_LOCK = RUNTIME_DIR / "daemon.lock"
AGENT_STATE_FILE = DATA_HOME / "agent.json"
WAKE_CHIME = DATA_HOME / "wake-chime.wav"

ASSETS_DIR = APP_HOME / "assets"
STYLE_FILE = ASSETS_DIR / "style.css"
LIGHT_STYLE_FILE = ASSETS_DIR / "light.css"
LOGO_FILE = DATA_HOME / "logo.png"

# مركز التواصل والتكاملات (Kai Hub)
HUB_DIR = DATA_HOME / "hub"
HUB_INBOX_FILE = HUB_DIR / "inbox.json"
HUB_AUDIT_FILE = HUB_DIR / "audit.jsonl"
HUB_RATE_FILE = HUB_DIR / "rate.json"
HUB_WEBHOOK_LOCK = HUB_DIR / "webhook.lock"
HUB_TELEGRAM_OFFSET = HUB_DIR / "telegram-offset.json"
HUB_MASTODON_STATE = HUB_DIR / "mastodon-state.json"
INTEGRATIONS_DIR = DATA_HOME / "integrations"
HERMES_PROXY_LOG = HUB_DIR / "hermes-proxy.log"

TTS_WORKER = APP_HOME / "app" / "tts_worker.py"
LOGIN_PLAYER = APP_HOME / "app" / "login_player.py"
ENGINE_SETUP_SCRIPT = APP_HOME / "engine-setup.sh"

# مسارات النسخة السابقة، تُستخدم للهجرة فقط.
LEGACY_DATA_HOME = Path.home() / ".local" / "share" / LEGACY_SLUG
LEGACY_CONFIG_DIR = _xdg_config_home() / LEGACY_SLUG


def _looks_default() -> bool:
    return not any(
        os.environ.get(name)
        for name in (
            "KAI_DATA_HOME", "SAWTI_DATA_HOME", "KAI_CONFIG_DIR",
            "SAWTI_CONFIG_DIR", "KAI_APP_HOME", "SAWTI_APP_HOME",
        )
    )


def migrate_legacy() -> None:
    """هجرة «صوتي» إلى Kai مرة واحدة دون نسخ محرك XTTS الثقيل.

    نربط مجلد البيانات الجديد بالقديم برابط رمزي، فتبقى المسارات المطلقة داخل
    بيئة XTTS صالحة، ثم ننسخ الإعدادات والمفاتيح فقط.
    """
    if not _looks_default():
        return
    try:
        if LEGACY_DATA_HOME.is_dir() and not DATA_HOME.exists():
            DATA_HOME.parent.mkdir(parents=True, exist_ok=True)
            DATA_HOME.symlink_to(LEGACY_DATA_HOME, target_is_directory=True)
        if LEGACY_CONFIG_DIR.is_dir() and not CONFIG_DIR.exists():
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            legacy_config = LEGACY_CONFIG_DIR / "config.json"
            if legacy_config.exists():
                target = CONFIG_DIR / "config.json"
                target.write_text(legacy_config.read_text(encoding="utf-8"), encoding="utf-8")
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
            for key_name in ("secret.key",):
                source = LEGACY_CONFIG_DIR / key_name
                if source.exists() and not (CONFIG_DIR / key_name).exists():
                    (CONFIG_DIR / key_name).write_bytes(source.read_bytes())
                    try:
                        os.chmod(CONFIG_DIR / key_name, 0o600)
                    except OSError:
                        pass
    except OSError:
        # الهجرة تحسين لا شرط؛ يستمر التطبيق بمجلد جديد عند الفشل.
        pass


def ensure_dirs() -> None:
    migrate_legacy()
    for folder in (
        DATA_HOME,
        VOICES_DIR,
        VOICE_PROFILES_DIR,
        GREETINGS_DIR,
        REMINDERS_DIR,
        LOG_DIR,
        TMP_DIR,
        MODELS_DIR,
        CONFIG_DIR,
        RUNTIME_DIR,
        VAULT_DIR,
        HUB_DIR,
        INTEGRATIONS_DIR,
    ):
        folder.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(DATA_HOME, 0o700)
        os.chmod(CONFIG_DIR, 0o700)
        os.chmod(RUNTIME_DIR, 0o700)
        os.chmod(VAULT_DIR, 0o700)
        os.chmod(HUB_DIR, 0o700)
    except OSError:
        pass


def venv_python() -> Path:
    return VENV_DIR / "bin" / "python"


def engine_ready() -> bool:
    return ENGINE_MARKER.exists() and venv_python().exists()


def xtts_ready() -> bool:
    """هل نُزّل نموذج XTTS مرة واحدة على الأقل؟ يسمح بالعزل الشبكي بعدها."""
    if XTTS_MARKER.exists():
        return True
    hub = MODELS_DIR / "hf" / "hub" / "models--tts-hub--XTTS-v2"
    try:
        return any(hub.glob("snapshots/*/model.pth"))
    except OSError:
        return False


def data_path(value: str | os.PathLike[str]) -> Path:
    """يحوّل مساراً نسبياً محفوظاً في الإعدادات إلى مسار مطلق داخل DATA_HOME."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = DATA_HOME / path
    return path


def stamp(value: str | os.PathLike[str]) -> str:
    path = data_path(value)
    try:
        return str(int(path.stat().st_mtime))
    except OSError:
        return ""


def exists(path: Path) -> bool:
    """يتعامل مع الملفات المشفّرة إلى جانب الملفات العادية."""
    return path.exists() or encrypted_path(path).exists()


def encrypted_path(path: Path) -> Path:
    return path.with_name(path.name + ".enc")


def cleanup_tmp(max_age: float = 6 * 3600) -> None:
    """يحذف ملفات العمل المؤقتة القديمة."""
    try:
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        cutoff = time.time() - max_age
        for child in TMP_DIR.iterdir():
            try:
                if child.is_file() and child.stat().st_mtime < cutoff:
                    child.unlink()
            except OSError:
                pass
    except OSError:
        pass


def login_launcher() -> Path:
    return Path.home() / ".local" / "bin" / f"{APP_SLUG}-login"
