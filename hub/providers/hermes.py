"""تكامل Hermes Agent: إرسال عبر بواباته، وبروكسي ذكاء محلي متوافق مع OpenAI."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import paths
from hub.models import ProviderStatus, SendResult
from hub.providers.base import Provider, ProviderError, request_json


class HermesProvider(Provider):
    id = "hermes"
    name = "Hermes Agent"

    def __init__(self, config) -> None:
        self.config = config

    # ------------------------------------------------------------------
    def find_bin(self) -> str:
        configured = str(getattr(self.config, "hermes_bin", "") or "").strip()
        if configured:
            path = Path(configured).expanduser()
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
        found = shutil.which("hermes")
        if found:
            return found
        fallback = Path.home() / ".local" / "bin" / "hermes"
        if fallback.is_file() and os.access(fallback, os.X_OK):
            return str(fallback)
        return ""

    def configured(self) -> bool:
        return bool(self.config.hermes_enabled and self.find_bin())

    def proxy_base_url(self) -> str:
        return f"http://127.0.0.1:{int(self.config.hermes_proxy_port)}/v1"

    # ------------------------------------------------------------------
    def _run(
        self,
        args: list[str],
        timeout: float = 20.0,
        *,
        input_text: str | None = None,
    ) -> subprocess.CompletedProcess:
        binary = self.find_bin()
        if not binary:
            raise ProviderError("Hermes غير مثبّت. ثبّته من hermes-agent أو حدّد مساره.")
        env = dict(os.environ)
        env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", "")
        try:
            return subprocess.run(
                [binary, *args],
                capture_output=True,
                text=True,
                timeout=max(2.0, float(timeout)),
                env=env,
                cwd=str(Path.home()),
                input=input_text,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError("انتهت مهلة انتظار Hermes.") from exc
        except OSError as exc:
            raise ProviderError(f"تعذّر تشغيل Hermes: {exc}") from exc

    # ------------------------------------------------------------------
    def version(self) -> str:
        try:
            result = self._run(["--version"], timeout=12)
        except ProviderError:
            return ""
        text = (result.stdout or result.stderr or "").strip().splitlines()
        return text[0][:160] if text else ""

    def gateway_running(self) -> tuple[bool, str]:
        try:
            result = self._run(["gateway", "status"], timeout=12)
        except ProviderError as exc:
            return False, str(exc)
        text = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        lower = text.lower()
        if "not running" in lower or "stopped" in lower or "✗" in text:
            return False, "بوابة Hermes متوقفة"
        if "running" in lower or "✓" in text:
            return True, "بوابة Hermes تعمل"
        return False, "حالة بوابة Hermes غير معروفة"

    def proxy_models(self) -> list[dict]:
        data = request_json(self.proxy_base_url() + "/models", timeout=3)
        items = data.get("data") if isinstance(data, dict) else None
        return [item for item in items or [] if isinstance(item, dict)]

    def proxy_running(self) -> bool:
        try:
            self.proxy_models()
            return True
        except ProviderError:
            return False

    @staticmethod
    def best_model(models: list[dict]) -> str:
        for item in models:
            model_id = str(item.get("id") or "")
            pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
            if model_id.endswith(":free"):
                return model_id
            if "prompt" not in pricing or "completion" not in pricing:
                continue
            try:
                if float(pricing.get("prompt") or 0) == 0 and float(pricing.get("completion") or 0) == 0:
                    return model_id
            except (TypeError, ValueError):
                continue
        return str(models[0].get("id") or "") if models else ""

    # ------------------------------------------------------------------
    def start_proxy(self) -> tuple[bool, str, str]:
        """يشغّل `hermes proxy` ويعيد (نجاح، رسالة، أفضل نموذج مجاني)."""
        if not self.config.hermes_enabled:
            return False, "تكامل Hermes معطّل من الإعدادات.", ""
        binary = self.find_bin()
        if not binary:
            return False, "Hermes غير مثبّت على هذا الجهاز.", ""
        if self.proxy_running():
            model = self.best_model(self.proxy_models())
            return True, "بروكسي Hermes يعمل مسبقاً.", model
        paths.HERMES_PROXY_LOG.parent.mkdir(parents=True, exist_ok=True)
        try:
            log = paths.HERMES_PROXY_LOG.open("a", encoding="utf-8")
            try:
                os.chmod(paths.HERMES_PROXY_LOG, 0o600)
            except OSError:
                pass
        except OSError as exc:
            return False, f"تعذّر فتح سجلّ بروكسي Hermes: {exc}", ""
        env = dict(os.environ)
        env["PATH"] = str(Path(binary).parent) + os.pathsep + env.get("PATH", "")
        process = None
        try:
            process = subprocess.Popen(
                [
                    binary, "proxy", "start",
                    "--provider", "nous",
                    "--host", "127.0.0.1",
                    "--port", str(int(self.config.hermes_proxy_port)),
                ],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
                cwd=str(Path.home()),
            )
        except OSError as exc:
            return False, f"تعذّر تشغيل بروكسي Hermes: {exc}", ""
        finally:
            try:
                log.close()
            except OSError:
                pass
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.proxy_running():
                model = self.best_model(self.proxy_models())
                return True, "شُغّل بروكسي Hermes.", model
            if process.poll() is not None:
                return (
                    False,
                    "انتهى بروكسي Hermes مبكراً. سجّل الدخول عبر `hermes portal login` "
                    "وراجع سجلّ البروكسي.",
                    "",
                )
            time.sleep(0.5)
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except OSError:
            pass
        return (
            False,
            "لم يستجب بروكسي Hermes. راجع سجلّ Hermes أو سجّل الدخول عبر `hermes portal login`.",
            "",
        )

    def ensure_proxy_model(self) -> tuple[bool, str, str]:
        ok, detail, model = self.start_proxy()
        if ok and not model:
            return False, "بروكسي Hermes يعمل لكن لا توجد نماذج متاحة.", ""
        return ok, detail, model

    # ------------------------------------------------------------------
    def targets(self) -> list[str]:
        try:
            result = self._run(["send", "--list", "--json"], timeout=15)
        except ProviderError:
            return []
        raw = (result.stdout or "").strip()
        try:
            data = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(data, dict):
            return []
        platforms = data.get("platforms")
        if not isinstance(platforms, dict):
            return []
        targets: list[str] = []
        for platform, info in platforms.items():
            if not isinstance(platform, str):
                continue
            if isinstance(info, dict):
                found = False
                for key in ("targets", "channels"):
                    values = info.get(key)
                    if isinstance(values, list):
                        for value in values:
                            if isinstance(value, str) and value.strip():
                                targets.append(value.strip())
                                found = True
                for key in ("home", "default", "home_channel"):
                    value = info.get(key)
                    if isinstance(value, str) and value.strip():
                        targets.append(value.strip())
                        found = True
                if not found:
                    targets.append(platform)
            elif isinstance(info, list):
                for value in info:
                    if isinstance(value, str) and value.strip():
                        targets.append(value.strip())
                targets.append(platform)
            else:
                targets.append(platform)
        result_list: list[str] = []
        for target in targets:
            if target and target not in result_list:
                result_list.append(target)
        return result_list

    # ------------------------------------------------------------------
    def status(self) -> ProviderStatus:
        if not self.config.hermes_enabled:
            return ProviderStatus(self.id, False, "معطّل", "فعّل Hermes من صفحة التواصل.")
        binary = self.find_bin()
        if not binary:
            return ProviderStatus(
                self.id, False, "غير مثبّت",
                "ثبّت Hermes Agent أو حدّد مسار التنفيذ في الإعدادات.",
            )
        version = self.version()
        gateway_ok, gateway_detail = self.gateway_running()
        try:
            models = self.proxy_models()
            proxy_ok = True
            proxy_detail = f"{len(models)} نموذج متاح"
        except ProviderError:
            proxy_ok = False
            proxy_detail = "البروكسي متوقف"
        targets = self.targets()
        ok = gateway_ok or proxy_ok
        if proxy_ok and gateway_ok:
            label = "البوابة والبروكسي يعملان"
        elif proxy_ok:
            label = "بروكسي الذكاء يعمل"
        elif gateway_ok:
            label = "البوابة تعمل"
        else:
            label = "مثبّت لكنه متوقف"
        detail = " · ".join(
            part for part in (version, gateway_detail, proxy_detail) if part
        )
        return ProviderStatus(
            self.id, ok, label, detail,
            {
                "binary": binary,
                "version": version,
                "gateway": gateway_ok,
                "gateway_detail": gateway_detail,
                "proxy": proxy_ok,
                "proxy_detail": proxy_detail,
                "proxy_url": self.proxy_base_url(),
                "targets": targets[:50],
            },
        )

    # ------------------------------------------------------------------
    def send(self, text: str, target: str) -> SendResult:
        if not self.configured():
            return SendResult(False, self.id, target, error="Hermes غير مهيّأ.")
        try:
            result = self._run(
                ["send", "--to", target, "--json"],
                timeout=60,
                input_text=str(text or ""),
            )
        except ProviderError as exc:
            return SendResult(False, self.id, target, error=str(exc))
        raw = (result.stdout or "").strip()
        payload = {}
        if raw:
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
        if isinstance(payload, dict) and payload.get("error"):
            return SendResult(
                False, self.id, target,
                error=str(payload["error"])[:400],
                detail=(result.stderr or "")[:600],
            )
        if result.returncode != 0:
            return SendResult(
                False, self.id, target,
                error=(result.stderr or "فشل Hermes في الإرسال.").strip()[:400],
            )
        message_id = ""
        if isinstance(payload, dict):
            message_id = str(
                payload.get("message_id") or payload.get("id") or payload.get("ts") or ""
            )
        return SendResult(True, self.id, target, message_id=message_id, detail="أُرسلت عبر Hermes.")
