"""وكيل Kai الدائم: كلمة تنبيه، استماع متدفق، وأوامر صوتية محلية.

يعمل داخل عامل الخدمة (login_player) دون واجهة، ويستخدم Vosk محلياً. لا يرفع
أي صوت إلى الشبكة. الحالات: off / starting / idle / active / thinking / speaking.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import paths
import voicecmd

WAKE_WORKER = paths.APP_HOME / "app" / "wake_worker.py"
WAKE_SAMPLE_RATE = 16000
CHUNK_BYTES = 3200
SILENCE_SECONDS = 1.15

_STATE_LABELS = {
    "off": "متوقف",
    "starting": "جارٍ البدء",
    "idle": "أسمع كلمة التنبيه",
    "active": "أستمع إليك",
    "thinking": "أفكّر",
    "speaking": "أتحدّث",
    "error": "خطأ",
}


# ======================================================================
# تطبيع عربي ومطابقة كلمة التنبيه
# ======================================================================
_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640]")
_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize(text: str) -> str:
    text = _DIACRITICS.sub("", str(text or ""))
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    text = _NON_WORD.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def _compact(text: str) -> str:
    return normalize(text).replace(" ", "")


def wake_patterns(wake_word: str) -> list[str]:
    base = _compact(wake_word) or "كاي"
    patterns = {
        base,
        "يا" + base,
        "هيا" + base,
        "هاي" + base,
        "هي" + base,
        "ok" + base,
        "hey" + base,
        "hi" + base,
    }
    if base == "كاي":
        # أخطاء شائعة في تعرّف Vosk على «كاي».
        patterns.update({
            "ياكي", "هياكي", "هايكي", "كايي", "كايات",
            "كأي", "ياكأي", "هياكأي", "هاي كاي", "يا كاي",
            "قي", "ياقي", "كايه", "ياكايه",
        })
    elif base:
        # جرّب أيضاً صيغاً بدون همزة/مد شائعة.
        patterns.add("يا" + base)
    return sorted(patterns, key=len, reverse=True)


def find_phrase(text: str, patterns: list[str]) -> tuple[int, int] | None:
    """يعيد أول وآخر رمز يطابق عبارة، مع السماح بعبارة من كلمتين."""
    tokens = normalize(text).split()
    if not tokens:
        return None
    compact = [token.replace(" ", "") for token in tokens]
    for start in range(len(tokens)):
        joined = ""
        for end in range(start, min(start + 3, len(tokens))):
            joined += compact[end]
            if joined in patterns:
                return start, end
            if len(joined) > 24:
                break
    return None


def contains_stop(text: str, stop_word: str) -> bool:
    wanted = _compact(stop_word) or "توقف"
    compact = _compact(text)
    if not compact:
        return False
    candidates = {wanted, "توقف", "اوقف", "اسكت", "كفى", "stop", "enough"}
    if wanted == "توقف":
        candidates = {wanted, "اوقف", "اسكت", "كفى", "stop", "enough", "خلص", "انهي"}
    return any(candidate and candidate in compact for candidate in candidates)


def strip_wake(text: str, wake_word: str) -> str:
    """يحذف كلمة التنبيه من النص مع الحفاظ على بقية الكلمات كما نُطقت."""
    span = find_phrase(text, wake_patterns(wake_word))
    words = str(text or "").split()
    if span is None:
        return str(text or "").strip()
    start, end = span
    if end >= len(words):
        return ""
    return " ".join(words[end + 1 :]).strip(" ،,.!?؟؛:")


# ======================================================================
# أدوات مساعدة
# ======================================================================
def agent_available() -> bool:
    return voicecmd.find_model() is not None and voicecmd.vosk_installed()


def capture_command() -> list[str] | None:
    """يبني أمر التقاط PCM خاماً 16kHz أحادي من الميكروفون."""
    if shutil.which("parec"):
        return [
            "parec", "--format=s16le", "--rate=16000", "--channels=1",
            "--latency-msec=60", "--raw",
        ]
    if shutil.which("pw-cat"):
        return [
            "pw-cat", "--record", "--format=s16", "--rate=16000",
            "--channels=1", "-",
        ]
    if shutil.which("pw-record"):
        return [
            "pw-record", "--rate", "16000", "--channels", "1",
            "--format", "s16", "-",
        ]
    if shutil.which("arecord"):
        return ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", "16000", "-c", "1"]
    return None


def write_chime(path: Path | None = None) -> Path | None:
    """ينشئ نغمة تنبيه قصيرة وهادئة مرة واحدة."""
    target = path or paths.WAKE_CHIME
    try:
        if target.exists() and target.stat().st_size > 1000:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        rate = 24000
        notes = ((660.0, 0.10), (880.0, 0.16))
        frames = bytearray()
        for freq, seconds in notes:
            count = int(rate * seconds)
            for index in range(count):
                fade = min(1.0, index / (rate * 0.02), (count - index) / (rate * 0.05))
                value = int(9000 * fade * math.sin(2 * math.pi * freq * index / rate))
                frames += struct.pack("<h", value)
        tmp = target.with_suffix(".tmp.wav")
        with wave.open(str(tmp), "wb") as writer:
            writer.setnchannels(1)
            writer.setsampwidth(2)
            writer.setframerate(rate)
            writer.writeframes(bytes(frames))
        os.replace(tmp, target)
        return target
    except (OSError, wave.Error):
        return None


def read_state() -> dict:
    try:
        data = json.loads(paths.AGENT_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    updated = float(data.get("updated", 0) or 0)
    alive = (time.time() - updated) < 20 if updated else False
    data.setdefault("state", "off")
    data["alive"] = alive
    data["label"] = _STATE_LABELS.get(str(data.get("state", "off")), "متوقف")
    return data


def _write_state(state: str, **extra) -> dict:
    payload = {
        "state": state,
        "label": _STATE_LABELS.get(state, state),
        "updated": time.time(),
        "pid": os.getpid(),
        **extra,
    }
    try:
        paths.DATA_HOME.mkdir(parents=True, exist_ok=True)
        tmp = paths.AGENT_STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, paths.AGENT_STATE_FILE)
    except OSError:
        pass
    return payload


# ======================================================================
# الوكيل
# ======================================================================
class WakeAgent:
    """محرك الاستماع الدائم: يستيقظ بكلمة التنبيه ويتوقف بكلمة الإيقاف."""

    def __init__(
        self,
        *,
        on_state=None,
        on_wake=None,
        on_command=None,
        on_audio=None,
    ) -> None:
        self.on_state = on_state
        self.on_wake = on_wake
        self.on_command = on_command
        self.on_audio = on_audio
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._capture: subprocess.Popen | None = None
        self._worker: subprocess.Popen | None = None
        self._threads: list[threading.Thread] = []
        self._state = "off"
        self._active_until = 0.0
        self._last_voice = 0.0
        self._buffer = ""
        self._heard = ""
        self._reply = ""
        self._error = ""
        self._started_at = 0.0
        self._wake_partial = ""
        self._last_heartbeat = 0.0

    # ------------------------------------------------------------------
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def set_state(self, state: str, **extra) -> None:
        """تحديث الحالة من خارج المحرك (الوكيل يستخدمه أثناء التفكير والنطق)."""
        self._emit(state, **extra)

    def running(self) -> bool:
        with self._lock:
            return self._state not in ("off", "error") and any(
                thread.is_alive() for thread in self._threads
            )

    def _set_state(self, state: str, **extra) -> None:
        with self._lock:
            changed = state != self._state
            self._state = state
            payload = _write_state(state, **extra)
        if changed and self.on_state is not None:
            try:
                self.on_state(state, payload)
            except Exception:  # noqa: BLE001
                pass

    def _emit(self, state: str, **extra) -> None:
        with self._lock:
            self._state = state
            payload = _write_state(state, **extra)
        if self.on_state is not None:
            try:
                self.on_state(state, payload)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    def start(self) -> bool:
        with self._lock:
            if any(thread.is_alive() for thread in self._threads):
                return True
            self._stop.clear()
            self._buffer = ""
            self._error = ""
            self._heard = ""
            self._reply = ""
            self._wake_partial = ""
            self._started_at = time.time()

        if not agent_available():
            self._set_state("off", error="نموذج التعرّف غير مثبّت")
            return False
        capture = capture_command()
        if capture is None:
            self._set_state("error", error="لا توجد أداة التقاط صوت (parec/arecord)")
            return False
        model = voicecmd.find_model()
        python = paths.venv_python()
        if model is None or not python.exists():
            self._set_state("error", error="بيئة المحرك غير جاهزة")
            return False

        self._set_state("starting")
        try:
            self._capture = subprocess.Popen(
                capture,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._worker = subprocess.Popen(
                [str(python), "-u", str(WAKE_WORKER), str(model)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=False,
            )
        except OSError as exc:
            self._error = str(exc)
            self.stop()
            self._set_state("error", error=str(exc))
            return False

        self._threads = [
            threading.Thread(target=self._pump_audio, daemon=True, name="kai-audio"),
            threading.Thread(target=self._read_results, daemon=True, name="kai-stt"),
            threading.Thread(target=self._monitor, daemon=True, name="kai-monitor"),
            threading.Thread(target=self._heartbeat, daemon=True, name="kai-heartbeat"),
        ]
        for thread in self._threads:
            thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        for proc in (self._capture, self._worker):
            if proc is None:
                continue
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except OSError:
                    pass
        self._capture = None
        self._worker = None
        self._set_state("off")

    def pause(self) -> None:
        """يوقف الالتقاط مؤقتاً دون إغلاق العامل."""
        self.stop()

    # ------------------------------------------------------------------
    def _pump_audio(self) -> None:
        capture, worker = self._capture, self._worker
        if capture is None or worker is None or worker.stdin is None:
            return
        try:
            while not self._stop.is_set():
                data = capture.stdout.read(CHUNK_BYTES) if capture.stdout else b""
                if not data:
                    break
                if self.on_audio is not None:
                    try:
                        self.on_audio(_level(data))
                    except Exception:  # noqa: BLE001
                        pass
                worker.stdin.write(data)
                worker.stdin.flush()
        except (OSError, ValueError, BrokenPipeError):
            pass
        finally:
            try:
                if worker.stdin is not None:
                    worker.stdin.close()
            except OSError:
                pass

    def _read_results(self) -> None:
        worker = self._worker
        if worker is None or worker.stdout is None:
            return
        try:
            for raw in iter(worker.stdout.readline, b""):
                if self._stop.is_set():
                    break
                try:
                    payload = json.loads(raw.decode("utf-8", "replace").strip() or "{}")
                except ValueError:
                    continue
                if payload.get("error"):
                    self._error = str(payload["error"])
                    self._set_state("error", error=self._error)
                    continue
                if payload.get("ready"):
                    with self._lock:
                        self._state = "idle"
                        self._active_until = 0.0
                    self._emit("idle")
                    continue
                if "final" in payload:
                    self._on_text(str(payload.get("final", "")), final=True)
                elif "partial" in payload:
                    self._on_text(str(payload.get("partial", "")), final=False)
        except (OSError, ValueError):
            pass
        finally:
            if not self._stop.is_set():
                self._stop.set()
                self._emit("error", error=self._error or "انقطع محرك التعرّف")

    # ------------------------------------------------------------------
    def _on_text(self, text: str, *, final: bool) -> None:
        text = (text or "").strip()
        if not text:
            return
        config_word, stop_word, timeout = self._config()
        now = time.monotonic()
        with self._lock:
            active = self._state in ("active", "idle")
            if self._state == "idle":
                span = find_phrase(text, wake_patterns(config_word))
                if span is not None:
                    remainder = strip_wake(text, config_word)
                    self._state = "active"
                    self._active_until = now + timeout
                    self._last_voice = now
                    self._buffer = remainder
                    self._heard = text
                    self._reply = ""
                    self._wake_partial = normalize(text) if not final else ""
                    wake = True
                else:
                    wake = False
            else:
                wake = False

        if wake:
            self._emit("active", heard=text, wake=True)
            if self.on_wake is not None:
                try:
                    self.on_wake()
                except Exception:  # noqa: BLE001
                    pass
            if not remainder:
                return
            # إن جاء الأمر مع كلمة التنبيه ننتظر اكتماله عبر الصمت.
            return

        with self._lock:
            if self._state != "active":
                return
            self._last_voice = now
            self._active_until = now + timeout
            if final:
                if contains_stop(text, stop_word):
                    self._state = "idle"
                    self._buffer = ""
                    self._heard = ""
                    self._reply = ""
                    self._wake_partial = ""
                    stopped = True
                else:
                    # إن استيقظ الوكيل على نص جزئي ثم وصل النص النهائي لنفس
                    # الجملة، نستبدل المخزن بدل تكرار الأمر مرتين.
                    replace = False
                    if self._wake_partial:
                        norm = normalize(text)
                        replace = (
                            norm.startswith(self._wake_partial)
                            or self._wake_partial in norm
                            or self._wake_partial.startswith(norm)
                        )
                        self._wake_partial = ""
                    if replace:
                        remainder = strip_wake(text, config_word)
                        if remainder:
                            self._buffer = remainder
                    else:
                        self._buffer = (self._buffer + " " + text).strip()
                    self._heard = text
                    stopped = False
            else:
                stopped = False
                # نص جزئي: نعرضه فقط، ولا نكرره في المخزن.
                self._heard = text
        if stopped:
            self._emit("idle", heard="", reply="توقفت")
            if self.on_command is not None:
                try:
                    self.on_command("__stop__", "")
                except Exception:  # noqa: BLE001
                    pass

    def _monitor(self) -> None:
        while not self._stop.wait(0.15):
            now = time.monotonic()
            with self._lock:
                if self._state != "active":
                    continue
                silence = now - self._last_voice
                expired = now >= self._active_until
                command = self._buffer.strip()
                if command and silence >= SILENCE_SECONDS:
                    self._buffer = ""
                    self._last_voice = now
                    self._active_until = now + float(self._config()[2])
                    fire = command
                    expired_only = False
                elif expired and not command:
                    self._state = "idle"
                    self._heard = ""
                    self._wake_partial = ""
                    fire = ""
                    expired_only = True
                else:
                    fire = ""
                    expired_only = False
            if fire:
                self._run_command(fire)
            elif expired_only:
                self._emit("idle", heard="")

    def _heartbeat(self) -> None:
        """يكتب الحالة دورياً حتى لو كان الوكيل مشغولاً بالتفكير أو النطق."""
        while not self._stop.wait(4.0):
            with self._lock:
                state = self._state
                heard = self._heard
                reply = self._reply
            if state not in ("off", "error", "starting"):
                _write_state(state, heard=heard, reply=reply)

    def _run_command(self, text: str) -> None:
        self._emit("thinking", heard=text)
        reply = ""
        if self.on_command is not None:
            try:
                reply = str(self.on_command(text, "voice") or "")
            except Exception as exc:  # noqa: BLE001
                reply = f"تعذّر تنفيذ الطلب: {exc}"
        self._reply = reply
        with self._lock:
            if self._state == "thinking":
                self._state = "active"
                self._last_voice = time.monotonic()
        self._emit("active", heard=text, reply=reply)

    # ------------------------------------------------------------------
    def _config(self) -> tuple[str, str, int]:
        try:
            from config import Config  # استيراد مؤجل لتفادي الدوران

            config = Config.load()
            return config.wake_word, config.wake_stop_word, int(config.wake_timeout)
        except Exception:  # noqa: BLE001
            return "كاي", "توقف", 25


def _level(data: bytes) -> float:
    """مستوى تقريبي 0..1 من PCM s16le."""
    if len(data) < 4:
        return 0.0
    total = 0.0
    count = 0
    for (value,) in struct.iter_unpack("<h", data[: len(data) // 2 * 2]):
        total += value * value
        count += 1
    if not count:
        return 0.0
    rms = math.sqrt(total / count) / 32768.0
    return max(0.0, min(1.0, rms * 3.2))


# ======================================================================
# تشغيل مستقل للتشخيص: python agent.py --status / --listen
# ======================================================================
def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="وكيل Kai الصوتي")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--listen", action="store_true")
    args = parser.parse_args()
    if args.status:
        print(json.dumps(read_state(), ensure_ascii=False))
        return 0
    if args.listen:
        paths.ensure_dirs()
        agent = WakeAgent(
            on_state=lambda state, payload: print(state, payload.get("heard", "")),
            on_command=lambda text, source: print("COMMAND:", text) or "",
        )
        if not agent.start():
            print("تعذّر بدء الوكيل — تأكد من تثبيت Vosk والنموذج.", file=sys.stderr)
            return 1
        print("أسمع كلمة التنبيه… Ctrl+C للإيقاف")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            agent.stop()
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
