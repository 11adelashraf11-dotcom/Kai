"""الأمان والخصوصية: تشفير الملفات، الصلاحيات، النسخ الاحتياطي، السلامة، العزل الشبكي."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

import paths

SENSITIVE_GLOBS = (
    "greeting.wav",
    "voices/reference.wav",
    "voices/profiles/*.wav",
    "greetings/*.wav",
    "reminders/*.wav",
    "logo.png",
)


# ----------------------------------------------------------------------
# المفاتيح والتشفير
# ----------------------------------------------------------------------
def _load_key() -> bytes:
    paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        key = paths.KEY_FILE.read_bytes().strip()
    except OSError:
        key = b""
    if len(key) < 20:
        from cryptography.fernet import Fernet

        key = Fernet.generate_key()
        paths.KEY_FILE.write_bytes(key + b"\n")
        try:
            os.chmod(paths.KEY_FILE, 0o600)
        except OSError:
            pass
    return key


def _fernet():
    from cryptography.fernet import Fernet

    return Fernet(_load_key())


SECRET_PREFIX = "enc:v1:"
PLAIN_PREFIX = "plain:v1:"


def crypto_available() -> bool:
    """هل مكتبة التشفير متاحة للواجهة الحالية؟"""
    try:
        from cryptography.fernet import Fernet  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def encrypt_text(value: str) -> str:
    """يشفّر سرّاً نصياً (مفتاح API مثلاً) قبل حفظه في الإعدادات."""
    text = str(value or "")
    if not text:
        return ""
    try:
        token = _fernet().encrypt(text.encode("utf-8")).decode("ascii")
        return SECRET_PREFIX + token
    except Exception:  # noqa: BLE001
        # لا نخفي الحقيقة: نضع علامة صريحة على أن السرّ غير مشفّر.
        return PLAIN_PREFIX + text


def decrypt_text(value: str) -> str:
    """يفكّ تشفير سرّ محفوظ، ويتعامل مع القيم القديمة غير المشفّرة."""
    text = str(value or "")
    if text.startswith(PLAIN_PREFIX):
        return text[len(PLAIN_PREFIX):]
    if not text.startswith(SECRET_PREFIX):
        return text
    try:
        return _fernet().decrypt(text[len(SECRET_PREFIX):].encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001
        return ""


def is_encrypted_text(value: str) -> bool:
    return str(value or "").startswith(SECRET_PREFIX)


def mask_secret(value: str, visible: int = 4) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= max(2, visible):
        return "•" * len(text)
    return "•" * min(24, max(4, len(text) - visible)) + text[-visible:]


def _vault_target(path: Path) -> Path:
    digest = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:12]
    return paths.VAULT_DIR / f"{digest}-{path.name}"


def encrypt_file(path: Path) -> bool:
    """يشفّر الملف إلى path.enc ويحذف الأصل. يعيد True عند التغيير."""
    if not path.exists() or path.stat().st_size == 0:
        return False
    token = _fernet().encrypt(path.read_bytes())
    target = paths.encrypted_path(path)
    target.write_bytes(token)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    try:
        path.unlink()
    except OSError:
        pass
    return True


def decrypt_file(path: Path, *, cache: bool = True) -> Path | None:
    """يعيد مسار نسخة غير مشفّرة صالحة للتشغيل، أو None."""
    if path.exists():
        return path
    encrypted = paths.encrypted_path(path)
    if not encrypted.exists():
        return None
    target = _vault_target(path)
    try:
        if cache and target.exists() and target.stat().st_mtime >= encrypted.stat().st_mtime:
            return target
        raw = _fernet().decrypt(encrypted.read_bytes())
        paths.VAULT_DIR.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")
        temp.write_bytes(raw)
        try:
            os.chmod(temp, 0o600)
        except OSError:
            pass
        os.replace(temp, target)
        return target
    except Exception:
        return None


def ensure_plain(path: Path) -> Path | None:
    return decrypt_file(path)


def seal(path: Path) -> Path | None:
    """يشفّر ملفاً إن كان التشفير مفعّلاً ويعيد المسار المشفّر."""
    if not path.exists():
        return paths.encrypted_path(path) if paths.encrypted_path(path).exists() else None
    encrypt_file(path)
    return paths.encrypted_path(path)


def sensitive_files() -> list[Path]:
    found: list[Path] = []
    for pattern in SENSITIVE_GLOBS:
        found.extend(paths.DATA_HOME.glob(pattern))
    return [item for item in found if item.is_file()]


def migrate_encryption(enable: bool) -> int:
    """يشفّر أو يفكّ تشفير كل الملفات الحساسة. يعيد عدد الملفات المتأثرة."""
    paths.ensure_dirs()
    changed = 0
    if enable:
        for path in sensitive_files():
            if encrypt_file(path):
                changed += 1
    else:
        for encrypted in paths.DATA_HOME.rglob("*.enc"):
            if not encrypted.is_file():
                continue
            original = encrypted.with_name(encrypted.name[:-4])
            plain = decrypt_file(original)
            if plain is not None and plain != original:
                try:
                    shutil.copyfile(plain, original)
                    os.chmod(original, 0o600)
                    encrypted.unlink()
                    changed += 1
                except OSError:
                    pass
    secure_tree()
    return changed


# ----------------------------------------------------------------------
# الصلاحيات
# ----------------------------------------------------------------------
def secure_tree() -> None:
    for folder in (
        paths.DATA_HOME,
        paths.CONFIG_DIR,
        paths.VOICES_DIR,
        paths.VOICE_PROFILES_DIR,
        paths.GREETINGS_DIR,
        paths.REMINDERS_DIR,
        paths.LOG_DIR,
        paths.RUNTIME_DIR,
        paths.VAULT_DIR,
    ):
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
    for pattern in (
        "*.wav", "*.wav.enc", "*.json", "*.log", "*.enc",
        "voices/*.wav", "voices/*.json", "voices/profiles/*", "greetings/*",
        "reminders/*",
    ):
        for item in paths.DATA_HOME.glob(pattern):
            if item.is_file():
                try:
                    os.chmod(item, 0o600)
                except OSError:
                    pass
    for item in (paths.CONFIG_FILE, paths.KEY_FILE, paths.CONFIG_DIR / "config.json"):
        if item.exists():
            try:
                os.chmod(item, 0o600)
            except OSError:
                pass


def safe_delete(path: Path) -> None:
    """حذف آمن نسبياً: يطمس محتوى الملف قبل حذفه."""
    try:
        if path.exists() and path.is_file():
            size = path.stat().st_size
            with path.open("r+b") as handle:
                remaining = size
                chunk = b"\x00" * 65536
                while remaining > 0:
                    handle.write(chunk[: min(len(chunk), remaining)])
                    remaining -= len(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            path.unlink()
    except OSError:
        try:
            path.unlink()
        except OSError:
            pass


# ----------------------------------------------------------------------
# بصمة السلامة
# ----------------------------------------------------------------------
def _manifest_targets() -> list[Path]:
    targets = [paths.CONFIG_FILE]
    for base in (paths.GREETING_WAV, paths.REFERENCE_WAV):
        if base.exists():
            targets.append(base)
        else:
            encrypted = paths.encrypted_path(base)
            if encrypted.exists():
                targets.append(encrypted)
    for pattern in ("greetings/*", "reminders/*", "voices/profiles/*"):
        targets.extend(paths.DATA_HOME.glob(pattern))
    return [
        item
        for item in targets
        if item.is_file()
        and not item.name.endswith(".tmp")
        and not item.name.endswith(".env.json")
    ]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def update_manifest() -> dict:
    paths.ensure_dirs()
    entries = {}
    for path in _manifest_targets():
        try:
            relative = str(path.relative_to(paths.DATA_HOME))
        except ValueError:
            relative = str(path)
        entries[relative] = {"sha256": _sha256(path), "size": path.stat().st_size}
    payload = {
        "version": 1,
        "updated": datetime.now().isoformat(timespec="seconds"),
        "files": entries,
    }
    paths.MANIFEST_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        os.chmod(paths.MANIFEST_FILE, 0o600)
    except OSError:
        pass
    return payload


def verify_manifest() -> tuple[bool, list[str]]:
    try:
        payload = json.loads(paths.MANIFEST_FILE.read_text(encoding="utf-8"))
        files = payload.get("files", {})
    except (OSError, ValueError):
        return False, ["لا توجد بصمة سلامة بعد. اضغط «تحديث البصمة» أولاً."]
    issues = []
    for relative, info in files.items():
        if relative.startswith("/"):
            path = Path(relative)
        else:
            path = paths.DATA_HOME / relative
        if not path.exists():
            issues.append(f"ملف مفقود: {relative}")
            continue
        if info.get("sha256") and _sha256(path) != info["sha256"]:
            issues.append(f"تغيّر الملف: {relative}")
    return not issues, issues


# ----------------------------------------------------------------------
# النسخ الاحتياطي والاستعادة
# ----------------------------------------------------------------------
def _openssl_encrypt(source: Path, target: Path, password: str) -> None:
    result = subprocess.run(
        [
            "openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-md", "sha256",
            "-in", str(source), "-out", str(target), "-pass", "stdin",
        ],
        input=password.encode("utf-8") + b"\n",
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=180,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip() or "فشل التشفير")


def _openssl_decrypt(source: Path, target: Path, password: str) -> None:
    result = subprocess.run(
        [
            "openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-md", "sha256",
            "-in", str(source), "-out", str(target), "-pass", "stdin",
        ],
        input=password.encode("utf-8") + b"\n",
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=180,
    )
    if result.returncode != 0:
        raise RuntimeError("كلمة المرور غير صحيحة أو الملف تالف")


def create_backup(destination: Path, password: str) -> Path:
    """ينشئ نسخة احتياطية مشفّرة (tar.gz ثم AES-256)."""
    if len(password) < 6:
        raise ValueError("كلمة المرور قصيرة جداً (6 أحرف على الأقل).")
    paths.ensure_dirs()
    destination = Path(destination).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kai-backup-") as temp:
        temp_dir = Path(temp)
        archive = temp_dir / "kai-backup.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            if paths.CONFIG_FILE.exists():
                tar.add(paths.CONFIG_FILE, arcname="config/config.json")
            for pattern in (
                "greeting.wav", "greeting.wav.enc", "logo.png", "manifest.json",
                "voices/reference.wav", "voices/reference.wav.enc",
                "voices/profiles", "greetings", "reminders",
            ):
                for item in paths.DATA_HOME.glob(pattern):
                    if item.name == "venv" or item.name == "models":
                        continue
                    tar.add(item, arcname=f"data/{item.relative_to(paths.DATA_HOME)}")
        _openssl_encrypt(archive, destination, password)
    try:
        os.chmod(destination, 0o600)
    except OSError:
        pass
    return destination


def restore_backup(archive: Path, password: str) -> int:
    """يستعيد نسخة احتياطية بأمان. يعيد عدد العناصر المستعادة."""
    archive = Path(archive).expanduser()
    if not archive.exists():
        raise FileNotFoundError(str(archive))
    restored = 0
    with tempfile.TemporaryDirectory(prefix="kai-restore-") as temp:
        temp_dir = Path(temp)
        tar_path = temp_dir / "restore.tar.gz"
        _openssl_decrypt(archive, tar_path, password)
        try:
            with tarfile.open(tar_path, "r:gz") as tar:
                members = []
                for member in tar.getmembers():
                    name = Path(member.name)
                    if name.is_absolute() or ".." in name.parts:
                        continue
                    if not (str(name).startswith("config/") or str(name).startswith("data/")):
                        continue
                    members.append(member)
                tar.extractall(temp_dir / "payload", members=members, filter="data")
        except tarfile.TarError as exc:
            raise RuntimeError("ملف النسخة الاحتياطية غير صالح") from exc

        payload = temp_dir / "payload"
        config_src = payload / "config" / "config.json"
        if config_src.exists():
            paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(config_src, paths.CONFIG_FILE)
            restored += 1
        data_src = payload / "data"
        if data_src.exists():
            for source in data_src.rglob("*"):
                if not source.is_file():
                    continue
                relative = source.relative_to(data_src)
                target = paths.DATA_HOME / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
                restored += 1
    secure_tree()
    return restored


# ----------------------------------------------------------------------
# العزل الشبكي
# ----------------------------------------------------------------------
_offline_supported: bool | None = None


def offline_supported() -> bool:
    global _offline_supported
    if _offline_supported is not None:
        return _offline_supported
    try:
        result = subprocess.run(
            [
                "systemd-run", "--user", "--scope", "--quiet",
                "-p", "IPAddressDeny=any", "--", "/bin/true",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
        )
        _offline_supported = result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        _offline_supported = False
    return bool(_offline_supported)


def offline_prefix() -> list[str]:
    if offline_supported():
        return [
            "systemd-run", "--user", "--scope", "--quiet",
            "-p", "IPAddressDeny=any", "--",
        ]
    return []


# ----------------------------------------------------------------------
# تقرير الخصوصية
# ----------------------------------------------------------------------
def _folder_size(folder: Path) -> int:
    total = 0
    try:
        for item in folder.rglob("*"):
            if item.is_file():
                total += item.stat().st_size
    except OSError:
        pass
    return total


def privacy_report() -> list[tuple[str, str]]:
    return [
        ("مجلد البيانات", str(paths.DATA_HOME)),
        ("تسجيل صوتك", "مشفّر" if paths.encrypted_path(paths.REFERENCE_WAV).exists() else "غير مشفّر"),
        ("ملف التحية", "مشفّر" if paths.encrypted_path(paths.GREETING_WAV).exists() else "غير مشفّر"),
        ("الإعدادات", str(paths.CONFIG_FILE)),
        ("النموذج والمحرك", f"{_folder_size(paths.MODELS_DIR) // (1024**2)} ميغابايت"),
        ("مفتاح التشفير", str(paths.KEY_FILE) if paths.KEY_FILE.exists() else "غير موجود"),
        ("حجم البيانات الصوتية", f"{(_folder_size(paths.VOICES_DIR) + _folder_size(paths.GREETINGS_DIR) + _folder_size(paths.REMINDERS_DIR)) // 1024} كيلوبايت"),
    ]
