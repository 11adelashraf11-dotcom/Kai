#!/usr/bin/env python3
"""عامل صوتي دائم: تحية الدخول، فتح الشاشة، العودة من السكون، التذكيرات، والأحداث."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version("GLib", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

import audio  # noqa: E402
import control  # noqa: E402
import paths  # noqa: E402
import rules  # noqa: E402
import security  # noqa: E402
import textproc  # noqa: E402
from config import Config  # noqa: E402

import agent as voice_agent  # noqa: E402
import aiagent  # noqa: E402
import aitools  # noqa: E402
import assistant  # noqa: E402
import hub as kai_hub  # noqa: E402
import llm  # noqa: E402
import voicecmd  # noqa: E402


def log(message: str) -> None:
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = paths.LOG_DIR / "login.log"
        if log_file.exists() and log_file.stat().st_size > 1_000_000:
            log_file.replace(paths.LOG_DIR / "login.log.old")
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now().isoformat(timespec='seconds')}] {message}\n")
    except OSError:
        pass


def notify(title: str, body: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Kai", "-i", "audio-speakers", title, body[:300]],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


class Player:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self._busy = False
        self._lock = threading.Lock()
        self._stop_requested = False
        self._last_trigger: dict[str, float] = {}

    # ------------------------------------------------------------------
    def _debounced(self, key: str, seconds: float = 3.0) -> bool:
        now = time.monotonic()
        previous = self._last_trigger.get(key, 0.0)
        if now - previous < seconds:
            return True
        self._last_trigger[key] = now
        return False

    def trigger(self, event: str = "login", *, manual: bool = False, text: str = "") -> None:
        if self._debounced(event if not manual else f"manual-{time.time()}", 2.0):
            return
        threading.Thread(
            target=self._play_worker,
            args=(event, manual, text),
            daemon=True,
        ).start()

    def trigger_blocking(self, event: str = "login", *, manual: bool = True, text: str = "") -> bool:
        return self._play_worker(event, manual, text)

    # ------------------------------------------------------------------
    def _play_worker(self, event: str, manual: bool, text_override: str) -> bool:
        with self._lock:
            if self._busy:
                log("هناك تشغيل قيد العمل — تجاهل الطلب الجديد.")
                return False
            self._busy = True
            self._stop_requested = False
        try:
            config = Config.load()
            if not manual:
                if event == "login" and not config.autostart:
                    log(f"التشغيل التلقائي معطّل — تجاهل حدث {event}.")
                    return False
                if event == "unlock" and not config.unlock_greeting:
                    log("تحية فتح الشاشة معطّلة — تجاهل.")
                    return False
                if event == "resume" and not config.resume_greeting:
                    log("تحية العودة من السكون معطّلة — تجاهل.")
                    return False

            if event == "summary":
                chosen = {
                    "key": "summary",
                    "text": rules.daily_summary(config),
                    "wav": paths.GREETINGS_DIR / "summary.wav",
                    "fallback": False,
                }
            else:
                chosen = rules.choose(config, event=event if event != "manual" else "login")
            if text_override:
                chosen["text"] = text_override

            wav = chosen.get("wav")
            plain = security.ensure_plain(wav) if wav else None
            if plain is None:
                fallback = security.ensure_plain(paths.GREETING_WAV)
                if fallback is None:
                    log("لا توجد تحية مولّدة بعد — خروج.")
                    return False
                plain = fallback
                chosen["text"] = config.text

            duration = audio.wav_duration(plain)
            if duration <= 0:
                log("ملف التحية غير صالح — خروج.")
                return False

            if not audio.wait_for_audio_server(45):
                log("لم يصبح خادم الصوت جاهزاً خلال المهلة — خروج.")
                return False

            display_text = textproc.prepare(str(chosen.get("text", "")), config)
            display_text = display_text.replace("،", "،").strip() or "أهلاً بعودتك"
            volume = config.effective_volume()
            log(
                f"تشغيل {chosen.get('key', 'default')} "
                f"({duration:.1f} ثانية، مستوى {volume}%)."
            )

            ok = False
            attempts = 6
            for attempt in range(1, attempts + 1):
                if self._stop_requested:
                    break
                if self._play_once(plain, volume, max(30.0, duration + 30.0)):
                    ok = True
                    break
                log(f"فشلت محاولة التشغيل {attempt}/{attempts} — إعادة المحاولة بعد ثانيتين.")
                audio.wait_for_audio_server(5)
                time.sleep(2)

            if ok:
                rules.mark_played(str(chosen.get("key", "default")))
                config.record_usage(config.style)
                try:
                    config.save()
                except OSError:
                    pass
                log("تم تشغيل التحية بنجاح.")
            else:
                log("تعذّر تشغيل التحية بعد كل المحاولات.")
            return ok
        except Exception:
            log("خطأ غير متوقع:\n" + traceback.format_exc())
            return False
        finally:
            with self._lock:
                self._busy = False

    # ------------------------------------------------------------------
    def _play_once(self, path: Path, volume: int, timeout: float) -> bool:
        """يشغّل ملفاً ويسجّل العملية كي يمكن إيقافها من الأمر stop."""
        try:
            process = audio.play_file(path, volume)
        except audio.AudioError as exc:
            log(str(exc))
            return False
        if not isinstance(process, subprocess.Popen):
            return bool(process)
        self.proc = process
        try:
            process.wait(timeout=timeout)
            return process.returncode == 0
        except subprocess.TimeoutExpired:
            audio.stop_process(process)
            return False
        finally:
            if self.proc is process:
                self.proc = None

    # ------------------------------------------------------------------
    def stop(self) -> None:
        self._stop_requested = True
        audio.stop_process(self.proc)
        self.proc = None

    def play_reminder(self, reminder: dict) -> None:
        config = Config.load()
        reminder_id = str(reminder.get("id", ""))
        wav = rules.reminder_wav(reminder_id)
        plain = security.ensure_plain(wav)
        if plain is None:
            log(f"تذكير {reminder_id} بلا صوت مولّد — إشعار فقط.")
            notify("تذكير", str(reminder.get("text", "")))
            return
        with self._lock:
            if self._busy:
                log(f"تذكير {reminder_id} مؤجل بسبب تشغيل آخر.")
                notify("تذكير", str(reminder.get("text", "")))
                return
            self._busy = True
        self._stop_requested = False
        try:
            volume = config.effective_volume()
            text = textproc.prepare(str(reminder.get("text", "")), config)
            notify("Kai", text)
            repeats = 2 if str(reminder.get("kind", "reminder")) == "alarm" else 1
            for index in range(repeats):
                if self._stop_requested:
                    break
                self._play_once(
                    plain,
                    volume,
                    max(30.0, audio.wav_duration(plain) + 30.0),
                )
                if index + 1 < repeats:
                    time.sleep(2)
            log(f"تم تشغيل التذكير {reminder_id}.")
        finally:
            with self._lock:
                self._busy = False


class Daemon:
    def __init__(self, *, login: bool = False) -> None:
        self.player = Player()
        self.login = login
        self.loop = GLib.MainLoop()
        self.running = True
        self.lock_handle = None
        self.server: socket.socket | None = None
        self._proxies = []
        self._voice_lock = threading.Lock()
        self._reply_proc = None
        self._ai_agent: aiagent.Agent | None = None
        self.hub: kai_hub.Hub | None = None
        self._last_hub_notify = 0.0
        self.agent = voice_agent.WakeAgent(
            on_state=self._on_agent_state,
            on_wake=self._on_wake_word,
            on_command=self._on_voice_command,
        )

    # ------------------------------------------------------------------
    def _acquire_lock(self) -> bool:
        paths.ensure_dirs()
        try:
            self.lock_handle = open(paths.DAEMON_LOCK, "w")
            fcntl.flock(self.lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except (OSError, BlockingIOError):
            return False

    def _start_dbus(self) -> None:
        try:
            session = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            proxy = Gio.DBusProxy.new_sync(
                session,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.gnome.ScreenSaver",
                "/org/gnome/ScreenSaver",
                "org.gnome.ScreenSaver",
                None,
            )
            proxy.connect("g-signal", self._on_screensaver)
            self._proxies.append(proxy)
            log("مراقبة قفل/فتح الشاشة عبر GNOME ScreenSaver.")
        except Exception as exc:
            log(f"تعذّر مراقبة شاشة القفل: {exc}")

        try:
            system = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            proxy = Gio.DBusProxy.new_sync(
                system,
                Gio.DBusProxyFlags.NONE,
                None,
                "org.freedesktop.login1",
                "/org/freedesktop/login1",
                "org.freedesktop.login1.Manager",
                None,
            )
            proxy.connect("g-signal", self._on_logind)
            self._proxies.append(proxy)
            log("مراقبة العودة من السكون عبر logind.")
        except Exception as exc:
            log(f"تعذّر مراقبة logind: {exc}")

    def _on_screensaver(self, _proxy, _sender, signal_name, params) -> None:
        if signal_name != "ActiveChanged":
            return
        try:
            active = bool(params.unpack()[0])
        except Exception:
            return
        if not active:
            log("فُتحت الشاشة — تحية unlock.")
            self.player.trigger("unlock")

    def _on_logind(self, _proxy, _sender, signal_name, params) -> None:
        if signal_name != "PrepareForSleep":
            return
        try:
            sleeping = bool(params.unpack()[0])
        except Exception:
            return
        if not sleeping:
            log("عاد الجهاز من السكون — تحية resume.")
            self.player.trigger("resume")

    # ------------------------------------------------------------------
    def _scheduler(self) -> bool:
        try:
            config = Config.load()
            for reminder in rules.due_reminders(config):
                rules.mark_reminder_fired(str(reminder.get("id", "")))
                threading.Thread(
                    target=self.player.play_reminder, args=(reminder,), daemon=True
                ).start()
        except Exception:
            log("خطأ في المجدول:\n" + traceback.format_exc())
        return True

    # ------------------------------------------------------------------
    # وكيل Kai الصوتي
    # ------------------------------------------------------------------
    def _on_agent_state(self, state: str, payload: dict) -> None:
        heard = str(payload.get("heard", "")).strip()
        log(f"وكيل Kai: {state}" + (f" — سمع: {heard[:80]}" if heard else ""))
        if state == "error":
            notify("Kai", f"تعذّر الوكيل الصوتي: {payload.get('error', '')}")

    def _on_wake_word(self) -> None:
        config = Config.load()
        if config.wake_chime:
            chime = voice_agent.write_chime()
            if chime is not None:
                try:
                    process = audio.play_file(chime, max(20, config.effective_volume()))
                    if isinstance(process, subprocess.Popen):
                        threading.Thread(target=process.wait, daemon=True).start()
                except audio.AudioError:
                    pass
        notify("Kai", "أنا أسمعك… تحدّث الآن.")

    def _on_voice_command(self, text: str, source: str = "voice") -> str:
        return self._voice_command(text)

    # ------------------------------------------------------------------
    # مركز التواصل — استقبال فقط، بلا إرسال صوتي
    # ------------------------------------------------------------------
    def _on_hub_inbound(self, message) -> None:
        try:
            provider = {
                "whatsapp": "واتساب",
                "telegram": "تيليجرام",
                "mastodon": "Mastodon",
            }.get(message.provider, message.provider)
            log(f"رسالة واردة من {provider}: {message.sender[:60]}")
            now = time.monotonic()
            if now - self._last_hub_notify >= 5.0:
                self._last_hub_notify = now
                notify("Kai", f"رسالة {provider} جديدة من {message.sender[:40]}")
        except Exception:  # noqa: BLE001
            log("خطأ في معالجة رسالة واردة:\n" + traceback.format_exc())

    def _start_hub(self) -> None:
        try:
            config = Config.load()
            if not config.hub_enabled:
                log("مركز التواصل معطّل من الإعدادات.")
                return
            self.hub = kai_hub.Hub(config, on_inbound=self._on_hub_inbound)
            self.hub.start_background()
            if self.hub.last_error:
                log("مركز التواصل: " + self.hub.last_error)
            else:
                log("مركز التواصل يعمل.")
        except Exception:  # noqa: BLE001
            log("تعذّر تشغيل مركز التواصل:\n" + traceback.format_exc())

    def _reload_hub(self) -> None:
        if self.hub is not None:
            try:
                self.hub.stop()
            except Exception:  # noqa: BLE001
                log("خطأ عند إيقاف مركز التواصل:\n" + traceback.format_exc())
            self.hub = None
        self._start_hub()

    def _voice_command(self, text: str) -> str:
        text = str(text or "").strip()
        if not text:
            return ""
        if text == "__stop__":
            self.player.stop()
            audio.stop_process(self._reply_proc)
            self._reply_proc = None
            self.agent.set_state("idle", reply="توقفت")
            return "توقفت"
        config = Config.load()

        action = voicecmd.match_command(text)
        reply = ""
        if action == "stop":
            self.player.stop()
            audio.stop_process(self._reply_proc)
            self._reply_proc = None
            reply = "حسناً، توقفت."
        elif action == "time":
            reply = f"الساعة الآن {datetime.now().strftime('%H:%M')}."
        elif action == "date":
            reply = textproc.arabic_date()
        elif action == "play":
            self.player.trigger("manual", manual=True)
            reply = "شغّلت التحية."
        elif action == "summary":
            reply = rules.daily_summary(config)
        elif action == "reminders":
            today = rules.todays_reminders(config)
            if today:
                lines = [f"{item.get('time', '')} {item.get('text', '')}" for item in today[:6]]
                reply = "تذكيرات اليوم: " + "، ".join(lines)
            else:
                reply = "لا توجد تذكيرات لليوم."
        elif action in ("settings", "greeting", "voices"):
            try:
                launcher = Path.home() / ".local" / "bin" / "kai"
                cmd = [str(launcher)] if launcher.exists() else ["kai"]
                subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception:
                pass
            names = {"settings": "الإعدادات", "greeting": "التحية", "voices": "الأصوات"}
            reply = f"فتحت {names.get(action, 'التطبيق')}." 
        elif action == "inbox":
            try:
                hub = self.hub or kai_hub.Hub(config)
                reply = hub.summary_text(3)
            except Exception as exc:  # noqa: BLE001
                reply = f"تعذّر قراءة صندوق الوارد: {exc}"
        elif action == "read_clipboard":
            reply = "لاصق الحافظة يحتاج نافذة التطبيق. افتح Kai ثم استخدم المساعد من الإعدادات."
        else:
            reply = self._ask_local_ai(text, config)

        if reply and config.wake_speak:
            self._speak_reply(reply, config)
        self.agent.set_state("active", heard=text, reply=reply)
        return reply

    # ------------------------------------------------------------------
    def _ask_local_ai(self, text: str, config: Config) -> str:
        if not config.wake_ai or not str(config.llm_model or "").strip():
            return (
                "لم أفهم الأمر. جرّب قول: كم الساعة، ما التاريخ، شغّل التحية، "
                "اقرأ الملخص، أو فعّل الذكاء المحلي من الإعدادات للأوامر الحرة."
            )
        client = llm.LLMClient(config.llm_base_url, config.llm_model, timeout=90)
        executor = aitools.Executor(
            config,
            play_greeting=lambda: self.player.trigger("manual", manual=True),
            stop_audio=self.player.stop,
            volume=config.volume,
        )

        def confirm(name: str, arguments: dict, summary: str) -> bool:
            # خلف الكواليس لا توجد نافذة تأكيد: نسمح فقط بالأدوات غير الحساسة.
            return not aitools.is_sensitive(name, arguments)

        if self._ai_agent is None:
            self._ai_agent = aiagent.Agent(client, executor, confirm=confirm)
        else:
            self._ai_agent.client = client
            self._ai_agent.executor = executor
            self._ai_agent.confirm = confirm
        self.agent.set_state("thinking", heard=text)
        try:
            return self._ai_agent.ask(text)
        except llm.LLMError as exc:
            return f"تعذّر الاتصال بالنموذج المحلي: {exc}"
        except Exception as exc:  # noqa: BLE001
            log("خطأ في وكيل الذكاء:\n" + traceback.format_exc())
            return f"حدث خطأ أثناء تنفيذ الطلب: {exc}"

    # ------------------------------------------------------------------
    def _speak_reply(self, text: str, config: Config | None = None) -> None:
        text = str(text or "").strip()
        if not text:
            return
        config = config or Config.load()
        if not (paths.engine_ready() and config.has_voice()):
            voicecmd.speak_feedback(text[:600])
            return
        if not self._voice_lock.acquire(blocking=False):
            voicecmd.speak_feedback(text[:600])
            return
        try:
            out = paths.TMP_DIR / "kai-reply.wav"
            ok, _message, duration = assistant.synthesize(text[:900], config, out)
            if not ok:
                voicecmd.speak_feedback(text[:600])
                return
            self.agent.set_state("speaking", reply=text)
            process = audio.play_file(out, max(20, config.effective_volume()))
            if isinstance(process, subprocess.Popen):
                self._reply_proc = process
                try:
                    process.wait(timeout=max(20.0, duration + 40.0))
                except subprocess.TimeoutExpired:
                    audio.stop_process(process)
                finally:
                    if self._reply_proc is process:
                        self._reply_proc = None
        except audio.AudioError as exc:
            log(f"تعذّر نطق الرد: {exc}")
        finally:
            self._voice_lock.release()

    def _autostart_agent(self) -> bool:
        try:
            config = Config.load()
            if config.wake_enabled and config.wake_autostart:
                if voice_agent.agent_available():
                    self.agent.start()
                else:
                    log("وكيل Kai: نموذج Vosk غير مثبّت — لن يبدأ الاستماع.")
        except Exception:  # noqa: BLE001
            log("تعذّر بدء وكيل Kai:\n" + traceback.format_exc())
        return False

    # ------------------------------------------------------------------
    def _control_server(self) -> None:
        paths.ensure_dirs()
        try:
            if paths.CONTROL_SOCKET.exists():
                paths.CONTROL_SOCKET.unlink()
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(paths.CONTROL_SOCKET))
            os.chmod(paths.CONTROL_SOCKET, 0o600)
            server.listen(8)
            server.settimeout(1.0)
            self.server = server
        except OSError as exc:
            log(f"تعذّر فتح مقبس التحكم: {exc}")
            return

        while self.running:
            try:
                conn, _addr = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                raw = conn.recv(4096)
                command = json.loads(raw.decode("utf-8", "replace").strip() or "{}")
                response = self._handle_command(command)
                conn.sendall(
                    json.dumps(response, ensure_ascii=False).encode("utf-8") + b"\n"
                )
            except Exception as exc:
                try:
                    conn.sendall(
                        json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False).encode("utf-8")
                    )
                except OSError:
                    pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle_command(self, command: dict) -> dict:
        name = str(command.get("command", ""))
        arg = str(command.get("arg", ""))
        if name in ("play", "now"):
            self.player.trigger("manual", manual=True)
            return {"ok": True, "action": "play"}
        if name == "event":
            event = arg or "task_done"
            self.player.trigger(event, manual=False)
            return {"ok": True, "action": event}
        if name == "stop":
            self.player.stop()
            return {"ok": True, "action": "stop"}
        if name == "summary":
            self.player.trigger("summary", manual=True)
            return {"ok": True, "action": "summary"}
        if name == "reload":
            return {"ok": True, "action": "reload"}
        if name in ("agent-status", "agent"):
            config = Config.load()
            state = voice_agent.read_state()
            return {
                "ok": True,
                "agent": state,
                "available": voice_agent.agent_available(),
                "enabled": config.wake_enabled,
                "wake_word": config.wake_word,
                "stop_word": config.wake_stop_word,
            }
        if name == "agent-start":
            config = Config.load()
            config.wake_enabled = True
            try:
                config.save()
            except OSError:
                pass
            ok = self.agent.start()
            return {"ok": ok, "agent": voice_agent.read_state()}
        if name == "agent-stop":
            config = Config.load()
            config.wake_enabled = False
            try:
                config.save()
            except OSError:
                pass
            self.agent.stop()
            return {"ok": True, "agent": voice_agent.read_state()}
        if name == "agent-restart":
            self.agent.stop()
            time.sleep(0.2)
            ok = self.agent.start()
            return {"ok": ok, "agent": voice_agent.read_state()}
        if name in ("talk", "ask"):
            text = arg.strip()
            if not text:
                return {"ok": False, "error": "النص فارغ"}
            self.agent.set_state("thinking", heard=text)

            def work() -> None:
                try:
                    self._voice_command(text)
                except Exception:  # noqa: BLE001
                    log("خطأ في أمر نصي:\n" + traceback.format_exc())

            threading.Thread(target=work, daemon=True).start()
            return {"ok": True, "accepted": text}
        if name in ("hub-reload", "hub-restart"):
            self._reload_hub()
            config = Config.load()
            error = self.hub.last_error if self.hub is not None else ""
            return {
                "ok": bool(config.hub_enabled) == bool(self.hub is not None) and not error,
                "enabled": config.hub_enabled,
                "running": self.hub is not None,
                "webhook": bool(self.hub is not None and self.hub._webhook is not None),
                "error": error,
            }
        if name == "inbox":
            try:
                hub = self.hub or kai_hub.Hub(Config.load())
                messages = hub.read_inbox(limit=10)
                return {
                    "ok": True,
                    "unread": hub.unread_count(),
                    "messages": [message.as_dict() for message in messages],
                }
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)}
        if name == "status":
            config = Config.load()
            state = voice_agent.read_state()
            return {
                "ok": True,
                "autostart": config.autostart,
                "greeting": paths.exists(paths.GREETING_WAV),
                "last_played": rules.load_state().get("last_played", ""),
                "agent": state,
                "wake_enabled": config.wake_enabled,
            }
        if name == "quit":
            self.running = False
            GLib.idle_add(self.loop.quit)
            return {"ok": True, "action": "quit"}
        return {"ok": False, "error": f"أمر غير معروف: {name}"}

    # ------------------------------------------------------------------
    def run(self) -> int:
        if not self._acquire_lock():
            log("العامل الصوتي يعمل مسبقاً — خروج.")
            return 0
        self._start_dbus()
        threading.Thread(target=self._control_server, daemon=True).start()
        self._start_hub()
        GLib.timeout_add_seconds(3, self._autostart_agent)
        GLib.timeout_add_seconds(20, self._scheduler)
        GLib.timeout_add_seconds(2, self._scheduler)
        if self.login:
            delay = max(0, min(300, int(Config.load().delay_seconds)))
            GLib.timeout_add_seconds(delay if delay else 1, self._login_once)
        log("بدء العامل الصوتي.")
        try:
            self.loop.run()
        finally:
            self.running = False
            self.player.stop()
            try:
                self.agent.stop()
            except Exception:  # noqa: BLE001
                pass
            if self.hub is not None:
                try:
                    self.hub.stop()
                except Exception:  # noqa: BLE001
                    pass
            audio.stop_process(self._reply_proc)
            if self.server is not None:
                try:
                    self.server.close()
                except OSError:
                    pass
            try:
                if paths.CONTROL_SOCKET.exists():
                    paths.CONTROL_SOCKET.unlink()
            except OSError:
                pass
            if self.lock_handle is not None:
                try:
                    fcntl.flock(self.lock_handle, fcntl.LOCK_UN)
                    self.lock_handle.close()
                except OSError:
                    pass
            log("إيقاف العامل الصوتي.")
        return 0

    def _login_once(self) -> bool:
        self.player.trigger("login")
        return False


# ----------------------------------------------------------------------
def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="عامل Kai الدائم")
    parser.add_argument("--now", action="store_true", help="تشغيل التحية الآن")
    parser.add_argument("--daemon", action="store_true", help="تشغيل العامل الدائم")
    parser.add_argument("--login", action="store_true", help="تشغيل تحية الدخول عند بدء العامل")
    parser.add_argument("--event", default="", help="حدث: task_done أو غيره")
    parser.add_argument("--stop", action="store_true", help="إيقاف التشغيل الحالي")
    args = parser.parse_args()

    paths.ensure_dirs()

    if args.now:
        return 0 if Player().trigger_blocking("manual", manual=True) else 0
    if args.event:
        result = control.send("event", args.event)
        if result.get("ok"):
            return 0
        return 0 if Player().trigger_blocking(args.event, manual=False) else 0
    if args.stop:
        result = control.send("stop")
        if not result.get("ok"):
            Player().stop()
        return 0
    if not args.daemon and not args.login:
        args.daemon = True
        args.login = True
    if args.login and not args.daemon:
        # إن كان العامل الدائم يعمل، يكفي إرسال حدث الدخول إليه.
        result = control.send("event", "login")
        if result.get("ok"):
            return 0
    if args.daemon or args.login:
        daemon = Daemon(login=args.login)
        signal.signal(signal.SIGTERM, lambda *_args: daemon.loop.quit())
        signal.signal(signal.SIGINT, lambda *_args: daemon.loop.quit())
        return daemon.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
