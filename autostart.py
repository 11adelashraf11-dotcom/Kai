"""إدارة تشغيل التحية تلقائياً عند تسجيل الدخول (XDG Autostart)."""

from __future__ import annotations

import os
from pathlib import Path

import paths

_RESERVED = set(' \t\n"\'\\><~|&;$*?#()`')


def _quote_exec(path: Path) -> str:
    value = str(path)
    if any(ch in _RESERVED for ch in value):
        value = value.replace("\\", "\\\\").replace('"', '\\"')
        value = value.replace("`", "\\`").replace("$", "\\$")
        return f'"{value}"'
    return value


def desktop_entry() -> str:
    launcher = paths.login_launcher()
    return "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Name=Kai — الوكيل الصوتي المحلي",
            "Comment=كلمة تنبيه صوتية، تحية الدخول، وتذكيرات — كلها محلية",
            f"Exec={_quote_exec(launcher)} --login",
            "Icon=kai",
            "Terminal=false",
            "NoDisplay=true",
            "StartupNotify=false",
            "X-GNOME-Autostart-enabled=true",
            "",
        ]
    )


def set_enabled(enabled: bool) -> None:
    target = paths.AUTOSTART_FILE
    if enabled:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(desktop_entry(), encoding="utf-8")
        os.replace(tmp, target)
        return
    try:
        target.unlink()
    except FileNotFoundError:
        pass


def is_enabled() -> bool:
    try:
        content = paths.AUTOSTART_FILE.read_text(encoding="utf-8")
    except OSError:
        return False
    return "Hidden=true" not in content


def sync(enabled: bool) -> str:
    """يجعل تشغيل التحية عند الدخول مطابقاً للإعداد. يعيد الوضع المستخدم."""
    if enabled:
        current = ""
        try:
            current = paths.AUTOSTART_FILE.read_text(encoding="utf-8")
        except OSError:
            pass
        if str(paths.login_launcher()) not in current or "--login" not in current:
            set_enabled(True)
        return "autostart"
    set_enabled(False)
    return "disabled"
