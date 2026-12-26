"""تسجيل الصوت من الميكروفون وتشغيل الملفات الصوتية عبر PipeWire/ALSA."""

from __future__ import annotations

import array
import math
import os
import shutil
import signal
import subprocess
import sys
import time
import wave
from dataclasses import dataclass
from pathlib import Path

SAMPLE_RATE = 24000
CHANNELS = 1
SAMPLE_WIDTH = 2
BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH


class AudioError(RuntimeError):
    pass


# ----------------------------------------------------------------------
# اكتشاف الأدوات المتاحة
# ----------------------------------------------------------------------
def detect_recorder() -> str | None:
    for name in ("pw-record", "arecord", "gst-launch-1.0"):
        if shutil.which(name):
            return name
    return None


def detect_player() -> str | None:
    for name in ("pw-play", "paplay", "gst-launch-1.0", "ffplay", "aplay"):
        if shutil.which(name):
            return name
    return None


def recorder_install_hint() -> str:
    return (
        "لم أجد أداة تسجيل صوت متوافقة. ثبّت إحدى الحزم التالية:\n"
        "sudo apt install pipewire-bin    (pw-record)\n"
        "أو: sudo apt install alsa-utils    (arecord)"
    )


# ----------------------------------------------------------------------
# التشغيل
# ----------------------------------------------------------------------
def _player_command(path: Path, volume: int) -> list[str] | None:
    volume = max(0, min(100, int(volume)))
    backend = detect_player()
    if backend == "pw-play":
        return ["pw-play", "--volume", f"{volume / 100:.2f}", str(path)]
    if backend == "paplay":
        return ["paplay", f"--volume={int(round(volume / 100 * 65536))}", str(path)]
    if backend == "gst-launch-1.0":
        return [
            "gst-launch-1.0",
            "-q",
            "playbin",
            f"uri={path.resolve().as_uri()}",
            f"volume={volume / 100:.2f}",
        ]
    if backend == "ffplay":
        return [
            "ffplay",
            "-nodisp",
            "-autoexit",
            "-loglevel",
            "quiet",
            "-volume",
            str(volume),
            str(path),
        ]
    if backend == "aplay":
        return ["aplay", "-q", str(path)]
    return None


