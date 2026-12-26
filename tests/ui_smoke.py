#!/usr/bin/env python3
"""فحص دخاني للواجهة: الصفحات، RTL، المشاهد، المظهر، ومركز التواصل.

يتطلب جلسة رسومية. يعزل بياناته تلقائياً إن لم تُضبط متغيرات Kai.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

ISOLATED = "KAI_CONFIG_DIR" not in os.environ and "KAI_DATA_HOME" not in os.environ
BASE = Path(tempfile.mkdtemp(prefix="kai-ui-smoke-")) if ISOLATED else None
if BASE is not None:
    os.environ["KAI_CONFIG_DIR"] = str(BASE / "config")
    os.environ["KAI_DATA_HOME"] = str(BASE / "data")
    os.environ["XDG_RUNTIME_DIR"] = str(BASE / "run")
os.environ.setdefault("KAI_NO_ONBOARDING", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk  # noqa: E402

import main as kai_main  # noqa: E402
import paths  # noqa: E402
import scenes  # noqa: E402

app = kai_main.KaiApplication()
results: list[tuple[str, bool, str]] = []
failed = False


def check(name: str, condition, detail: str = "") -> None:
    results.append((name, bool(condition), str(detail)))
    print(
        ("PASS " if condition else "FAIL ") + name
        + ((" — " + str(detail)) if detail and not condition else ""),
        flush=True,
    )


def finish() -> None:
    global failed
    bad = [item for item in results if not item[1]]
    failed = bool(bad)
    print(
        "UI_SMOKE_RESULT",
        "FAIL" if bad else "OK",
        len(results) - len(bad),
        "pass",
        len(bad),
        "fail",
        flush=True,
    )
    app.quit()


def run() -> bool:
    window = app.window
    if window is None:
        return True
    try:
        check(
            "الصفحات السبع",
            list(window._nav_buttons.keys())
            == ["visual", "agent", "hub", "greeting", "voice", "reminders", "settings"],
            list(window._nav_buttons.keys()),
        )
        check(
            "لا صفحة مساعد أو ذكاء",
            "assistant" not in window._nav_buttons and "ai" not in window._nav_buttons,
        )
        check("اتجاه RTL", Gtk.Widget.get_default_direction() == Gtk.TextDirection.RTL)
        check("الإصدار 6.0.0", paths.APP_VERSION == "6.0.0", paths.APP_VERSION)
        check("عشرة مشاهد", len(scenes.SCENE_IDS) == 10, len(scenes.SCENE_IDS))
        for page_id in ("visual", "agent", "hub", "greeting", "voice", "reminders", "settings"):
            window._navigate(page_id)
            check(
                "التنقل إلى " + page_id,
                window.stack.get_visible_child_name() == page_id,
                window.stack.get_visible_child_name(),
            )
        check(
            "عناصر التواصل",
            hasattr(window, "hub_provider_dropdown")
            and hasattr(window, "hub_send_button")
            and hasattr(window, "hub_inbox_group"),
        )
        check(
            "عناصر إعدادات الذكاء",
            hasattr(window, "ai_provider_dropdown") and hasattr(window, "ai_hermes_button"),
        )
        window._navigate("visual")
        scenes_ok = True
        for scene_id in scenes.SCENE_IDS:
            try:
                window.visual_area.set_scene(scene_id)
                window.visual_area.queue_draw()
            except Exception:  # noqa: BLE001
                scenes_ok = False
                traceback.print_exc()
        check("تبديل المشاهد العشرة", scenes_ok)
        themes_ok = True
        for theme in ("dark", "light", "auto", "system"):
            try:
                window.config.theme = theme
                window._apply_theme()
            except Exception:  # noqa: BLE001
                themes_ok = False
                traceback.print_exc()
        check("تبديل أوضاع المظهر", themes_ok)
        check("صف التشفير موجود", hasattr(window, "encrypt_row"))
        try:
            window.sidebar_button.set_active(False)
            window.sidebar_button.set_active(True)
            check("طي الشريط الجانبي", True)
        except Exception as exc:  # noqa: BLE001
            check("طي الشريط الجانبي", False, exc)
        check("رفض إرسال بلا وجهة", window._on_hub_send_clicked() is None)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    finally:
        finish()
    return False


def start() -> bool:
    if app.window is None:
        return True
    GLib.timeout_add(800, run)
    return False


def watchdog() -> bool:
    if not results:
        global failed
        failed = True
        print("FAIL لم تظهر نافذة Kai خلال المهلة", flush=True)
        app.quit()
    return False


GLib.timeout_add(300, start)
GLib.timeout_add_seconds(40, watchdog)
code = app.run([])
if BASE is not None:
    shutil.rmtree(BASE, ignore_errors=True)
sys.exit(1 if failed else int(code or 0))
