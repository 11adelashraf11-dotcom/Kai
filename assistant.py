#!/usr/bin/env python3
"""المساعد الصوتي: قراءة نصوص وملفات، تلخيصها، والاستماع إليها بصوت المستخدم."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import audio  # noqa: E402
import paths  # noqa: E402
import rules  # noqa: E402
import security  # noqa: E402
import textproc  # noqa: E402
import voicepack  # noqa: E402
from config import Config  # noqa: E402


def _reference(config: Config) -> Path | None:
    plain = security.ensure_plain(config.reference_path())
    return plain


def synthesize(
    text: str,
    config: Config,
    out_path: Path,
    *,
    summarize: bool = False,
    on_stage=None,
) -> tuple[bool, str, float]:
    """يولّد الصوت باستخدام عامل المحرك. يعيد (نجاح، رسالة، مدة)."""
    text = text.strip()
    if not text:
        return False, "النص فارغ", 0.0
    if summarize:
        text = textproc.summarize(text)
    prepared = textproc.prepare(text, config)
    language = (
        textproc.detect_language(prepared)
        if config.language == "auto"
        else config.language
    )
    open_id = voicepack.pick_voice(
        prepared, language, config.open_voice_ar, config.open_voice_en
    )
    speaker = None if open_id else _reference(config)
    if open_id:
        if not voicepack.is_downloaded(open_id):
            return False, "الصوت البديل غير منزّل. نزّله من صفحة الأصوات.", 0.0
        if voicepack.missing_deps(open_id):
            return False, "حزم محرك الأصوات البديلة ناقصة. فعّلها من صفحة الأصوات.", 0.0
    elif speaker is None:
        return False, "لا يوجد تسجيل صوتي محفوظ. سجّل صوتك أولاً.", 0.0
    if not paths.engine_ready():
        return False, "محرك الصوت غير مثبّت.", 0.0

    paths.ensure_dirs()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    job_path = paths.TMP_DIR / f"say-{os.getpid()}-{int(time.time() * 1000)}.json"
    job = {
        "text": prepared,
        "language": language,
        "speaker_wav": str(speaker or ""),
        "out_path": str(out_path),
        "open_voice": open_id,
        "style": config.style,
        "speed": config.speed,
        "pitch": config.pitch,
        "diacritize": config.diacritize,
    }
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    sealed = paths.xtts_ready()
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
    command = [str(paths.venv_python()), str(paths.TTS_WORKER), str(job_path)]
    if sealed and security.offline_supported():
        command = security.offline_prefix() + command
    duration = 0.0
    error = ""
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=env,
            start_new_session=True,
        )
        assert process.stdout is not None
        for line in process.stdout:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("{"):
                try:
                    event = json.loads(stripped)
                except ValueError:
                    continue
                stage = event.get("stage")
                if on_stage:
                    on_stage(stage, event)
                if stage == "done":
                    duration = float(event.get("duration", 0.0) or 0.0)
                elif stage == "error":
                    error = str(event.get("message", ""))
        code = process.wait()
    except Exception as exc:  # noqa: BLE001
        return False, str(exc), 0.0
    finally:
        try:
            job_path.unlink()
        except OSError:
            pass
    if code != 0 or not out_path.exists():
        return False, error or f"فشل التوليد (رمز {code}).", 0.0
    if duration <= 0:
        duration = audio.wav_duration(out_path)
    return True, "", duration


def speak(
    text: str,
    config: Config | None = None,
    *,
    summarize: bool = False,
) -> tuple[bool, str]:
    config = config or Config.load()
    out_path = paths.TMP_DIR / f"say-{int(time.time())}.wav"
    ok, message, duration = synthesize(text, config, out_path, summarize=summarize)
    if not ok:
        return False, message
    try:
        audio.play_file(
            out_path,
            config.effective_volume(),
            blocking=True,
            timeout=max(30.0, duration + 30.0),
        )
    finally:
        try:
            out_path.unlink()
        except OSError:
            pass
    return True, ""


def read_file(path: Path, config: Config, *, summarize: bool = True) -> tuple[bool, str]:
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"تعذّر قراءة الملف: {exc}"
    return speak(text, config, summarize=summarize and len(text) > 700)


def main() -> int:
    parser = argparse.ArgumentParser(description="اقرأ نصاً بصوتك المستنسخ")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--text", "-t", default="")
    group.add_argument("--file", "-f", default="")
    group.add_argument("--summary", action="store_true")
    group.add_argument("--clipboard", action="store_true")
    parser.add_argument("--summarize", action="store_true")
    parser.add_argument("--no-play", action="store_true")
    parser.add_argument("--out", default="")
    args = parser.parse_args()

    config = Config.load()
    if args.summary:
        text = rules.daily_summary(config)
    elif args.clipboard:
        try:
            text = subprocess.run(
                ["xclip", "-selection", "clipboard", "-o"],
                capture_output=True, text=True, timeout=5,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"تعذّر قراءة الحافظة: {exc}", file=sys.stderr)
            return 1
    elif args.file:
        try:
            text = Path(args.file).expanduser().read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"تعذّر قراءة الملف: {exc}", file=sys.stderr)
            return 1
    else:
        text = args.text
    if not text.strip():
        parser.error("لا يوجد نص لقراءته.")

    if args.out:
        ok, message, duration = synthesize(
            text, config, Path(args.out).expanduser(), summarize=args.summarize
        )
        if not ok:
            print(f"خطأ: {message}", file=sys.stderr)
            return 1
        print(f"تم إنشاء الملف: {args.out} ({duration:.1f} ثانية)")
        return 0

    if args.summarize:
        print(textproc.summarize(text))
    if args.no_play:
        print(textproc.prepare(text, config))
        return 0
    ok, message = speak(text, config, summarize=args.summarize)
    if not ok:
        print(f"خطأ: {message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
