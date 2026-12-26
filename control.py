#!/usr/bin/env python3
"""عميل أوامر خفيف للتحدث مع عامل صوتي (daemon) عبر مقبس محلي."""

from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import paths  # noqa: E402


def send(command: str, arg: str = "") -> dict:
    payload = json.dumps({"command": command, "arg": arg}, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(str(paths.CONTROL_SOCKET))
            client.sendall(payload)
            data = client.recv(65536)
        if not data:
            return {"ok": False, "error": "لا يوجد رد من العامل الصوتي"}
        return json.loads(data.decode("utf-8", "replace").strip() or "{}")
    except FileNotFoundError:
        return {
            "ok": False,
            "error": "العامل الصوتي Kai غير مشغّل — شغّله بالأمر: kai-login --daemon",
        }
    except (ConnectionRefusedError, TimeoutError):
        return {"ok": False, "error": "تعذّر الاتصال بعامل Kai — قد يكون مشغولاً أو متوقفاً."}
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}


def main() -> int:
    parser = argparse.ArgumentParser(description="التحكم في Kai")
    parser.add_argument(
        "command", nargs="?", default="status",
        choices=[
            "play", "event", "stop", "reload", "quit", "status", "summary",
            "agent-status", "agent-start", "agent-stop", "agent-restart",
            "talk", "ask", "inbox", "hub-reload",
        ],
    )
    parser.add_argument("arg", nargs="?", default="")
    args = parser.parse_args()
    result = send(args.command, args.arg)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
