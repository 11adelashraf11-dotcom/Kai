#!/usr/bin/env python3
"""فحص ربط صفحة المجسم: حالة الأزرار، تحديث الإعدادات، وبدائل المصدر والشكل."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib  # noqa: E402

import main as kai_main  # noqa: E402

app = kai_main.KaiApplication()


def probe() -> bool:
    window = getattr(app, "window", None)
    if window is None:
        return True
    stack = getattr(window, "stack", None)
    if stack is None:
        return True
    stack.set_visible_child_name("visual")
    print(
        "بداية: out=%s in=%s source=%s shape=%s sens=%s"
        % (
            window.visual_out_button.get_active(),
            window.visual_in_button.get_active(),
            window.config.visual_source,
            window.config.visual_shape,
            window.config.visual_sensitivity,
        ),
        flush=True,
    )
    window.visual_in_button.set_active(True)
    print(
        "بعد مصدر المدخل: out=%s in=%s source=%s status=%r"
        % (
            window.visual_out_button.get_active(),
            window.visual_in_button.get_active(),
            window.config.visual_source,
            window.visual_status.get_text(),
        ),
        flush=True,
    )
    window.visual_shape_dropdown.set_selected(2)
    print(
        "بعد شكل الحلقة: shape=%s status=%r"
        % (window.config.visual_shape, window.visual_status.get_text()),
        flush=True,
    )
    window.visual_sensitivity_scale.set_value(2.0)
    print(
        "بعد الحساسية: sens=%s area=%s"
        % (window.config.visual_sensitivity, window.visual_area.sensitivity),
        flush=True,
    )
    window.visual_out_button.set_active(True)
    window.visual_shape_dropdown.set_selected(0)
    window.visual_sensitivity_scale.set_value(1.0)
    print(
        "العودة: source=%s shape=%s sens=%s | نشط واحد فقط=%s"
        % (
            window.config.visual_source,
            window.config.visual_shape,
            window.config.visual_sensitivity,
            window.visual_out_button.get_active() != window.visual_in_button.get_active(),
        ),
        flush=True,
    )
    return False


GLib.timeout_add(3500, probe)
app.run([])
