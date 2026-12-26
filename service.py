"""إدارة عامل صوتي كخدمة systemd للمستخدم، مع XDG Autostart كبديل."""

from __future__ import annotations

import subprocess

import paths

SERVICE_NAME = f"{paths.APP_SLUG}-daemon.service"


def _unit_exec(path) -> str:
    value = str(path).replace("%", "%%")
    if any(ch in value for ch in ' \t"\'\\'):
        value = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{value}"'
    return value


def systemd_available() -> bool:
    import os

    if os.environ.get("KAI_DISABLE_SYSTEMD") or os.environ.get("SAWTI_DISABLE_SYSTEMD"):
        return False
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show-environment"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def unit_text() -> str:
    launcher = paths.login_launcher()
    return "\n".join(
        [
            "[Unit]",
            "Description=Kai local voice agent daemon",
            "Documentation=file://" + str(paths.DATA_HOME / "app" / "README.md"),
            "After=pipewire.service wireplumber.service graphical-session.target",
            "PartOf=graphical-session.target",
            "",
            "[Service]",
            "Type=simple",
            f"Environment=KAI_DATA_HOME={_unit_exec(paths.DATA_HOME)}",
            f"ExecStart={_unit_exec(launcher)} --daemon",
            "Restart=on-failure",
            "RestartSec=5",
            "TimeoutStopSec=10",
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
    )


def _systemctl(*args: str, timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["systemctl", "--user", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def write_unit() -> None:
    paths.SYSTEMD_SERVICE.parent.mkdir(parents=True, exist_ok=True)
    paths.SYSTEMD_SERVICE.write_text(unit_text(), encoding="utf-8")


def install(enabled: bool = True) -> bool:
    if not systemd_available():
        return False
    try:
        write_unit()
        _systemctl("daemon-reload")
        if enabled:
            result = _systemctl("enable", "--now", SERVICE_NAME)
            return result.returncode == 0
        _systemctl("disable", "--now", SERVICE_NAME)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def uninstall() -> None:
    if systemd_available():
        try:
            _systemctl("disable", "--now", SERVICE_NAME)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        paths.SYSTEMD_SERVICE.unlink()
    except OSError:
        pass
    if systemd_available():
        try:
            _systemctl("daemon-reload")
        except (OSError, subprocess.SubprocessError):
            pass


def is_enabled() -> bool:
    if not systemd_available():
        return False
    try:
        result = _systemctl("is-enabled", SERVICE_NAME, timeout=5)
        return result.returncode == 0 and result.stdout.strip() == "enabled"
    except (OSError, subprocess.SubprocessError):
        return False


def is_active() -> bool:
    if not systemd_available():
        return False
    try:
        result = _systemctl("is-active", SERVICE_NAME, timeout=5)
        return result.returncode == 0 and result.stdout.strip() == "active"
    except (OSError, subprocess.SubprocessError):
        return False


def start() -> bool:
    if not systemd_available():
        return False
    try:
        write_unit()
        _systemctl("daemon-reload")
        return _systemctl("start", SERVICE_NAME).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def stop() -> None:
    if not systemd_available():
        return
    try:
        _systemctl("stop", SERVICE_NAME)
    except (OSError, subprocess.SubprocessError):
        pass
