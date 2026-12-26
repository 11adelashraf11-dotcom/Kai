#!/usr/bin/env python3
"""يفتح واجهة Kai وينتقل إلى صفحة محددة — أداة مساعدة لأخذ لقطات شاشة.

الاستخدام:
    KAI_TEST_PAGE=agent python3 tests/show_page.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

import main as kai_main  # noqa: E402

PAGE = os.environ.get("KAI_TEST_PAGE") or os.environ.get("SAWTI_TEST_PAGE", "visual")
SCROLL = os.environ.get("KAI_TEST_SCROLL") or os.environ.get("SAWTI_TEST_SCROLL", "")
SIDEBAR = os.environ.get("KAI_TEST_SIDEBAR", "")

app = kai_main.KaiApplication()


def _scroll_to_end(adjustment) -> bool:
    adjustment.set_value(max(0.0, adjustment.get_upper() - adjustment.get_page_size()))
    return False


def navigate() -> bool:
    window = getattr(app, "window", None)
    if window is None:
        return True  # إعادة المحاولة حتى تُنشأ النافذة
    stack = getattr(window, "stack", None)
    if stack is None:
        print(f"لا يوجد stack في الصفحة {PAGE}", file=sys.stderr, flush=True)
        return False
    if SIDEBAR and hasattr(window, "sidebar_button"):
        window.sidebar_button.set_active(SIDEBAR not in ("0", "false", "no"))
    try:
        window._navigate(PAGE)
    except Exception as exc:  # noqa: BLE001
        print(f"تعذّر الانتقال إلى الصفحة {PAGE}: {exc}", file=sys.stderr, flush=True)
        return False
    if SCROLL:
        child = stack.get_visible_child()
        adjustment = child.get_vadjustment() if child is not None else None
        if adjustment is not None:
            GLib.timeout_add(500, _scroll_to_end, adjustment)
    return False


GLib.timeout_add(700, navigate)
sys.exit(app.run(sys.argv))