def play_file(
    path: Path | str,
    volume: int = 80,
    *,
    blocking: bool = False,
    timeout: float | None = None,
) -> subprocess.Popen | bool:
    """يشغّل ملفاً صوتياً. يعيد العملية (غير حاجز) أو نجاح التشغيل (حاجز)."""
    path = Path(path)
    if not path.exists():
        raise AudioError(f"الملف الصوتي غير موجود: {path}")
    command = _player_command(path, volume)
    if command is None:
        raise AudioError(
            "لم أجد أداة تشغيل صوت متوافقة. ثبّت: sudo apt install pipewire-bin"
        )
    if blocking:
        try:
            result = subprocess.run(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, OSError):
            return False
    return subprocess.Popen(
        command,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        try:
            process.terminate()
        except OSError:
            return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def audio_socket_path() -> Path | None:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        for relative in (Path("pulse") / "native", Path("pipewire-0")):
            candidate = Path(runtime) / relative
            if candidate.exists():
                return candidate
    fallback = Path(f"/run/user/{os.getuid()}/pulse/native")
    if fallback.exists():
        return fallback
    fallback = Path(f"/run/user/{os.getuid()}/pipewire-0")
    return fallback if fallback.exists() else None


def wait_for_audio_server(timeout: float = 45.0) -> bool:
    """ينتظر ظهور مقبس خادم الصوت بعد تسجيل الدخول."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if audio_socket_path() is not None:
            return True
        time.sleep(0.5)
    return audio_socket_path() is not None


# ----------------------------------------------------------------------
# قراءة معلومات WAV
# ----------------------------------------------------------------------
def wav_duration(path: Path | str) -> float:
    try:
        with wave.open(str(path), "rb") as reader:
            rate = reader.getframerate() or SAMPLE_RATE
            return reader.getnframes() / float(rate)
    except (OSError, wave.Error, EOFError):
        return 0.0


def format_seconds(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


# ----------------------------------------------------------------------
# التسجيل
# ----------------------------------------------------------------------
@dataclass
class Recording:
    path: Path
    duration: float
    peak: float
    rms: float


def _samples_from_bytes(data: bytes) -> array.array:
    samples = array.array("h")
    samples.frombytes(data[: len(data) // 2 * 2])
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


class Recorder:
    """يسجّل PCM أحادي 24kHz بصيغة s16 ثم يغلفه في ملف WAV."""

    def __init__(self, work_dir: Path) -> None:
        self.work_dir = Path(work_dir)
        self.backend = detect_recorder()
        if self.backend is None:
            raise AudioError(recorder_install_hint())
        self.proc: subprocess.Popen | None = None
        # pw-record يكتب WAV جاهزاً، بينما arecord/gstreamer يكتبان PCM خاماً
        self._capture_is_wav = self.backend == "pw-record"
        self._data_offset = 0
        self.capture_path: Path | None = None
        self.wav_path: Path | None = None
        self.err_path: Path | None = None
        self.started_at = 0.0
        self._offset = 0
        self._err_file = None

    # ------------------------------------------------------------------
    def _command(self) -> list[str]:
        assert self.capture_path is not None
        if self.backend == "pw-record":
            return [
                "pw-record",
                "--rate",
                str(SAMPLE_RATE),
                "--channels",
                str(CHANNELS),
                "--format",
                "s16",
                str(self.capture_path),
            ]
        if self.backend == "arecord":
            return [
                "arecord",
                "-q",
                "-t",
                "raw",
                "-f",
                "S16_LE",
                "-r",
                str(SAMPLE_RATE),
                "-c",
                str(CHANNELS),
                str(self.capture_path),
            ]
        return [
            "gst-launch-1.0",
            "-q",
            "-e",
            "autoaudiosrc",
            "!",
            "audioconvert",
            "!",
            "audioresample",
            "!",
            f"audio/x-raw,format=S16LE,rate={SAMPLE_RATE},channels={CHANNELS}",
            "!",
            "filesink",
            f"location={self.capture_path}",
        ]

    # ------------------------------------------------------------------
    def start(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = self.work_dir / f"rec-{stamp}-{os.getpid()}"
        suffix = ".capture.wav" if self._capture_is_wav else ".raw"
        self.capture_path = base.with_suffix(suffix)
        self.wav_path = base.with_suffix(".wav")
        self.err_path = base.with_suffix(".log")
        self._err_file = open(self.err_path, "wb")
        try:
            self.proc = subprocess.Popen(
                self._command(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=self._err_file,
                start_new_session=True,
            )
        except OSError as exc:
            self._close_err()
            raise AudioError(f"تعذّر بدء التسجيل: {exc}") from exc

        time.sleep(0.4)
        if self.proc.poll() is not None:
            tail = self._read_err()
            self._close_err()
            raise AudioError("تعذّر فتح الميكروفون." + (f"\n{tail}" if tail else ""))

        if self._capture_is_wav:
            self._data_offset = _wav_data_offset(self.capture_path)
        self.started_at = time.monotonic()
        self._offset = 0

    # ------------------------------------------------------------------
    def elapsed(self) -> float:
        if not self.started_at:
            return 0.0
        return max(0.0, time.monotonic() - self.started_at)

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def level(self) -> float:
        """مستوى الصوت اللحظي (0..1) من البيانات المكتوبة حديثاً."""
        if self.capture_path is None:
            return 0.0
        if self._capture_is_wav and self._data_offset == 0:
            self._data_offset = _wav_data_offset(self.capture_path)
        start = self._data_offset
        try:
            size = self.capture_path.stat().st_size
        except OSError:
            return 0.0
        available = size - start - self._offset
        if available <= 0:
            return 0.0
        try:
            with open(self.capture_path, "rb") as handle:
                handle.seek(start + self._offset)
                chunk = handle.read(min(9600, available))
        except OSError:
            return 0.0
        self._offset += len(chunk)
        samples = _samples_from_bytes(chunk)
        if not samples:
            return 0.0
        peak = max(max(samples), -min(samples))
        return min(1.0, peak / 32768.0)

    # ------------------------------------------------------------------
    def _read_err(self) -> str:
        if self.err_path is None:
            return ""
        try:
            data = self.err_path.read_bytes()
        except OSError:
            return ""
        return data.decode("utf-8", "replace").strip()[-1200:]

    def _close_err(self) -> None:
        if self._err_file is not None:
            try:
                self._err_file.close()
            except OSError:
                pass
            self._err_file = None

    def _stop_process(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                    try:
                        self.proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        self._close_err()

    # ------------------------------------------------------------------
    def stop(self) -> Recording:
        if self.proc is None or self.capture_path is None or self.wav_path is None:
            raise AudioError("لا يوجد تسجيل جارٍ.")
        self._stop_process()

        if self._capture_is_wav and self._data_offset == 0:
            self._data_offset = _wav_data_offset(self.capture_path)
        offset = self._data_offset if self._capture_is_wav else 0
        try:
            size = self.capture_path.stat().st_size
        except OSError:
            size = 0
        pcm_bytes = max(0, size - offset)
        if pcm_bytes < BYTES_PER_SECOND // 4:
            tail = self._read_err()
            self._cleanup()
            raise AudioError("لم يُسجَّل أي صوت." + (f"\n{tail}" if tail else ""))

        duration = pcm_bytes / BYTES_PER_SECOND
        peak, rms = _analyze_pcm(self.capture_path, offset)
        self._wrap_wav(self.capture_path, self.wav_path, offset)
        result = Recording(path=self.wav_path, duration=duration, peak=peak, rms=rms)
        try:
            self.capture_path.unlink()
        except OSError:
            pass
        if self.err_path:
            try:
                self.err_path.unlink()
            except OSError:
                pass
        self.proc = None
        return result

    def _wrap_wav(self, source: Path, wav_path: Path, offset: int = 0) -> None:
        with wave.open(str(wav_path), "wb") as writer:
            writer.setnchannels(CHANNELS)
            writer.setsampwidth(SAMPLE_WIDTH)
            writer.setframerate(SAMPLE_RATE)
            with open(source, "rb") as raw:
                raw.seek(offset)
                while True:
                    chunk = raw.read(1 << 20)
                    if not chunk:
                        break
                    writer.writeframes(chunk[: len(chunk) // 2 * 2])

    def _cleanup(self) -> None:
        for path in (self.capture_path, self.wav_path, self.err_path):
            if path is not None:
                try:
                    path.unlink()
                except OSError:
                    pass

    def abort(self) -> None:
        """يوقف التسجيل ويتخلص من الملفات دون حفظ."""
        if self.proc is not None:
            self._stop_process()
        self._cleanup()
        self.proc = None


def _wav_data_offset(path: Path) -> int:
    """يعيد موضع أول بايت من بيانات PCM داخل ملف WAV (0 إن لم يكن WAV)."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(4096)
    except OSError:
        return 0
    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        return 0
    pos = 12
    while pos + 8 <= len(header):
        chunk_id = header[pos : pos + 4]
        chunk_size = int.from_bytes(header[pos + 4 : pos + 8], "little")
        if chunk_id == b"data":
            return pos + 8
        pos += 8 + chunk_size + (chunk_size & 1)
    return 0


def _analyze_pcm(path: Path, offset: int = 0) -> tuple[float, float]:
    """يحسب أعلى قيمة وجذر متوسط المربعات تقريبياً لبيانات PCM."""
    peak = 0
    total = 0.0
    count = 0
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            while True:
                chunk = handle.read(1 << 20)
                if not chunk:
                    break
                samples = _samples_from_bytes(chunk)
                if not samples:
                    continue
                current_peak = max(max(samples), -min(samples))
                if current_peak > peak:
                    peak = current_peak
                # عينة كل 4 قيم تكفي لتقدير مستوى الصوت بسرعة
                sparse = samples[::4]
                total += sum(float(value) * float(value) for value in sparse)
                count += len(sparse)
    except OSError:
        return 0.0, 0.0
    peak_f = min(1.0, peak / 32768.0)
    rms = math.sqrt(total / count) / 32768.0 if count else 0.0
    return peak_f, min(1.0, rms)
