#!/usr/bin/env python3
"""التعرّف على الكلام محلياً عبر Vosk (يعمل داخل بيئة المحرك)."""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print(json.dumps({"error": "الاستخدام: stt_worker.py model_dir audio.wav"}, ensure_ascii=False))
        return 2
    model_dir = Path(sys.argv[1])
    wav_path = Path(sys.argv[2])
    if not model_dir.exists() or not wav_path.exists():
        print(json.dumps({"error": "النموذج أو الملف غير موجود"}, ensure_ascii=False))
        return 2
    try:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)
        model = Model(str(model_dir))
        with wave.open(str(wav_path), "rb") as reader:
            if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
                print(json.dumps({"error": "ملف الصوت يجب أن يكون mono PCM16"}, ensure_ascii=False))
                return 2
            recognizer = KaldiRecognizer(model, reader.getframerate())
            recognizer.SetWords(False)
            while True:
                data = reader.readframes(4000)
                if not data:
                    break
                recognizer.AcceptWaveform(data)
        result = json.loads(recognizer.FinalResult())
        print(json.dumps({"text": result.get("text", "")}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
