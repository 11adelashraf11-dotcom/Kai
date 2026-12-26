#!/usr/bin/env bash
# فحص دخاني حيّ للعامل الدائم: المقبس، الأوامر، الويبهوك، والوارد.
# يعمل على نسخة معزولة تماماً في مجلد مؤقت. يتطلب PipeWire غير ضروري هنا.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-/usr/bin/python3}"
BASE="$(mktemp -d "${TMPDIR:-/tmp}/kai-daemon-smoke.XXXXXX")"
TOKEN="smoke-$(date +%s)-$$"
PORT="$("$PYTHON" - <<'PY'
import socket
sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1])
sock.close()
PY
)"
mkdir -p "$BASE/config" "$BASE/data" "$BASE/run"
cat > "$BASE/config/config.json" <<JSON
{
  "onboarding_done": true,
  "wake_enabled": false,
  "wake_autostart": false,
  "autostart": false,
  "greeting_enabled": false,
  "hub_enabled": true,
  "hub_webhook_enabled": true,
  "hub_webhook_port": $PORT,
  "hub_webhook_token": "$TOKEN",
  "hub_rate_limit": 12
}
JSON

export KAI_CONFIG_DIR="$BASE/config"
export KAI_DATA_HOME="$BASE/data"
export XDG_RUNTIME_DIR="$BASE/run"

DAEMON_PID=""
cleanup() {
  if [ -n "$DAEMON_PID" ]; then
    kill "$DAEMON_PID" 2>/dev/null || true
    wait "$DAEMON_PID" 2>/dev/null || true
  fi
  if [ "${KAI_SMOKE_KEEP:-0}" = "1" ]; then
    echo "KAI_SMOKE_KEEP=1 — kept $BASE"
  else
    rm -rf "$BASE"
  fi
}
trap cleanup EXIT

"$PYTHON" "$ROOT/app/login_player.py" --daemon > "$BASE/daemon.log" 2>&1 &
DAEMON_PID=$!

for _ in $(seq 1 80); do
  if [ -S "$BASE/run/kai/control.sock" ]; then break; fi
  sleep 0.25
done

if [ ! -S "$BASE/run/kai/control.sock" ]; then
  echo "FAIL لم يبدأ مقبس العامل"
  tail -40 "$BASE/daemon.log"
  exit 1
fi

"$PYTHON" - "$ROOT" "$BASE" "$PORT" "$TOKEN" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

root, base, port, token = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
sys.path.insert(0, str(Path(root) / "app"))
import control  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + ((" — " + str(detail)) if detail and not condition else ""))
    if not condition:
        failures.append(name)


status = control.send("status")
check("المقبس يستجيب", status.get("ok") is True, status)
agent = control.send("agent-status")
check("حالة الوكيل تُقرأ", agent.get("ok") is True, agent)
reload_result = control.send("hub-reload")
check("إعادة تحميل المركز", reload_result.get("ok") is True, reload_result)
check("الويبهوك يعمل", reload_result.get("webhook") is True, reload_result)

payload = {
    "event": "messages.upsert",
    "data": {
        "key": {
            "remoteJid": "201234567890@s.whatsapp.net",
            "fromMe": False,
            "id": f"SMOKE-{time.time_ns()}",
        },
        "pushName": "مختبر",
        "message": {"conversation": "رسالة فحص حي"},
    },
}


def post(path):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


code, _body = post("/webhook/evolution")
check("رفض الويبهوك بلا رمز", code == 401, code)
code, body = post(f"/webhook/evolution?token={token}")
check("قبول الويبهوك الموثّق", code == 200 and body.get("accepted") == 1, body)
code, body = post(f"/webhook/evolution?token={token}")
check("منع تكرار الويبهوك", code == 200 and body.get("accepted") == 0, body)
inbox = control.send("inbox")
check(
    "وصول الرسالة إلى الوارد",
    inbox.get("ok") is True and any(m.get("text") == "رسالة فحص حي" for m in inbox.get("messages", [])),
    inbox,
)

print("DAEMON_SMOKE_RESULT", "FAIL" if failures else "OK", len(failures), "fail")
sys.exit(1 if failures else 0)
PY
