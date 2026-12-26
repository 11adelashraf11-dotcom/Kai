#!/usr/bin/env python3
"""فحص دخاني لمعالج أول تشغيل: الصفحات السبع، الهوية، ووسم v6.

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
BASE = Path(tempfile.mkdtemp(prefix="kai-onboarding-smoke-")) if ISOLATED else None
if BASE is not None:
    os.environ["KAI_CONFIG_DIR"] = str(BASE / "config")
    os.environ["KAI_DATA_HOME"] = str(BASE / "data")
    os.environ["XDG_RUNTIME_DIR"] = str(BASE / "run")
os.environ["KAI_NO_ONBOARDING"] = "1"

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk  # noqa: E402

import main as kai_main  # noqa: E402
from config import Config  # noqa: E402
from onboarding import STEPS, SetupWizard  # noqa: E402

app = kai_main.KaiApplication()
failed = False
EXPECTED = ["welcome", "identity", "look", "wake", "voice", "ai", "done"]


def collect_texts(widget) -> list[str]:
    texts: list[str] = []

    def walk(node) -> None:
        if isinstance(node, Gtk.Label):
            texts.append(node.get_text())
        child = node.get_first_child() if hasattr(node, "get_first_child") else None
        while child is not None:
            walk(child)
            child = child.get_next_sibling()

    walk(widget)
    return texts


def finish(ok: bool) -> None:
    global failed
    failed = not ok
    print("ONBOARDING_SMOKE_RESULT", "OK" if ok else "FAIL", flush=True)
    app.quit()


def run() -> bool:
    window = app.window
    if window is None:
        return True
    try:
        wizard = SetupWizard(
            window,
            Config.load(),
            apply_theme=lambda: None,
            apply_scene=lambda _scene: None,
            on_finished=lambda: None,
        )
        pages = [page.get_name() for page in wizard.stack.get_pages()]
        texts = collect_texts(wizard)
        has_identity = any("Kai v6" in text for text in texts)
        has_welcome = any("أهلاً بك في Kai" in text for text in texts)
        print(
            "PAGES", pages,
            "HAS_V6", has_identity,
            "HAS_WELCOME", has_welcome,
            "LABELS", len(texts),
            flush=True,
        )
        wizard.destroy()
        finish(pages == EXPECTED and has_identity and has_welcome and STEPS == 7)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        finish(False)
    return False


def start() -> bool:
    if app.window is None:
        return True
    GLib.timeout_add(700, run)
    return False


def watchdog() -> bool:
    if not failed and app.window is None:
        print("FAIL لم تظهر نافذة Kai خلال المهلة", flush=True)
        finish(False)
    return False


GLib.timeout_add(300, start)
GLib.timeout_add_seconds(40, watchdog)
code = app.run([])
if BASE is not None:
    shutil.rmtree(BASE, ignore_errors=True)
sys.exit(1 if failed else int(code or 0))
