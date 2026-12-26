"""تشغيل سكربت تثبيت محرك الصوت ومتابعة سجل التقدم."""

from __future__ import annotations

import os
import signal
import subprocess
import threading

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

import paths  # noqa: E402


class EngineJob:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------
    def start(self, *, on_line, on_done) -> None:
        paths.ensure_dirs()
        self._thread = threading.Thread(
            target=self._run, args=(on_line, on_done), daemon=True
        )
        self._thread.start()

    # ------------------------------------------------------------------
    def cancel(self) -> None:
        self.cancelled = True
        proc = self.proc
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    proc.terminate()
                except OSError:
                    pass

    # ------------------------------------------------------------------
    def _run(self, on_line, on_done) -> None:
        env = os.environ.copy()
        env.update(
            {
                "KAI_DATA_HOME": str(paths.DATA_HOME),
                "KAI_VENV": str(paths.VENV_DIR),
                "PYTHONUNBUFFERED": "1",
            }
        )
        script = paths.ENGINE_SETUP_SCRIPT
        if not script.exists():
            GLib.idle_add(on_line, f"ملف التثبيت غير موجود: {script}")
            GLib.idle_add(on_done, -1)
            return

        return_code = -1
        try:
            self.proc = subprocess.Popen(
                ["bash", str(script)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=env,
                start_new_session=True,
            )
            if self.cancelled:
                self.cancel()
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                if line.strip():
                    GLib.idle_add(on_line, line.rstrip())
            return_code = self.proc.wait()
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(on_line, f"خطأ: {exc}")
        finally:
            if self.cancelled:
                return_code = -2

        GLib.idle_add(on_done, return_code)
