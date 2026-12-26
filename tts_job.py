"""تشغيل عامل توليد الكلام في الخلفية مع بث مراحل التقدم إلى الواجهة."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib  # noqa: E402

import audio  # noqa: E402
import paths  # noqa: E402
import security  # noqa: E402


class TTSJob:
    def __init__(
        self,
        text: str,
        language: str,
        speaker_wav: Path,
        out_path: Path,
        *,
        voice_stamp: str = "",
        options: dict | None = None,
        offline: bool = True,
        synthesis_text: str | None = None,
        open_voice: str = "",
    ) -> None:
        self.text = text
        self.synthesis_text = synthesis_text if synthesis_text is not None else text
        self.language = language
        self.speaker_wav = Path(speaker_wav)
        self.out_path = Path(out_path)
        self.voice_stamp = voice_stamp
        self.options = dict(options or {})
        self.offline = offline
        self.open_voice = open_voice

        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self._thread: threading.Thread | None = None
        self._job_file: Path | None = None
        self._duration = 0.0
        self._error_message = ""
        self._tail: deque[str] = deque(maxlen=120)
        self.log_path = paths.LOG_DIR / "tts.log"

    # ------------------------------------------------------------------
    def start(self, *, on_stage, on_done, on_error, on_cancelled) -> None:
        paths.ensure_dirs()
        self._job_file = paths.TMP_DIR / f"tts-job-{int(time.time() * 1000)}-{os.getpid()}.json"
        payload = {
            "text": self.synthesis_text,
            "language": self.language,
            "speaker_wav": str(self.speaker_wav),
            "out_path": str(self.out_path),
            "open_voice": self.open_voice,
        }
        payload.update(self.options)
        self._job_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._thread = threading.Thread(
            target=self._run,
            args=(on_stage, on_done, on_error, on_cancelled),
            daemon=True,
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
    def _run(self, on_stage, on_done, on_error, on_cancelled) -> None:
        if self.cancelled:
            GLib.idle_add(on_cancelled)
            self._cleanup_job_file()
            return

        # نمنع الشبكة فقط بعد تنزيل نموذج XTTS مرة واحدة،
        # وإلا فشل أول توليد لأنه لم يستطع تنزيل النموذج.
        sealed = self.offline and paths.xtts_ready()
        env = os.environ.copy()
        env.update(
            {
                "COQUI_TOS_AGREED": "1",
                "TTS_HOME": str(paths.MODELS_DIR / "tts"),
                "HF_HOME": str(paths.MODELS_DIR / "hf"),
                "TOKENIZERS_PARALLELISM": "false",
                "PYTHONUNBUFFERED": "1",
            }
        )
        if sealed:
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
        command = [
            str(paths.venv_python()),
            str(paths.TTS_WORKER),
            str(self._job_file),
        ]
        if sealed and security.offline_supported():
            command = security.offline_prefix() + command

        return_code = -1
        try:
            with self.log_path.open("a", encoding="utf-8") as log:
                log.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} | "
                    f"lang={self.language} chars={len(self.text)} | "
                    f"voice={self.speaker_wav.name} ===\n"
                )
                log.flush()
                self.proc = subprocess.Popen(
                    command,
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
                    log.write(line)
                    log.flush()
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if stripped.startswith("{"):
                        try:
                            event = json.loads(stripped)
                        except ValueError:
                            self._tail.append(stripped)
                            continue
                        stage = event.get("stage")
                        if stage == "done":
                            try:
                                self._duration = float(event.get("duration", 0.0))
                            except (TypeError, ValueError):
                                self._duration = 0.0
                        elif stage == "error":
                            self._error_message = str(event.get("message") or "")
                        if stage in ("loading", "synthesizing", "done"):
                            GLib.idle_add(on_stage, stage, event)
                    else:
                        self._tail.append(stripped)
                return_code = self.proc.wait()
        except Exception as exc:  # noqa: BLE001 - نريد إظهار أي خطأ للمستخدم
            self._error_message = str(exc) or exc.__class__.__name__
            self._tail.append(self._error_message)
            return_code = -1
        finally:
            self._cleanup_job_file()

        if self.cancelled:
            self._remove_output()
            GLib.idle_add(on_cancelled)
            return

        if return_code == 0 and self.out_path.exists():
            if self._duration <= 0:
                self._duration = audio.wav_duration(self.out_path)
            GLib.idle_add(on_done, self._duration)
            return

        self._remove_output()
        tail = "\n".join(self._tail)
        message = self._error_message or f"فشل عامل التوليد (رمز الخروج {return_code})."
        GLib.idle_add(on_error, message, tail)

    # ------------------------------------------------------------------
    def _remove_output(self) -> None:
        try:
            if self.out_path.exists():
                self.out_path.unlink()
        except OSError:
            pass

    def _cleanup_job_file(self) -> None:
        if self._job_file is not None:
            try:
                self._job_file.unlink()
            except OSError:
                pass
            self._job_file = None
