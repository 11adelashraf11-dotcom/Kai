"""خادم ويبهوك محلي لاستقبال رسائل Evolution API — 127.0.0.1 فقط."""

from __future__ import annotations

import fcntl
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import paths


class _Handler(BaseHTTPRequestHandler):
    server_version = "KaiHub/1.0"

    def log_message(self, _format, *_args) -> None:  # noqa: D401
        return

    def _reply(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def do_GET(self) -> None:  # noqa: N802
        if urlsplit(self.path).path.rstrip("/") == "/health":
            self._reply(200, {"ok": True, "service": "kai-hub"})
        else:
            self._reply(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        owner = self.server.owner  # type: ignore[attr-defined]
        path = urlsplit(self.path).path.rstrip("/")
        if path != "/webhook/evolution":
            self._reply(404, {"ok": False, "error": "not found"})
            return
        query = parse_qs(urlsplit(self.path).query)
        provided = (
            self.headers.get("X-Kai-Token")
            or self.headers.get("X-Webhook-Token")
            or (query.get("token") or [""])[0]
        )
        if not owner.token or not hmac.compare_digest(str(provided), str(owner.token)):
            self._reply(401, {"ok": False, "error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self._reply(413, {"ok": False, "error": "payload too large"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._reply(400, {"ok": False, "error": "invalid json"})
            return
        if not isinstance(payload, dict):
            self._reply(400, {"ok": False, "error": "invalid payload"})
            return
        try:
            messages = owner.parse(payload)
        except Exception:  # noqa: BLE001
            messages = []
        accepted = 0
        for message in messages:
            try:
                if owner.on_message(message) is not False:
                    accepted += 1
            except Exception:  # noqa: BLE001
                pass
        self._reply(200, {"ok": True, "accepted": accepted, "received": len(messages)})


class WebhookServer:
    def __init__(self, port: int, token: str, parse, on_message) -> None:
        self.port = int(port)
        self.token = str(token or "")
        self.parse = parse
        self.on_message = on_message
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock_handle = None
        self.error = ""

    # ------------------------------------------------------------------
    def _acquire_lock(self) -> bool:
        paths.HUB_WEBHOOK_LOCK.parent.mkdir(parents=True, exist_ok=True)
        handle = None
        try:
            handle = paths.HUB_WEBHOOK_LOCK.open("a+", encoding="utf-8")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
            return False
        self._lock_handle = handle
        return True

    def start(self) -> bool:
        if self._server is not None:
            return True
        if not self._acquire_lock():
            self.error = "خادم ويبهوك آخر يعمل بالفعل."
            return False
        try:
            server = ThreadingHTTPServer(("127.0.0.1", self.port), _Handler)
        except OSError as exc:
            self.error = f"تعذّر فتح منفذ {self.port}: {exc}"
            try:
                if self._lock_handle is not None:
                    self._lock_handle.close()
            except OSError:
                pass
            self._lock_handle = None
            return False
        server.daemon_threads = True
        server.owner = self  # type: ignore[attr-defined]
        self._server = server
        self.port = int(server.server_address[1])
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.4}, daemon=True, name="kai-hub-webhook"
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:  # noqa: BLE001
                pass
        thread, self._thread = self._thread, None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        if self._lock_handle is not None:
            try:
                self._lock_handle.close()
            except OSError:
                pass
            self._lock_handle = None

    def url(self, token: str | None = None) -> str:
        value = self.token if token is None else token
        return f"http://127.0.0.1:{self.port}/webhook/evolution?token={value}"
