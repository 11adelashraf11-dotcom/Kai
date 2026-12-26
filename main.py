#!/usr/bin/env python3
"""Kai — وكيل صوتي محلي يعمل في الخلفية، بواجهة تضع المجسم في المقدمة.

واجهة GTK4 / libadwaita على Zorin OS (GNOME):
  • كلمة تنبيه صوتية («يا كاي») واستماع مستمر عبر Vosk محلي.
  • XTTS v2 لاستنساخ الصوت، وLM Studio للذكاء المحلي وأدوات الجهاز.
  • مشهد كوني إجرائي يتفاعل مع الصوت وحالة الوكيل.
كل المعالجة محلية؛ لا يخرج الصوت أو النصوص خارج جهازك.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))

import agent as wake_agent  # noqa: E402
import aiagent  # noqa: E402
import aitools  # noqa: E402
import assistant  # noqa: E402
import audio  # noqa: E402
import autostart  # noqa: E402
import control  # noqa: E402
import hub as kai_hub  # noqa: E402
import llm  # noqa: E402
import onboarding  # noqa: E402
import paths  # noqa: E402
import rules  # noqa: E402
import security  # noqa: E402
import service  # noqa: E402
import textproc  # noqa: E402
import voicecmd  # noqa: E402
import voicepack  # noqa: E402
import voices  # noqa: E402
import visualizer  # noqa: E402
from config import (  # noqa: E402
    DEFAULT_VARIANTS,
    DIALECT_CODES,
    DIALECT_NAMES,
    LANGUAGE_CODES,
    LANGUAGE_NAMES,
    STYLE_CODES,
    STYLE_NAMES,
    THEME_CODES,
    THEME_NAMES,
    Config,
    current_voice_stamp,
)
from engine_job import EngineJob  # noqa: E402
from tts_job import TTSJob  # noqa: E402

SAMPLE_TEXT = (
    "مرحباً، هذا تسجيل لصوتي. أقرأ هذه الفقرة بهدوء ووضوح حتى يتعرّف البرنامج "
    "على طابع صوتي. أحب قراءة الكتب في المساء، وأستمتع بسماع الموسيقى الهادئة. "
    "الطقس اليوم جميل والسماء صافية. أتمنى أن تكون هذه التجربة ناجحة، وأن يبدو "
    "صوتي طبيعياً عندما أسمعه لاحقاً. شكراً لاستماعكم."
)

VARIANT_ORDER = [
    "morning", "afternoon", "evening", "night", "resume", "reminder",
    "task_done", "occasion_ramadan", "occasion_eid_fitr", "occasion_eid_adha",
    "occasion_new_year",
]

EVENT_LABELS = {
    "login": "تسجيل الدخول",
    "unlock": "فتح الشاشة",
    "resume": "العودة من السكون",
}

WEEKDAY_SHORT = ["اثن", "ثلا", "أرب", "خمي", "جمع", "سبت", "أحد"]


# ----------------------------------------------------------------------
# أدوات بناء الواجهة
# ----------------------------------------------------------------------
def make_label(text: str, css: str | None = None, *, wrap: bool = False) -> Gtk.Label:
    label = Gtk.Label(label=text)
    rtl = Gtk.Widget.get_default_direction() == Gtk.TextDirection.RTL
    label.set_xalign(1.0 if rtl else 0.0)
    if wrap:
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        for name in css.split():
            label.add_css_class(name)
    return label


def make_button(label: str, icon: str | None = None, css: str | None = None) -> Gtk.Button:
    """زر يحمل أيقونة ونصاً معاً (Adw.ButtonContent)."""
    button = Gtk.Button()
    if icon:
        content = Adw.ButtonContent()
        content.set_icon_name(icon)
        content.set_label(label)
        button.set_child(content)
        button._button_content = content  # type: ignore[attr-defined]
    else:
        button.set_label(label)
    if css:
        for name in css.split():
            button.add_css_class(name)
    return button


def set_button_label(button: Gtk.Button, label: str, icon: str | None = None) -> None:
    content = getattr(button, "_button_content", None)
    if content is not None:
        content.set_label(label)
        if icon is not None:
            content.set_icon_name(icon)
    else:
        button.set_label(label)


def make_icon(name: str, size: int = 16) -> Gtk.Image:
    image = Gtk.Image.new_from_icon_name(name)
    image.set_pixel_size(size)
    return image


def page_shell(title: str, subtitle: str) -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroll.set_vexpand(True)

    clamp = Adw.Clamp(maximum_size=780)
    clamp.set_unit(Adw.LengthUnit.PX)
    clamp.set_tightening_threshold(780)
    clamp.set_hexpand(True)
    clamp.set_margin_top(26)
    clamp.set_margin_bottom(34)
    clamp.set_margin_start(18)
    clamp.set_margin_end(18)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    box.set_hexpand(True)
    box.append(make_label(title, "title-1", wrap=True))
    box.append(make_label(subtitle, "dim-label", wrap=True))

    clamp.set_child(box)
    scroll.set_child(clamp)
    return scroll, box


def make_card(spacing: int = 10) -> tuple[Gtk.Frame, Gtk.Box]:
    frame = Gtk.Frame()
    frame.add_css_class("card")
    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    inner.set_margin_top(16)
    inner.set_margin_bottom(16)
    inner.set_margin_start(16)
    inner.set_margin_end(16)
    frame.set_child(inner)
    return frame, inner


# ----------------------------------------------------------------------
# النافذة الرئيسية
# ----------------------------------------------------------------------
class KaiWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app)
        self.set_title(paths.APP_NAME)
        self.set_default_size(1180, 800)
        self.set_size_request(860, 620)
        self.add_css_class("kai-window")

        self.config = Config.load()
        self._loading_ui = True
        self._busy = False
        self._tts_job: TTSJob | None = None
        self._engine_job: EngineJob | None = None
        self._player = None
        self._recorder: audio.Recorder | None = None
        self._record_timer_id = 0
        self._pending_recording: audio.Recording | None = None
        self._save_timeout_id = 0
        self._status_timeout_id = 0
        self._last_engine_line = ""
        self._synth_queue: list[dict] = []
        self._synth_busy = False
        self._assistant_busy = False
        self._assistant_proc = None
        self._command_recorder: audio.Recorder | None = None
        self._command_timer_id = 0
        self._vocab_busy = False
        self._ai_agent: aiagent.Agent | None = None
        self._ai_tool_executor: aitools.Executor | None = None
        self._ai_busy = False
        self._ai_models: list[str] = []
        self._ai_loading_models = False
        self._ai_status_token = 0
        self._nav_buttons: dict[str, Gtk.Button] = {}
        self._agent_ui_loading = False
        self._agent_busy = False
        self._last_agent_state = "off"
        self._wizard = None
        self._hub_status_labels: dict[str, Gtk.Label] = {}
        self._hub_dots: dict[str, Gtk.Label] = {}
        self._hub_last_status: dict[str, object] = {}
        self._hub_status_busy = False
        self._hub_send_busy = False
        self._hub_inbox_rows: list[Gtk.Widget] = []
        self._hub_inbox_signature = None
        self._hub_apply_busy = False
        self._hub_apply_timeout_id = 0

        self._build_ui()
        self._apply_config_to_ui()
        self._loading_ui = False
        self._apply_theme()
        self._refresh_voice_ui()
        self._refresh_engine_ui()
        self._refresh_status()
        self._refresh_setup_card()
        self._refresh_profiles()
        self._refresh_reminders()
        self._refresh_rules()
        self._refresh_variants()
        self._refresh_occasions()
        self._refresh_pronunciation()
        self._refresh_summary()
        self._refresh_service_ui()
        self._refresh_voice_command_ui()
        self._sync_autostart()
        self._apply_agent_config_to_ui()
        self._poll_agent_state()
        self._agent_timer_id = GLib.timeout_add_seconds(2, self._poll_agent_state)

        self.connect("close-request", self._on_close_request)
        GLib.timeout_add(700, self._maybe_show_onboarding)

    # ==================================================================
    # بناء الواجهة: المجسم أولاً + شريط جانبي قابل للطيّ
    # ==================================================================
    def _build_ui(self) -> None:
        self._pages = [
            ("visual", "الرئيسية", "applications-graphics-symbolic", "مشهد Kai الحي"),
            ("agent", "الوكيل", "audio-input-microphone-symbolic", "كلمة التنبيه والاستماع"),
            ("hub", "التواصل", "network-workgroup-symbolic", "واتساب وتيليجرام وMastodon وHermes"),
            ("greeting", "التحية", "audio-speakers-symbolic", "صوتك عند الدخول"),
            ("voice", "الأصوات", "audio-input-microphone-symbolic", "الاستنساخ والمكتبة"),
            ("reminders", "التذكيرات", "alarm-symbolic", "المواعيد والمناسبات"),
            ("settings", "الإعدادات", "preferences-system-symbolic", "التحكم الكامل"),
        ]

        self.stack = Adw.ViewStack()
        self.stack.set_vexpand(True)
        self.stack.set_hexpand(True)
        self.stack.add_css_class("kai-content")

        builders = {
            "visual": self._build_visual_page,
            "agent": self._build_agent_page,
            "hub": self._build_hub_page,
            "greeting": self._build_greeting_page,
            "voice": self._build_voice_page,
            "reminders": self._build_reminders_page,
            "settings": self._build_settings_page,
        }
        for page_id, title, icon, _subtitle in self._pages:
            page = builders[page_id]()
            self.stack.add_titled(page, page_id, title).set_icon_name(icon)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.set_vexpand(True)
        body.add_css_class("kai-body")

        self.sidebar_revealer = Gtk.Revealer()
        self.sidebar_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.sidebar_revealer.set_transition_duration(220)
        self.sidebar_revealer.set_valign(Gtk.Align.FILL)
        self.sidebar_revealer.set_hexpand(False)
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_size_request(286, -1)
        sidebar_scroll.set_propagate_natural_width(False)
        sidebar_scroll.add_css_class("kai-sidebar-scroll")
        sidebar_scroll.set_child(self._build_sidebar())
        self.sidebar_revealer.set_child(sidebar_scroll)
        self.sidebar_revealer.set_reveal_child(bool(self.config.ui_sidebar_visible))
        self.sidebar_revealer.connect("notify::reveal-child", self._on_sidebar_revealed)
        body.append(self.sidebar_revealer)
        body.append(self.stack)

        self.header = Adw.HeaderBar()
        self.header.add_css_class("kai-topbar")

        self.sidebar_button = Gtk.ToggleButton()
        self.sidebar_button.set_icon_name("view-list-symbolic")
        self.sidebar_button.set_tooltip_text("إظهار أو إخفاء القائمة")
        self.sidebar_button.set_active(self.sidebar_revealer.get_reveal_child())
        self.sidebar_button.connect("toggled", self._on_sidebar_toggled)
        self.header.pack_start(self.sidebar_button)

        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        brand.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label="KAI", xalign=0.5)
        title.add_css_class("kai-brand")
        brand.append(title)
        self.page_title_label = Gtk.Label(label="الرئيسية", xalign=0.5)
        self.page_title_label.add_css_class("kai-page-title")
        brand.append(self.page_title_label)
        self.header.set_title_widget(brand)

        self.agent_pill = Gtk.Button()
        self.agent_pill.add_css_class("kai-pill")
        self.agent_pill.set_valign(Gtk.Align.CENTER)
        pill_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self.agent_pill_dot = Gtk.Label(label="●")
        self.agent_pill_dot.add_css_class("kai-status-dot")
        pill_box.append(self.agent_pill_dot)
        self.agent_pill_label = Gtk.Label(label="الوكيل متوقف")
        self.agent_pill_label.add_css_class("kai-pill-label")
        pill_box.append(self.agent_pill_label)
        self.agent_pill.set_child(pill_box)
        self.agent_pill.set_tooltip_text("حالة وكيل Kai — اضغط للفتح")
        self.agent_pill.connect("clicked", lambda *_: self._navigate("agent"))
        self.header.pack_end(self.agent_pill)

        self.theme_button = Gtk.MenuButton()
        self.theme_button.set_icon_name("display-brightness-symbolic")
        self.theme_button.set_tooltip_text("المظهر: فاتح/داكن")
        theme_popover = Gtk.Popover()
        theme_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        theme_box.set_margin_top(12)
        theme_box.set_margin_bottom(12)
        theme_box.set_margin_start(14)
        theme_box.set_margin_end(14)
        theme_label = Gtk.Label(label="المظهر", xalign=0)
        theme_label.add_css_class("heading")
        theme_box.append(theme_label)
        self.theme_quick_dropdown = Gtk.DropDown.new_from_strings(THEME_NAMES)
        theme_box.append(self.theme_quick_dropdown)
        theme_popover.set_child(theme_box)
        self.theme_button.set_popover(theme_popover)
        self.theme_quick_dropdown.connect("notify::selected", self._on_theme_quick)
        self.header.pack_end(self.theme_button)

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("القائمة")
        menu = Gio.Menu()
        menu.append("الوكيل الصوتي", "app.agent")
        menu.append("معالج الإعداد", "app.setup")
        menu.append("حول Kai", "app.about")
        menu.append("إغلاق", "app.quit")
        menu_button.set_menu_model(menu)
        self.header.pack_end(menu_button)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.append(self.header)
        root.append(body)

        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(root)
        self.set_content(self.toast_overlay)

        self.stack.connect("notify::visible-child", self._on_visible_page_changed)
        self._update_nav("visual")

    # ------------------------------------------------------------------
    def _build_sidebar(self) -> Gtk.Widget:
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.add_css_class("kai-sidebar")
        panel.set_size_request(268, -1)
        panel.set_margin_top(12)
        panel.set_margin_bottom(12)
        panel.set_margin_start(12)
        panel.set_margin_end(12)

        brand = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        brand.set_margin_top(10)
        brand.set_margin_start(12)
        brand.set_margin_end(12)
        brand.set_margin_bottom(4)
        brand_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="KAI", xalign=0)
        title.add_css_class("kai-sidebar-brand")
        brand_row.append(title)
        version = Gtk.Label(label="v6")
        version.add_css_class("kai-version")
        version.set_valign(Gtk.Align.CENTER)
        brand_row.append(version)
        brand.append(brand_row)
        tagline = Gtk.Label(label="وكيلك المحلي، دائماً في الخلفية", xalign=0)
        tagline.add_css_class("kai-sidebar-tagline")
        brand.append(tagline)
        panel.append(brand)

        nav_scroll = Gtk.ScrolledWindow()
        nav_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        nav_scroll.set_vexpand(True)
        nav_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        nav_box.set_margin_start(8)
        nav_box.set_margin_end(8)
        for page_id, title_text, icon, subtitle in self._pages:
            button = Gtk.Button()
            button.add_css_class("kai-nav-item")
            button.set_tooltip_text(subtitle)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.append(Gtk.Image.new_from_icon_name(icon))
            label = Gtk.Label(label=title_text, xalign=0)
            label.set_hexpand(True)
            row.append(label)
            if page_id == "visual":
                badge = Gtk.Label(label="LIVE")
                badge.add_css_class("kai-badge")
                row.append(badge)
            button.set_child(row)
            button.connect("clicked", lambda _b, target=page_id: self._navigate(target))
            self._nav_buttons[page_id] = button
            nav_box.append(button)
        nav_scroll.set_child(nav_box)
        panel.append(nav_scroll)

        panel.append(Gtk.Separator())

        agent_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        agent_card.add_css_class("kai-agent-card")
        agent_card.set_margin_start(8)
        agent_card.set_margin_end(8)
        agent_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.sidebar_agent_dot = Gtk.Label(label="●")
        self.sidebar_agent_dot.add_css_class("kai-status-dot")
        agent_head.append(self.sidebar_agent_dot)
        self.sidebar_agent_label = Gtk.Label(label="الوكيل متوقف", xalign=0)
        self.sidebar_agent_label.add_css_class("kai-agent-label")
        self.sidebar_agent_label.set_hexpand(True)
        agent_head.append(self.sidebar_agent_label)
        agent_card.append(agent_head)
        self.sidebar_agent_hint = Gtk.Label(
            label="فعّل الوكيل من صفحة «الوكيل» ليستمع لكلمة التنبيه.",
            xalign=0, wrap=True,
        )
        self.sidebar_agent_hint.add_css_class("kai-agent-hint")
        agent_card.append(self.sidebar_agent_hint)
        panel.append(agent_card)

        setup_button = Gtk.Button()
        setup_button.add_css_class("kai-nav-item")
        setup_button.set_tooltip_text("معالج البداية: خصّص الاسم والمظهر والمشهد والصوت")
        setup_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        setup_row.append(Gtk.Image.new_from_icon_name("starred-symbolic"))
        setup_label = Gtk.Label(label="الإعداد السريع", xalign=0)
        setup_label.set_hexpand(True)
        setup_row.append(setup_label)
        setup_button.set_child(setup_row)
        setup_button.set_margin_start(8)
        setup_button.set_margin_end(8)
        setup_button.connect("clicked", lambda *_: self._open_onboarding(force=True))
        panel.append(setup_button)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        footer.set_margin_start(8)
        footer.set_margin_end(8)
        footer.set_margin_bottom(8)
        agent_button = Gtk.Button(label="صفحة الوكيل")
        agent_button.add_css_class("flat")
        agent_button.set_hexpand(True)
        agent_button.connect("clicked", lambda *_: self._navigate("agent"))
        footer.append(agent_button)
        settings_button = Gtk.Button.new_from_icon_name("emblem-system-symbolic")
        settings_button.add_css_class("flat")
        settings_button.set_tooltip_text("الإعدادات")
        settings_button.connect("clicked", lambda *_: self._navigate("settings"))
        footer.append(settings_button)
        panel.append(footer)

        return panel

    # ------------------------------------------------------------------
    def _navigate(self, page_id: str) -> None:
        if page_id not in self._nav_buttons:
            return
        self.stack.set_visible_child_name(page_id)
        self._update_nav(page_id)

    def _update_nav(self, page_id: str) -> None:
        for key, button in self._nav_buttons.items():
            if key == page_id:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")
        for key, title, _icon, _subtitle in self._pages:
            if key == page_id:
                self.page_title_label.set_text(title)
                break

    def _on_sidebar_toggled(self, button: Gtk.ToggleButton) -> None:
        reveal = bool(button.get_active())
        if self.sidebar_revealer.get_reveal_child() != reveal:
            self.sidebar_revealer.set_reveal_child(reveal)
        self.config.ui_sidebar_visible = reveal
        self._schedule_config_save()

    def _on_sidebar_revealed(self, revealer: Gtk.Revealer, _pspec) -> None:
        active = bool(revealer.get_reveal_child())
        if self.sidebar_button.get_active() != active:
            self.sidebar_button.set_active(active)

    def _on_theme_quick(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        if 0 <= index < len(THEME_CODES):
            self.config.theme = THEME_CODES[index]
            self._schedule_config_save()
            self._apply_theme()

    # ==================================================================
    # وكيل Kai: الحالة والتحكم
    # ==================================================================
    _STATE_TEXT = {
        "idle": "يستمع لكلمة التنبيه",
        "starting": "جارٍ تشغيل الوكيل",
        "active": "يستمع إليك",
        "thinking": "يفكّر",
        "speaking": "يتحدّث",
        "off": "الوكيل متوقف",
        "error": "خطأ في الوكيل",
    }

    def _poll_agent_state(self) -> bool:
        try:
            state = wake_agent.read_state()
        except Exception:  # noqa: BLE001
            state = {"state": "off", "alive": False}
        self._apply_agent_state(state)
        return True

    def _apply_agent_state(self, payload: dict) -> None:
        state = str(payload.get("state", "off"))
        if not payload.get("alive", False):
            state = "off"
        self._last_agent_state = state
        text = self._STATE_TEXT.get(state, "الوكيل متوقف")
        heard = str(payload.get("heard", "")).strip()
        reply = str(payload.get("reply", "")).strip()

        if hasattr(self, "agent_pill_label"):
            self.agent_pill_label.set_text(text)
            self.agent_pill.remove_css_class("state-idle")
            self.agent_pill.remove_css_class("state-active")
            self.agent_pill.remove_css_class("state-thinking")
            self.agent_pill.add_css_class(f"state-{state}")
        for dot in (getattr(self, "agent_pill_dot", None), getattr(self, "sidebar_agent_dot", None)):
            if dot is not None:
                for css in ("dot-idle", "dot-active", "dot-thinking", "dot-speaking", "dot-off"):
                    dot.remove_css_class(css)
                dot.add_css_class("dot-idle" if state in ("idle", "starting") else f"dot-{state}")
        if hasattr(self, "sidebar_agent_label"):
            self.sidebar_agent_label.set_text(text)
        if hasattr(self, "sidebar_agent_hint"):
            if state == "off":
                self.sidebar_agent_hint.set_text(
                    "الوكيل متوقف. شغّل العامل الدائم وفعّل الاستماع من صفحة الوكيل."
                )
            elif heard:
                self.sidebar_agent_hint.set_text(f"سمع: {heard[:90]}")
            else:
                self.sidebar_agent_hint.set_text(
                    f"قل «{self.config.wake_word}» لبدء محادثة، و«{self.config.wake_stop_word}» للتوقف."
                )
        if hasattr(self, "hud_state_label"):
            self.hud_state_label.set_text(text)
            if heard:
                self.hud_heard_label.set_text(heard[:120])
            elif reply:
                self.hud_heard_label.set_text(reply[:160])
            else:
                self.hud_heard_label.set_text(
                    f"قل «{self.config.wake_word}» لتبدأ…"
                )
            self.hud_reply_label.set_text(reply[:220] if reply else "")
            self.hud_reply_label.set_visible(bool(reply))
        if hasattr(self, "agent_state_label"):
            self.agent_state_label.set_text(text)
        if hasattr(self, "agent_heard_label"):
            self.agent_heard_label.set_text(heard or "—")
        if hasattr(self, "agent_reply_label"):
            self.agent_reply_label.set_text(reply or "—")
        if hasattr(self, "visual_area") and self.visual_area is not None:
            self.visual_area.set_agent_state(state)

        if hasattr(self, "agent_toggle_row") and not self._agent_ui_loading:
            self._agent_ui_loading = True
            try:
                self.agent_toggle_row.set_active(state not in ("off", "error"))
            finally:
                self._agent_ui_loading = False

    def _on_agent_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        if self._agent_ui_loading or self._loading_ui:
            return
        enabled = bool(row.get_active())
        self.config.wake_enabled = enabled
        self._schedule_config_save()
        self._agent_busy = True
        self._toast("جارٍ تشغيل الوكيل…" if enabled else "جارٍ إيقاف الوكيل…")

        def work() -> None:
            result = control.send("agent-start" if enabled else "agent-stop")
            GLib.idle_add(self._agent_toggle_done, enabled, result)

        threading.Thread(target=work, daemon=True).start()

    def _agent_toggle_done(self, enabled: bool, result: dict) -> bool:
        self._agent_busy = False
        if not result.get("ok"):
            message = str(result.get("error", "تعذّر التحكم بالوكيل"))
            self._toast(message[:180])
        else:
            self._toast("الوكيل يعمل الآن." if enabled else "أُوقف الوكيل.")
        self._poll_agent_state()
        return False

    def _build_agent_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "وكيل Kai",
            "كلمة تنبيه واحدة تكفي: قل «يا كاي» ثم اطلب ما تريد. كل التعرّف يحدث محلياً.",
        )

        hero, hero_box = make_card(10)
        hero.add_css_class("kai-hero-card")
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.append(make_icon("audio-input-microphone-symbolic", 42))
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        labels.set_hexpand(True)
        title = make_label("الاستماع الدائم", "title-2")
        labels.append(title)
        self.agent_state_label = make_label("الوكيل متوقف", "dim-label")
        labels.append(self.agent_state_label)
        top.append(labels)
        toggle_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        toggle_box.set_valign(Gtk.Align.CENTER)
        toggle_label = make_label("تشغيل الوكيل", "dim-label caption")
        toggle_label.set_halign(Gtk.Align.CENTER)
        toggle_box.append(toggle_label)
        self.agent_toggle_row = Gtk.Switch()
        self.agent_toggle_row.set_valign(Gtk.Align.CENTER)
        self.agent_toggle_row.set_halign(Gtk.Align.CENTER)
        self.agent_toggle_row.set_tooltip_text("تشغيل أو إيقاف الاستماع الدائم")
        self.agent_toggle_row.connect("notify::active", self._on_agent_toggled)
        toggle_box.append(self.agent_toggle_row)
        top.append(toggle_box)
        hero_box.append(top)

        meta = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        meta.append(make_label("آخر ما سمعه", "heading"))
        self.agent_heard_label = make_label("—", "dim-label", wrap=True)
        self.agent_heard_label.set_hexpand(True)
        meta.append(self.agent_heard_label)
        hero_box.append(meta)
        meta2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        meta2.append(make_label("آخر ردّ", "heading"))
        self.agent_reply_label = make_label("—", "dim-label", wrap=True)
        self.agent_reply_label.set_hexpand(True)
        meta2.append(self.agent_reply_label)
        hero_box.append(meta2)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        listen_button = make_button("إعادة تشغيل الاستماع", "view-refresh-symbolic", "suggested-action")
        listen_button.connect("clicked", self._on_agent_restart)
        actions.append(listen_button)
        install_button = make_button("تثبيت محرّك التعرّف", "folder-download-symbolic", "flat")
        install_button.connect("clicked", lambda *_: self._on_install_voicecmd(None))
        actions.append(install_button)
        hero_box.append(actions)
        box.append(hero)

        wake_group = Adw.PreferencesGroup(title="كلمة التنبيه والإيقاف")
        wake_group.set_description(
            "يتعرّف Vosk على الكلام محلياً. اختر كلمة قصيرة وواضحة، مثل «كاي» أو «يا كاي»."
        )

        self.wake_word_row = Adw.EntryRow(title="كلمة التنبيه")
        self.wake_word_row.set_text(self.config.wake_word)
        self.wake_word_row.connect("changed", self._on_wake_word_changed)
        wake_group.add(self.wake_word_row)

        self.wake_stop_row = Adw.EntryRow(title="كلمة الإيقاف")
        self.wake_stop_row.set_text(self.config.wake_stop_word)
        self.wake_stop_row.connect("changed", self._on_wake_stop_changed)
        wake_group.add(self.wake_stop_row)

        self.wake_timeout_row = Adw.SpinRow.new_with_range(5, 120, 1)
        self.wake_timeout_row.set_title("مدة الاستماع بعد التنبيه (ثانية)")
        self.wake_timeout_row.set_value(self.config.wake_timeout)
        self.wake_timeout_row.connect(
            "notify::value",
            lambda row, _pspec: self._set_config_value("wake_timeout", int(row.get_value())),
        )
        wake_group.add(self.wake_timeout_row)
        box.append(wake_group)

        behaviour = Adw.PreferencesGroup(title="سلوك الوكيل")
        self.wake_ai_row = Adw.SwitchRow()
        self.wake_ai_row.set_title("استخدم الذكاء المحلي للأوامر غير المباشرة")
        self.wake_ai_row.set_subtitle("يتصل بـ LM Studio على جهازك فقط عند الحاجة")
        self.wake_ai_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("wake_ai", bool(row.get_active())),
        )
        behaviour.add(self.wake_ai_row)

        self.wake_speak_row = Adw.SwitchRow()
        self.wake_speak_row.set_title("انطق الردود بصوتك")
        self.wake_speak_row.set_subtitle("يستخدم XTTS المحلي؛ وإلا يظهر الرد نصياً")
        self.wake_speak_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("wake_speak", bool(row.get_active())),
        )
        behaviour.add(self.wake_speak_row)

        self.wake_chime_row = Adw.SwitchRow()
        self.wake_chime_row.set_title("نغمة خفيفة عند كلمة التنبيه")
        self.wake_chime_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("wake_chime", bool(row.get_active())),
        )
        behaviour.add(self.wake_chime_row)

        self.wake_autostart_row = Adw.SwitchRow()
        self.wake_autostart_row.set_title("شغّل الاستماع مع العامل الدائم")
        self.wake_autostart_row.set_subtitle("بعد تسجيل الدخول مباشرة، دون فتح النافذة")
        self.wake_autostart_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("wake_autostart", bool(row.get_active())),
        )
        behaviour.add(self.wake_autostart_row)

        self.agent_vosk_row = Adw.ActionRow(title="محرك التعرّف على الكلام (Vosk)")
        self.agent_vosk_row.set_subtitle("جارٍ الفحص…")
        self.agent_vosk_button = Gtk.Button(label="تثبيت")
        self.agent_vosk_button.set_valign(Gtk.Align.CENTER)
        self.agent_vosk_button.connect("clicked", self._on_install_voicecmd)
        self.agent_vosk_row.add_suffix(self.agent_vosk_button)
        behaviour.add(self.agent_vosk_row)
        box.append(behaviour)

        hint = make_label(
            "خصوصيتك: يُحوَّل الصوت إلى نص على جهازك عبر Vosk. لا يُرفع أي مقطع صوتي. "
            "عندما تحتاج أداة حساسة (حذف ملف، تغيير إعداد خطير) يرفض الوكيل التنفيذ "
            "خلف الكواليس ويطلب منك تنفيذها من الواجهة.",
            "dim-label caption",
            wrap=True,
        )
        box.append(hint)
        return scroll

    def _on_agent_restart(self, _button) -> None:
        self._toast("جارٍ إعادة تشغيل الوكيل…")

        def work() -> None:
            result = control.send("agent-start")
            GLib.idle_add(self._agent_restart_done, result)

        threading.Thread(target=work, daemon=True).start()

    def _agent_restart_done(self, result: dict) -> bool:
        if result.get("ok"):
            self._toast("الوكيل يستمع الآن.")
        else:
            self._toast(str(result.get("error", "تعذّر تشغيل الوكيل"))[:180])
        self._poll_agent_state()
        return False

    def _on_wake_word_changed(self, entry: Adw.EntryRow) -> None:
        if self._loading_ui:
            return
        value = entry.get_text().strip()
        if not value:
            return
        self.config.wake_word = value[:60]
        self._schedule_config_save()

    def _on_wake_stop_changed(self, entry: Adw.EntryRow) -> None:
        if self._loading_ui:
            return
        value = entry.get_text().strip()
        if not value:
            return
        self.config.wake_stop_word = value[:60]
        self._schedule_config_save()

    def _apply_agent_config_to_ui(self) -> None:
        self._loading_ui = True
        try:
            if hasattr(self, "wake_word_row"):
                self.wake_word_row.set_text(self.config.wake_word)
            if hasattr(self, "wake_stop_row"):
                self.wake_stop_row.set_text(self.config.wake_stop_word)
            if hasattr(self, "wake_timeout_row"):
                self.wake_timeout_row.set_value(self.config.wake_timeout)
            if hasattr(self, "wake_ai_row"):
                self.wake_ai_row.set_active(self.config.wake_ai)
                self.wake_speak_row.set_active(self.config.wake_speak)
                self.wake_chime_row.set_active(self.config.wake_chime)
                self.wake_autostart_row.set_active(self.config.wake_autostart)
            if hasattr(self, "agent_toggle_row"):
                state = wake_agent.read_state()
                self.agent_toggle_row.set_active(
                    state.get("alive", False) and state.get("state") not in ("off", "error")
                )
            if hasattr(self, "theme_quick_dropdown"):
                try:
                    self.theme_quick_dropdown.set_selected(THEME_CODES.index(self.config.theme))
                except ValueError:
                    self.theme_quick_dropdown.set_selected(0)
            if hasattr(self, "visual_quality_dropdown"):
                qualities = ["low", "balanced", "high"]
                try:
                    self.visual_quality_dropdown.set_selected(
                        qualities.index(self.config.visual_quality)
                    )
                except ValueError:
                    self.visual_quality_dropdown.set_selected(2)
            if hasattr(self, "visual_speed_dropdown"):
                speeds = [0.6, 1.0, 1.5]
                nearest = min(range(len(speeds)), key=lambda i: abs(speeds[i] - float(self.config.visual_speed)))
                self.visual_speed_dropdown.set_selected(nearest)
            scene_index = visualizer.SHAPE_IDS.index(
                self.config.visual_shape
            ) if self.config.visual_shape in visualizer.SHAPE_IDS else 0
            if hasattr(self, "visual_scene_setting"):
                self.visual_scene_setting.set_selected(scene_index)
            if hasattr(self, "visual_shape_dropdown"):
                self.visual_shape_dropdown.set_selected(scene_index)
        finally:
            self._loading_ui = False

    # ------------------------------------------------------------------
    def _build_greeting_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "تحيتك عند تسجيل الدخول",
            "اكتب ما تريد أن يسمعه جهازك بصوتك عند كل تسجيل دخول.",
        )

        # بطاقة تنبيه للخطوات الناقصة
        self.setup_revealer = Gtk.Revealer()
        self.setup_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.setup_revealer.set_reveal_child(False)

        hint = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hint.add_css_class("hint-card")
        self.setup_icon = make_icon("audio-input-microphone-symbolic", 24)
        self.setup_icon.set_valign(Gtk.Align.CENTER)
        hint.append(self.setup_icon)

        hint_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        hint_text.set_hexpand(True)
        self.setup_title = make_label("", "heading", wrap=True)
        self.setup_subtitle = make_label("", "dim-label", wrap=True)
        hint_text.append(self.setup_title)
        hint_text.append(self.setup_subtitle)
        hint.append(hint_text)

        self.setup_button = Gtk.Button.new_with_label("متابعة")
        self.setup_button.add_css_class("pill")
        self.setup_button.set_valign(Gtk.Align.CENTER)
        self.setup_button.connect("clicked", self._on_setup_action)
        hint.append(self.setup_button)

        self.setup_revealer.set_child(hint)
        box.append(self.setup_revealer)

        # بطاقة نص التحية
        text_frame, text_inner = make_card()
        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_row.append(make_label("نص التحية", "heading"))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        title_row.append(spacer)
        self.counter_label = make_label("\u20660 / 1000\u2069", "dim-label caption")
        title_row.append(self.counter_label)
        text_inner.append(title_row)

        self.text_buffer = Gtk.TextBuffer()
        self.text_buffer.connect("changed", self._on_text_changed)
        self.text_view = Gtk.TextView.new_with_buffer(self.text_buffer)
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.text_view.set_top_margin(10)
        self.text_view.set_bottom_margin(10)
        self.text_view.set_left_margin(12)
        self.text_view.set_right_margin(12)
        self.text_view.set_accepts_tab(False)
        self.text_view.add_css_class("greeting-text")

        text_scroll = Gtk.ScrolledWindow()
        text_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        text_scroll.set_min_content_height(150)
        text_scroll.set_max_content_height(260)
        text_scroll.add_css_class("text-scroll")
        text_scroll.set_child(self.text_view)
        text_inner.append(text_scroll)

        lang_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lang_row.append(make_label("لغة النص", "dim-label"))
        self.lang_dropdown = Gtk.DropDown.new_from_strings(LANGUAGE_NAMES)
        self.lang_dropdown.set_tooltip_text("لغة النص المكتوب")
        self.lang_dropdown.connect("notify::selected", self._on_language_changed)
        lang_row.append(self.lang_dropdown)
        lang_row.append(make_label("تُقرأ بنفس اللغة المختارة.", "dim-label caption"))
        text_inner.append(lang_row)
        box.append(text_frame)

        # أزرار التوليد
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.generate_button = make_button(
            "حفظ وتوليد الصوت", "audio-volume-high-symbolic", "suggested-action"
        )
        self.generate_button.connect("clicked", self._on_generate_clicked)
        actions.append(self.generate_button)

        self.generate_spinner = Gtk.Spinner()
        self.generate_spinner.set_valign(Gtk.Align.CENTER)
        self.generate_spinner.set_visible(False)
        actions.append(self.generate_spinner)

        self.cancel_button = Gtk.Button.new_with_label("إلغاء")
        self.cancel_button.add_css_class("flat")
        self.cancel_button.set_visible(False)
        self.cancel_button.connect("clicked", self._on_cancel_generate)
        actions.append(self.cancel_button)

        actions_spacer = Gtk.Box()
        actions_spacer.set_hexpand(True)
        actions.append(actions_spacer)

        self.preview_button = make_button(
            "معاينة", "media-playback-start-symbolic", "flat"
        )
        self.preview_button.connect("clicked", self._on_preview_clicked)
        actions.append(self.preview_button)

        box.append(actions)

        # حالة التحية
        status_group = Adw.PreferencesGroup(title="حالة التحية")
        self.status_row = Adw.ActionRow(title="لم تُنشأ التحية بعد")
        self.status_row.set_subtitle("اكتب النص ثم اضغط «حفظ وتوليد الصوت».")
        self.status_icon = make_icon("audio-speakers-symbolic", 18)
        self.status_row.add_prefix(self.status_icon)
        self.status_play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
        self.status_play.set_valign(Gtk.Align.CENTER)
        self.status_play.add_css_class("flat")
        self.status_play.set_tooltip_text("تشغيل التحية الحالية")
        self.status_play.set_sensitive(False)
        self.status_play.connect("clicked", self._on_preview_clicked)
        self.status_row.add_suffix(self.status_play)
        status_group.add(self.status_row)
        box.append(status_group)

        # إعدادات تسجيل الدخول
        login_group = Adw.PreferencesGroup(title="عند تسجيل الدخول")
        self.autostart_row = Adw.SwitchRow()
        self.autostart_row.set_title("تشغيل التحية تلقائياً")
        self.autostart_row.set_subtitle("بعد فتح سطح المكتب مباشرةً")
        self.autostart_row.connect("notify::active", self._on_autostart_toggled)
        login_group.add(self.autostart_row)

        self.delay_row = Adw.SpinRow.new_with_range(0, 300, 1)
        self.delay_row.set_title("مهلة الانتظار")
        self.delay_row.set_subtitle("ثوانٍ قبل التشغيل، لإتاحة الوقت لجهاز الصوت")
        self.delay_row.connect("notify::value", self._on_delay_changed)
        login_group.add(self.delay_row)

        self.unlock_row = Adw.SwitchRow()
        self.unlock_row.set_title("تحية عند فتح الشاشة")
        self.unlock_row.set_subtitle("تُشغَّل بعد إدخال كلمة المرور وعودة سطح المكتب")
        self.unlock_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("unlock_greeting", row.get_active()),
        )
        login_group.add(self.unlock_row)

        self.resume_row = Adw.SwitchRow()
        self.resume_row.set_title("تحية العودة من السكون")
        self.resume_row.set_subtitle("تُشغَّل عند استيقاظ الجهاز من الإسبات")
        self.resume_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("resume_greeting", row.get_active()),
        )
        login_group.add(self.resume_row)

        volume_row = Adw.ActionRow()
        volume_row.set_title("مستوى الصوت")
        volume_row.set_subtitle("مستوى تشغيل التحية عند الدخول")
        self.volume_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.volume_scale.set_draw_value(True)
        self.volume_scale.set_digits(0)
        self.volume_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.volume_scale.set_size_request(210, -1)
        self.volume_scale.set_valign(Gtk.Align.CENTER)
        self.volume_scale.connect("value-changed", self._on_volume_changed)
        volume_row.add_suffix(self.volume_scale)
        login_group.add(volume_row)
        box.append(login_group)

        footer = make_label(
            "التوليد يتم محلياً على جهازك، ولا يُرسل تسجيل صوتك إلى أي خدمة خارجية.",
            "dim-label caption",
            wrap=True,
        )
        box.append(footer)

        return scroll

    # ------------------------------------------------------------------
    def _build_voice_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "بصمة صوتك",
            "سجّل من 15 إلى 30 ثانية من صوتك في مكان هادئ. سيُستخدم هذا التسجيل "
            "لاستنساخ صوتك في التحية، ويُحفظ على جهازك فقط.",
        )

        sample_frame, sample_inner = make_card(8)
        sample_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        sample_head.append(make_label("النص المقترح للتسجيل", "heading"))
        sample_spacer = Gtk.Box()
        sample_spacer.set_hexpand(True)
        sample_head.append(sample_spacer)
        self.dialect_dropdown = Gtk.DropDown.new_from_strings(DIALECT_NAMES)
        self.dialect_dropdown.set_tooltip_text("لهجة نص التسجيل")
        self.dialect_dropdown.connect("notify::selected", self._on_sample_dialect_changed)
        sample_head.append(self.dialect_dropdown)
        sample_inner.append(sample_head)
        self.sample_text = make_label(SAMPLE_TEXT, "body", wrap=True)
        self.sample_text.set_selectable(True)
        sample_inner.append(self.sample_text)
        box.append(sample_frame)

        record_frame, record_inner = make_card(12)
        record_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.record_button = make_button(
            "بدء التسجيل", "media-record-symbolic", "suggested-action"
        )
        self.record_button.set_valign(Gtk.Align.CENTER)
        self.record_button.connect("clicked", self._on_record_clicked)
        record_top.append(self.record_button)

        self.record_timer = make_label("00:00", "title-2 timer")
        self.record_timer.set_valign(Gtk.Align.CENTER)
        record_top.append(self.record_timer)

        self.level_bar = Gtk.LevelBar.new_for_interval(0.0, 1.0)
        self.level_bar.set_mode(Gtk.LevelBarMode.CONTINUOUS)
        self.level_bar.set_value(0.0)
        self.level_bar.set_hexpand(True)
        self.level_bar.set_valign(Gtk.Align.CENTER)
        self.level_bar.set_size_request(180, -1)
        self.level_bar.add_css_class("record-level")
        record_top.append(self.level_bar)
        record_inner.append(record_top)

        self.record_hint = make_label(
            "اضغط «بدء التسجيل» ثم اقرأ النص أعلاه بصوت طبيعي. الحد الأقصى 60 ثانية.",
            "dim-label",
            wrap=True,
        )
        record_inner.append(self.record_hint)

        self.take_revealer = Gtk.Revealer()
        self.take_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.take_revealer.set_reveal_child(False)
        take_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.play_take_button = make_button(
            "استمع للتسجيل", "media-playback-start-symbolic", "flat"
        )
        self.play_take_button.connect("clicked", self._on_play_pending)
        take_box.append(self.play_take_button)

        self.save_take_button = make_button(
            "احفظ هذا الصوت", "object-select-symbolic", "suggested-action"
        )
        self.save_take_button.connect("clicked", self._on_save_pending)
        take_box.append(self.save_take_button)

        self.discard_take_button = Gtk.Button.new_with_label("إعادة التسجيل")
        self.discard_take_button.add_css_class("flat")
        self.discard_take_button.connect("clicked", self._on_discard_pending)
        take_box.append(self.discard_take_button)
        self.take_revealer.set_child(take_box)
        record_inner.append(self.take_revealer)
        box.append(record_frame)

        voice_group = Adw.PreferencesGroup(title="الصوت المحفوظ")
        self.voice_row = Adw.ActionRow(title="لا يوجد صوت محفوظ بعد")
        self.voice_row.set_subtitle("سجّل صوتك ليبدأ التطبيق باستنساخه.")
        self.voice_icon = make_icon("audio-input-microphone-symbolic", 18)
        self.voice_row.add_prefix(self.voice_icon)
        self.voice_play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
        self.voice_play.set_valign(Gtk.Align.CENTER)
        self.voice_play.add_css_class("flat")
        self.voice_play.set_tooltip_text("الاستماع إلى الصوت المحفوظ")
        self.voice_play.set_sensitive(False)
        self.voice_play.connect("clicked", self._on_play_reference)
        self.voice_row.add_suffix(self.voice_play)
        voice_group.add(self.voice_row)
        box.append(voice_group)

        library_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        import_button = make_button(
            "استيراد صوت", "document-open-symbolic", "flat"
        )
        import_button.connect("clicked", self._on_import_voice)
        library_actions.append(import_button)
        merge_button = make_button("دمج عدة تسجيلات", "list-add-symbolic", "flat")
        merge_button.connect("clicked", self._on_merge_voices)
        library_actions.append(merge_button)

        self.profiles_group = Adw.PreferencesGroup(title="مكتبة الأصوات")
        self.profiles_group.set_description(
            "احفظ أكثر من بصمة صوت، وبدّل بينها متى شئت."
        )
        self.profiles_group.set_header_suffix(library_actions)
        box.append(self.profiles_group)

        engine_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.open_deps_button = make_button(
            "تفعيل المحرك", "emblem-system-symbolic", "flat"
        )
        self.open_deps_button.set_tooltip_text("تنزيل حزم المحرك (مرة واحدة)")
        self.open_deps_button.connect("clicked", self._on_install_open_deps)
        engine_actions.append(self.open_deps_button)

        self.open_group = Adw.PreferencesGroup(title="الأصوات المفتوحة")
        self.open_group.set_description(
            "أصوات بديلة مفتوحة المصدر، لكل صوت ترخيصه ظاهر. تُنزَّل مرة واحدة "
            "وتعمل محلياً دون إنترنت، ويمكن استخدامها بدل استنساخ صوتك في التحية."
        )
        self.open_group.set_header_suffix(engine_actions)
        box.append(self.open_group)
        self._open_rows: dict[str, Adw.ActionRow] = {}
        self._open_busy = False
        self._refresh_open_voices()

        note = make_label(
            "نصيحة: استخدم ميكروفوناً جيداً، وابتعد عن الضجيج. التسجيل القصير جداً "
            "أو الهادئ يقلل جودة استنساخ الصوت.",
            "dim-label caption",
            wrap=True,
        )
        box.append(note)

        return scroll

    # ------------------------------------------------------------------
    def _build_reminders_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "التذكيرات والأحداث",
            "تذكيرات تتحدث بصوتك، وأحداث تُشغّل تحيات مناسبة، وقواعد ذكية حسب الوقت والشبكة.",
        )

        add_button = make_button("تذكير جديد", "alarm-symbolic", "suggested-action")
        add_button.connect("clicked", self._on_add_reminder)

        self.reminders_group = Adw.PreferencesGroup(title="تذكيراتك")
        self.reminders_group.set_header_suffix(add_button)
        self.reminders_group.set_description(
            "يقرأ العامل الصوتي التذكير في وقته. يُنشأ الصوت تلقائياً بعد الحفظ."
        )
        box.append(self.reminders_group)

        events_group = Adw.PreferencesGroup(title="أحداث فورية")
        task_row = Adw.ActionRow(title="إنجاز مهمة")
        task_row.set_subtitle("شغّل تحية الإنجاز بصوتك الآن")
        task_button = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
        task_button.set_valign(Gtk.Align.CENTER)
        task_button.add_css_class("flat")
        task_button.connect("clicked", lambda *_: self._send_event("task_done"))
        task_row.add_suffix(task_button)
        events_group.add(task_row)

        stop_row = Adw.ActionRow(title="إيقاف الصوت الحالي")
        stop_row.set_subtitle("أوقف أي تحية أو تذكير قيد التشغيل")
        stop_button = Gtk.Button.new_from_icon_name("media-playback-stop-symbolic")
        stop_button.set_valign(Gtk.Align.CENTER)
        stop_button.add_css_class("flat")
        stop_button.connect("clicked", self._on_stop_audio)
        stop_row.add_suffix(stop_button)
        events_group.add(stop_row)
        box.append(events_group)

        add_rule = make_button("قاعدة جديدة", "list-add-symbolic", "flat")
        add_rule.connect("clicked", self._on_add_rule)
        self.rules_group = Adw.PreferencesGroup(title="قواعد ذكية")
        self.rules_group.set_header_suffix(add_rule)
        self.rules_group.set_description(
            "اختر تحية مختلفة حسب الحدث أو الوقت أو شبكة Wi-Fi الحالية."
        )
        box.append(self.rules_group)

        return scroll

    # ------------------------------------------------------------------
    def _build_assistant_section(self, box: Gtk.Box) -> None:
        # --- قسم مدمج داخل الإعدادات (يعمل أيضاً في الخلفية عبر الوكيل) ---
        assistant_group = Adw.PreferencesGroup(title="المساعد الصوتي")
        assistant_group.set_description(
            "اقرأ نصاً بصوتك أو لخّصه. يعمل أيضاً تلقائياً عندما تطلب ذلك من الوكيل."
        )
        box.append(assistant_group)

        text_frame, text_inner = make_card(8)
        text_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        text_head.append(make_label("النص", "heading"))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        text_head.append(spacer)
        self.assistant_counter = make_label("٠ / ٨٠٠٠", "dim-label caption")
        text_head.append(self.assistant_counter)
        text_inner.append(text_head)

        self.assistant_buffer = Gtk.TextBuffer()
        self.assistant_buffer.connect("changed", self._on_assistant_text_changed)
        self.assistant_view = Gtk.TextView.new_with_buffer(self.assistant_buffer)
        self.assistant_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.assistant_view.set_top_margin(10)
        self.assistant_view.set_bottom_margin(10)
        self.assistant_view.set_left_margin(12)
        self.assistant_view.set_right_margin(12)
        self.assistant_view.add_css_class("greeting-text")
        assistant_scroll = Gtk.ScrolledWindow()
        assistant_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        assistant_scroll.set_min_content_height(170)
        assistant_scroll.set_max_content_height(320)
        assistant_scroll.add_css_class("text-scroll")
        assistant_scroll.set_child(self.assistant_view)
        text_inner.append(assistant_scroll)
        box.append(text_frame)

        buttons_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.assistant_speak_button = make_button(
            "اقرأ النص", "audio-volume-high-symbolic", "suggested-action"
        )
        self.assistant_speak_button.connect("clicked", lambda *_: self._assistant_speak(False))
        buttons_row.append(self.assistant_speak_button)

        summarize_button = make_button("لخّص واقرأ", "view-list-symbolic", "flat")
        summarize_button.connect("clicked", lambda *_: self._assistant_speak(True))
        buttons_row.append(summarize_button)

        save_button = make_button("حفظ WAV", "document-save-symbolic", "flat")
        save_button.connect("clicked", self._on_assistant_save)
        buttons_row.append(save_button)

        self.assistant_stop_button = make_button(
            "إيقاف", "media-playback-stop-symbolic", "flat"
        )
        self.assistant_stop_button.set_sensitive(False)
        self.assistant_stop_button.connect("clicked", self._on_stop_audio)
        buttons_row.append(self.assistant_stop_button)
        box.append(buttons_row)

        sources_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        clipboard_button = make_button("من الحافظة", "edit-paste-symbolic", "flat")
        clipboard_button.connect("clicked", self._on_assistant_clipboard)
        sources_row.append(clipboard_button)
        file_button = make_button("من ملف", "document-open-symbolic", "flat")
        file_button.connect("clicked", self._on_assistant_file)
        sources_row.append(file_button)
        sources_spacer = Gtk.Box()
        sources_spacer.set_hexpand(True)
        sources_row.append(sources_spacer)
        box.append(sources_row)

        self.assistant_status = Adw.ActionRow(title="جاهز")
        self.assistant_status.set_subtitle("اكتب نصاً أو اختر مصدراً، ثم اضغط «اقرأ النص».")
        self.assistant_spinner = Gtk.Spinner()
        self.assistant_spinner.set_valign(Gtk.Align.CENTER)
        self.assistant_status.add_suffix(self.assistant_spinner)
        status_group = Adw.PreferencesGroup(title="الحالة")
        status_group.add(self.assistant_status)
        box.append(status_group)

        summary_frame, summary_inner = make_card(8)
        summary_inner.append(make_label("ملخص اليوم", "heading"))
        self.summary_label = make_label(
            "اضغط «تحديث» لإنشاء ملخص بالتاريخ والتذكيرات والطقس.",
            "body",
            wrap=True,
        )
        self.summary_label.set_selectable(True)
        summary_inner.append(self.summary_label)
        summary_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        refresh_summary = make_button("تحديث", "view-refresh-symbolic", "flat")
        refresh_summary.connect("clicked", lambda *_: self._refresh_summary(force=True))
        summary_actions.append(refresh_summary)
        speak_summary = make_button("اقرأ الملخص", "audio-volume-high-symbolic", "flat")
        speak_summary.connect("clicked", self._on_speak_summary)
        summary_actions.append(speak_summary)
        summary_inner.append(summary_actions)
        box.append(summary_frame)

        voice_group = Adw.PreferencesGroup(title="الأوامر الصوتية")
        voice_group.set_description(
            "تعرّف محلي على أوامر قصيرة مثل: توقّف، كم الساعة، اقرأ الحافظة، ملخص اليوم، افتح الإعدادات."
        )
        self.voicecmd_status = Adw.ActionRow(title="التعرّف على الكلام غير مثبّت")
        self.voicecmd_status.set_subtitle(
            "يتطلب تنزيل نموذج عربي صغير (نحو 100 ميغابايت) لمرة واحدة."
        )
        self.voicecmd_install_button = Gtk.Button.new_with_label("تثبيت")
        self.voicecmd_install_button.set_valign(Gtk.Align.CENTER)
        self.voicecmd_install_button.connect("clicked", self._on_install_voicecmd)
        self.voicecmd_status.add_suffix(self.voicecmd_install_button)
        voice_group.add(self.voicecmd_status)

        self.voicecmd_listen_button = make_button(
            "استمع لأمر (٤ ثوانٍ)", "audio-input-microphone-symbolic", "flat"
        )
        self.voicecmd_listen_button.set_sensitive(False)
        self.voicecmd_listen_button.connect("clicked", self._on_listen_command)
        listen_row = Adw.ActionRow(title="جرّب أمراً صوتياً")
        listen_row.set_subtitle("سيُسجَّل أربع ثوانٍ ثم يُنفَّذ الأمر المطابق.")
        listen_row.add_suffix(self.voicecmd_listen_button)
        voice_group.add(listen_row)
        box.append(voice_group)

    # ------------------------------------------------------------------
    def _build_ai_section(self, box: Gtk.Box) -> None:

        # مزوّد الذكاء
        provider_group = Adw.PreferencesGroup(title="مزوّد الذكاء")
        provider_group.set_description(
            "LM Studio محلي بالكامل. Hermes Proxy خيار إضافي يمرّ عبر حساب Nous Portal."
        )
        provider_row = Adw.ActionRow(title="المزوّد")
        provider_row.set_subtitle("اختر المحلي أو Hermes، ثم اختبر الاتصال.")
        self.ai_provider_dropdown = Gtk.DropDown.new_from_strings(
            ["LM Studio (محلي)", "Hermes Proxy (Nous)"]
        )
        self.ai_provider_dropdown.set_valign(Gtk.Align.CENTER)
        self.ai_provider_dropdown.connect("notify::selected", self._on_ai_provider_changed)
        provider_row.add_suffix(self.ai_provider_dropdown)
        provider_group.add(provider_row)

        hermes_row = Adw.ActionRow(title="بروكسي Hermes")
        hermes_row.set_subtitle("يشغّل hermes proxy على 127.0.0.1:8645 ويختار نموذجاً مجانياً إن توفر.")
        self.ai_hermes_button = Gtk.Button.new_with_label("تشغيل وفحص")
        self.ai_hermes_button.set_valign(Gtk.Align.CENTER)
        self.ai_hermes_button.add_css_class("flat")
        self.ai_hermes_button.connect("clicked", lambda *_: self._on_hub_start_hermes())
        hermes_row.add_suffix(self.ai_hermes_button)
        provider_group.add(hermes_row)

        self.ai_provider_note = make_label(
            "LM Studio لا يرسل النصوص خارج جهازك. Hermes Proxy يرسلها إلى Nous Portal.",
            "dim-label caption", wrap=True,
        )
        provider_group.add(self.ai_provider_note)
        box.append(provider_group)

        # بطاقة الاتصال
        conn_frame, conn = make_card(10)
        conn.append(make_label("خادم LM Studio", "heading"))

        url_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.ai_url_entry = Gtk.Entry()
        self.ai_url_entry.set_hexpand(True)
        self.ai_url_entry.set_text(self.config.llm_base_url)
        self.ai_url_entry.set_placeholder_text("http://127.0.0.1:1234/v1")
        self.ai_url_entry.set_tooltip_text("عنوان خادم LM Studio المحلي")
        self.ai_url_entry.set_direction(Gtk.TextDirection.LTR)
        self.ai_url_entry.connect("activate", lambda *_: self._on_ai_refresh_models())
        url_row.append(self.ai_url_entry)

        self.ai_connect_button = make_button(
            "اتصال", "network-wired-symbolic", "suggested-action"
        )
        self.ai_connect_button.connect("clicked", self._on_ai_refresh_models)
        url_row.append(self.ai_connect_button)
        conn.append(url_row)

        model_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        model_row.append(make_label("النموذج", "heading"))
        self.ai_model_dropdown = Gtk.DropDown.new_from_strings(
            [self.config.llm_model or "لم يُتصل بعد"]
        )
        self.ai_model_dropdown.set_hexpand(True)
        self.ai_model_dropdown.set_sensitive(False)
        self.ai_model_dropdown.connect("notify::selected", self._on_ai_model_selected)
        model_row.append(self.ai_model_dropdown)

        self.ai_refresh_button = make_button("تحديث", "view-refresh-symbolic", "flat")
        self.ai_refresh_button.set_tooltip_text("تحديث قائمة النماذج من الخادم")
        self.ai_refresh_button.connect("clicked", self._on_ai_refresh_models)
        model_row.append(self.ai_refresh_button)
        conn.append(model_row)

        self.ai_status_row = Adw.ActionRow(title="غير متصل")
        self.ai_status_row.set_subtitle(
            "شغّل الخادم من LM Studio عبر Developer ← Start Server، ثم اضغط «اتصال»."
        )
        self.ai_status_icon = make_icon("network-offline-symbolic", 18)
        self.ai_status_icon.set_valign(Gtk.Align.CENTER)
        self.ai_status_row.add_prefix(self.ai_status_icon)
        self.ai_spinner = Gtk.Spinner()
        self.ai_spinner.set_valign(Gtk.Align.CENTER)
        self.ai_spinner.set_visible(False)
        self.ai_status_row.add_suffix(self.ai_spinner)
        conn.append(self.ai_status_row)

        hint = make_label(
            "يبقى كل شيء على جهازك: الخادم محلي والنموذج يعمل دون إنترنت. "
            "قد تحتاج إلى نموذج يدعم استدعاء الأدوات (Tool Calling).",
            "dim-label caption",
            wrap=True,
        )
        conn.append(hint)
        box.append(conn_frame)

        # المحادثة
        chat_frame, chat = make_card(8)
        chat_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chat_head.append(make_label("المحادثة", "heading"))
        chat_spacer = Gtk.Box()
        chat_spacer.set_hexpand(True)
        chat_head.append(chat_spacer)
        self.ai_clear_button = make_button("مسح", "edit-clear-symbolic", "flat")
        self.ai_clear_button.connect("clicked", self._on_ai_clear)
        chat_head.append(self.ai_clear_button)
        chat.append(chat_head)

        self.ai_buffer = Gtk.TextBuffer()
        self.ai_buffer.create_tag("user", weight=Pango.Weight.BOLD)
        self.ai_buffer.create_tag("assistant", weight=Pango.Weight.NORMAL)
        self.ai_buffer.create_tag(
            "tool", style=Pango.Style.ITALIC, foreground="#77767b"
        )
        self.ai_buffer.create_tag("error", weight=Pango.Weight.BOLD, foreground="#e01b24")
        self.ai_view = Gtk.TextView.new_with_buffer(self.ai_buffer)
        self.ai_view.set_editable(False)
        self.ai_view.set_cursor_visible(False)
        self.ai_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.ai_view.set_top_margin(10)
        self.ai_view.set_bottom_margin(10)
        self.ai_view.set_left_margin(12)
        self.ai_view.set_right_margin(12)
        self.ai_view.add_css_class("greeting-text")
        chat_scroll = Gtk.ScrolledWindow()
        chat_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        chat_scroll.set_min_content_height(150)
        chat_scroll.set_max_content_height(340)
        chat_scroll.add_css_class("text-scroll")
        chat_scroll.set_child(self.ai_view)
        chat.append(chat_scroll)

        self.ai_buffer.set_text(
            "أهلاً! اطلب مني فتح ملف، قراءة محتوى، تشغيل فيديو أو صوت، "
            "أو تغيير إعدادات Kai.\n"
        )

        prompt_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.ai_entry = Gtk.Entry()
        self.ai_entry.set_hexpand(True)
        self.ai_entry.set_placeholder_text("مثال: افتح مجلد التنزيلات ثم اقرأ أحدث ملف نصي فيه")
        self.ai_entry.connect("activate", self._on_ai_send)
        prompt_row.append(self.ai_entry)

        self.ai_send_button = make_button("أرسل", "send-to-symbolic", "suggested-action")
        self.ai_send_button.connect("clicked", self._on_ai_send)
        prompt_row.append(self.ai_send_button)

        self.ai_chat_spinner = Gtk.Spinner()
        self.ai_chat_spinner.set_valign(Gtk.Align.CENTER)
        self.ai_chat_spinner.set_visible(False)
        prompt_row.append(self.ai_chat_spinner)
        chat.append(prompt_row)
        box.append(chat_frame)

        # الخيارات
        options = Adw.PreferencesGroup(title="الخيارات")
        options.set_description("تحكّم في طريقة تنفيذ المساعد لأوامرك.")

        self.ai_confirm_switch = Adw.SwitchRow(title="اسأل قبل تنفيذ الأوامر الحساسة")
        self.ai_confirm_switch.set_subtitle(
            "تأكيد قبل فتح الملفات وتشغيل الوسائط وتغيير الإعدادات."
        )
        self.ai_confirm_switch.set_active(bool(self.config.llm_confirm))
        self.ai_confirm_switch.connect("notify::active", self._on_ai_confirm_changed)
        options.add(self.ai_confirm_switch)

        self.ai_speak_switch = Adw.SwitchRow(title="انطق ردود المساعد")
        self.ai_speak_switch.set_subtitle("يُقرأ الرد النهائي بصوتك المستنسخ.")
        self.ai_speak_switch.set_active(bool(self.config.llm_speak))
        self.ai_speak_switch.connect("notify::active", self._on_ai_speak_changed)
        options.add(self.ai_speak_switch)

        self.ai_voice_switch = Adw.SwitchRow(title="استخدم الذكاء للأوامر الصوتية")
        self.ai_voice_switch.set_subtitle(
            "الأوامر الصوتية غير المطابقة تُرسل إلى النموذج المحلي ويُقرأ ردّه."
        )
        self.ai_voice_switch.set_active(bool(self.config.llm_voice))
        self.ai_voice_switch.connect("notify::active", self._on_ai_voice_changed)
        options.add(self.ai_voice_switch)
        box.append(options)

        tips = make_label(
            "جرّب: «ما حالة التطبيق؟» · «افتح مجلد المستندات» · "
            "«شغّل هذا الملف الصوتي» · «غيّر سرعة الصوت إلى ١.٢» · "
            "«أضف تذكيراً الساعة ٨:٣٠ لشرب الماء».",
            "dim-label caption",
            wrap=True,
        )
        box.append(tips)

    # ------------------------------------------------------------------
    # مركز التواصل (Kai Hub)
    # ------------------------------------------------------------------
    def _build_hub_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "التواصل",
            "اربط واتساب وتيليجرام وMastodon وHermes. كل إرسال يحتاج تأكيداً، "
            "ولا يُقبل إلا مرسل إليه موجود في قائمة السماح.",
        )
        self._hub_status_labels = {}
        self._hub_dots = {}
        self._hub_last_status = {}

        # ----------------------------------------------------------
        # السياسة
        # ----------------------------------------------------------
        policy = Adw.PreferencesGroup(title="سياسة الإرسال")
        policy.set_description(
            "قائمة السماح إلزامية. لا يوجد إرسال جماعي أو رد تلقائي. "
            "سجل التدقيق لا يحفظ نص الرسالة، فقط طولها ونتيجة الإرسال."
        )

        self.hub_enabled_row = Adw.SwitchRow(title="تفعيل مركز التواصل")
        self.hub_enabled_row.set_subtitle("يبقى معطّلاً بالكامل عند إيقافه.")
        self.hub_enabled_row.set_active(bool(self.config.hub_enabled))
        self.hub_enabled_row.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("hub_enabled", row),
        )
        policy.add(self.hub_enabled_row)

        self.hub_webhook_row = Adw.SwitchRow(title="استقبال رسائل WhatsApp")
        self.hub_webhook_row.set_subtitle("يشغّل ويبهوك محلياً على 127.0.0.1 فقط.")
        self.hub_webhook_row.set_active(bool(self.config.hub_webhook_enabled))
        self.hub_webhook_row.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("hub_webhook_enabled", row),
        )
        policy.add(self.hub_webhook_row)

        port_row = Adw.SpinRow.new_with_range(1024, 65535, 1)
        port_row.set_title("منفذ الويبهوك المحلي")
        port_row.set_subtitle("افتراضياً 8765؛ غيّره إن كان المنفذ مستخدماً.")
        port_row.set_value(int(self.config.hub_webhook_port))
        port_row.connect(
            "notify::value",
            lambda row, _pspec: self._set_config_value(
                "hub_webhook_port", int(row.get_value())
            ),
        )
        self.hub_port_row = port_row
        policy.add(port_row)

        self.hub_public_url_entry = Gtk.Entry()
        self.hub_public_url_entry.set_hexpand(True)
        self.hub_public_url_entry.set_placeholder_text("https://kai.example.com")
        self.hub_public_url_entry.set_direction(Gtk.TextDirection.LTR)
        self.hub_public_url_entry.set_text(self.config.hub_webhook_public_url)
        self.hub_public_url_entry.connect(
            "changed",
            lambda entry: self._set_text_value(
                "hub_webhook_public_url", entry.get_text()
            ),
        )
        public_row = Adw.ActionRow(title="عنوان عام للويبهوك (اختياري)")
        public_row.set_subtitle(
            "إذا كان Evolution على جهاز آخر، ضع عنوان نفق HTTPS يصل إلى هذا الجهاز. "
            "الخادم نفسه يستمع على 127.0.0.1 فقط."
        )
        public_row.add_suffix(self.hub_public_url_entry)
        policy.add(public_row)

        rate_row = Adw.SpinRow.new_with_range(1, 120, 1)
        rate_row.set_title("حدّ الإرسال في الدقيقة")
        rate_row.set_subtitle("حماية من الإرسال المتكرر أو الأخطاء.")
        rate_row.set_value(int(self.config.hub_rate_limit))
        rate_row.connect(
            "notify::value",
            lambda row, _pspec: self._set_config_value(
                "hub_rate_limit", int(row.get_value())
            ),
        )
        self.hub_rate_row = rate_row
        policy.add(rate_row)

        allow_row = Adw.ActionRow(title="قائمة السماح")
        allow_row.set_subtitle(
            "سطر أو فاصلة بين الوجهات: whatsapp:+201234567890 · "
            "telegram:123456789 · hermes:telegram:123456789 · mastodon"
        )
        self.hub_allowlist_entry = Gtk.Entry()
        self.hub_allowlist_entry.set_hexpand(True)
        self.hub_allowlist_entry.set_width_chars(34)
        self.hub_allowlist_entry.set_placeholder_text("whatsapp:+201..., telegram:123..., mastodon")
        self.hub_allowlist_entry.set_text("\n".join(self.config.hub_allowlist))
        self.hub_allowlist_entry.connect("changed", self._on_hub_allowlist_changed)
        allow_row.add_suffix(self.hub_allowlist_entry)
        policy.add(allow_row)

        webhook_row = Adw.ActionRow(title="عنوان الويبهوك")
        webhook_row.set_subtitle("انسخه إلى Evolution API بعد تشغيل القناة.")
        copy_webhook = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        copy_webhook.set_valign(Gtk.Align.CENTER)
        copy_webhook.add_css_class("flat")
        copy_webhook.set_tooltip_text("نسخ عنوان الويبهوك")
        copy_webhook.connect("clicked", lambda *_: self._on_hub_copy_webhook())
        webhook_row.add_suffix(copy_webhook)
        policy.add(webhook_row)

        audit_row = Adw.ActionRow(title="سجل التدقيق")
        audit_row.set_subtitle(str(paths.HUB_AUDIT_FILE))
        open_audit = Gtk.Button.new_with_label("فتح")
        open_audit.set_valign(Gtk.Align.CENTER)
        open_audit.add_css_class("flat")
        open_audit.connect("clicked", lambda *_: self._open_file(paths.HUB_AUDIT_FILE))
        audit_row.add_suffix(open_audit)
        policy.add(audit_row)

        apply_row = Adw.ActionRow(title="تطبيق إعدادات التواصل")
        apply_row.set_subtitle(
            "يحدّث العامل فوراً بالقنوات والويبهوك الجديدة. لا يوقف التطبيق."
        )
        apply_button = Gtk.Button.new_with_label("تطبيق الآن")
        apply_button.set_valign(Gtk.Align.CENTER)
        apply_button.add_css_class("flat")
        apply_button.connect("clicked", lambda *_: self._hub_apply_now())
        apply_row.add_suffix(apply_button)
        policy.add(apply_row)
        box.append(policy)

        # ----------------------------------------------------------
        # القنوات
        # ----------------------------------------------------------
        channels_head = Adw.PreferencesGroup(title="القنوات")
        channels_head.set_description(
            "كل قناة اختيارية. الرموز تُحفظ مشفّرة محلياً. "
            "Evolution API مكوّن مفتوح المصدر بترخيص Apache-2.0 مع شرط إشعار."
        )
        box.append(channels_head)

        # WhatsApp / Evolution
        inner = self._hub_channel_card(
            box, "whatsapp", "WhatsApp عبر Evolution API",
            "واتساب عبر خدمة Evolution API التي تشغّلها أنت (محلياً أو على خادمك).",
        )
        self.hub_whatsapp_switch = Gtk.Switch()
        self.hub_whatsapp_switch.set_active(bool(self.config.evolution_enabled))
        self.hub_whatsapp_switch.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("evolution_enabled", row),
        )
        inner.append(self._hub_switch_row("تفعيل WhatsApp", self.hub_whatsapp_switch))
        self.hub_evolution_url = self._hub_entry(
            inner, "عنوان Evolution API", self.config.evolution_base_url,
            "http://127.0.0.1:8080", ltr=True,
        )
        self.hub_evolution_url.connect(
            "changed", lambda entry: self._set_text_value("evolution_base_url", entry.get_text())
        )
        self.hub_evolution_key = self._hub_entry(
            inner, "مفتاح API", self.config.evolution_api_key,
            "AUTHENTICATION_API_KEY", secret=True,
        )
        self.hub_evolution_key.connect(
            "changed", lambda entry: self._set_text_value("evolution_api_key", entry.get_text())
        )
        self.hub_evolution_instance = self._hub_entry(
            inner, "اسم النسخة", self.config.evolution_instance, "kai", ltr=True,
        )
        self.hub_evolution_instance.connect(
            "changed", lambda entry: self._set_text_value("evolution_instance", entry.get_text())
        )
        inner.append(
            self._hub_actions(
                [
                    ("فحص الاتصال", "view-refresh-symbolic", lambda *_: self._on_hub_test("whatsapp")),
                    ("تسجيل الويبهوك", "emblem-ok-symbolic", lambda *_: self._on_hub_register_webhook()),
                ]
            )
        )
        inner.append(
            make_label(
                "Evolution API — Apache-2.0 مع شرط إشعار. هذا التطبيق يستخدمه كخدمة خارجية "
                "اختيارية ولا يعيد توزيعه.",
                "dim-label caption", wrap=True,
            )
        )

        # Telegram
        inner = self._hub_channel_card(
            box, "telegram", "Telegram",
            "بوت رسمي عبر BotFather. الإرسال والاستقبال يحتاجان اتصالاً بالإنترنت.",
        )
        self.hub_telegram_switch = Gtk.Switch()
        self.hub_telegram_switch.set_active(bool(self.config.telegram_enabled))
        self.hub_telegram_switch.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("telegram_enabled", row),
        )
        inner.append(self._hub_switch_row("تفعيل Telegram", self.hub_telegram_switch))
        self.hub_telegram_token = self._hub_entry(
            inner, "رمز البوت", self.config.telegram_token, "123456:ABC...", secret=True,
        )
        self.hub_telegram_token.connect(
            "changed", lambda entry: self._set_text_value("telegram_token", entry.get_text())
        )
        inner.append(
            self._hub_actions(
                [("فحص البوت", "view-refresh-symbolic", lambda *_: self._on_hub_test("telegram"))]
            )
        )

        # Mastodon
        inner = self._hub_channel_card(
            box, "mastodon", "Mastodon",
            "نشر إلى حسابك عبر API الرسمي. لا نشر تلقائي ولا رسائل جماعية.",
        )
        self.hub_mastodon_switch = Gtk.Switch()
        self.hub_mastodon_switch.set_active(bool(self.config.mastodon_enabled))
        self.hub_mastodon_switch.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("mastodon_enabled", row),
        )
        inner.append(self._hub_switch_row("تفعيل Mastodon", self.hub_mastodon_switch))
        self.hub_mastodon_url = self._hub_entry(
            inner, "عنوان الخادم", self.config.mastodon_base_url,
            "https://mastodon.social", ltr=True,
        )
        self.hub_mastodon_url.connect(
            "changed", lambda entry: self._set_text_value("mastodon_base_url", entry.get_text())
        )
        self.hub_mastodon_token = self._hub_entry(
            inner, "رمز الوصول", self.config.mastodon_token, "Access token", secret=True,
        )
        self.hub_mastodon_token.connect(
            "changed", lambda entry: self._set_text_value("mastodon_token", entry.get_text())
        )
        visibility_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        visibility_row.append(make_label("ظهور المنشور", "dim-label"))
        self.hub_mastodon_visibility = Gtk.DropDown.new_from_strings(
            ["عام", "غير مدرج", "خاص", "مباشر"]
        )
        self.hub_mastodon_visibility.set_selected(
            {"public": 0, "unlisted": 1, "private": 2, "direct": 3}.get(
                self.config.hub_mastodon_visibility, 1
            )
        )
        self.hub_mastodon_visibility.connect(
            "notify::selected",
            lambda dropdown, _pspec: self._set_config_value(
                "hub_mastodon_visibility",
                ["public", "unlisted", "private", "direct"][
                    max(0, min(3, dropdown.get_selected()))
                ],
            ),
        )
        visibility_row.append(self.hub_mastodon_visibility)
        inner.append(visibility_row)
        inner.append(
            self._hub_actions(
                [("فحص الحساب", "view-refresh-symbolic", lambda *_: self._on_hub_test("mastodon"))]
            )
        )

        # Hermes
        inner = self._hub_channel_card(
            box, "hermes", "Hermes Agent",
            "Hermes مثبّت محلياً. يمكن استخدام بوابته للإرسال أو بروكسيه للذكاء.",
        )
        self.hub_hermes_switch = Gtk.Switch()
        self.hub_hermes_switch.set_active(bool(self.config.hermes_enabled))
        self.hub_hermes_switch.connect(
            "notify::active",
            lambda row, _pspec: self._on_hub_switch("hermes_enabled", row),
        )
        inner.append(self._hub_switch_row("تفعيل Hermes", self.hub_hermes_switch))
        self.hub_hermes_bin = self._hub_entry(
            inner, "مسار Hermes (اختياري)", self.config.hermes_bin,
            "اتركه فارغاً للاكتشاف التلقائي", ltr=True,
        )
        self.hub_hermes_bin.connect(
            "changed", lambda entry: self._set_text_value("hermes_bin", entry.get_text())
        )
        self.hub_hermes_targets = make_label("الوجهات: غير معروفة", "dim-label caption", wrap=True)
        inner.append(self.hub_hermes_targets)
        inner.append(
            self._hub_actions(
                [
                    ("فحص", "view-refresh-symbolic", lambda *_: self._on_hub_test("hermes")),
                    ("تشغيل بروكسي الذكاء", "media-playback-start-symbolic", lambda *_: self._on_hub_start_hermes()),
                ]
            )
        )
        inner.append(
            make_label(
                "بروكسي Hermes يرسل النصوص إلى Nous Portal (سحابي). "
                "لا تستخدمه للنصوص الحساسة. LM Studio يبقى الخيار المحلي الكامل.",
                "dim-label caption", wrap=True,
            )
        )

        # ----------------------------------------------------------
        # الإرسال
        # ----------------------------------------------------------
        compose_frame, compose = make_card(10)
        compose.append(make_label("إرسال رسالة", "heading"))
        compose.append(
            make_label(
                "لا يُرسل شيء قبل تأكيدك، ولا تُقبل الوجهة خارج قائمة السماح.",
                "dim-label caption", wrap=True,
            )
        )
        provider_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hub_provider_dropdown = Gtk.DropDown.new_from_strings(
            ["WhatsApp", "Telegram", "Mastodon", "Hermes"]
        )
        self.hub_provider_dropdown.connect("notify::selected", self._on_hub_provider_changed)
        provider_row.append(self.hub_provider_dropdown)
        self.hub_target_entry = Gtk.Entry()
        self.hub_target_entry.set_hexpand(True)
        self.hub_target_entry.set_placeholder_text("+201234567890")
        provider_row.append(self.hub_target_entry)
        compose.append(provider_row)
        self.hub_target_hint = make_label(
            "وجهة WhatsApp: رقم دولي دون مسافات.", "dim-label caption", wrap=True
        )
        compose.append(self.hub_target_hint)

        self.hub_message_buffer = Gtk.TextBuffer()
        self.hub_message_view = Gtk.TextView.new_with_buffer(self.hub_message_buffer)
        self.hub_message_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.hub_message_view.set_top_margin(8)
        self.hub_message_view.set_bottom_margin(8)
        self.hub_message_view.set_left_margin(10)
        self.hub_message_view.set_right_margin(10)
        self.hub_message_view.add_css_class("greeting-text")
        message_scroll = Gtk.ScrolledWindow()
        message_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        message_scroll.set_min_content_height(90)
        message_scroll.set_max_content_height(180)
        message_scroll.add_css_class("text-scroll")
        message_scroll.set_child(self.hub_message_view)
        compose.append(message_scroll)

        send_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.hub_send_button = make_button(
            "إرسال بعد التأكيد", "send-to-symbolic", "suggested-action"
        )
        self.hub_send_button.connect("clicked", self._on_hub_send_clicked)
        send_row.append(self.hub_send_button)
        self.hub_send_spinner = Gtk.Spinner()
        self.hub_send_spinner.set_valign(Gtk.Align.CENTER)
        self.hub_send_spinner.set_visible(False)
        send_row.append(self.hub_send_spinner)
        self.hub_send_status = make_label("جاهز", "dim-label caption", wrap=True)
        self.hub_send_status.set_hexpand(True)
        send_row.append(self.hub_send_status)
        compose.append(send_row)
        box.append(compose_frame)

        # ----------------------------------------------------------
        # صندوق الوارد
        # ----------------------------------------------------------
        self.hub_inbox_group = Adw.PreferencesGroup(title="صندوق الوارد")
        self.hub_inbox_group.set_description(
            "رسائل واردة من القنوات المفعّلة. لا يوجد رد تلقائي."
        )
        inbox_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        refresh_inbox = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_inbox.set_tooltip_text("تحديث صندوق الوارد")
        refresh_inbox.add_css_class("flat")
        refresh_inbox.connect("clicked", lambda *_: self._refresh_hub_inbox())
        inbox_actions.append(refresh_inbox)
        mark_read = Gtk.Button.new_from_icon_name("object-select-symbolic")
        mark_read.set_tooltip_text("تعليم الكل كمقروء")
        mark_read.add_css_class("flat")
        mark_read.connect("clicked", lambda *_: self._on_hub_mark_read())
        inbox_actions.append(mark_read)
        clear_inbox = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        clear_inbox.set_tooltip_text("مسح صندوق الوارد")
        clear_inbox.add_css_class("flat")
        clear_inbox.connect("clicked", lambda *_: self._on_hub_clear_inbox())
        inbox_actions.append(clear_inbox)
        self.hub_inbox_group.set_header_suffix(inbox_actions)
        box.append(self.hub_inbox_group)
        GLib.timeout_add(500, self._refresh_hub_inbox)

        # ----------------------------------------------------------
        # الخصوصية
        # ----------------------------------------------------------
        privacy = Adw.PreferencesGroup(title="الخصوصية والتراخيص")
        privacy.add(
            self._hub_info_row(
                "Hermes Agent",
                "مشروع مفتوح المصدر بترخيص MIT. تكامل اختياري ولا يُعاد توزيعه مع Kai.",
            )
        )
        privacy.add(
            self._hub_info_row(
                "Evolution API",
                "Apache-2.0 مع شرط إشعار. يعمل كخدمة خارجية اختيارية؛ راجع THIRD_PARTY_NOTICES.",
            )
        )
        privacy.add(
            self._hub_info_row(
                "تنبيه الشبكة",
                "Telegram وMastodon وHermes Proxy تستخدم الإنترنت. WhatsApp يعتمد على خادم Evolution الذي تختاره.",
            )
        )
        if not security.crypto_available():
            privacy.add(
                self._hub_info_row(
                    "تحذير التشفير",
                    "مكتبة cryptography غير مثبّتة. الرموز ستُحفظ بعلامة plain:v1 غير مشفّرة. "
                    "ثبّت python3-cryptography فوراً.",
                )
            )
        box.append(privacy)

        GLib.timeout_add(700, self._refresh_hub_status)
        GLib.timeout_add_seconds(5, self._hub_inbox_tick)
        return scroll

    # ------------------------------------------------------------------
    def _hub_channel_card(self, box: Gtk.Box, provider_id: str, title: str, subtitle: str) -> Gtk.Box:
        frame, inner = make_card(8)
        head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        dot = Gtk.Label(label="●")
        dot.add_css_class("kai-status-dot")
        dot.add_css_class("dot-off")
        head.append(dot)
        head.append(make_label(title, "heading"))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        head.append(spacer)
        status = make_label("غير مفحوص", "dim-label caption")
        head.append(status)
        inner.append(head)
        inner.append(make_label(subtitle, "dim-label caption", wrap=True))
        box.append(frame)
        self._hub_status_labels[provider_id] = status
        self._hub_dots[provider_id] = dot
        return inner

    @staticmethod
    def _hub_switch_row(title: str, switch: Gtk.Switch) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.append(make_label(title, "body"))
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)
        switch.set_valign(Gtk.Align.CENTER)
        row.append(switch)
        return row

    @staticmethod
    def _hub_entry(
        box: Gtk.Box,
        title: str,
        value: str,
        placeholder: str,
        *,
        secret: bool = False,
        ltr: bool = False,
    ) -> Gtk.Entry:
        box.append(make_label(title, "dim-label caption"))
        entry = Gtk.Entry()
        entry.set_hexpand(True)
        entry.set_placeholder_text(placeholder)
        entry.set_text(str(value or ""))
        if secret:
            entry.set_visibility(False)
            entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        if ltr:
            entry.set_direction(Gtk.TextDirection.LTR)
        box.append(entry)
        return entry

    @staticmethod
    def _hub_actions(items: list[tuple[str, str, object]]) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for label, icon, callback in items:
            button = make_button(label, icon, "flat")
            button.connect("clicked", callback)
            row.append(button)
        return row

    @staticmethod
    def _hub_info_row(title: str, subtitle: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        row.set_subtitle(subtitle)
        return row

    # ------------------------------------------------------------------
    # أحداث مركز التواصل
    # ------------------------------------------------------------------
    def _on_hub_switch(self, attr: str, row) -> None:
        self._set_config_value(attr, bool(row.get_active()))
        if self._loading_ui:
            return
        self._schedule_hub_apply()
        if attr in ("hub_enabled", "hub_webhook_enabled"):
            self._refresh_hub_status()

    def _schedule_hub_apply(self) -> None:
        if self._hub_apply_timeout_id:
            try:
                GLib.source_remove(self._hub_apply_timeout_id)
            except Exception:  # noqa: BLE001
                pass
        self._hub_apply_timeout_id = GLib.timeout_add(900, self._hub_apply_timeout)

    def _hub_apply_timeout(self) -> bool:
        self._hub_apply_timeout_id = 0
        self._hub_apply_now()
        return False

    def _hub_apply_now(self) -> None:
        if self._hub_apply_busy:
            return
        if self._hub_apply_timeout_id:
            try:
                GLib.source_remove(self._hub_apply_timeout_id)
            except Exception:  # noqa: BLE001
                pass
            self._hub_apply_timeout_id = 0
        try:
            self.config.save()
        except OSError as exc:
            self._toast(f"تعذّر حفظ إعدادات التواصل: {exc}")
            return
        self._hub_apply_busy = True
        self._toast("جارٍ تطبيق إعدادات التواصل على العامل…")

        def work() -> None:
            try:
                result = control.send("hub-reload")
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": str(exc)}
            GLib.idle_add(self._hub_apply_done, result)

        threading.Thread(target=work, daemon=True, name="kai-hub-apply").start()

    def _hub_apply_done(self, result: dict) -> bool:
        self._hub_apply_busy = False
        if result.get("ok"):
            self._toast("طُبّقت إعدادات التواصل.")
        else:
            error = str(result.get("error") or "")
            if "غير مشغّل" in error or "تعذّر الاتصال" in error:
                self._toast("حُفظت الإعدادات؛ ستُطبّق عند تشغيل العامل.")
            else:
                self._toast(f"تعذّر تطبيق إعدادات التواصل: {error[:150]}")
        self._refresh_hub_status()
        return False

    def _hub_inbox_tick(self) -> bool:
        if hasattr(self, "hub_inbox_group"):
            self._refresh_hub_inbox()
        return True

    def _on_hub_allowlist_changed(self, entry: Gtk.Entry) -> None:
        if self._loading_ui:
            return
        raw = entry.get_text().replace(",", "\n").replace("؛", "\n").replace(";", "\n")
        values: list[str] = []
        for line in raw.splitlines():
            text = line.strip()
            if text and text not in values:
                values.append(text[:300])
        self._set_config_value("hub_allowlist", values[:200])

    def _on_hub_provider_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        index = max(0, min(3, dropdown.get_selected()))
        placeholders = [
            ("+201234567890", "وجهة WhatsApp: رقم دولي دون مسافات."),
            ("123456789 أو @channel", "معرّف محادثة Telegram أو اسم قناة."),
            ("self", "Mastodon ينشر إلى حسابك؛ اكتب self."),
            ("telegram:123456789", "وجهة Hermes مثل telegram أو telegram:123456789."),
        ]
        self.hub_target_entry.set_placeholder_text(placeholders[index][0])
        self.hub_target_hint.set_text(placeholders[index][1])

    def _on_hub_test(self, provider_id: str) -> None:
        label = self._hub_status_labels.get(provider_id)
        if label is not None:
            label.set_text("جارٍ الفحص…")

        def work() -> None:
            try:
                hub = kai_hub.Hub(self.config)
                provider = hub.provider(provider_id)
                status = provider.status() if provider is not None else None
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._hub_test_failed, provider_id, str(exc))
                return
            if status is None:
                GLib.idle_add(self._hub_test_failed, provider_id, "مزوّد غير معروف.")
                return
            GLib.idle_add(self._hub_status_done, provider_id, status)

        threading.Thread(target=work, daemon=True, name=f"kai-hub-test-{provider_id}").start()

    def _hub_test_failed(self, provider_id: str, message: str) -> bool:
        label = self._hub_status_labels.get(provider_id)
        if label is not None:
            label.set_text("خطأ")
            label.set_tooltip_text(message)
        dot = self._hub_dots.get(provider_id)
        if dot is not None:
            self._hub_set_dot(dot, ok=False)
        return False

    def _hub_status_done(self, provider_id: str, status) -> bool:
        self._hub_last_status[provider_id] = status
        label = self._hub_status_labels.get(provider_id)
        if label is not None:
            label.set_text(status.label)
            label.set_tooltip_text(status.detail)
        dot = self._hub_dots.get(provider_id)
        if dot is not None:
            self._hub_set_dot(dot, ok=bool(status.ok))
        if provider_id == "hermes":
            targets = status.extra.get("targets") if isinstance(status.extra, dict) else None
            self.hub_hermes_targets.set_text(
                "الوجهات: " + ("، ".join(targets) if targets else "لا توجد منصات مُعدّة بعد")
            )
        return False

    @staticmethod
    def _hub_set_dot(dot: Gtk.Label, *, ok: bool) -> None:
        for cls in ("dot-idle", "dot-active", "dot-thinking", "dot-speaking", "dot-off", "dot-error"):
            dot.remove_css_class(cls)
        dot.add_css_class("dot-active" if ok else "dot-error")

    def _refresh_hub_status(self) -> bool:
        if self._hub_status_busy:
            return False
        self._hub_status_busy = True

        def work() -> None:
            try:
                hub = kai_hub.Hub(self.config)
                statuses = hub.status_all()
            except Exception:  # noqa: BLE001
                statuses = []
            GLib.idle_add(self._hub_status_all_done, statuses)

        threading.Thread(target=work, daemon=True, name="kai-hub-status").start()
        return False

    def _hub_status_all_done(self, statuses: list) -> bool:
        self._hub_status_busy = False
        for status in statuses:
            self._hub_status_done(status.provider, status)
        return False

    def _on_hub_copy_webhook(self) -> None:
        try:
            hub = kai_hub.Hub(self.config)
            url = hub.webhook_url()
        except Exception as exc:  # noqa: BLE001
            self._toast(f"تعذّر إنشاء عنوان الويبهوك: {exc}")
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._toast(url)
            return
        display.get_clipboard().set(url)
        self._toast("نُسخ عنوان الويبهوك. الصقه في Evolution API.")

    def _on_hub_register_webhook(self) -> None:
        self._toast("جارٍ تسجيل الويبهوك في Evolution…")

        def work() -> None:
            try:
                hub = kai_hub.Hub(self.config)
                ok, detail = hub.register_evolution_webhook()
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, str(exc)
            GLib.idle_add(self._hub_register_done, ok, detail)

        threading.Thread(target=work, daemon=True, name="kai-hub-webhook").start()

    def _hub_register_done(self, ok: bool, detail: str) -> bool:
        self._toast(detail[:180])
        if ok:
            self._refresh_hub_status()
        return False

    def _on_hub_start_hermes(self) -> None:
        self._toast("جارٍ تشغيل بروكسي Hermes…")

        def work() -> None:
            try:
                hub = kai_hub.Hub(self.config)
                ok, detail, model = hub.hermes.ensure_proxy_model()
            except Exception as exc:  # noqa: BLE001
                ok, detail, model = False, str(exc), ""
            GLib.idle_add(self._hub_hermes_done, ok, detail, model)

        threading.Thread(target=work, daemon=True, name="kai-hub-hermes").start()

    def _hub_hermes_done(self, ok: bool, detail: str, model: str) -> bool:
        if not ok:
            self._toast(detail[:200])
            return False
        self.config.llm_provider = "hermes"
        self.config.llm_base_url = f"http://127.0.0.1:{int(self.config.hermes_proxy_port)}/v1"
        if model:
            self.config.llm_model = model
        self._save_config()
        self._apply_config_to_ui()
        self._refresh_hub_status()
        self._toast(f"{detail} النموذج: {model or 'تلقائي'}")
        return False

    def _on_hub_send_clicked(self, _button=None) -> None:
        if self._hub_send_busy:
            return
        index = max(0, min(3, self.hub_provider_dropdown.get_selected()))
        provider_id = ["whatsapp", "telegram", "mastodon", "hermes"][index]
        names = ["WhatsApp", "Telegram", "Mastodon", "Hermes"]
        target = self.hub_target_entry.get_text().strip()
        buffer = self.hub_message_buffer
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()
        if not target:
            self._toast("اكتب وجهة الإرسال أولاً.")
            return
        if not text:
            self._toast("اكتب نص الرسالة أولاً.")
            return
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("تأكيد الإرسال")
        dialog.set_body(
            f"{names[index]} → {target}\n\n{text[:240]}"
            + ("…" if len(text) > 240 else "")
        )
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("send", "إرسال")
        dialog.set_response_appearance("send", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response == "send":
                self._hub_do_send(provider_id, target, text)

        dialog.connect("response", on_response)
        dialog.present()

    def _hub_do_send(self, provider_id: str, target: str, text: str) -> None:
        self._hub_send_busy = True
        self.hub_send_button.set_sensitive(False)
        self.hub_send_spinner.set_visible(True)
        self.hub_send_spinner.start()
        self.hub_send_status.set_text("جارٍ الإرسال…")

        def work() -> None:
            try:
                hub = kai_hub.Hub(self.config)
                result = hub.send(provider_id, target, text, confirmed=True)
            except Exception as exc:  # noqa: BLE001
                result = kai_hub.SendResult(False, provider_id, target, error=str(exc))
            GLib.idle_add(self._hub_send_done, result)

        threading.Thread(target=work, daemon=True, name="kai-hub-send").start()

    def _hub_send_done(self, result) -> bool:
        self._hub_send_busy = False
        self.hub_send_button.set_sensitive(True)
        self.hub_send_spinner.stop()
        self.hub_send_spinner.set_visible(False)
        if result.ok:
            self.hub_send_status.set_text(result.detail or "أُرسلت الرسالة.")
            self.hub_message_buffer.set_text("")
            self._toast("أُرسلت الرسالة.")
            self._refresh_hub_inbox()
        else:
            self.hub_send_status.set_text(result.error or "تعذّر الإرسال.")
            self._toast((result.error or "تعذّر الإرسال.")[:180])
        return False

    def _refresh_hub_inbox(self) -> bool:
        if not hasattr(self, "hub_inbox_group"):
            return False
        try:
            hub = kai_hub.Hub(self.config)
            messages = hub.read_inbox(limit=24)
            unread = hub.unread_count()
        except Exception as exc:  # noqa: BLE001
            messages, unread = [], 0
            self.hub_inbox_group.set_description(str(exc)[:180])
            return False
        signature = tuple((message.id, bool(message.unread)) for message in messages)
        if signature == self._hub_inbox_signature:
            self.hub_inbox_group.set_description(
                f"{unread} غير مقروءة" if unread else "لا رسائل غير مقروءة"
            )
            return False
        self._hub_inbox_signature = signature
        for row in self._hub_inbox_rows:
            try:
                self.hub_inbox_group.remove(row)
            except Exception:  # noqa: BLE001
                pass
        self._hub_inbox_rows = []
        self.hub_inbox_group.set_description(
            f"{unread} غير مقروءة" if unread else "لا رسائل غير مقروءة"
        )
        if not messages:
            row = Adw.ActionRow(title="لا توجد رسائل بعد")
            row.set_subtitle("ستظهر هنا رسائل WhatsApp وTelegram وMastodon الواردة.")
            self.hub_inbox_group.add(row)
            self._hub_inbox_rows.append(row)
            return False
        labels = {"whatsapp": "WhatsApp", "telegram": "Telegram", "mastodon": "Mastodon"}
        for message in messages:
            row = Adw.ActionRow(title=f"{labels.get(message.provider, message.provider)} · {message.sender}")
            body = message.text.replace("\n", " ").strip()
            row.set_subtitle(body[:180] + ("…" if len(body) > 180 else ""))
            if message.unread:
                row.add_prefix(make_icon("mail-unread-symbolic", 16))
            stamp = datetime.fromtimestamp(message.timestamp).strftime("%H:%M")
            suffix = make_label(stamp, "dim-label caption")
            row.add_suffix(suffix)
            self.hub_inbox_group.add(row)
            self._hub_inbox_rows.append(row)
        return False

    def _on_hub_mark_read(self) -> None:
        try:
            kai_hub.Hub(self.config).inbox.mark_all_read()
        except Exception as exc:  # noqa: BLE001
            self._toast(f"تعذّر تعليم الرسائل: {exc}")
            return
        self._hub_inbox_signature = None
        self._refresh_hub_inbox()

    def _on_hub_clear_inbox(self) -> None:
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("مسح صندوق الوارد؟")
        dialog.set_body("سيُحذف سجل الرسائل الواردة فقط. لن تُحذف إعدادات القنوات.")
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("clear", "مسح")
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "clear":
                return
            try:
                kai_hub.Hub(self.config).clear_inbox()
            except Exception as exc:  # noqa: BLE001
                self._toast(f"تعذّر المسح: {exc}")
                return
            self._hub_inbox_signature = None
            self._refresh_hub_inbox()

        dialog.connect("response", on_response)
        dialog.present()

    # ------------------------------------------------------------------
    def _build_visual_page(self) -> Gtk.Widget:
        """المجسم هو الصفحة الرئيسية: مشهد كامل مع طبقة تحكم عائمة."""
        overlay = Gtk.Overlay()
        overlay.set_vexpand(True)
        overlay.set_hexpand(True)
        overlay.add_css_class("kai-stage")

        self.visual_area = visualizer.VisualizerArea()
        self.visual_area.set_shape(self.config.visual_shape)
        self.visual_area.set_source(self.config.visual_source)
        self.visual_area.set_quality(self.config.visual_quality)
        self.visual_area.sensitivity = float(self.config.visual_sensitivity)
        self.visual_area.speed = float(self.config.visual_speed)
        self.visual_area.on_status = self._on_visual_status
        overlay.set_child(self.visual_area)

        # شارة علوية صغيرة: كل شيء محلي.
        top_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        top_wrap.set_halign(Gtk.Align.END)
        top_wrap.set_valign(Gtk.Align.START)
        top_wrap.set_margin_top(18)
        top_wrap.set_margin_end(18)
        top_wrap.set_margin_start(18)
        local_chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        local_chip.add_css_class("kai-local-chip")
        local_chip.append(Gtk.Image.new_from_icon_name("security-high-symbolic"))
        local_chip.append(make_label("محلي ١٠٠٪", "kai-local-label"))
        top_wrap.append(local_chip)
        overlay.add_overlay(top_wrap)

        # طبقة التحكم السفلية.
        hud_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        hud_wrap.set_valign(Gtk.Align.END)
        hud_wrap.set_halign(Gtk.Align.FILL)
        hud_wrap.set_margin_top(18)
        hud_wrap.set_margin_bottom(18)
        hud_wrap.set_margin_start(20)
        hud_wrap.set_margin_end(20)

        hud = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        hud.add_css_class("kai-hud")

        state_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.hud_dot = Gtk.Label(label="●")
        self.hud_dot.add_css_class("kai-status-dot")
        self.hud_dot.add_css_class("dot-off")
        state_row.append(self.hud_dot)
        state_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        state_box.set_hexpand(True)
        self.hud_state_label = make_label("الوكيل متوقف", "kai-hud-title")
        state_box.append(self.hud_state_label)
        self.hud_heard_label = make_label(
            f"قل «{self.config.wake_word}» لتبدأ…", "kai-hud-sub", wrap=True
        )
        state_box.append(self.hud_heard_label)
        state_row.append(state_box)

        source_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        source_buttons.add_css_class("linked")
        source_buttons.add_css_class("kai-hud-linked")
        self.visual_out_button = Gtk.ToggleButton(label=visualizer.SOURCE_NAMES[0])
        self.visual_out_button.set_tooltip_text("يتفاعل المجسم مع الصوت الذي يشغّله الجهاز")
        self.visual_in_button = Gtk.ToggleButton(label=visualizer.SOURCE_NAMES[1])
        self.visual_in_button.set_tooltip_text("يتفاعل المجسم مع صوت الميكروفون")
        self.visual_in_button.set_group(self.visual_out_button)
        if self.config.visual_source == "input":
            self.visual_in_button.set_active(True)
        else:
            self.visual_out_button.set_active(True)
        self.visual_out_button.connect("toggled", self._on_visual_source, "output")
        self.visual_in_button.connect("toggled", self._on_visual_source, "input")
        source_buttons.append(self.visual_out_button)
        source_buttons.append(self.visual_in_button)
        state_row.append(source_buttons)

        self.visual_shape_dropdown = Gtk.DropDown.new_from_strings(visualizer.SHAPE_NAMES)
        shape_index = (
            visualizer.SHAPE_IDS.index(self.config.visual_shape)
            if self.config.visual_shape in visualizer.SHAPE_IDS
            else 0
        )
        self.visual_shape_dropdown.set_selected(shape_index)
        self.visual_shape_dropdown.set_valign(Gtk.Align.CENTER)
        self.visual_shape_dropdown.add_css_class("kai-hud-drop")
        self.visual_shape_dropdown.connect("notify::selected", self._on_visual_shape)
        state_row.append(self.visual_shape_dropdown)
        hud.append(state_row)

        self.hud_reply_label = make_label("", "kai-hud-reply", wrap=True)
        self.hud_reply_label.set_visible(False)
        hud.append(self.hud_reply_label)

        bottom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        bottom_row.append(make_label("الحساسية", "kai-hud-label"))
        self.visual_sensitivity_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0.5, 3.0, 0.1
        )
        self.visual_sensitivity_scale.set_value(float(self.config.visual_sensitivity))
        self.visual_sensitivity_scale.set_hexpand(True)
        self.visual_sensitivity_scale.set_draw_value(False)
        self.visual_sensitivity_scale.add_css_class("kai-hud-scale")
        self.visual_sensitivity_scale.set_tooltip_text("مدى استجابة المجسم لشدة الصوت")
        self.visual_sensitivity_scale.connect("value-changed", self._on_visual_sensitivity)
        bottom_row.append(self.visual_sensitivity_scale)

        self.visual_status = make_label("", "kai-hud-status", wrap=True)
        self.visual_status.set_visible(False)
        self.visual_status.set_text("المشهد يستجيب للصوت الخارجي. بدّل المصدر للاستماع للميكروفون.")
        bottom_row.append(self.visual_status)
        hud.append(bottom_row)

        hud_wrap.append(hud)
        overlay.add_overlay(hud_wrap)
        return overlay

    def _on_visible_page_changed(self, stack: Adw.ViewStack, _pspec) -> None:
        page = stack.get_visible_child_name() or "visual"
        self._update_nav(page)
        area = getattr(self, "visual_area", None)
        if area is None:
            return
        if page == "visual":
            area.start_monitor()
        else:
            area.stop_monitor()

    def _on_visual_status(self, message: str) -> None:
        label = getattr(self, "visual_status", None)
        if label is None:
            return
        label.set_text(
            message or "المشهد يستجيب للصوت. بدّل المصدر للاستماع للميكروفون."
        )
        area = getattr(self, "visual_area", None)
        if area is not None:
            area.set_tooltip_text(label.get_text())

    def _on_visual_source(self, button: Gtk.ToggleButton, source: str) -> None:
        if self._loading_ui or not button.get_active():
            return
        self.config.visual_source = source
        self._schedule_config_save()
        area = getattr(self, "visual_area", None)
        if area is not None:
            area.set_source(source)

    def _on_visual_shape(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        if 0 <= index < len(visualizer.SHAPE_IDS):
            scene = visualizer.SHAPE_IDS[index]
            self.config.visual_shape = scene
            self._schedule_config_save()
            area = getattr(self, "visual_area", None)
            if area is not None:
                area.set_scene(scene)
            other = getattr(self, "visual_scene_setting", None)
            if other is not None and other.get_selected() != index:
                self._loading_ui = True
                try:
                    other.set_selected(index)
                finally:
                    self._loading_ui = False

    def _on_visual_scene_setting(self, dropdown: Gtk.DropDown, _pspec) -> None:
        self._on_visual_shape(dropdown, _pspec)

    def _on_visual_sensitivity(self, scale: Gtk.Scale) -> None:
        if self._loading_ui:
            return
        value = round(float(scale.get_value()), 2)
        self.config.visual_sensitivity = value
        self._schedule_config_save()
        area = getattr(self, "visual_area", None)
        if area is not None:
            area.sensitivity = value

    def _on_visual_quality(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        qualities = ("low", "balanced", "high")
        if 0 <= index < len(qualities):
            self.config.visual_quality = qualities[index]
            self._schedule_config_save()
            area = getattr(self, "visual_area", None)
            if area is not None:
                area.set_quality(qualities[index])

    def _on_visual_speed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        speeds = (0.6, 1.0, 1.5)
        if 0 <= index < len(speeds):
            self.config.visual_speed = speeds[index]
            self._schedule_config_save()
            area = getattr(self, "visual_area", None)
            if area is not None:
                area.speed = speeds[index]

    # ------------------------------------------------------------------
    def _build_settings_page(self) -> Gtk.ScrolledWindow:
        scroll, box = page_shell(
            "الإعدادات",
            "اضبط الصوت والتحيات والأمان والمظهر، وأدر المحرك والبيانات.",
        )

        # ----------------------------------------------------------
        # الأسلوب والنطق
        # ----------------------------------------------------------
        style_group = Adw.PreferencesGroup(title="النطق والأسلوب")
        style_group.set_description(
            "تُطبَّق هذه الخيارات على التحية والمساعد والتذكيرات عند التوليد."
        )

        dialect_row = Adw.ActionRow(title="اللهجة")
        dialect_row.set_subtitle("تحويل تلقائي لبعض الكلمات الشائعة قبل النطق")
        self.dialect_setting = Gtk.DropDown.new_from_strings(DIALECT_NAMES)
        self.dialect_setting.set_valign(Gtk.Align.CENTER)
        self.dialect_setting.connect(
            "notify::selected",
            lambda dropdown, _pspec: self._set_choice("dialect", DIALECT_CODES, dropdown),
        )
        dialect_row.add_suffix(self.dialect_setting)
        style_group.add(dialect_row)

        style_row = Adw.ActionRow(title="أسلوب الأداء")
        style_row.set_subtitle("نبرة الصوت وسرعته الافتراضية")
        self.style_setting = Gtk.DropDown.new_from_strings(STYLE_NAMES)
        self.style_setting.set_valign(Gtk.Align.CENTER)
        self.style_setting.connect(
            "notify::selected",
            lambda dropdown, _pspec: self._set_choice("style", STYLE_CODES, dropdown),
        )
        style_row.add_suffix(self.style_setting)
        style_group.add(style_row)

        speed_row = Adw.ActionRow(title="السرعة")
        speed_row.set_subtitle("٠٫٦ بطيء جداً — ١٫٥ سريع")
        self.speed_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.6, 1.5, 0.05)
        self.speed_scale.set_digits(2)
        self.speed_scale.set_draw_value(True)
        self.speed_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.speed_scale.set_size_request(220, -1)
        self.speed_scale.set_valign(Gtk.Align.CENTER)
        self.speed_scale.connect("value-changed", lambda scale: self._set_number("speed", scale.get_value()))
        speed_row.add_suffix(self.speed_scale)
        style_group.add(speed_row)

        pitch_row = Adw.ActionRow(title="طبقة الصوت")
        pitch_row.set_subtitle("نصف نغمة أدقّ من النغمة")
        self.pitch_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -6.0, 6.0, 0.5)
        self.pitch_scale.set_digits(1)
        self.pitch_scale.set_draw_value(True)
        self.pitch_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.pitch_scale.set_size_request(220, -1)
        self.pitch_scale.set_valign(Gtk.Align.CENTER)
        self.pitch_scale.connect("value-changed", lambda scale: self._set_number("pitch", scale.get_value()))
        pitch_row.add_suffix(self.pitch_scale)
        style_group.add(pitch_row)

        self.diacritize_row = Adw.SwitchRow()
        self.diacritize_row.set_title("تشكيل النص قبل النطق")
        self.diacritize_row.set_subtitle("قد يحسّن مخارج الحروف العربية، لكنه يزيد زمن التوليد")
        self.diacritize_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("diacritize", row.get_active()),
        )
        style_group.add(self.diacritize_row)

        self.numbers_row = Adw.SwitchRow()
        self.numbers_row.set_title("نطق الأرقام بالكلمات")
        self.numbers_row.set_subtitle("مثل: ٢٠٢٦ ← ألفان وستة وعشرون")
        self.numbers_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("numbers_in_words", row.get_active()),
        )
        style_group.add(self.numbers_row)

        self.learn_row = Adw.SwitchRow()
        self.learn_row.set_title("تعلّم الأسلوب المفضل")
        self.learn_row.set_subtitle("يرصد أوقات التشغيل والأساليب المختارة لتحسين الاقتراحات")
        self.learn_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("learn_preferences", row.get_active()),
        )
        style_group.add(self.learn_row)
        box.append(style_group)

        # ----------------------------------------------------------
        # التحيات المتغيرة
        # ----------------------------------------------------------
        generate_all = make_button("توليد الكل", "audio-volume-high-symbolic", "flat")
        generate_all.connect("clicked", self._on_generate_all_variants)
        self.variants_group = Adw.PreferencesGroup(title="التحيات حسب الوقت")
        self.variants_group.set_header_suffix(generate_all)
        self.variants_group.set_description(
            "نص مختلف لكل فترة، ولكل حدث. بعد تعديل النص اضغط زر التوليد بجانبه."
        )

        self.use_variants_row = Adw.SwitchRow()
        self.use_variants_row.set_title("استخدام تحية الصباح والمساء تلقائياً")
        self.use_variants_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("use_time_variants", row.get_active()),
        )
        self.variants_group.add(self.use_variants_row)
        box.append(self.variants_group)

        self.occasions_group = Adw.PreferencesGroup(title="المناسبات")
        self.occasions_group.set_description(
            "تُختار تحية المناسبة تلقائياً في يومها إن كان صوتها مولّداً."
        )
        box.append(self.occasions_group)

        # ----------------------------------------------------------
        # الأحداث والعامل الدائم
        # ----------------------------------------------------------
        event_group = Adw.PreferencesGroup(title="الأحداث والعامل الصوتي")

        self.away_row = Adw.SwitchRow()
        self.away_row.set_title("تذكير بعد الغياب")
        self.away_row.set_subtitle("تحية خاصة إن مرّت أيام دون فتح التطبيق")
        self.away_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("reminder_if_away", row.get_active()),
        )
        event_group.add(self.away_row)

        self.away_days_row = Adw.SpinRow.new_with_range(1, 365, 1)
        self.away_days_row.set_title("عدد أيام الغياب")
        self.away_days_row.connect(
            "notify::value",
            lambda row, _pspec: self._set_config_value("away_days", int(row.get_value())),
        )
        event_group.add(self.away_days_row)

        self.service_row = Adw.SwitchRow()
        self.service_row.set_title("عامل صوتي دائم عبر systemd")
        self.service_row.set_subtitle("يشغّل التحية والتذكيرات حتى دون فتح التطبيق")
        self.service_row.connect("notify::active", self._on_service_toggled)
        event_group.add(self.service_row)

        self.service_status_row = Adw.ActionRow(title="حالة العامل")
        self.service_status_row.set_subtitle("جارٍ الفحص...")
        service_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        service_button.set_valign(Gtk.Align.CENTER)
        service_button.add_css_class("flat")
        service_button.set_tooltip_text("تحديث حالة العامل")
        service_button.connect("clicked", lambda *_: self._refresh_service_ui(force=True))
        self.service_status_row.add_suffix(service_button)
        event_group.add(self.service_status_row)
        box.append(event_group)

        # ----------------------------------------------------------
        # المظهر
        # ----------------------------------------------------------
        look_group = Adw.PreferencesGroup(title="المظهر")

        theme_row = Adw.ActionRow(title="سمة الواجهة")
        theme_row.set_subtitle("تلقائي يعني داكن ليلاً وفاتح نهاراً")
        self.theme_dropdown = Gtk.DropDown.new_from_strings(THEME_NAMES)
        self.theme_dropdown.set_valign(Gtk.Align.CENTER)
        self.theme_dropdown.connect(
            "notify::selected",
            lambda dropdown, _pspec: self._set_choice(
                "theme", THEME_CODES, dropdown, after=self._apply_theme
            ),
        )
        theme_row.add_suffix(self.theme_dropdown)
        look_group.add(theme_row)

        scene_row = Adw.ActionRow(title="مشهد المجسم")
        scene_row.set_subtitle("عشرة مشاهد 2D و3D — اختر ما يناسب مزاجك")
        self.visual_scene_setting = Gtk.DropDown.new_from_strings(visualizer.SHAPE_NAMES)
        self.visual_scene_setting.set_valign(Gtk.Align.CENTER)
        self.visual_scene_setting.connect("notify::selected", self._on_visual_scene_setting)
        scene_row.add_suffix(self.visual_scene_setting)
        look_group.add(scene_row)

        quality_row = Adw.ActionRow(title="جودة المشهد")
        quality_row.set_subtitle("خفيفة توفر المعالج، وعالية تُظهر كل الجزيئات والشهب")
        self.visual_quality_dropdown = Gtk.DropDown.new_from_strings(
            ["خفيفة", "متوازنة", "عالية"]
        )
        self.visual_quality_dropdown.set_valign(Gtk.Align.CENTER)
        self.visual_quality_dropdown.connect(
            "notify::selected", self._on_visual_quality
        )
        quality_row.add_suffix(self.visual_quality_dropdown)
        look_group.add(quality_row)

        speed_row = Adw.ActionRow(title="سرعة حركة المشهد")
        speed_row.set_subtitle("تتحرك الحلقات والجزيئات أسرع أو أبطأ")
        self.visual_speed_dropdown = Gtk.DropDown.new_from_strings(
            ["هادئة", "عادية", "سريعة"]
        )
        self.visual_speed_dropdown.set_valign(Gtk.Align.CENTER)
        self.visual_speed_dropdown.connect("notify::selected", self._on_visual_speed)
        speed_row.add_suffix(self.visual_speed_dropdown)
        look_group.add(speed_row)

        box.append(look_group)

        # ----------------------------------------------------------
        # البداية السريعة
        # ----------------------------------------------------------
        setup_group = Adw.PreferencesGroup(title="البداية السريعة")
        wizard_row = Adw.ActionRow(title="معالج الإعداد")
        wizard_row.set_subtitle("اسمك، المظهر، المشهد، كلمة التنبيه، الصوت، والذكاء المحلي")
        wizard_button = Gtk.Button(label="فتح المعالج")
        wizard_button.set_valign(Gtk.Align.CENTER)
        wizard_button.add_css_class("suggested-action")
        wizard_button.connect("clicked", lambda *_: self._open_onboarding(force=True))
        wizard_row.add_suffix(wizard_button)
        setup_group.add(wizard_row)
        box.append(setup_group)

        # ----------------------------------------------------------
        # الوضع الهادئ
        # ----------------------------------------------------------
        quiet_group = Adw.PreferencesGroup(title="الوضع الهادئ")
        self.quiet_row = Adw.SwitchRow()
        self.quiet_row.set_title("خفض الصوت في أوقات محددة")
        self.quiet_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("quiet_mode", row.get_active()),
        )
        quiet_group.add(self.quiet_row)

        quiet_times = Adw.ActionRow(title="من — إلى")
        quiet_times.set_subtitle("صيغة 24 ساعة، مثل 22:00 و 07:00")
        times_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.quiet_start_entry = Gtk.Entry()
        self.quiet_start_entry.set_width_chars(5)
        self.quiet_start_entry.set_max_length(5)
        self.quiet_start_entry.set_placeholder_text("22:00")
        self.quiet_start_entry.connect(
            "changed", lambda entry: self._set_text_value("quiet_start", entry.get_text())
        )
        times_box.append(self.quiet_start_entry)
        times_box.append(make_label("—", "dim-label"))
        self.quiet_end_entry = Gtk.Entry()
        self.quiet_end_entry.set_width_chars(5)
        self.quiet_end_entry.set_max_length(5)
        self.quiet_end_entry.set_placeholder_text("07:00")
        self.quiet_end_entry.connect(
            "changed", lambda entry: self._set_text_value("quiet_end", entry.get_text())
        )
        times_box.append(self.quiet_end_entry)
        quiet_times.add_suffix(times_box)
        quiet_group.add(quiet_times)
        box.append(quiet_group)

        # ----------------------------------------------------------
        # النطق المخصص
        # ----------------------------------------------------------
        add_pronunciation = make_button("إضافة", "list-add-symbolic", "flat")
        add_pronunciation.connect("clicked", self._on_add_pronunciation)
        self.pronunciation_group = Adw.PreferencesGroup(title="قاموس النطق")
        self.pronunciation_group.set_header_suffix(add_pronunciation)
        self.pronunciation_group.set_description(
            "استبدل كلمة أو اختصاراً بكيفية نطقه، مثل: API ← إيه بي آي."
        )
        box.append(self.pronunciation_group)

        # ----------------------------------------------------------
        # ملخص اليوم
        # ----------------------------------------------------------
        summary_group = Adw.PreferencesGroup(title="ملخص اليوم")
        self.weather_row = Adw.SwitchRow()
        self.weather_row.set_title("إضافة الطقس")
        self.weather_row.set_subtitle("يستخدم خدمة Open-Meteo عند إنشاء الملخص")
        self.weather_row.connect(
            "notify::active",
            lambda row, _pspec: self._set_config_value("summary_weather", row.get_active()),
        )
        summary_group.add(self.weather_row)

        city_row = Adw.ActionRow(title="المدينة")
        city_row.set_subtitle("مثل: الرياض، القاهرة، عمّان")
        self.city_entry = Gtk.Entry()
        self.city_entry.set_width_chars(18)
        self.city_entry.connect(
            "changed", lambda entry: self._set_text_value("summary_city", entry.get_text())
        )
        city_row.add_suffix(self.city_entry)
        summary_group.add(city_row)

        calendar_row = Adw.ActionRow(title="أمر التقويم")
        calendar_row.set_subtitle("أمر يُطبع أول سطر من خرجه، مثل: khal list --format ...")
        self.calendar_entry = Gtk.Entry()
        self.calendar_entry.set_hexpand(True)
        self.calendar_entry.set_width_chars(24)
        self.calendar_entry.connect(
            "changed",
            lambda entry: self._set_text_value("summary_calendar_command", entry.get_text()),
        )
        calendar_row.add_suffix(self.calendar_entry)
        summary_group.add(calendar_row)

        unread_row = Adw.ActionRow(title="أمر الرسائل غير المقروءة")
        unread_row.set_subtitle("أمر يُطبع عدداً أو ملخصاً قصيراً")
        self.unread_entry = Gtk.Entry()
        self.unread_entry.set_hexpand(True)
        self.unread_entry.set_width_chars(24)
        self.unread_entry.connect(
            "changed",
            lambda entry: self._set_text_value("summary_unread_command", entry.get_text()),
        )
        unread_row.add_suffix(self.unread_entry)
        summary_group.add(unread_row)
        box.append(summary_group)

        # ----------------------------------------------------------
        # الخصوصية والأمان
        # ----------------------------------------------------------
        privacy_group = Adw.PreferencesGroup(title="الخصوصية والأمان")

        self.encrypt_row = Adw.SwitchRow()
        self.encrypt_row.set_title("تشفير التسجيلات والتحيات")
        self.encrypt_row.set_subtitle("AES عبر مفتاح محلي بصلاحيات 0600 — قد يبطئ التشغيل قليلاً")
        self.encrypt_row.connect("notify::active", self._on_encryption_toggled)
        privacy_group.add(self.encrypt_row)
        if not security.crypto_available():
            self.encrypt_row.set_sensitive(False)
            self.encrypt_row.set_subtitle(
                "مكتبة python3-cryptography غير مثبّتة — ثبّتها لتفعيل التشفير."
            )

        report_row = Adw.ActionRow(title="تقرير الخصوصية")
        report_row.set_subtitle("أين تُحفظ بياناتك وحجمها وحالة التشفير")
        report_button = Gtk.Button.new_with_label("عرض")
        report_button.set_valign(Gtk.Align.CENTER)
        report_button.add_css_class("flat")
        report_button.connect("clicked", self._on_privacy_report)
        report_row.add_suffix(report_button)
        privacy_group.add(report_row)

        verify_row = Adw.ActionRow(title="سلامة البيانات")
        verify_row.set_subtitle("بصمة SHA-256 تكشف تعديل الملفات أو فقدانها")
        verify_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        update_digest = Gtk.Button.new_with_label("تحديث البصمة")
        update_digest.add_css_class("flat")
        update_digest.connect("clicked", self._on_update_manifest)
        verify_box.append(update_digest)
        verify_button = Gtk.Button.new_with_label("فحص")
        verify_button.add_css_class("flat")
        verify_button.connect("clicked", self._on_verify_manifest)
        verify_box.append(verify_button)
        verify_row.add_suffix(verify_box)
        privacy_group.add(verify_row)

        backup_row = Adw.ActionRow(title="نسخة احتياطية مشفّرة")
        backup_row.set_subtitle("يجمع الإعدادات والأصوات في ملف AES-256")
        backup_button = Gtk.Button.new_with_label("إنشاء")
        backup_button.set_valign(Gtk.Align.CENTER)
        backup_button.add_css_class("flat")
        backup_button.connect("clicked", self._on_backup)
        backup_row.add_suffix(backup_button)
        privacy_group.add(backup_row)

        restore_row = Adw.ActionRow(title="استعادة نسخة احتياطية")
        restore_row.set_subtitle("استبدل الإعدادات والأصوات من ملف سابق")
        restore_button = Gtk.Button.new_with_label("استعادة")
        restore_button.set_valign(Gtk.Align.CENTER)
        restore_button.add_css_class("flat")
        restore_button.connect("clicked", self._on_restore)
        restore_row.add_suffix(restore_button)
        privacy_group.add(restore_row)
        box.append(privacy_group)

        # ----------------------------------------------------------
        # المحرك
        # ----------------------------------------------------------
        engine_group = Adw.PreferencesGroup(title="محرك الصوت")
        self.engine_row = Adw.ActionRow(title="محرك XTTS v2")
        self.engine_row.set_subtitle("جارٍ الفحص...")
        self.engine_icon = make_icon("preferences-system-symbolic", 18)
        self.engine_row.add_prefix(self.engine_icon)
        self.engine_button = Gtk.Button.new_with_label("تثبيت")
        self.engine_button.set_valign(Gtk.Align.CENTER)
        self.engine_button.connect("clicked", self._on_engine_install_clicked)
        self.engine_row.add_suffix(self.engine_button)
        engine_group.add(self.engine_row)

        self.engine_progress_row = Adw.ActionRow(title="جارٍ تثبيت المحرك...")
        self.engine_progress_row.set_subtitle("يبدأ التثبيت بعد قليل")
        self.engine_progress_row.set_visible(False)
        self.engine_spinner = Gtk.Spinner()
        self.engine_spinner.set_valign(Gtk.Align.CENTER)
        self.engine_progress_row.add_suffix(self.engine_spinner)
        engine_group.add(self.engine_progress_row)

        log_row = Adw.ActionRow(title="سجل تثبيت المحرك")
        log_row.set_subtitle(str(paths.LOG_DIR / "engine-setup.log"))
        log_button = Gtk.Button.new_with_label("فتح")
        log_button.set_valign(Gtk.Align.CENTER)
        log_button.add_css_class("flat")
        log_button.connect("clicked", lambda *_: self._open_file(paths.LOG_DIR / "engine-setup.log"))
        log_row.add_suffix(log_button)
        engine_group.add(log_row)
        box.append(engine_group)

        engine_note = make_label(
            "عند أول توليد يُنزّل التطبيق نموذج XTTS v2 (نحو 1.9 غيغابايت) مرة واحدة. "
            "التوليد يعمل على المعالج (CPU) وقد يستغرق من 30 ثانية إلى بضع دقائق "
            "حسب طول النص وقوة الجهاز. لا يحتاج التوليد إلى إنترنت بعد تنزيل النموذج.",
            "dim-label caption",
            wrap=True,
        )
        box.append(engine_note)

        # ----------------------------------------------------------
        # البيانات
        # ----------------------------------------------------------
        data_group = Adw.PreferencesGroup(title="البيانات")
        folder_row = Adw.ActionRow(title="مجلد البيانات")
        folder_row.set_subtitle(str(paths.DATA_HOME))
        open_folder = Gtk.Button.new_with_label("فتح")
        open_folder.set_valign(Gtk.Align.CENTER)
        open_folder.add_css_class("flat")
        open_folder.connect("clicked", self._on_open_data_folder)
        folder_row.add_suffix(open_folder)
        data_group.add(folder_row)

        logs_row = Adw.ActionRow(title="سجلات التشغيل والتوليد")
        logs_row.set_subtitle("الدخول، التوليد، المحرك")
        logs_button = Gtk.Button.new_with_label("فتح")
        logs_button.set_valign(Gtk.Align.CENTER)
        logs_button.add_css_class("flat")
        logs_button.connect("clicked", lambda *_: self._open_uri(paths.LOG_DIR.as_uri()))
        logs_row.add_suffix(logs_button)
        data_group.add(logs_row)

        delete_row = Adw.ActionRow(title="حذف بيانات التحية")
        delete_row.set_subtitle("يزيل النص وتسجيل صوتك والتحية، ويُبقي محرك الصوت.")
        delete_button = Gtk.Button.new_with_label("حذف")
        delete_button.set_valign(Gtk.Align.CENTER)
        delete_button.add_css_class("destructive-action")
        delete_button.connect("clicked", self._on_delete_data_clicked)
        delete_row.add_suffix(delete_button)
        data_group.add(delete_row)
        box.append(data_group)

        # ----------------------------------------------------------
        # الذكاء المحلي والمساعد (في الخلفية، دون صفحة مستقلة)
        # ----------------------------------------------------------
        ai_group = Adw.PreferencesGroup(title="الذكاء المحلي والمساعد")
        ai_group.set_description(
            "يعملان في الخلفية داخل الوكيل. اربط LM Studio هنا، واستخدم أدوات القراءة والتلخيص عند الحاجة."
        )
        box.append(ai_group)
        self._build_ai_section(box)
        self._build_assistant_section(box)

        # ----------------------------------------------------------
        # حول
        # ----------------------------------------------------------
        about_group = Adw.PreferencesGroup(title="حول")
        version_row = Adw.ActionRow(title="الإصدار")
        version_row.set_subtitle(paths.APP_VERSION)
        about_group.add(version_row)
        tech_row = Adw.ActionRow(title="التقنية")
        tech_row.set_subtitle("XTTS v2 · Coqui TTS · PipeWire · GTK4 · Vosk")
        about_group.add(tech_row)
        privacy_row = Adw.ActionRow(title="الخصوصية")
        privacy_row.set_subtitle("كل المعالجة محلية؛ لا يُرسل الصوت إلى أي خادم.")
        about_group.add(privacy_row)
        box.append(about_group)

        return scroll

    # ==================================================================
    # تحميل الإعدادات إلى الواجهة
    # ==================================================================
    def _apply_config_to_ui(self) -> None:
        self._loading_ui = True
        try:
            self.text_buffer.set_text(self.config.text)
            try:
                index = LANGUAGE_CODES.index(self.config.language)
            except ValueError:
                index = 0
            self.lang_dropdown.set_selected(index)
            self.autostart_row.set_active(self.config.autostart)
            self.delay_row.set_value(self.config.delay_seconds)
            self.volume_scale.set_value(self.config.volume)
            self.unlock_row.set_active(self.config.unlock_greeting)
            self.resume_row.set_active(self.config.resume_greeting)
            self._select_by_code(self.dialect_dropdown, DIALECT_CODES, self.config.dialect)
            self._select_by_code(self.style_setting, STYLE_CODES, self.config.style)
            self._select_by_code(self.theme_dropdown, THEME_CODES, self.config.theme)
            self.speed_scale.set_value(self.config.speed)
            self.pitch_scale.set_value(self.config.pitch)
            self.diacritize_row.set_active(self.config.diacritize)
            self.numbers_row.set_active(self.config.numbers_in_words)
            self.learn_row.set_active(self.config.learn_preferences)
            self.use_variants_row.set_active(self.config.use_time_variants)
            self.away_row.set_active(self.config.reminder_if_away)
            self.away_days_row.set_value(self.config.away_days)
            self.quiet_row.set_active(self.config.quiet_mode)
            self.quiet_start_entry.set_text(self.config.quiet_start)
            self.quiet_end_entry.set_text(self.config.quiet_end)
            self.weather_row.set_active(self.config.summary_weather)
            self.city_entry.set_text(self.config.summary_city)
            self.calendar_entry.set_text(self.config.summary_calendar_command)
            self.unread_entry.set_text(self.config.summary_unread_command)
            self.encrypt_row.set_active(self.config.encrypt_data)
            self._select_by_code(self.dialect_dropdown, DIALECT_CODES, self.config.dialect)
            self.sample_text.set_text(voices.training_text(self.config.dialect))
            self.ai_url_entry.set_text(self.config.llm_base_url)
            self.ai_confirm_switch.set_active(bool(self.config.llm_confirm))
            self.ai_speak_switch.set_active(bool(self.config.llm_speak))
            self.ai_voice_switch.set_active(bool(self.config.llm_voice))
            self._apply_ai_provider_ui()
            self._apply_hub_config_to_ui()
            self._update_counter()
            area = getattr(self, "visual_area", None)
            if area is not None:
                area.set_quality(self.config.visual_quality)
                area.speed = float(self.config.visual_speed)
                area.set_scene(self.config.visual_shape)
        finally:
            self._loading_ui = False

    def _apply_hub_config_to_ui(self) -> None:
        if not hasattr(self, "hub_enabled_row"):
            return
        self.hub_enabled_row.set_active(bool(self.config.hub_enabled))
        self.hub_webhook_row.set_active(bool(self.config.hub_webhook_enabled))
        self.hub_port_row.set_value(int(self.config.hub_webhook_port))
        self.hub_rate_row.set_value(int(self.config.hub_rate_limit))
        self.hub_public_url_entry.set_text(self.config.hub_webhook_public_url)
        self.hub_allowlist_entry.set_text("\n".join(self.config.hub_allowlist))
        self.hub_whatsapp_switch.set_active(bool(self.config.evolution_enabled))
        self.hub_evolution_url.set_text(self.config.evolution_base_url)
        self.hub_evolution_key.set_text(self.config.evolution_api_key)
        self.hub_evolution_instance.set_text(self.config.evolution_instance)
        self.hub_telegram_switch.set_active(bool(self.config.telegram_enabled))
        self.hub_telegram_token.set_text(self.config.telegram_token)
        self.hub_mastodon_switch.set_active(bool(self.config.mastodon_enabled))
        self.hub_mastodon_url.set_text(self.config.mastodon_base_url)
        self.hub_mastodon_token.set_text(self.config.mastodon_token)
        self.hub_mastodon_visibility.set_selected(
            {"public": 0, "unlisted": 1, "private": 2, "direct": 3}.get(
                self.config.hub_mastodon_visibility, 1
            )
        )
        self.hub_hermes_switch.set_active(bool(self.config.hermes_enabled))
        self.hub_hermes_bin.set_text(self.config.hermes_bin)

    @staticmethod
    def _select_by_code(dropdown: Gtk.DropDown, codes: list[str], value: str) -> None:
        try:
            dropdown.set_selected(codes.index(value))
        except (ValueError, TypeError):
            dropdown.set_selected(0)

    # ------------------------------------------------------------------
    # كتابة الإعدادات من الواجهة
    # ------------------------------------------------------------------
    def _set_config_value(self, attr: str, value) -> None:
        if self._loading_ui:
            return
        if getattr(self.config, attr, None) == value:
            return
        setattr(self.config, attr, value)
        self._schedule_config_save()

    def _set_choice(
        self,
        attr: str,
        codes: list[str],
        dropdown: Gtk.DropDown,
        *,
        after=None,
    ) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        if 0 <= index < len(codes):
            self._set_config_value(attr, codes[index])
            if after is not None:
                after()

    def _set_number(self, attr: str, value, digits: int = 3) -> None:
        self._set_config_value(attr, round(float(value), digits))

    def _set_text_value(self, attr: str, value: str) -> None:
        if self._loading_ui:
            return
        self._set_config_value(attr, value.strip() if attr != "summary_calendar_command" else value)

    def _on_sample_dialect_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        code = DIALECT_CODES[index] if 0 <= index < len(DIALECT_CODES) else "msa"
        self.sample_text.set_text(voices.training_text(code))

    # ------------------------------------------------------------------
    # معالج البداية
    # ------------------------------------------------------------------
    def _maybe_show_onboarding(self) -> bool:
        try:
            if onboarding.should_show(self.config):
                self._open_onboarding()
        except Exception:  # noqa: BLE001
            pass
        return False

    def _open_onboarding(self, force: bool = False) -> None:
        existing = getattr(self, "_wizard", None)
        if existing is not None:
            existing.present()
            return
        if not force and not onboarding.should_show(self.config):
            return
        wizard = onboarding.SetupWizard(
            self,
            self.config,
            apply_theme=self._on_onboarding_theme,
            apply_scene=self._on_onboarding_scene,
            on_finished=self._on_onboarding_finished,
        )
        self._wizard = wizard
        wizard.connect("destroy", lambda *_: setattr(self, "_wizard", None))
        wizard.present()

    def _on_onboarding_theme(self, code: str) -> None:
        if code in THEME_CODES:
            self.config.theme = code
            self._apply_theme()
            self._loading_ui = True
            try:
                self._select_by_code(self.theme_dropdown, THEME_CODES, code)
                try:
                    self.theme_quick_dropdown.set_selected(THEME_CODES.index(code))
                except ValueError:
                    pass
            finally:
                self._loading_ui = False

    def _on_onboarding_scene(self, scene: str) -> None:
        scene = scene if scene in visualizer.SHAPE_IDS else "core"
        self.config.visual_shape = scene
        area = getattr(self, "visual_area", None)
        if area is not None:
            area.set_scene(scene)
        index = visualizer.SHAPE_IDS.index(scene)
        self._loading_ui = True
        try:
            if hasattr(self, "visual_scene_setting"):
                self.visual_scene_setting.set_selected(index)
            if hasattr(self, "visual_shape_dropdown"):
                self.visual_shape_dropdown.set_selected(index)
        finally:
            self._loading_ui = False
        self._schedule_config_save()

    def _on_onboarding_finished(self) -> None:
        self._apply_config_to_ui()
        self._apply_agent_config_to_ui()
        self._apply_theme()
        self._refresh_status()
        self._refresh_setup_card()
        self._refresh_voice_ui()
        self._refresh_summary()
        self._poll_agent_state()
        state = wake_agent.read_state()
        if self.config.wake_enabled and not state.get("alive", False):
            def work() -> None:
                control.send("agent-start")

            threading.Thread(target=work, daemon=True).start()
            self._toast("جارٍ تشغيل الوكيل…")

    def _apply_theme(self) -> None:
        manager = Adw.StyleManager.get_default()
        theme = self.config.theme
        if theme == "light":
            manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            light = True
        elif theme == "dark":
            manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            light = False
        elif theme == "auto":
            dark = datetime.now().hour >= 20 or datetime.now().hour < 6
            manager.set_color_scheme(
                Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT
            )
            light = not dark
        else:
            manager.set_color_scheme(Adw.ColorScheme.DEFAULT)
            light = not manager.get_dark()
        # بعض سمات Zorin تعرّف ألواناً داكنة فقط رغم طلب الوضع الفاتح،
        # لذا نفرض لوحة فاتحة صريحة عند الحاجة.
        apply_light = getattr(self.get_application(), "set_light_mode", None)
        if apply_light is not None:
            apply_light(bool(light))
        dropdown = getattr(self, "theme_quick_dropdown", None)
        if dropdown is not None:
            try:
                dropdown.set_selected(THEME_CODES.index(theme))
            except ValueError:
                dropdown.set_selected(0)

    def _current_text(self) -> str:
        buffer = self.text_buffer
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()

    def _update_counter(self) -> None:
        count = self.text_buffer.get_char_count()
        self.counter_label.set_text(f"\u2066{count} / {paths.MAX_TEXT_LENGTH}\u2069")

    # ==================================================================
    # أحداث النص والإعدادات
    # ==================================================================
    def _on_text_changed(self, _buffer: Gtk.TextBuffer) -> None:
        if self._loading_ui:
            return
        count = self.text_buffer.get_char_count()
        if count > paths.MAX_TEXT_LENGTH:
            start = self.text_buffer.get_iter_at_offset(paths.MAX_TEXT_LENGTH)
            end = self.text_buffer.get_end_iter()
            self.text_buffer.delete(start, end)
            self._toast(f"الحد الأقصى لنص التحية {paths.MAX_TEXT_LENGTH} حرفاً.")
            count = self.text_buffer.get_char_count()

        self._update_counter()
        self.config.text = self._current_text()
        self._schedule_config_save()
        self._schedule_status_refresh()

    def _on_language_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        index = dropdown.get_selected()
        if 0 <= index < len(LANGUAGE_CODES):
            self.config.language = LANGUAGE_CODES[index]
            self._schedule_config_save()
            self._schedule_status_refresh()

    def _on_autostart_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        if self._loading_ui:
            return
        enabled = row.get_active()
        self.config.autostart = enabled
        self.config.save()
        try:
            autostart.sync(enabled)
        except OSError as exc:
            self._toast(f"تعذّر تعديل التشغيل التلقائي: {exc}")
            return
        if enabled:
            if paths.exists(paths.GREETING_WAV):
                self._toast("ستُشغَّل التحية تلقائياً عند تسجيل الدخول.")
            else:
                self._toast("سيُفعَّل التشغيل التلقائي بعد توليد التحية.")
        else:
            self._toast("تم إيقاف تشغيل التحية عند تسجيل الدخول.")

    def _on_delay_changed(self, row: Adw.SpinRow, _pspec) -> None:
        if self._loading_ui:
            return
        self.config.delay_seconds = int(row.get_value())
        self._schedule_config_save()

    def _on_volume_changed(self, scale: Gtk.Scale) -> None:
        if self._loading_ui:
            return
        self.config.volume = int(round(scale.get_value()))
        self._schedule_config_save()

    def _schedule_config_save(self) -> None:
        if self._save_timeout_id:
            GLib.source_remove(self._save_timeout_id)
        self._save_timeout_id = GLib.timeout_add(700, self._save_config_debounced)

    def _save_config_debounced(self) -> bool:
        self._save_timeout_id = 0
        try:
            self.config.save()
        except OSError as exc:
            self._toast(f"تعذّر حفظ الإعدادات: {exc}")
        return False

    def _schedule_status_refresh(self) -> None:
        if self._status_timeout_id:
            GLib.source_remove(self._status_timeout_id)
        self._status_timeout_id = GLib.timeout_add(450, self._status_refresh_debounced)

    def _status_refresh_debounced(self) -> bool:
        self._status_timeout_id = 0
        self._refresh_status()
        return False

    # ==================================================================
    # الحالة
    # ==================================================================
    def _refresh_status(self) -> None:
        if self._busy:
            return

        exists = paths.exists(paths.GREETING_WAV)
        current = exists and self.config.greeting_is_current()
        plain_greeting = security.ensure_plain(paths.GREETING_WAV) if exists else None
        duration = audio.wav_duration(plain_greeting) if plain_greeting else 0.0

        if not exists:
            self.status_row.set_title("لم تُنشأ التحية بعد")
            self.status_row.set_subtitle("اكتب النص ثم اضغط «حفظ وتوليد الصوت».")
            self.status_icon.set_from_icon_name("audio-speakers-symbolic")
        elif current:
            stamp = ""
            try:
                stamp = datetime.fromisoformat(self.config.greeting_updated).strftime("%Y-%m-%d %H:%M")
            except ValueError:
                pass
            self.status_row.set_title("التحية جاهزة")
            subtitle = f"المدة {audio.format_seconds(duration)}"
            if stamp:
                subtitle += f" · آخر توليد {stamp}"
            self.status_row.set_subtitle(subtitle)
            self.status_icon.set_from_icon_name("object-select-symbolic")
        else:
            self.status_row.set_title("التحية تحتاج تحديثاً")
            self.status_row.set_subtitle("تغيّر النص أو الصوت — أعد التوليد لتطابق التحية.")
            self.status_icon.set_from_icon_name("dialog-warning-symbolic")

        self.preview_button.set_sensitive(exists)
        self.status_play.set_sensitive(exists)

    def _refresh_setup_card(self) -> None:
        if not self.config.has_voice():
            self.setup_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.setup_title.set_text("ابدأ بتسجيل صوتك")
            self.setup_subtitle.set_text(
                "التطبيق يحتاج عيّنة من صوتك (15–30 ثانية) ليستنسخه في التحية."
            )
            self.setup_button.set_label("تسجيل الصوت")
            self.setup_revealer.set_reveal_child(True)
            return

        if not paths.engine_ready():
            self.setup_icon.set_from_icon_name("dialog-warning-symbolic")
            self.setup_title.set_text("محرك الصوت غير مهيأ")
            self.setup_subtitle.set_text(
                "ثبّت المحرك مرة واحدة (نحو 1.5 غيغابايت) لتفعيل توليد الصوت."
            )
            self.setup_button.set_label("فتح الإعدادات")
            self.setup_revealer.set_reveal_child(True)
            return

        self.setup_revealer.set_reveal_child(False)

    def _on_setup_action(self, _button: Gtk.Button) -> None:
        if not self.config.has_voice():
            self.stack.set_visible_child_name("voice")
        elif not paths.engine_ready():
            self.stack.set_visible_child_name("settings")
        else:
            self.setup_revealer.set_reveal_child(False)

    # ==================================================================
    # التوليد
    # ==================================================================
    def _on_generate_clicked(self, _button: Gtk.Button) -> None:
        if self._busy:
            return
        text = self._current_text()
        if len(text) < 2:
            self._toast("اكتب نص التحية أولاً.")
            self.text_view.grab_focus()
            return
        if not paths.engine_ready():
            self._toast("ثبّت محرك الصوت أولاً من صفحة الإعدادات.")
            self.stack.set_visible_child_name("settings")
            return
        if not paths.TTS_WORKER.exists():
            self._toast("ملفات التطبيق ناقصة: عامل التوليد غير موجود.")
            return

        self.config.text = text
        index = self.lang_dropdown.get_selected()
        if 0 <= index < len(LANGUAGE_CODES):
            self.config.language = LANGUAGE_CODES[index]
        try:
            self.config.save()
        except OSError:
            pass

        prepared = textproc.prepare(text, self.config)
        open_id = voicepack.pick_voice(
            prepared,
            self.config.language,
            self.config.open_voice_ar,
            self.config.open_voice_en,
        )
        if open_id:
            if not voicepack.is_downloaded(open_id):
                self._toast("نزّل الصوت البديل أولاً من صفحة الأصوات.")
                self.stack.set_visible_child_name("voice")
                return
            if voicepack.missing_deps(open_id):
                self._toast("فعّل محرك الأصوات البديلة من صفحة الأصوات.")
                self.stack.set_visible_child_name("voice")
                return
            speaker = paths.REFERENCE_WAV
        else:
            if not self.config.has_voice():
                self._toast("سجّل صوتك أولاً لتوليد التحية.")
                self.stack.set_visible_child_name("voice")
                return
            speaker = security.ensure_plain(self.config.reference_path())
            if speaker is None:
                self._toast("تعذّر الوصول إلى تسجيل صوتك.")
                return

        paths.ensure_dirs()
        out_path = paths.TMP_DIR / f"greeting-{int(time.time() * 1000)}.wav"
        job = TTSJob(
            text=text,
            language=self.config.language,
            speaker_wav=speaker,
            out_path=out_path,
            voice_stamp=current_voice_stamp(),
            options={
                "style": self.config.style,
                "speed": self.config.speed,
                "pitch": self.config.pitch,
                "diacritize": self.config.diacritize,
            },
            offline=True,
            synthesis_text=prepared,
            open_voice=open_id,
        )
        self._tts_job = job
        self._busy = True
        # نؤجّل تحديث الأزرار إلى ما بعد انتهاء حدث النقر لتجنّب تحذيرات GTK
        GLib.idle_add(self._set_busy, True)
        self.status_row.set_title("جارٍ تجهيز الصوت...")
        self.status_row.set_subtitle("يتم تحميل المحرك، وقد يستغرق ذلك لحظات.")
        self.status_icon.set_from_icon_name("audio-speakers-symbolic")

        job.start(
            on_stage=lambda stage, payload: self._on_tts_stage(job, stage, payload),
            on_done=lambda duration: self._on_tts_done(job, out_path, duration),
            on_error=lambda message, tail: self._on_tts_error(job, message, tail),
            on_cancelled=lambda: self._on_tts_cancelled(job),
        )

    def _on_tts_stage(self, job: TTSJob, stage: str, payload: dict) -> None:
        if job is not self._tts_job:
            return
        message = str(payload.get("message") or "")
        if stage == "loading":
            self.status_row.set_subtitle(
                message
                or "جارٍ تحميل نموذج الصوت... قد يستغرق التنزيل عدة دقائق في المرة الأولى."
            )
        elif stage == "synthesizing":
            self.status_row.set_subtitle(message or "جارٍ تحويل النص إلى صوتك...")

    def _on_tts_done(self, job: TTSJob, out_path: Path, duration: float) -> None:
        if job is not self._tts_job:
            self._safe_unlink(out_path)
            return
        self._tts_job = None
        self._set_busy(False)

        try:
            if not out_path.exists():
                raise OSError("لم يُنتج المحرك ملفاً صوتياً.")
            os.replace(out_path, paths.GREETING_WAV)
            if self.config.encrypt_data:
                security.encrypt_file(paths.GREETING_WAV)
            security.update_manifest()
        except OSError as exc:
            self._safe_unlink(out_path)
            self._refresh_status()
            self._show_error_dialog("تعذّر حفظ التحية", str(exc))
            return

        self.config.mark_rendered(
            job.text, job.language, voice_stamp=job.voice_stamp, open_voice=job.open_voice
        )
        try:
            self.config.save()
        except OSError:
            pass

        self._refresh_status()
        self._refresh_setup_card()
        self._toast(f"تم توليد التحية ({audio.format_seconds(duration)}).")
        self._play_greeting()

    def _on_tts_error(self, job: TTSJob, message: str, tail: str) -> None:
        if job is not self._tts_job:
            return
        self._tts_job = None
        self._set_busy(False)
        self._refresh_status()
        self._show_error_dialog(
            "تعذّر توليد الصوت",
            message or "حدث خطأ غير متوقع أثناء التوليد.",
            tail=tail,
            log_path=paths.LOG_DIR / "tts.log",
        )

    def _on_tts_cancelled(self, job: TTSJob) -> None:
        if job is not self._tts_job:
            return
        self._tts_job = None
        self._set_busy(False)
        self._refresh_status()
        self._toast("تم إلغاء توليد التحية.")

    def _on_cancel_generate(self, _button: Gtk.Button) -> None:
        if self._tts_job is not None:
            self._tts_job.cancel()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.generate_button.set_sensitive(not busy)
        self.cancel_button.set_visible(busy)
        if busy:
            self.generate_spinner.set_visible(True)
            self.generate_spinner.start()
        else:
            self.generate_spinner.stop()
            self.generate_spinner.set_visible(False)
        self._refresh_setup_card()
        if not busy and self._synth_queue and not self._synth_busy:
            GLib.idle_add(self._start_next_synth)

    # ==================================================================
    # التشغيل والمعاينة
    # ==================================================================
    def _play_greeting(self) -> None:
        if not paths.exists(paths.GREETING_WAV):
            self._toast("لا توجد تحية مولّدة بعد.")
            return
        plain = security.ensure_plain(paths.GREETING_WAV)
        if plain is None:
            self._toast("تعذّر فتح ملف التحية.")
            return
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(plain, self.config.effective_volume())
            self._toast("جارٍ تشغيل التحية...")
        except audio.AudioError as exc:
            self._toast(str(exc))

    def _on_preview_clicked(self, _button: Gtk.Button) -> None:
        self._play_greeting()

    def _on_play_reference(self, _button: Gtk.Button) -> None:
        plain = security.ensure_plain(self.config.reference_path())
        if plain is None:
            self._toast("لا يوجد تسجيل صوت محفوظ.")
            return
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(plain, self.config.volume)
        except audio.AudioError as exc:
            self._toast(str(exc))

    def _on_stop_audio(self, _button: Gtk.Button | None = None) -> None:
        audio.stop_process(self._player)
        self._player = None
        audio.stop_process(self._assistant_proc)
        self._assistant_proc = None
        try:
            control.send("stop")
        except Exception:
            pass
        self.assistant_stop_button.set_sensitive(False)
        if self._assistant_busy:
            self._set_assistant_busy(False, "أُوقف التشغيل.")
        else:
            self.assistant_status.set_title("جاهز")
            self.assistant_status.set_subtitle("أُوقف الصوت.")
        self._toast("تم إيقاف الصوت.")

    def _send_event(self, event: str) -> None:
        result = control.send("event", event)
        if not result.get("ok"):
            try:
                subprocess.Popen(
                    [str(paths.login_launcher()), "--event", event],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError as exc:
                self._toast(f"تعذّر تشغيل الحدث: {exc}")
                return
        self._toast("أُرسل الحدث إلى العامل الصوتي.")

    # ==================================================================
    # التسجيل
    # ==================================================================
    def _on_record_clicked(self, _button: Gtk.Button) -> None:
        if self._recorder is not None:
            self._finish_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        if self._pending_recording is not None:
            self._discard_pending(None)
        try:
            self._recorder = audio.Recorder(paths.TMP_DIR)
            self._recorder.start()
        except audio.AudioError as exc:
            self._recorder = None
            self._show_error_dialog("تعذّر بدء التسجيل", str(exc))
            return

        set_button_label(self.record_button, "إيقاف التسجيل", "media-playback-stop-symbolic")
        self.record_button.remove_css_class("suggested-action")
        self.record_button.add_css_class("destructive-action")
        self.record_timer.set_text("00:00")
        self.level_bar.set_value(0.0)
        self.record_hint.set_text(
            "جارٍ التسجيل... اقرأ النص بهدوء ووضوح. سيُوقف التسجيل تلقائياً عند 60 ثانية."
        )
        self.take_revealer.set_reveal_child(False)
        self._record_timer_id = GLib.timeout_add(100, self._on_record_tick)

    def _on_record_tick(self) -> bool:
        if self._recorder is None:
            self._record_timer_id = 0
            return False
        if not self._recorder.is_running():
            self._record_timer_id = 0
            self._finish_recording(unexpected=True)
            return False

        elapsed = self._recorder.elapsed()
        self.record_timer.set_text(audio.format_seconds(elapsed))
        self.level_bar.set_value(self._recorder.level())

        if elapsed >= paths.MAX_RECORD_SECONDS:
            self._record_timer_id = 0
            self._finish_recording(auto=True)
            return False
        return True

    def _stop_record_timer(self) -> None:
        if self._record_timer_id:
            try:
                GLib.source_remove(self._record_timer_id)
            except Exception:
                pass
            self._record_timer_id = 0

    def _finish_recording(self, *, auto: bool = False, unexpected: bool = False) -> None:
        if self._recorder is None:
            return
        self._stop_record_timer()
        recorder = self._recorder
        self._recorder = None
        self._reset_record_button()

        try:
            recording = recorder.stop()
        except audio.AudioError as exc:
            self.level_bar.set_value(0.0)
            self.record_hint.set_text("تعذّر إنهاء التسجيل. حاول مرة أخرى.")
            if not unexpected:
                self._show_error_dialog("تعذّر إنهاء التسجيل", str(exc))
            return

        if recording.duration < paths.MIN_REFERENCE_SECONDS:
            self._safe_unlink(recording.path)
            self.level_bar.set_value(0.0)
            self.record_timer.set_text("00:00")
            self.record_hint.set_text(
                f"التسجيل قصير جداً ({audio.format_seconds(recording.duration)}). "
                "سجّل 5 ثوانٍ على الأقل، والأفضل 15–30 ثانية."
            )
            self._toast("التسجيل قصير جداً — لم يُحفظ.")
            return

        self._pending_recording = recording
        self.level_bar.set_value(0.0)
        self.record_timer.set_text(audio.format_seconds(recording.duration))
        self.take_revealer.set_reveal_child(True)
        self.record_hint.set_text(
            f"مدة التسجيل {audio.format_seconds(recording.duration)}. "
            "استمع إليه، ثم احفظه كصوتك إن كان واضحاً."
        )
        if auto:
            self._toast("تم إيقاف التسجيل عند الحد الأقصى (60 ثانية).")
        if recording.rms < 0.006:
            self._toast("مستوى التسجيل منخفض جداً؛ جرّب الاقتراب من الميكروفون.")

    def _reset_record_button(self) -> None:
        set_button_label(self.record_button, "بدء التسجيل", "media-record-symbolic")
        self.record_button.remove_css_class("destructive-action")
        self.record_button.add_css_class("suggested-action")

    def _on_play_pending(self, _button: Gtk.Button) -> None:
        if self._pending_recording is None:
            return
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(self._pending_recording.path, self.config.volume)
        except audio.AudioError as exc:
            self._toast(str(exc))

    def _on_save_pending(self, _button: Gtk.Button) -> None:
        if self._pending_recording is None:
            return
        paths.ensure_dirs()
        source = self._pending_recording.path
        dialect_index = self.dialect_dropdown.get_selected()
        dialect = (
            DIALECT_CODES[dialect_index]
            if 0 <= dialect_index < len(DIALECT_CODES)
            else self.config.dialect
        )
        name = f"Kai — {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        profile = None
        try:
            profile = voices.create_profile(
                source,
                name,
                dialect=dialect,
                clean=True,
                normalize=True,
                encrypt=False,
            )
            if not voices.activate(profile["id"], encrypt=self.config.encrypt_data):
                raise OSError("تعذّر تفعيل الصوت الجديد.")
            if self.config.encrypt_data:
                security.encrypt_file(voices.profile_wav(profile["id"]))
        except Exception:
            # خطة بديلة: نسخ مباشر دون معالجة
            if profile is not None:
                voices.delete(profile["id"])
            temp = paths.REFERENCE_WAV.with_name("reference.tmp.wav")
            try:
                shutil.copyfile(source, temp)
                os.replace(temp, paths.REFERENCE_WAV)
                if self.config.encrypt_data:
                    security.encrypt_file(paths.REFERENCE_WAV)
            except OSError as exc:
                self._safe_unlink(temp)
                self._show_error_dialog("تعذّر حفظ الصوت", str(exc))
                return

        self._safe_unlink(source)
        self._pending_recording = None
        self.take_revealer.set_reveal_child(False)
        self.record_hint.set_text("تم حفظ صوتك. يمكنك الآن توليد التحية من صفحة «التحية».")
        self.config.voice_ref = paths.relative_to_data(paths.REFERENCE_WAV)
        try:
            self.config.save()
        except OSError:
            pass
        try:
            security.update_manifest()
        except Exception:
            pass
        self._refresh_profiles()
        self._refresh_voice_ui()
        self._refresh_status()
        self._refresh_setup_card()
        self._toast("تم حفظ صوتك بنجاح.")

    def _on_discard_pending(self, _button: Gtk.Button | None) -> None:
        if self._pending_recording is not None:
            self._safe_unlink(self._pending_recording.path)
            self._pending_recording = None
        self.take_revealer.set_reveal_child(False)
        self.record_timer.set_text("00:00")
        self.level_bar.set_value(0.0)
        self.record_hint.set_text(
            "اضغط «بدء التسجيل» ثم اقرأ النص أعلاه بصوت طبيعي. الحد الأقصى 60 ثانية."
        )

    def _refresh_voice_ui(self) -> None:
        reference = self.config.reference_path()
        plain = security.ensure_plain(reference) if self.config.has_voice() else None
        if self.config.has_voice() and plain is not None:
            duration = audio.wav_duration(plain)
            try:
                stamp = datetime.fromtimestamp(plain.stat().st_mtime).strftime("%Y-%m-%d")
            except OSError:
                stamp = ""
            subtitle = f"المدة {audio.format_seconds(duration)}"
            if stamp:
                subtitle += f" · آخر تحديث {stamp}"
            self.voice_row.set_title("صوتك المحفوظ")
            self.voice_row.set_subtitle(subtitle)
            self.voice_icon.set_from_icon_name("object-select-symbolic")
            self.voice_play.set_sensitive(True)
        else:
            self.voice_row.set_title("لا يوجد صوت محفوظ بعد")
            self.voice_row.set_subtitle("سجّل صوتك ليبدأ التطبيق باستنساخه.")
            self.voice_icon.set_from_icon_name("audio-input-microphone-symbolic")
            self.voice_play.set_sensitive(False)

    # ==================================================================
    # محرك الصوت
    # ==================================================================
    def _refresh_engine_ui(self) -> None:
        if self._engine_job is not None:
            return
        ready = paths.engine_ready()
        if ready:
            self.engine_row.set_title("محرك XTTS v2 جاهز")
            self.engine_row.set_subtitle("التوليد يعمل محلياً على جهازك.")
            self.engine_icon.set_from_icon_name("object-select-symbolic")
            self.engine_button.set_label("إعادة التثبيت")
        else:
            self.engine_row.set_title("محرك XTTS v2 غير مهيأ")
            self.engine_row.set_subtitle("يتطلب تثبيتاً لمرة واحدة (نحو 1.5 غيغابايت).")
            self.engine_icon.set_from_icon_name("dialog-warning-symbolic")
            self.engine_button.set_label("تثبيت المحرك")
        self.engine_button.set_sensitive(True)
        self.engine_progress_row.set_visible(False)

    def _on_engine_install_clicked(self, _button: Gtk.Button) -> None:
        if self._engine_job is not None:
            return
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("تثبيت محرك الصوت")
        dialog.set_body(
            "سيُنزّل التطبيق مكتبات XTTS v2 داخل بيئة معزولة في مجلد بياناته. "
            "قد يستهلك التثبيت نحو 1.5 غيغابايت ويستغرق من 10 إلى 20 دقيقة حسب سرعة الإنترنت. "
            "يمكنك متابعة استخدام التطبيق أثناء التثبيت."
        )
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("install", "متابعة")
        dialog.set_response_appearance("install", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("install")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response",
            lambda _dialog, response: self._start_engine_install() if response == "install" else None,
        )
        dialog.present()

    def _start_engine_install(self) -> None:
        if self._engine_job is not None:
            return
        if not paths.ENGINE_SETUP_SCRIPT.exists():
            self._show_error_dialog(
                "ملف التثبيت غير موجود",
                f"لم أجد السكربت:\n{paths.ENGINE_SETUP_SCRIPT}",
            )
            return

        job = EngineJob()
        self._engine_job = job
        self._last_engine_line = ""
        self.engine_progress_row.set_visible(True)
        self.engine_progress_row.set_title("جارٍ تثبيت المحرك...")
        self.engine_progress_row.set_subtitle("بدء التثبيت...")
        self.engine_spinner.start()
        self.engine_button.set_sensitive(False)

        job.start(
            on_line=lambda line: self._on_engine_line(job, line),
            on_done=lambda code: self._on_engine_done(job, code),
        )

    def _on_engine_line(self, job: EngineJob, line: str) -> None:
        if job is not self._engine_job:
            return
        line = line.strip()
        if not line:
            return
        self._last_engine_line = line
        if len(line) > 140:
            line = line[-140:]
        self.engine_progress_row.set_subtitle(line)

    def _on_engine_done(self, job: EngineJob, code: int) -> None:
        if job is not self._engine_job:
            return
        self._engine_job = None
        self.engine_spinner.stop()
        self.engine_progress_row.set_visible(False)
        self.engine_button.set_sensitive(True)
        self._refresh_engine_ui()
        self._refresh_setup_card()
        if code == 0 and paths.engine_ready():
            self._toast("تم تثبيت محرك الصوت بنجاح.")
        else:
            self._show_error_dialog(
                "تعذّر تثبيت محرك الصوت",
                "لم يكتمل التثبيت. راجع سجل التثبيت لمعرفة السبب.",
                log_path=paths.LOG_DIR / "engine-setup.log",
            )

    # ==================================================================
    # التشغيل التلقائي والبيانات
    # ==================================================================
    def _sync_autostart(self) -> None:
        try:
            autostart.sync(self.config.autostart)
        except OSError as exc:
            self._toast(f"تعذّر ضبط التشغيل التلقائي: {exc}")

    def _on_open_data_folder(self, _button: Gtk.Button) -> None:
        paths.ensure_dirs()
        self._open_uri(paths.DATA_HOME.as_uri())

    def _on_delete_data_clicked(self, _button: Gtk.Button) -> None:
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("حذف بيانات التحية؟")
        dialog.set_body(
            "سيُحذف نص التحية وتسجيل صوتك والملف الصوتي المولّد، ويُوقف التشغيل "
            "التلقائي. لن يُحذف محرك الصوت أو النموذج، ويمكنك البدء من جديد في أي وقت."
        )
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("delete", "حذف")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response",
            lambda _dialog, response: self._delete_data() if response == "delete" else None,
        )
        dialog.present()

    def _delete_data(self) -> None:
        if self._synth_busy or self._busy:
            self._toast("انتظر انتهاء التوليد قبل الحذف.")
            return
        audio.stop_process(self._player)
        self._player = None
        audio.stop_process(self._assistant_proc)
        self._assistant_proc = None
        try:
            control.send("stop")
        except Exception:
            pass
        if self._pending_recording is not None:
            self._safe_unlink(self._pending_recording.path)
            self._pending_recording = None

        targets: list[Path] = [
            paths.GREETING_WAV,
            paths.REFERENCE_WAV,
            paths.MANIFEST_FILE,
        ]
        for folder in (paths.GREETINGS_DIR, paths.REMINDERS_DIR, paths.VOICE_PROFILES_DIR):
            try:
                targets.extend(item for item in folder.iterdir() if item.is_file())
            except OSError:
                pass
        for target in targets:
            security.safe_delete(target)
            security.safe_delete(paths.encrypted_path(target))
            if target.suffix == ".wav":
                self._safe_unlink(target.with_suffix(".env.json"))
        try:
            paths.CONFIG_FILE.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            self._toast(f"تعذّر حذف الإعدادات: {exc}")

        try:
            autostart.sync(False)
        except OSError:
            pass

        self.config = Config()
        self.config.autostart = False
        try:
            self.config.save()
        except OSError:
            pass

        self._loading_ui = True
        try:
            self.text_buffer.set_text(self.config.text)
            self.lang_dropdown.set_selected(0)
            self.autostart_row.set_active(False)
            self.delay_row.set_value(self.config.delay_seconds)
            self.volume_scale.set_value(self.config.volume)
            self._update_counter()
        finally:
            self._loading_ui = False

        self.take_revealer.set_reveal_child(False)
        self.record_timer.set_text("00:00")
        self.level_bar.set_value(0.0)
        self.record_hint.set_text(
            "اضغط «بدء التسجيل» ثم اقرأ النص أعلاه بصوت طبيعي. الحد الأقصى 60 ثانية."
        )
        self.assistant_buffer.set_text("")
        self._apply_config_to_ui()
        self._refresh_all()
        self._toast("تم حذف بيانات التحية.")

    # ==================================================================
    # الأصوات المفتوحة
    # ==================================================================
    def _refresh_open_voices(self) -> None:
        for row in getattr(self, "_open_rows", {}).values():
            try:
                self.open_group.remove(row)
            except Exception:
                pass
        self._open_rows = {}

        missing = voicepack.missing_deps()
        self.open_deps_button.set_label("تفعيل المحرك")
        self.open_deps_button.set_sensitive(True)
        self.open_deps_button.set_visible(bool(missing))

        active = {self.config.open_voice_ar, self.config.open_voice_en}
        for voice in voicepack.VOICES:
            vid = voice["id"]
            downloaded = voicepack.is_downloaded(vid)
            voice_missing = voicepack.missing_deps(vid)

            row = Adw.ActionRow(title=voice["name"])
            row.set_subtitle(
                " · ".join(
                    [
                        f"الترخيص: {voice['license']}",
                        f"≈ {voice['size_mb']} ميغابايت",
                        voice["source"],
                    ]
                )
            )
            row.add_prefix(make_icon("audio-speakers-symbolic", 18))

            status_icon = make_icon(
                "emblem-ok-symbolic" if downloaded else "folder-download-symbolic", 16
            )
            status_icon.set_tooltip_text("منزَّل على الجهاز" if downloaded else "غير منزَّل")
            row.add_suffix(status_icon)

            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)

            download_button = Gtk.Button.new_from_icon_name(
                "user-trash-symbolic" if downloaded else "folder-download-symbolic"
            )
            download_button.set_valign(Gtk.Align.CENTER)
            download_button.add_css_class("flat")
            download_button.set_tooltip_text("حذف من الجهاز" if downloaded else "تنزيل الصوت")
            download_button.set_sensitive(not self._open_busy)
            download_button.connect(
                "clicked",
                self._on_remove_open_voice if downloaded else self._on_download_open_voice,
                voice,
            )
            actions.append(download_button)

            test_button = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
            test_button.set_valign(Gtk.Align.CENTER)
            test_button.add_css_class("flat")
            test_button.set_tooltip_text("تجربة الصوت")
            test_button.set_sensitive(downloaded and not voice_missing and not self._open_busy)
            test_button.connect("clicked", self._on_test_open_voice, voice)
            actions.append(test_button)

            use_button = Gtk.ToggleButton.new_with_label("استخدام")
            use_button.set_valign(Gtk.Align.CENTER)
            use_button.set_active(vid in active)
            use_button.set_sensitive(downloaded and not voice_missing and not self._open_busy)
            use_button.connect("toggled", self._on_toggle_open_voice, voice)
            actions.append(use_button)

            row.add_suffix(actions)
            self.open_group.add(row)
            self._open_rows[vid] = row

    def _on_toggle_open_voice(self, button: Gtk.ToggleButton, voice: dict) -> None:
        vid = voice["id"]
        key = "open_voice_ar" if voice["lang"] == "ar" else "open_voice_en"
        lang_name = "العربية" if voice["lang"] == "ar" else "الإنجليزية"
        changed = False

        if button.get_active():
            if not voicepack.is_downloaded(vid):
                GLib.idle_add(button.set_active, False)
                self._toast("نزّل الصوت أولاً.")
                return
            if voicepack.missing_deps(vid):
                GLib.idle_add(button.set_active, False)
                self._toast("فعّل محرك الأصوات البديلة أولاً.")
                return
            if getattr(self.config, key) != vid:
                setattr(self.config, key, vid)
                changed = True
            message = f"سيُستخدم «{voice['name']}» مع نصوص {lang_name}."
        else:
            if getattr(self.config, key) == vid:
                setattr(self.config, key, "")
                changed = True
            message = f"سيعود التطبيق إلى استنساخ صوتك مع نصوص {lang_name}."

        if not changed:
            return
        try:
            self.config.save()
        except OSError:
            pass
        self._refresh_open_voices()
        self._refresh_status()
        if paths.exists(paths.GREETING_WAV):
            message += " أعد توليد التحية لتطابق الصوت الجديد."
        self._toast(message)

    def _on_download_open_voice(self, _button: Gtk.Button, voice: dict) -> None:
        if self._open_busy:
            self._toast("هناك عملية جارية. انتظر قليلاً.")
            return
        vid = voice["id"]
        self._open_busy = True
        row = self._open_rows.get(vid)
        if row is not None:
            row.set_sensitive(False)
            row.set_subtitle("جارٍ التنزيل… 0%")

        def work() -> None:
            error = None
            try:
                voicepack.download(
                    vid,
                    on_progress=lambda percent, _message: GLib.idle_add(
                        self._on_open_download_progress, vid, percent
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            GLib.idle_add(self._on_open_download_done, vid, error)

        threading.Thread(target=work, daemon=True).start()
        self._toast(f"جارٍ تنزيل «{voice['name']}»…")

    def _on_open_download_progress(self, voice_id: str, percent: int) -> bool:
        row = self._open_rows.get(voice_id)
        if row is not None:
            row.set_subtitle(f"جارٍ التنزيل… {percent}%")
        return False

    def _on_open_download_done(self, voice_id: str, error: str | None) -> bool:
        self._open_busy = False
        self._refresh_open_voices()
        if error:
            self._toast(f"تعذّر التنزيل: {error}")
        else:
            self._toast("تم تنزيل الصوت. جرّبه أو فعّله لاستخدامه.")
        return False

    def _on_remove_open_voice(self, _button: Gtk.Button, voice: dict) -> None:
        if self._open_busy:
            self._toast("هناك عملية جارية. انتظر قليلاً.")
            return
        vid = voice["id"]
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("حذف الصوت؟")
        dialog.set_body(
            f"سيُحذف «{voice['name']}» من جهازك ({voice['size_mb']} ميغابايت). "
            "يمكنك تنزيله مجدداً في أي وقت."
        )
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("delete", "حذف")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "delete":
                return
            key = "open_voice_ar" if voice["lang"] == "ar" else "open_voice_en"
            if getattr(self.config, key) == vid:
                setattr(self.config, key, "")
                try:
                    self.config.save()
                except OSError:
                    pass
            self._open_busy = True

            def work() -> None:
                try:
                    voicepack.remove_voice(vid)
                except Exception as exc:  # noqa: BLE001
                    GLib.idle_add(self._on_open_download_done, vid, str(exc))
                    return
                GLib.idle_add(self._on_open_download_done, vid, None)

            threading.Thread(target=work, daemon=True).start()
            self._toast("جارٍ حذف الصوت...")

        dialog.connect("response", on_response)
        dialog.present()

    def _on_test_open_voice(self, _button: Gtk.Button, voice: dict) -> None:
        if self._open_busy:
            self._toast("هناك عملية جارية. انتظر قليلاً.")
            return
        vid = voice["id"]
        if not voicepack.is_downloaded(vid):
            self._toast("نزّل الصوت أولاً.")
            return
        if voicepack.missing_deps(vid):
            self._toast("فعّل محرك الأصوات البديلة أولاً.")
            return
        self._open_busy = True
        out_path = paths.TMP_DIR / f"opentest-{vid}-{int(time.time() * 1000)}.wav"

        def work() -> None:
            error = None
            try:
                command = [
                    str(paths.venv_python()),
                    str(paths.APP_HOME / "app" / "voicepack.py"),
                    "synth",
                    vid,
                    "--out",
                    str(out_path),
                    "--text",
                    voice["sample"],
                ]
                result = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=600,
                    env={**os.environ, "PYTHONUNBUFFERED": "1"},
                )
                payload = {}
                for line in reversed(result.stdout.splitlines()):
                    if line.strip().startswith("{"):
                        payload = json.loads(line.strip())
                        break
                if result.returncode != 0 or not payload.get("ok"):
                    error = str(
                        payload.get("error")
                        or (result.stderr or "").strip()[-300:]
                        or "فشل توليد العينة"
                    )
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            GLib.idle_add(self._on_open_test_ready, str(out_path), error)

        threading.Thread(target=work, daemon=True).start()

    def _on_open_test_ready(self, path: str, error: str | None) -> bool:
        self._open_busy = False
        if error:
            self._toast(f"تعذّر توليد العينة: {error}")
            return False
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(Path(path), self.config.volume)
            self._toast("جارٍ تشغيل عينة الصوت...")
        except audio.AudioError as exc:
            self._toast(str(exc))
        return False

    def _on_install_open_deps(self, _button: Gtk.Button) -> None:
        if self._open_busy:
            self._toast("هناك عملية جارية. انتظر قليلاً.")
            return
        self._open_busy = True
        self.open_deps_button.set_sensitive(False)
        self.open_deps_button.set_label("جارٍ التثبيت...")

        def work() -> None:
            error = None
            try:
                voicepack.ensure_deps()
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            GLib.idle_add(self._on_open_deps_done, error)

        threading.Thread(target=work, daemon=True).start()
        self._toast("جارٍ تثبيت حزم محرك الأصوات البديلة...")

    def _on_open_deps_done(self, error: str | None) -> bool:
        self._open_busy = False
        self._refresh_open_voices()
        if error:
            self._toast(f"تعذّر تثبيت المحرك: {error}")
        else:
            self._toast("تم تفعيل محرك الأصوات البديلة.")
        return False

    # ==================================================================
    # مكتبة الأصوات
    # ==================================================================
    def _refresh_profiles(self) -> None:
        rows = getattr(self, "_profile_rows", [])
        for row in rows:
            try:
                self.profiles_group.remove(row)
            except Exception:
                pass
        self._profile_rows = []
        try:
            voices.ensure_legacy_profile()
        except Exception:
            pass
        try:
            profiles = voices.list_profiles()
        except Exception:
            profiles = []

        if not profiles:
            row = Adw.ActionRow(title="لا توجد أصوات محفوظة")
            row.set_subtitle("سجّل صوتك أو استورد ملفاً صوتياً لإضافته هنا.")
            self.profiles_group.add(row)
            self._profile_rows.append(row)
            return

        for profile in profiles:
            profile_id = str(profile.get("id", ""))
            name = str(profile.get("name", "صوت"))
            quality = int(profile.get("quality", 0) or 0)
            duration = float(profile.get("duration", 0.0) or 0.0)
            active = bool(profile.get("active"))
            row = Adw.ActionRow(title=name)
            parts = [voices.quality_label(quality)]
            if duration:
                parts.append(audio.format_seconds(duration))
            dialect = str(profile.get("dialect", ""))
            if dialect in DIALECT_CODES:
                parts.append(DIALECT_NAMES[DIALECT_CODES.index(dialect)])
            if active:
                parts.append("نشط الآن")
            if profile.get("encrypted"):
                parts.append("مشفّر")
            row.set_subtitle(" · ".join(parts))
            row.set_activatable(True)
            row.add_prefix(
                make_icon(
                    "object-select-symbolic" if active else "audio-input-microphone-symbolic",
                    18,
                )
            )

            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
            play.set_valign(Gtk.Align.CENTER)
            play.add_css_class("flat")
            play.set_tooltip_text("استماع")
            play.connect(
                "clicked",
                lambda _button, item=profile: self._play_profile(item),
            )
            actions.append(play)

            use = Gtk.Button.new_from_icon_name(
                "object-select-symbolic" if active else "emblem-ok-symbolic"
            )
            use.set_valign(Gtk.Align.CENTER)
            use.add_css_class("flat")
            use.set_tooltip_text("تفعيل هذا الصوت")
            use.set_sensitive(not active)
            use.connect(
                "clicked",
                lambda _button, item=profile: self._activate_profile(item),
            )
            actions.append(use)

            delete = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            delete.set_valign(Gtk.Align.CENTER)
            delete.add_css_class("flat")
            delete.set_tooltip_text("حذف")
            delete.connect(
                "clicked",
                lambda _button, item=profile: self._confirm_delete_profile(item),
            )
            actions.append(delete)
            row.add_suffix(actions)
            row.connect(
                "activated",
                lambda _row, item=profile: self._rename_profile(item),
            )
            self.profiles_group.add(row)
            self._profile_rows.append(row)

    def _play_profile(self, profile: dict) -> None:
        path = security.ensure_plain(Path(str(profile.get("path", ""))))
        if path is None:
            self._toast("تعذّر فتح ملف الصوت.")
            return
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(path, self.config.volume)
            self._toast("جارٍ تشغيل العينة...")
        except audio.AudioError as exc:
            self._toast(str(exc))

    def _activate_profile(self, profile: dict) -> None:
        profile_id = str(profile.get("id", ""))
        if not voices.activate(profile_id, encrypt=self.config.encrypt_data):
            self._toast("تعذّر تفعيل الصوت.")
            return
        self.config.voice_ref = paths.relative_to_data(paths.REFERENCE_WAV)
        try:
            self.config.save()
            security.update_manifest()
        except OSError:
            pass
        self._refresh_profiles()
        self._refresh_voice_ui()
        self._refresh_status()
        self._toast("تم تفعيل الصوت. أعد توليد التحية لتطابق الصوت الجديد.")

    def _rename_profile(self, profile: dict) -> None:
        self._prompt_entry(
            "اسم الصوت",
            "اسم يسهّل التعرّف على هذه البصمة.",
            str(profile.get("name", "")),
            lambda name: self._apply_profile_name(profile, name),
        )

    def _apply_profile_name(self, profile: dict, name: str) -> None:
        if not name.strip():
            return
        voices.rename(str(profile.get("id", "")), name)
        self._refresh_profiles()
        self._toast("تم تغيير الاسم.")

    def _confirm_delete_profile(self, profile: dict) -> None:
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("حذف الصوت؟")
        dialog.set_body(f"سيُحذف «{profile.get('name', 'الصوت')}» من المكتبة نهائياً.")
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("delete", "حذف")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "delete":
                return
            profile_id = str(profile.get("id", ""))
            encrypted = paths.encrypted_path(voices.profile_wav(profile_id))
            voices.delete(profile_id)
            self._safe_unlink(encrypted)
            self._refresh_profiles()
            self._toast("تم حذف الصوت.")

        dialog.connect("response", on_response)
        dialog.present()

    def _on_import_voice(self, _button: Gtk.Button) -> None:
        self._choose_file(
            "استيراد تسجيل صوتي",
            self._start_import_voice,
            mime="audio",
            patterns=("*.wav", "*.mp3", "*.ogg", "*.flac", "*.m4a", "*.opus", "*.aac"),
        )

    def _start_import_voice(self, source: Path) -> None:
        self._prompt_entry(
            "اسم الصوت المستورد",
            f"سيُحوَّل «{source.name}» إلى WAV أحادي بجودة مناسبة.",
            source.stem[:40],
            lambda name: self._import_voice_worker(source, name),
        )

    def _import_voice_worker(self, source: Path, name: str) -> None:
        dialect_index = self.dialect_dropdown.get_selected()
        dialect = (
            DIALECT_CODES[dialect_index]
            if 0 <= dialect_index < len(DIALECT_CODES)
            else self.config.dialect
        )
        encrypt = self.config.encrypt_data

        def work() -> None:
            try:
                voices.create_profile(
                    source, name, dialect=dialect, clean=True, normalize=True, encrypt=encrypt
                )
            except Exception as exc:
                GLib.idle_add(self._toast, f"تعذّر استيراد الصوت: {exc}")
                return
            GLib.idle_add(self._import_voice_done)

        threading.Thread(target=work, daemon=True).start()
        self._toast("جارٍ استيراد الصوت...")

    def _import_voice_done(self) -> bool:
        self._refresh_profiles()
        self._toast("تمت إضافة الصوت إلى المكتبة.")
        return False

    def _on_merge_voices(self, _button: Gtk.Button) -> None:
        try:
            profiles = voices.list_profiles()
        except Exception:
            profiles = []
        if len(profiles) < 2:
            self._toast("تحتاج إلى صوتين محفوظين على الأقل للدمج.")
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        checks: list[tuple[Gtk.CheckButton, dict]] = []
        for profile in profiles:
            check = Gtk.CheckButton(label=str(profile.get("name", "صوت")))
            check.set_active(True)
            box.append(check)
            checks.append((check, profile))
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("دمج الأصوات")
        dialog.set_body("سيُدمج التسجيلان في عينة واحدة أطول، وقد يحسّن ثبات الصوت.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("merge", "دمج")
        dialog.set_response_appearance("merge", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("merge")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "merge":
                return
            paths_selected = []
            for check, profile in checks:
                if check.get_active():
                    plain = security.ensure_plain(Path(str(profile.get("path", ""))))
                    if plain is not None:
                        paths_selected.append(plain)
            if len(paths_selected) < 2:
                self._toast("اختر صوتين على الأقل.")
                return
            self._prompt_entry(
                "اسم الصوت المدمج",
                "سيُحفظ كبصمة مستقلة ويمكن تفعيله لاحقاً.",
                "صوت مدمج",
                lambda name: self._merge_worker(paths_selected, name),
            )

        dialog.connect("response", on_response)
        dialog.present()

    def _merge_worker(self, sources: list[Path], name: str) -> None:
        encrypt = self.config.encrypt_data

        def work() -> None:
            try:
                voices.merge_profiles(sources, name)
                if encrypt:
                    profiles = voices.list_profiles()
                    # آخر مقطع مضاف هو الأعلى وقتاً
                    if profiles:
                        security.encrypt_file(
                            voices.profile_wav(str(profiles[0].get("id", "")))
                        )
            except Exception as exc:
                GLib.idle_add(self._toast, f"تعذّر الدمج: {exc}")
                return
            GLib.idle_add(self._import_voice_done)

        threading.Thread(target=work, daemon=True).start()
        self._toast("جارٍ دمج الأصوات...")

    # ==================================================================
    # التذكيرات والقواعد
    # ==================================================================
    def _refresh_reminders(self) -> None:
        rows = getattr(self, "_reminder_rows", [])
        for row in rows:
            try:
                self.reminders_group.remove(row)
            except Exception:
                pass
        self._reminder_rows = []
        reminders = sorted(
            self.config.reminders, key=lambda item: str(item.get("time", ""))
        )
        if not reminders:
            row = Adw.ActionRow(title="لا توجد تذكيرات")
            row.set_subtitle("أضف تذكيراً ليُقرأ بصوتك في وقته.")
            self.reminders_group.add(row)
            self._reminder_rows.append(row)
            return
        for reminder in reminders:
            self._reminder_rows.append(self._build_reminder_row(reminder))

    def _build_reminder_row(self, reminder: dict) -> Adw.ActionRow:
        title = str(reminder.get("title") or reminder.get("text", ""))[:60]
        row = Adw.ActionRow(title=title or "تذكير")
        kind = "منبه" if str(reminder.get("kind", "reminder")) == "alarm" else "تذكير"
        parts = [str(reminder.get("time", "")) or "بدون وقت", kind, rules.format_days(reminder.get("days"))]
        reminder_id = str(reminder.get("id", ""))
        has_audio = paths.exists(rules.reminder_wav(reminder_id))
        parts.append("صوت جاهز" if has_audio else "سيُقرأ كإشعار حتى يُولَّد صوته")
        row.set_subtitle(" · ".join(parts))
        row.set_activatable(True)
        row.add_prefix(make_icon("alarm-symbolic", 18))

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        if has_audio:
            play = Gtk.Button.new_from_icon_name("media-playback-start-symbolic")
            play.set_valign(Gtk.Align.CENTER)
            play.add_css_class("flat")
            play.set_tooltip_text("تشغيل التذكير")
            play.connect(
                "clicked",
                lambda _button, item=reminder: self._play_reminder(item),
            )
            actions.append(play)
        edit = Gtk.Button.new_from_icon_name("document-edit-symbolic")
        edit.set_valign(Gtk.Align.CENTER)
        edit.add_css_class("flat")
        edit.set_tooltip_text("تعديل")
        edit.connect("clicked", lambda _button, item=reminder: self._edit_reminder(item))
        actions.append(edit)

        enabled = Gtk.Switch()
        enabled.set_valign(Gtk.Align.CENTER)
        enabled.set_active(bool(reminder.get("enabled", True)))
        enabled.connect(
            "notify::active",
            lambda switch, _pspec, item=reminder: self._toggle_reminder(item, switch.get_active()),
        )
        actions.append(enabled)
        row.add_suffix(actions)
        row.connect("activated", lambda _row, item=reminder: self._edit_reminder(item))
        self.reminders_group.add(row)
        return row

    def _toggle_reminder(self, reminder: dict, active: bool) -> None:
        reminder["enabled"] = bool(active)
        try:
            self.config.save()
        except OSError:
            pass

    def _play_reminder(self, reminder: dict) -> None:
        reminder_id = str(reminder.get("id", ""))
        plain = security.ensure_plain(rules.reminder_wav(reminder_id))
        if plain is None:
            self._toast("لا يوجد صوت لهذا التذكير.")
            return
        audio.stop_process(self._player)
        try:
            self._player = audio.play_file(plain, self.config.effective_volume())
        except audio.AudioError as exc:
            self._toast(str(exc))

    def _on_add_reminder(self, _button: Gtk.Button) -> None:
        self._edit_reminder(None)

    def _edit_reminder(self, reminder: dict | None) -> None:
        is_new = reminder is None
        reminder = dict(reminder or {})
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        title_entry = Gtk.Entry()
        title_entry.set_placeholder_text("عنوان التذكير، مثل: شرب الماء")
        title_entry.set_text(str(reminder.get("title", "")))
        box.append(make_label("العنوان", "dim-label"))
        box.append(title_entry)

        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_top_margin(6)
        text_view.set_bottom_margin(6)
        text_buffer = text_view.get_buffer()
        text_buffer.set_text(str(reminder.get("text", "")))
        text_scroll = Gtk.ScrolledWindow()
        text_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        text_scroll.set_min_content_height(80)
        text_scroll.set_max_content_height(130)
        text_scroll.set_child(text_view)
        text_scroll.add_css_class("text-scroll")
        box.append(make_label("النص المقروء", "dim-label"))
        box.append(text_scroll)

        time_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        time_entry = Gtk.Entry()
        time_entry.set_width_chars(6)
        time_entry.set_max_length(5)
        time_entry.set_placeholder_text("08:30")
        time_entry.set_text(str(reminder.get("time", "08:00")))
        time_row.append(make_label("الوقت", "dim-label"))
        time_row.append(time_entry)
        kind_dropdown = Gtk.DropDown.new_from_strings(["تذكير", "منبه"])
        kind_dropdown.set_selected(1 if str(reminder.get("kind", "")) == "alarm" else 0)
        time_row.append(kind_dropdown)
        enabled_switch = Gtk.Switch()
        enabled_switch.set_active(bool(reminder.get("enabled", True)))
        time_row.append(make_label("مفعّل", "dim-label"))
        time_row.append(enabled_switch)
        box.append(time_row)

        box.append(make_label("أيام التكرار (اتركها فارغة لكل يوم)", "dim-label"))
        days_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        day_checks: list[Gtk.CheckButton] = []
        selected_days = reminder.get("days")
        selected_days = selected_days if isinstance(selected_days, list) else [0, 1, 2, 3, 4, 5, 6]
        for index, label in enumerate(WEEKDAY_SHORT):
            check = Gtk.CheckButton(label=label)
            check.set_active(index in selected_days)
            day_checks.append(check)
            days_row.append(check)
        box.append(days_row)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(220)
        scrolled.set_max_content_height(430)
        scrolled.set_child(box)

        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("تذكير جديد" if is_new else "تعديل التذكير")
        dialog.set_body("سيُولَّد صوت التذكير تلقائياً بعد الحفظ إن كان المحرك جاهزاً.")
        dialog.set_extra_child(scrolled)
        dialog.add_response("cancel", "إلغاء")
        if not is_new:
            dialog.add_response("delete", "حذف")
            dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.add_response("save", "حفظ")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            reminder_id = str(reminder.get("id", ""))
            if response == "delete" and reminder_id:
                self.config.reminders = [
                    item for item in self.config.reminders
                    if str(item.get("id", "")) != reminder_id
                ]
                self._safe_unlink(rules.reminder_wav(reminder_id))
                self._safe_unlink(paths.encrypted_path(rules.reminder_wav(reminder_id)))
                self._save_config()
                self._refresh_reminders()
                self._toast("تم حذف التذكير.")
                return
            if response != "save":
                return
            text = text_buffer.get_text(
                text_buffer.get_start_iter(), text_buffer.get_end_iter(), False
            ).strip()
            title = title_entry.get_text().strip()
            when = time_entry.get_text().strip()
            try:
                datetime.strptime(when, "%H:%M")
            except ValueError:
                self._toast("صيغة الوقت غير صحيحة. استخدم مثل 08:30.")
                return
            if not text:
                self._toast("اكتب نص التذكير.")
                return
            days = [index for index, check in enumerate(day_checks) if check.get_active()]
            payload = {
                "id": reminder_id or f"rem-{int(time.time() * 1000)}",
                "title": title or text[:40],
                "text": text,
                "time": when,
                "kind": "alarm" if kind_dropdown.get_selected() == 1 else "reminder",
                "days": days,
                "enabled": bool(enabled_switch.get_active()),
            }
            if is_new:
                self.config.reminders.append(payload)
            else:
                for index, item in enumerate(self.config.reminders):
                    if str(item.get("id", "")) == reminder_id:
                        self.config.reminders[index] = payload
                        break
            self._save_config()
            self._refresh_reminders()
            self._toast("تم حفظ التذكير.")
            if paths.engine_ready() and self.config.has_voice():
                self._queue_synth(
                    rules.reminder_wav(payload["id"]),
                    text,
                    "تذكير",
                    on_done=self._refresh_reminders,
                )
            else:
                self._toast("سيُقرأ التذكير كإشعار حتى يُثبَّت المحرك ويسجَّل الصوت.")

        dialog.connect("response", on_response)
        dialog.present()

    def _refresh_rules(self) -> None:
        rows = getattr(self, "_rule_rows", [])
        for row in rows:
            try:
                self.rules_group.remove(row)
            except Exception:
                pass
        self._rule_rows = []
        if not self.config.rules:
            row = Adw.ActionRow(title="لا توجد قواعد")
            row.set_subtitle("أضف قاعدة لتغيير التحية حسب الوقت أو الشبكة.")
            self.rules_group.add(row)
            self._rule_rows.append(row)
            return
        for rule in self.config.rules:
            event = EVENT_LABELS.get(str(rule.get("event", "login")), "حدث")
            variant = rules.VARIANT_LABELS.get(str(rule.get("variant", "")), "تحية مخصصة")
            parts = [event, variant, f"{rule.get('start', '00:00')}–{rule.get('end', '23:59')}"]
            if rule.get("network"):
                parts.append(f"شبكة {rule.get('network')}")
            row = Adw.ActionRow(title=f"عند {event}")
            row.set_subtitle(" · ".join(parts))
            row.set_activatable(True)
            row.add_prefix(make_icon("emblem-system-symbolic", 18))
            enabled = Gtk.Switch()
            enabled.set_active(bool(rule.get("enabled", True)))
            enabled.set_valign(Gtk.Align.CENTER)
            enabled.connect(
                "notify::active",
                lambda switch, _pspec, item=rule: self._toggle_rule(item, switch.get_active()),
            )
            row.add_suffix(enabled)
            row.connect("activated", lambda _row, item=rule: self._edit_rule(item))
            self.rules_group.add(row)
            self._rule_rows.append(row)

    def _toggle_rule(self, rule: dict, active: bool) -> None:
        rule["enabled"] = bool(active)
        self._save_config()

    def _on_add_rule(self, _button: Gtk.Button) -> None:
        self._edit_rule(None)

    def _edit_rule(self, rule: dict | None) -> None:
        is_new = rule is None
        original = rule
        rule = dict(rule or {})
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        event_dropdown = Gtk.DropDown.new_from_strings(list(EVENT_LABELS.values()))
        event_codes = list(EVENT_LABELS.keys())
        try:
            event_dropdown.set_selected(event_codes.index(str(rule.get("event", "login"))))
        except ValueError:
            event_dropdown.set_selected(0)
        box.append(make_label("عند حدوث", "dim-label"))
        box.append(event_dropdown)

        variant_codes = list(VARIANT_ORDER)
        variant_dropdown = Gtk.DropDown.new_from_strings(
            [rules.VARIANT_LABELS.get(key, key) for key in variant_codes]
        )
        try:
            variant_dropdown.set_selected(
                variant_codes.index(str(rule.get("variant", "morning")))
            )
        except ValueError:
            variant_dropdown.set_selected(0)
        box.append(make_label("استخدم تحية", "dim-label"))
        box.append(variant_dropdown)

        time_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        start_entry = Gtk.Entry()
        start_entry.set_width_chars(6)
        start_entry.set_max_length(5)
        start_entry.set_text(str(rule.get("start", "00:00")))
        end_entry = Gtk.Entry()
        end_entry.set_width_chars(6)
        end_entry.set_max_length(5)
        end_entry.set_text(str(rule.get("end", "23:59")))
        time_row.append(start_entry)
        time_row.append(make_label("إلى", "dim-label"))
        time_row.append(end_entry)
        box.append(make_label("ضمن الوقت", "dim-label"))
        box.append(time_row)

        network_entry = Gtk.Entry()
        network_entry.set_placeholder_text("اسم شبكة Wi-Fi (اختياري)")
        network_entry.set_text(str(rule.get("network", "")))
        box.append(make_label("على شبكة", "dim-label"))
        box.append(network_entry)

        box.append(make_label("أيام الأسبوع (اتركها فارغة لكل يوم)", "dim-label"))
        days_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        day_checks: list[Gtk.CheckButton] = []
        rule_days = rule.get("days")
        rule_days = rule_days if isinstance(rule_days, list) else []
        for index, label in enumerate(WEEKDAY_SHORT):
            check = Gtk.CheckButton(label=label)
            check.set_active(index in rule_days)
            day_checks.append(check)
            days_row.append(check)
        box.append(days_row)

        enabled_switch = Gtk.Switch()
        enabled_switch.set_active(bool(rule.get("enabled", True)))
        enabled_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        enabled_row.append(make_label("مفعّلة", "dim-label"))
        enabled_row.append(enabled_switch)
        box.append(enabled_row)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(260)
        scrolled.set_max_content_height(460)
        scrolled.set_child(box)

        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("قاعدة جديدة" if is_new else "تعديل القاعدة")
        dialog.set_body("تُطبَّق أول قاعدة مطابقة. تحتاج التحية المختارة إلى صوت مولّد.")
        dialog.set_extra_child(scrolled)
        dialog.add_response("cancel", "إلغاء")
        if not is_new:
            dialog.add_response("delete", "حذف")
            dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.add_response("save", "حفظ")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response == "delete" and not is_new:
                self.config.rules = [item for item in self.config.rules if item is not original]
                self._save_config()
                self._refresh_rules()
                self._toast("تم حذف القاعدة.")
                return
            if response != "save":
                return
            payload = {
                "event": event_codes[event_dropdown.get_selected()],
                "variant": variant_codes[variant_dropdown.get_selected()],
                "start": start_entry.get_text().strip() or "00:00",
                "end": end_entry.get_text().strip() or "23:59",
                "network": network_entry.get_text().strip(),
                "days": [index for index, check in enumerate(day_checks) if check.get_active()],
                "enabled": bool(enabled_switch.get_active()),
            }
            if is_new:
                self.config.rules.append(payload)
            else:
                for index, item in enumerate(self.config.rules):
                    if item is original:
                        self.config.rules[index] = payload
                        break
            self._save_config()
            self._refresh_rules()
            self._toast("تم حفظ القاعدة.")

        dialog.connect("response", on_response)
        dialog.present()

    # ==================================================================
    # التحيات المتغيرة والمناسبات والنطق
    # ==================================================================
    def _refresh_variants(self) -> None:
        rows = getattr(self, "_variant_rows", [])
        for row in rows:
            try:
                self.variants_group.remove(row)
            except Exception:
                pass
        self._variant_rows = []
        keys = list(VARIANT_ORDER)
        for key in self.config.variants:
            if key not in keys:
                keys.append(key)
        for key in keys:
            text = self.config.variant_text(key)
            row = Adw.ActionRow(title=rules.VARIANT_LABELS.get(key, key))
            row.set_subtitle(text[:90] + ("…" if len(text) > 90 else "") or "لا يوجد نص")
            row.set_activatable(True)
            row.add_prefix(
                make_icon(
                    "object-select-symbolic"
                    if paths.exists(rules.variant_wav(key))
                    else "audio-volume-muted-symbolic",
                    18,
                )
            )
            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            generate = Gtk.Button.new_from_icon_name("audio-volume-high-symbolic")
            generate.set_valign(Gtk.Align.CENTER)
            generate.add_css_class("flat")
            generate.set_tooltip_text("توليد صوت هذه التحية")
            generate.connect(
                "clicked", lambda _button, variant_key=key: self._generate_variant(variant_key)
            )
            actions.append(generate)
            edit = Gtk.Button.new_from_icon_name("document-edit-symbolic")
            edit.set_valign(Gtk.Align.CENTER)
            edit.add_css_class("flat")
            edit.set_tooltip_text("تعديل النص")
            edit.connect(
                "clicked", lambda _button, variant_key=key: self._edit_variant(variant_key)
            )
            actions.append(edit)
            row.add_suffix(actions)
            row.connect("activated", lambda _row, variant_key=key: self._edit_variant(variant_key))
            self.variants_group.add(row)
            self._variant_rows.append(row)

    def _edit_variant(self, key: str) -> None:
        text = self.config.variant_text(key)
        view = Gtk.TextView()
        view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        view.set_top_margin(8)
        view.set_bottom_margin(8)
        buffer = view.get_buffer()
        buffer.set_text(text)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(150)
        scrolled.set_child(view)
        scrolled.add_css_class("text-scroll")

        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading(f"تحية {rules.VARIANT_LABELS.get(key, key)}")
        dialog.set_body("يمكنك استخدام {name} لاسمك، و[pause] لوقفة قصيرة.")
        dialog.set_extra_child(scrolled)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("save", "حفظ")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "save":
                return
            value = buffer.get_text(
                buffer.get_start_iter(), buffer.get_end_iter(), False
            ).strip()
            if not value:
                self._toast("النص فارغ.")
                return
            self.config.variants[key] = value
            self._save_config()
            self._refresh_variants()
            self._toast("تم حفظ النص. ولّد صوته ليُستخدم.")

        dialog.connect("response", on_response)
        dialog.present()

    def _generate_variant(self, key: str) -> None:
        if not self.config.has_voice():
            self._toast("سجّل صوتك أولاً.")
            return
        if not paths.engine_ready():
            self._toast("ثبّت محرك الصوت أولاً.")
            return
        text = self.config.variant_text(key)
        if not text.strip():
            self._toast("لا يوجد نص لهذه التحية.")
            return
        self._queue_synth(
            rules.variant_wav(key),
            text,
            f"تحية {rules.VARIANT_LABELS.get(key, key)}",
            on_done=self._refresh_variants,
        )

    def _on_generate_all_variants(self, _button: Gtk.Button) -> None:
        if not self.config.has_voice() or not paths.engine_ready():
            self._toast("سجّل صوتك وثبّت المحرك أولاً.")
            return
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("توليد كل التحيات؟")
        dialog.set_body(
            "سيُولَّد صوت لكل نصوص التحيات والمناسبات الموجودة. قد يستغرق ذلك "
            "عدة دقائق على المعالج. يمكنك متابعة العمل أثناء التوليد."
        )
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("go", "ابدأ")
        dialog.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "go":
                return
            keys = [key for key in VARIANT_ORDER if self.config.variant_text(key).strip()]
            for key in keys:
                self._queue_synth(
                    rules.variant_wav(key),
                    self.config.variant_text(key),
                    f"تحية {rules.VARIANT_LABELS.get(key, key)}",
                    on_done=self._refresh_variants,
                )
            self._toast(f"أُضيف {len(keys)} توليداً إلى قائمة الانتظار.")

        dialog.connect("response", on_response)
        dialog.present()

    def _refresh_occasions(self) -> None:
        rows = getattr(self, "_occasion_rows", [])
        for row in rows:
            try:
                self.occasions_group.remove(row)
            except Exception:
                pass
        self._occasion_rows = []
        add_button = make_button("مناسبة مخصصة", "list-add-symbolic", "flat")
        add_button.connect("clicked", self._on_add_occasion)
        self.occasions_group.set_header_suffix(add_button)
        for item in self.config.occasions + self.config.custom_occasions:
            kind = "هجري" if item.get("kind") == "hijri" else "ميلادي"
            subtitle = (
                f"{kind}: {item.get('month', 1)}/{item.get('day', 1)} · "
                f"{item.get('days', 1)} يوم"
            )
            row = Adw.SwitchRow()
            row.set_title(str(item.get("name", "مناسبة")))
            row.set_subtitle(subtitle)
            row.set_active(bool(item.get("enabled", True)))
            row.connect(
                "notify::active",
                lambda switch, _pspec, occasion=item: self._toggle_occasion(
                    occasion, switch.get_active()
                ),
            )
            self.occasions_group.add(row)
            self._occasion_rows.append(row)

    def _toggle_occasion(self, occasion: dict, active: bool) -> None:
        occasion["enabled"] = bool(active)
        self._save_config()

    def _on_add_occasion(self, _button: Gtk.Button) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text("مثل: عيد ميلادي")
        box.append(make_label("الاسم", "dim-label"))
        box.append(name_entry)

        kind_dropdown = Gtk.DropDown.new_from_strings(["ميلادي", "هجري"])
        box.append(make_label("التقويم", "dim-label"))
        box.append(kind_dropdown)

        date_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        month_spin = Gtk.SpinButton.new_with_range(1, 12, 1)
        day_spin = Gtk.SpinButton.new_with_range(1, 31, 1)
        days_spin = Gtk.SpinButton.new_with_range(1, 60, 1)
        days_spin.set_value(1)
        date_row.append(make_label("شهر", "dim-label"))
        date_row.append(month_spin)
        date_row.append(make_label("يوم", "dim-label"))
        date_row.append(day_spin)
        date_row.append(make_label("لمدة", "dim-label"))
        date_row.append(days_spin)
        box.append(date_row)

        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_top_margin(6)
        text_view.set_bottom_margin(6)
        default_text = "كل عام وأنت بخير يا {name}! أتمنى لك يوماً سعيداً."
        text_view.get_buffer().set_text(default_text)
        text_scroll = Gtk.ScrolledWindow()
        text_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        text_scroll.set_min_content_height(90)
        text_scroll.set_child(text_view)
        text_scroll.add_css_class("text-scroll")
        box.append(make_label("نص التحية", "dim-label"))
        box.append(text_scroll)
        box.append(make_label("استخدم {name} لاسمك.", "dim-label caption"))

        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("مناسبة مخصصة")
        dialog.set_body("ستُضاف إلى المناسبات، ويمكن توليد صوتها من قائمة التحيات.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("save", "إضافة")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "save":
                return
            name = name_entry.get_text().strip()
            if not name:
                self._toast("اكتب اسم المناسبة.")
                return
            buffer = text_view.get_buffer()
            greeting = buffer.get_text(
                buffer.get_start_iter(), buffer.get_end_iter(), False
            ).strip()
            occasion_id = f"custom-{int(time.time() * 1000)}"
            variant_key = f"custom_{occasion_id}"
            item = {
                "id": occasion_id,
                "name": name,
                "kind": "hijri" if kind_dropdown.get_selected() == 1 else "gregorian",
                "month": int(month_spin.get_value()),
                "day": int(day_spin.get_value()),
                "days": int(days_spin.get_value()),
                "variant": variant_key,
                "enabled": True,
                "custom": True,
            }
            self.config.custom_occasions.append(item)
            self.config.variants[variant_key] = greeting
            self._save_config()
            self._refresh_occasions()
            self._refresh_variants()
            self._toast("أُضيفت المناسبة. ولّد صوتها من قائمة التحيات.")

        dialog.connect("response", on_response)
        dialog.present()

    def _refresh_pronunciation(self) -> None:
        rows = getattr(self, "_pronunciation_rows", [])
        for row in rows:
            try:
                self.pronunciation_group.remove(row)
            except Exception:
                pass
        self._pronunciation_rows = []
        if not self.config.pronunciation:
            row = Adw.ActionRow(title="لا توجد كلمات مخصصة")
            row.set_subtitle("أضف كلمة أو اختصاراً وكيفية نطقه.")
            self.pronunciation_group.add(row)
            self._pronunciation_rows.append(row)
            return
        for entry in self.config.pronunciation:
            row = Adw.ActionRow(title=str(entry.get("from", "")))
            row.set_subtitle(f"تُنطق: {entry.get('to', '')}")
            delete = Gtk.Button.new_from_icon_name("user-trash-symbolic")
            delete.set_valign(Gtk.Align.CENTER)
            delete.add_css_class("flat")
            delete.connect(
                "clicked",
                lambda _button, item=entry: self._delete_pronunciation(item),
            )
            row.add_suffix(delete)
            self.pronunciation_group.add(row)
            self._pronunciation_rows.append(row)

    def _on_add_pronunciation(self, _button: Gtk.Button) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        source = Gtk.Entry()
        source.set_placeholder_text("الكلمة أو الاختصار")
        target = Gtk.Entry()
        target.set_placeholder_text("كيفية النطق")
        box.append(source)
        box.append(target)
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("إضافة نطق مخصص")
        dialog.set_body("تُطبَّق القاعدة قبل إرسال النص إلى المحرك.")
        dialog.set_extra_child(box)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("save", "إضافة")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "save":
                return
            word = source.get_text().strip()
            pronunciation = target.get_text().strip()
            if not word or not pronunciation:
                self._toast("املأ الحقلين.")
                return
            self.config.pronunciation.append({"from": word[:80], "to": pronunciation[:120]})
            self._save_config()
            self._refresh_pronunciation()
            self._toast("أُضيفت قاعدة النطق.")

        dialog.connect("response", on_response)
        dialog.present()

    def _delete_pronunciation(self, entry: dict) -> None:
        self.config.pronunciation = [
            item for item in self.config.pronunciation if item is not entry
        ]
        self._save_config()
        self._refresh_pronunciation()

    # ==================================================================
    # المساعد الصوتي والأوامر
    # ==================================================================
    def _on_assistant_text_changed(self, _buffer: Gtk.TextBuffer) -> None:
        count = self.assistant_buffer.get_char_count()
        if count > 8000:
            start = self.assistant_buffer.get_iter_at_offset(8000)
            end = self.assistant_buffer.get_end_iter()
            self.assistant_buffer.delete(start, end)
            count = 8000
            self._toast("الحد الأقصى ٨٠٠٠ حرف.")
        self.assistant_counter.set_text(f"\u2066{count} / 8000\u2069")

    def _assistant_text(self) -> str:
        buffer = self.assistant_buffer
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()

    def _set_assistant_busy(self, busy: bool, status: str = "") -> None:
        self._assistant_busy = busy
        self.assistant_speak_button.set_sensitive(not busy)
        self.assistant_spinner.set_visible(busy)
        if busy:
            self.assistant_spinner.start()
        else:
            self.assistant_spinner.stop()
        if status:
            self.assistant_status.set_title("جارٍ العمل..." if busy else "جاهز")
            self.assistant_status.set_subtitle(status)

    def _assistant_speak(self, summarize: bool = False) -> None:
        text = self._assistant_text()
        if not text:
            self._toast("اكتب نصاً أو اختر مصدراً أولاً.")
            return
        self._speak_text(text, summarize=summarize)

    def _speak_text(self, text: str, *, summarize: bool = False) -> None:
        if self._assistant_busy:
            return
        if not self.config.has_voice():
            self._toast("سجّل صوتك أولاً.")
            return
        if not paths.engine_ready():
            self._toast("ثبّت محرك الصوت أولاً.")
            return
        paths.ensure_dirs()
        out_path = paths.TMP_DIR / f"assistant-{int(time.time() * 1000)}.wav"
        self._set_assistant_busy(True, "جارٍ توليد الكلام بصوتك...")
        config = Config.load()

        def on_stage(stage: str, _payload: dict) -> None:
            messages = {
                "loading": "جارٍ تحميل نموذج الصوت...",
                "synthesizing": "جارٍ تحويل النص إلى صوتك...",
            }
            if stage in messages:
                GLib.idle_add(self.assistant_status.set_subtitle, messages[stage])

        def work() -> None:
            ok, message, duration = assistant.synthesize(
                text, config, out_path, summarize=summarize, on_stage=on_stage
            )
            GLib.idle_add(self._on_speech_ready, ok, message, duration, out_path, text)

        threading.Thread(target=work, daemon=True).start()

    def _on_speech_ready(
        self,
        ok: bool,
        message: str,
        duration: float,
        out_path: Path,
        text: str,
    ) -> bool:
        self._set_assistant_busy(False)
        if not ok:
            self._safe_unlink(out_path)
            self.assistant_status.set_title("تعذّر التوليد")
            self.assistant_status.set_subtitle(message or "خطأ غير متوقع.")
            self._toast(message or "تعذّر التوليد.")
            return False
        image_path = out_path
        if self.config.encrypt_data:
            image_path = security.ensure_plain(out_path) or out_path
        audio.stop_process(self._assistant_proc)
        try:
            self._assistant_proc = audio.play_file(
                out_path, self.config.effective_volume()
            )
        except audio.AudioError as exc:
            self._toast(str(exc))
            self._safe_unlink(out_path)
            return False
        self.assistant_status.set_title("يتحدث الآن")
        self.assistant_status.set_subtitle(f"المدة {audio.format_seconds(duration)}")
        self.assistant_stop_button.set_sensitive(True)
        GLib.timeout_add_seconds(
            max(5, int(duration) + 4), self._cleanup_assistant_audio, out_path
        )
        return False

    def _cleanup_assistant_audio(self, out_path: Path) -> bool:
        if self._assistant_proc is not None and self._assistant_proc.poll() is None:
            return True
        self._safe_unlink(out_path)
        self.assistant_stop_button.set_sensitive(False)
        self.assistant_status.set_title("جاهز")
        self.assistant_status.set_subtitle("يمكنك قراءة نص جديد.")
        return False

    def _on_assistant_save(self, _button: Gtk.Button) -> None:
        text = self._assistant_text()
        if not text:
            self._toast("اكتب نصاً أولاً.")
            return
        default_name = f"kai-{datetime.now().strftime('%Y%m%d-%H%M')}.wav"
        self._choose_file(
            "حفظ الصوت",
            lambda path: self._save_assistant_audio(text, path),
            save=True,
            initial_name=default_name,
        )

    def _save_assistant_audio(self, text: str, path: Path) -> None:
        self._queue_synth(
            path,
            text,
            "ملف الصوت",
            summarize=False,
            encrypt=False,
            on_done=lambda: self._toast(f"تم حفظ الملف: {path.name}"),
        )

    def _on_assistant_clipboard(self, _button: Gtk.Button) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("الحافظة غير متاحة.")
            return
        clipboard = display.get_clipboard()
        clipboard.read_text_async(None, self._on_clipboard_ready)

    def _on_clipboard_ready(self, clipboard, result) -> None:
        try:
            text = clipboard.read_text_finish(result) or ""
        except GLib.Error:
            text = ""
        if not text.strip():
            # محاولة احتياطية عبر xclip (X11)
            try:
                text = subprocess.run(
                    ["xclip", "-selection", "clipboard", "-o"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                ).stdout
            except (OSError, subprocess.SubprocessError):
                text = ""
        if not text.strip():
            self._toast("الحافظة فارغة أو غير متاحة.")
            return
        self.assistant_buffer.set_text(text[:8000])
        self._toast("قُرئت الحافظة. جارٍ التوليد...")
        self._speak_text(text[:8000], summarize=len(text) > 900)

    def _on_assistant_file(self, _button: Gtk.Button) -> None:
        self._choose_file(
            "اختر ملفاً نصياً",
            self._start_assistant_file,
            patterns=("*.txt", "*.md", "*.text", "*.csv", "*.json", "*.html"),
        )

    def _start_assistant_file(self, path: Path) -> None:
        def work() -> None:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                GLib.idle_add(self._toast, f"تعذّر قراءة الملف: {exc}")
                return
            if not text.strip():
                GLib.idle_add(self._toast, "الملف فارغ.")
                return
            text = text[:12000]
            GLib.idle_add(self._assistant_file_ready, text)

        threading.Thread(target=work, daemon=True).start()
        self._toast("جارٍ قراءة الملف...")

    def _assistant_file_ready(self, text: str) -> bool:
        self.assistant_buffer.set_text(text)
        self._speak_text(text, summarize=len(text) > 900)
        return False

    # ==================================================================
    # الذكاء المحلي (LM Studio)
    # ==================================================================
    def _ai_set_status(self, state: str, title: str, subtitle: str) -> None:
        icons = {
            "ok": "emblem-ok-symbolic",
            "error": "dialog-error-symbolic",
            "busy": "content-loading-symbolic",
            "idle": "network-offline-symbolic",
        }
        self.ai_status_icon.set_from_icon_name(icons.get(state, "network-offline-symbolic"))
        self.ai_status_row.set_title(title)
        self.ai_status_row.set_subtitle(subtitle)

    def _ai_end_loading(self) -> None:
        self.ai_spinner.stop()
        self.ai_spinner.set_visible(False)
        self.ai_connect_button.set_sensitive(True)
        self.ai_refresh_button.set_sensitive(True)

    def _on_ai_confirm_changed(self, row: Adw.SwitchRow, _pspec) -> None:
        self._set_config_value("llm_confirm", bool(row.get_active()))

    def _on_ai_speak_changed(self, row: Adw.SwitchRow, _pspec) -> None:
        self._set_config_value("llm_speak", bool(row.get_active()))

    def _on_ai_voice_changed(self, row: Adw.SwitchRow, _pspec) -> None:
        self._set_config_value("llm_voice", bool(row.get_active()))

    def _apply_ai_provider_ui(self) -> None:
        provider = self.config.llm_provider if self.config.llm_provider in ("lmstudio", "hermes") else "lmstudio"
        try:
            self.ai_provider_dropdown.set_selected(0 if provider == "lmstudio" else 1)
        except Exception:  # noqa: BLE001
            pass
        if hasattr(self, "ai_hermes_button"):
            self.ai_hermes_button.set_sensitive(bool(self.config.hermes_enabled))
        if hasattr(self, "ai_provider_note"):
            if provider == "hermes":
                self.ai_provider_note.set_text(
                    "Hermes Proxy يرسل النصوص إلى Nous Portal (سحابي). "
                    "لا تستخدمه للنصوص الحساسة؛ LM Studio يبقى محلياً بالكامل."
                )
            else:
                self.ai_provider_note.set_text(
                    "LM Studio لا يرسل النصوص خارج جهازك. "
                    "Hermes Proxy خيار اختياري يمرّ عبر حساب Nous Portal."
                )

    def _on_ai_provider_changed(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._loading_ui:
            return
        provider = "hermes" if dropdown.get_selected() == 1 else "lmstudio"
        if provider == self.config.llm_provider:
            self._apply_ai_provider_ui()
            return
        self.config.llm_provider = provider
        if provider == "hermes":
            self.config.llm_base_url = (
                f"http://127.0.0.1:{int(self.config.hermes_proxy_port)}/v1"
            )
            self.ai_url_entry.set_text(self.config.llm_base_url)
            self._schedule_config_save()
            self._apply_ai_provider_ui()
            self._on_hub_start_hermes()
        else:
            self.config.llm_base_url = "http://127.0.0.1:1234/v1"
            self.config.llm_model = ""
            self.ai_url_entry.set_text(self.config.llm_base_url)
            self._schedule_config_save()
            self._apply_ai_provider_ui()

    def _on_ai_model_selected(self, dropdown: Gtk.DropDown, _pspec) -> None:
        if self._ai_loading_models:
            return
        index = dropdown.get_selected()
        if not 0 <= index < len(self._ai_models):
            return
        model = self._ai_models[index]
        if model == self.config.llm_model:
            return
        self.config.llm_model = model
        self._schedule_config_save()
        self._ai_set_status(
            "ok", f"متصل — {model}", f"{len(self._ai_models)} نموذج متاح على {self.config.llm_base_url}"
        )

    # ------------------------------------------------------------------
    def _on_ai_refresh_models(self, _button=None) -> None:
        url = llm.normalize_base_url(self.ai_url_entry.get_text())
        self.ai_url_entry.set_text(url)
        self.config.llm_base_url = url
        self._schedule_config_save()

        self._ai_status_token += 1
        token = self._ai_status_token
        self._ai_set_status("busy", "جارٍ الاتصال…", url)
        self.ai_spinner.set_visible(True)
        self.ai_spinner.start()
        self.ai_connect_button.set_sensitive(False)
        self.ai_refresh_button.set_sensitive(False)
        self.ai_model_dropdown.set_sensitive(False)

        def work() -> None:
            client = llm.LLMClient(url, "", timeout=15)
            try:
                models = client.list_models()
            except llm.LLMError as exc:
                GLib.idle_add(self._on_ai_models_failed, token, str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._on_ai_models_failed, token, f"خطأ غير متوقع: {exc}")
                return
            GLib.idle_add(self._on_ai_models_loaded, token, models)

        threading.Thread(target=work, daemon=True).start()

    def _on_ai_models_loaded(self, token: int, models: list) -> bool:
        if token != self._ai_status_token:
            return False
        self._ai_end_loading()
        if not models:
            self._ai_models = []
            self.ai_model_dropdown.set_model(Gtk.StringList.new(["لا يوجد نموذج محمّل"]))
            self.ai_model_dropdown.set_sensitive(False)
            self._ai_set_status(
                "error",
                "الخادم يعمل بلا نموذج",
                "حمّل نموذجاً من LM Studio (Local Models) ثم أعد المحاولة.",
            )
            return False
        self._ai_models = [str(model) for model in models]
        wanted = self.config.llm_model if self.config.llm_model in self._ai_models else self._ai_models[0]
        self._ai_loading_models = True
        self.ai_model_dropdown.set_model(Gtk.StringList.new(self._ai_models))
        self.ai_model_dropdown.set_selected(self._ai_models.index(wanted))
        self._ai_loading_models = False
        self.ai_model_dropdown.set_sensitive(True)
        if wanted != self.config.llm_model:
            self.config.llm_model = wanted
            self._schedule_config_save()
        self._ai_set_status(
            "ok",
            f"متصل — {wanted}",
            f"{len(self._ai_models)} نموذج متاح على {self.config.llm_base_url}",
        )
        return False

    def _on_ai_models_failed(self, token: int, message: str) -> bool:
        if token != self._ai_status_token:
            return False
        self._ai_end_loading()
        self.ai_model_dropdown.set_sensitive(bool(self._ai_models))
        self._ai_set_status("error", "تعذّر الاتصال", message)
        return False

    # ------------------------------------------------------------------
    def _ai_append(self, text: str, tag: str = "assistant") -> None:
        buffer = self.ai_buffer
        if buffer.get_char_count():
            buffer.insert(buffer.get_end_iter(), "\n")
        buffer.insert_with_tags_by_name(buffer.get_end_iter(), text + "\n", tag)
        self.ai_view.scroll_to_iter(buffer.get_end_iter(), 0.0, False, 0, 0)

    def _on_ai_clear(self, _button=None) -> None:
        if self._ai_agent is not None:
            self._ai_agent.reset()
        self.ai_buffer.set_text("")
        self._ai_append("بدأت محادثة جديدة. اطلب مني ما تريد.", "tool")

    def _ai_set_busy(self, busy: bool) -> None:
        self._ai_busy = busy
        self.ai_send_button.set_sensitive(not busy)
        if busy:
            self.ai_chat_spinner.set_visible(True)
            self.ai_chat_spinner.start()
        else:
            self.ai_chat_spinner.stop()
            self.ai_chat_spinner.set_visible(False)

    def _ai_event(self, kind: str, payload: dict) -> None:
        GLib.idle_add(self._ai_handle_event, kind, payload)

    def _ai_handle_event(self, kind: str, payload: dict) -> bool:
        if kind == "thinking":
            self._ai_set_status("busy", "يفكّر…", "النموذج يحلّل الطلب ويختار الأداة.")
        elif kind == "tool_start":
            summary = str(payload.get("summary", ""))
            self._ai_append("⚙ " + summary, "tool")
            self._ai_set_status("busy", "ينفّذ أداة…", summary)
        elif kind == "tool_result":
            ok = bool(payload.get("ok"))
            message = str(payload.get("message", ""))
            self._ai_append(("✓ " if ok else "✗ ") + message, "tool" if ok else "error")
        elif kind == "assistant_note":
            text = str(payload.get("text", "")).strip()
            if text:
                self._ai_append("أنت: " + text, "assistant")
        return False

    def _ai_confirm_tool(self, name: str, arguments: dict, summary: str) -> bool:
        if not self.config.llm_confirm or not aitools.is_sensitive(name, arguments):
            return True
        event = threading.Event()
        answer = {"ok": False}

        def present() -> bool:
            dialog = Adw.MessageDialog.new(self)
            dialog.set_heading("تأكيد تنفيذ الأمر")
            dialog.set_body(summary)
            dialog.add_response("cancel", "إلغاء")
            dialog.add_response("run", "تنفيذ")
            dialog.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("run")
            dialog.set_close_response("cancel")

            def on_response(_dialog, response: str) -> None:
                answer["ok"] = response == "run"
                event.set()

            dialog.connect("response", on_response)
            dialog.present()
            return False

        GLib.idle_add(present)
        if not event.wait(timeout=120):
            return False
        return bool(answer["ok"])

    def _ai_open_page(self, page_id: str) -> None:
        GLib.idle_add(self.stack.set_visible_child_name, page_id)

    def _ai_apply_config(self) -> None:
        GLib.idle_add(self._ai_refresh_ui)

    def _ai_refresh_ui(self) -> bool:
        self._apply_config_to_ui()
        self._refresh_all()
        self._ai_set_status("ok", "حُدّثت الإعدادات", "طُبّقت تغييرات المساعد على التطبيق.")
        return False

    def _ai_reminder_audio(self, reminder: dict) -> None:
        if not paths.engine_ready() or not self.config.has_voice():
            return
        reminder_id = str(reminder.get("id", ""))
        text = str(reminder.get("text", ""))
        if not reminder_id or not text:
            return

        def queue() -> bool:
            self._queue_synth(
                rules.reminder_wav(reminder_id),
                text,
                "تذكير",
                on_done=self._refresh_reminders,
            )
            return False

        GLib.idle_add(queue)

    def _ai_executor(self) -> aitools.Executor:
        if self._ai_tool_executor is None:
            self._ai_tool_executor = aitools.Executor(
                self.config,
                speak=lambda text: GLib.idle_add(self._speak_text, text),
                open_page=self._ai_open_page,
                refresh=self._ai_apply_config,
                play_greeting=lambda: GLib.idle_add(self._play_greeting),
                stop_audio=lambda: GLib.idle_add(self._on_stop_audio),
                generate_greeting=lambda: GLib.idle_add(self._on_generate_clicked, None),
                add_reminder_audio=self._ai_reminder_audio,
                volume=self.config.volume,
            )
        else:
            self._ai_tool_executor.set_config(self.config)
        return self._ai_tool_executor

    def _ai_agent_for_chat(self) -> aiagent.Agent:
        client = llm.LLMClient(self.config.llm_base_url, self.config.llm_model)
        executor = self._ai_executor()
        if self._ai_agent is None:
            self._ai_agent = aiagent.Agent(
                client,
                executor,
                confirm=self._ai_confirm_tool,
                on_event=self._ai_event,
            )
        else:
            self._ai_agent.client = client
            self._ai_agent.executor = executor
            self._ai_agent.confirm = self._ai_confirm_tool
            self._ai_agent.on_event = self._ai_event
        return self._ai_agent

    # ------------------------------------------------------------------
    def _on_ai_send(self, _widget=None) -> None:
        self._ai_submit(self.ai_entry.get_text())

    def _ai_submit(self, text: str, *, source: str = "text", speak_reply: bool = False) -> None:
        if self._ai_busy:
            self._toast("المساعد مشغول بطلب آخر.")
            return
        text = str(text or "").strip()
        if not text:
            return
        if not self.ai_url_entry.get_text().strip():
            self._toast("أدخل عنوان خادم LM Studio أولاً.")
            return
        if source == "text":
            self.ai_entry.set_text("")
        prefix = "🎤 " if source == "voice" else ""
        self._ai_append(prefix + "أنت: " + text, "user")
        self._ai_set_busy(True)
        self._ai_set_status("busy", "يفكّر…", "جارٍ إرسال الطلب إلى النموذج المحلي.")
        agent = self._ai_agent_for_chat()

        def work() -> None:
            try:
                answer = agent.ask(text)
            except llm.LLMError as exc:
                GLib.idle_add(self._on_ai_failed, str(exc))
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                GLib.idle_add(self._on_ai_failed, f"خطأ غير متوقع: {exc}")
            else:
                GLib.idle_add(self._on_ai_done, answer, speak_reply)

        threading.Thread(target=work, daemon=True).start()

    def _on_ai_done(self, answer: str, speak_reply: bool = False) -> bool:
        self._ai_set_busy(False)
        self._ai_append("أنت: " + answer, "assistant")
        self._ai_set_status("ok", "جاهز", "يمكنك طلب شيء آخر.")
        if (speak_reply or self.config.llm_speak) and answer:
            self._speak_text(answer[:4000])
        return False

    def _on_ai_failed(self, message: str) -> bool:
        self._ai_set_busy(False)
        self._ai_append("تعذّر: " + message, "error")
        self._ai_set_status("error", "تعذّر تنفيذ الطلب", message)
        self._toast(message[:180])
        return False

    def _refresh_summary(self, force: bool = False) -> None:
        self.summary_label.set_text("جارٍ إنشاء ملخص اليوم...")
        config = Config.load()

        def work() -> None:
            try:
                text = rules.daily_summary(config)
            except Exception as exc:
                text = f"تعذّر إنشاء الملخص: {exc}"
            GLib.idle_add(self.summary_label.set_text, text)

        threading.Thread(target=work, daemon=True).start()

    def _on_speak_summary(self, _button: Gtk.Button) -> None:
        text = self.summary_label.get_text()
        if not text or text.startswith("جارٍ") or text.startswith("اضغط"):
            self._refresh_summary(force=True)
            self._toast("جارٍ إنشاء الملخص...")
            return
        self._speak_text(text)

    # ------------------------------------------------------------------
    # الأوامر الصوتية
    # ------------------------------------------------------------------
    def _refresh_voice_command_ui(self) -> None:
        if self._vocab_busy or getattr(self, "_voicecmd_checking", False):
            return
        self._voicecmd_checking = True
        if hasattr(self, "voicecmd_status"):
            self.voicecmd_status.set_subtitle("جارٍ فحص محرّك التعرّف على الكلام…")

        def work() -> None:
            try:
                ready = voicecmd.ready()
            except Exception:  # noqa: BLE001
                ready = False
            GLib.idle_add(self._apply_voice_command_state, ready)

        threading.Thread(target=work, daemon=True).start()

    def _apply_voice_command_state(self, ready: bool) -> bool:
        self._voicecmd_checking = False
        if ready:
            title = "التعرّف على الكلام جاهز"
            subtitle = "نموذج Vosk العربي المحلي جاهز — لا يُرسل الصوت خارج جهازك."
            button = "إعادة التثبيت"
            can_listen = True
        else:
            title = "التعرّف على الكلام غير مثبّت"
            subtitle = "يتطلب تنزيل نموذج Vosk العربي (نحو 290 ميغابايت) لمرة واحدة. هذا مطلوب لكلمة التنبيه."
            button = "تثبيت النموذج"
            can_listen = False
        if hasattr(self, "voicecmd_status"):
            self.voicecmd_status.set_title(title)
            self.voicecmd_status.set_subtitle(subtitle)
            self.voicecmd_install_button.set_label(button)
            self.voicecmd_listen_button.set_sensitive(can_listen)
        if hasattr(self, "agent_vosk_row"):
            self.agent_vosk_row.set_title("محرك التعرّف على الكلام (Vosk)")
            self.agent_vosk_row.set_subtitle(subtitle)
            self.agent_vosk_button.set_label(button)
        return False

    def _on_install_voicecmd(self, _button: Gtk.Button) -> None:
        if self._vocab_busy:
            return
        self._vocab_busy = True
        for btn in (getattr(self, "voicecmd_install_button", None), getattr(self, "agent_vosk_button", None)):
            if btn is not None:
                btn.set_sensitive(False)
        if hasattr(self, "voicecmd_status"):
            self.voicecmd_status.set_title("جارٍ تجهيز التعرّف على الكلام...")
            self.voicecmd_status.set_subtitle("قد يستغرق التنزيل عدة دقائق حسب الإنترنت.")
        if hasattr(self, "agent_vosk_row"):
            self.agent_vosk_row.set_subtitle("جارٍ تنزيل نموذج Vosk العربي… قد يستغرق بضع دقائق.")

        def progress(message: str) -> None:
            def apply() -> bool:
                if hasattr(self, "voicecmd_status"):
                    self.voicecmd_status.set_subtitle(message)
                if hasattr(self, "agent_vosk_row"):
                    self.agent_vosk_row.set_subtitle(message)
                return False
            GLib.idle_add(apply)

        def work() -> None:
            ok, message = voicecmd.install_dependencies(progress)
            if ok:
                ok, message = voicecmd.download_model(progress)
            GLib.idle_add(self._voicecmd_install_done, ok, message)

        threading.Thread(target=work, daemon=True).start()

    def _voicecmd_install_done(self, ok: bool, message: str) -> bool:
        self._vocab_busy = False
        for btn in (getattr(self, "voicecmd_install_button", None), getattr(self, "agent_vosk_button", None)):
            if btn is not None:
                btn.set_sensitive(True)
        self._refresh_voice_command_ui()
        if ok:
            self._toast("أصبح التعرّف على الكلام جاهزاً. يمكنك تشغيل الوكيل الآن.")
        else:
            self._toast(f"تعذّر تثبيت التعرّف: {message}")
        return False

    def _on_listen_command(self, _button: Gtk.Button) -> None:
        if self._command_recorder is not None:
            self._finish_command_recording()
            return
        if not voicecmd.ready():
            self._toast("ثبّت التعرّف على الكلام أولاً.")
            return
        try:
            self._command_recorder = audio.Recorder(paths.TMP_DIR)
            self._command_recorder.start()
        except audio.AudioError as exc:
            self._command_recorder = None
            self._toast(str(exc))
            return
        self.voicecmd_status.set_title("أستمع... تحدث الآن")
        self.voicecmd_status.set_subtitle("سيتوقف التسجيل تلقائياً بعد أربع ثوانٍ.")
        self.voicecmd_listen_button.set_label("إيقاف الاستماع")
        self._command_timer_id = GLib.timeout_add(4000, self._finish_command_recording)

    def _finish_command_recording(self) -> bool:
        self._command_timer_id = 0
        recorder = self._command_recorder
        self._command_recorder = None
        self.voicecmd_listen_button.set_label("استمع لأمر (٤ ثوانٍ)")
        if recorder is None:
            return False
        try:
            recording = recorder.stop()
        except audio.AudioError as exc:
            self.voicecmd_status.set_title("تعذّر التسجيل")
            self.voicecmd_status.set_subtitle(str(exc))
            return False
        if recording.duration < 0.8:
            self._safe_unlink(recording.path)
            self._toast("التسجيل قصير جداً.")
            return False
        self.voicecmd_status.set_title("جارٍ التعرّف...")
        self.voicecmd_status.set_subtitle("تحليل محلي للكلام")

        def work() -> None:
            ok, text = voicecmd.recognize(recording.path)
            self._safe_unlink(recording.path)
            GLib.idle_add(self._on_command_recognized, ok, text)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _on_command_recognized(self, ok: bool, text: str) -> bool:
        if not ok:
            self.voicecmd_status.set_title("تعذّر التعرّف")
            self.voicecmd_status.set_subtitle(text or "خطأ غير معروف")
            return False
        action = voicecmd.match_command(text)
        self.voicecmd_status.set_title("تم التعرّف")
        self.voicecmd_status.set_subtitle(f"سمعت: {text[:160]}")
        self._handle_voice_action(action, text)
        return False

    def _handle_voice_action(self, action: str, text: str) -> None:
        if not action:
            if self.config.llm_voice:
                self.stack.set_visible_child_name("ai")
                self._ai_submit(text, source="voice", speak_reply=True)
            else:
                self._toast(f"لم أطابق الأمر: {text[:80]}")
            return
        if action == "stop":
            self._on_stop_audio(None)
        elif action == "time":
            message = f"الساعة الآن {datetime.now().strftime('%H:%M')}."
            voicecmd.speak_feedback(message)
            self._toast(message)
        elif action == "date":
            message = textproc.arabic_date()
            voicecmd.speak_feedback(message)
            self._toast(message)
        elif action == "read_clipboard":
            self.stack.set_visible_child_name("assistant")
            self._on_assistant_clipboard(None)
        elif action == "summary":
            self.stack.set_visible_child_name("assistant")
            self._on_speak_summary(None)
        elif action == "play":
            self._play_greeting()
        elif action == "reminders":
            self.stack.set_visible_child_name("reminders")
        elif action == "voices":
            self.stack.set_visible_child_name("voice")
        elif action == "settings":
            self.stack.set_visible_child_name("settings")
        elif action == "assistant":
            self.stack.set_visible_child_name("assistant")
        elif action == "greeting":
            self.stack.set_visible_child_name("greeting")
        else:
            self._toast(f"تم التعرّف على: {text[:80]}")

    # ==================================================================
    # الأمان والنسخ الاحتياطي والسلامة
    # ==================================================================
    def _on_encryption_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        if self._loading_ui:
            return
        desired = row.get_active()
        if desired == self.config.encrypt_data:
            return
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("تفعيل التشفير؟" if desired else "إيقاف التشفير؟")
        if desired:
            body = (
                "ستُشفَّر التسجيلات والتحيات والتذكيرات بمفتاح محلي. يبقى المفتاح في "
                "مجلد الإعدادات بصلاحيات 0600. التشفير يحمي الملفات إن نُسخت، لكنه "
                "لا يحمي الجهاز إن كان مفتوحاً أو مسروقاً بالكامل."
            )
        else:
            body = "ستُفكّ ملفاتك وتُحفظ غير مشفّرة. يمكنك إعادة التفعيل لاحقاً."
        dialog.set_body(body)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("go", "متابعة")
        dialog.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def reset_row() -> None:
            self._loading_ui = True
            row.set_active(self.config.encrypt_data)
            self._loading_ui = False

        def on_response(_dialog, response: str) -> None:
            if response != "go":
                reset_row()
                return
            row.set_sensitive(False)

            def work() -> None:
                try:
                    changed = security.migrate_encryption(desired)
                    GLib.idle_add(self._encryption_done, desired, changed)
                except Exception as exc:
                    GLib.idle_add(self._encryption_failed, str(exc))

            threading.Thread(target=work, daemon=True).start()

        dialog.connect("response", on_response)
        dialog.present()

    def _encryption_done(self, enabled: bool, changed: int) -> bool:
        self.config.encrypt_data = enabled
        self._save_config()
        self.encrypt_row.set_sensitive(True)
        self._loading_ui = True
        self.encrypt_row.set_active(enabled)
        self._loading_ui = False
        self._refresh_status()
        self._refresh_voice_ui()
        self._refresh_profiles()
        self._refresh_reminders()
        self._refresh_variants()
        self._toast(
            ("تم تفعيل التشفير" if enabled else "تم إيقاف التشفير")
            + f" ({changed} ملفاً)."
        )
        return False

    def _encryption_failed(self, message: str) -> bool:
        self.encrypt_row.set_sensitive(True)
        self._toast(f"تعذّر تغيير التشفير: {message}")
        return False

    def _on_privacy_report(self, _button: Gtk.Button) -> None:
        lines = [f"{name}: {value}" for name, value in security.privacy_report()]
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("تقرير الخصوصية")
        dialog.set_body("\n".join(lines)[:1200])
        dialog.add_response("close", "إغلاق")
        dialog.set_close_response("close")
        dialog.present()

    def _on_update_manifest(self, _button: Gtk.Button) -> None:
        def work() -> None:
            try:
                payload = security.update_manifest()
                count = len(payload.get("files", {}))
                GLib.idle_add(self._toast, f"حُدِّثت بصمة السلامة ({count} ملفاً).")
            except Exception as exc:
                GLib.idle_add(self._toast, f"تعذّر تحديث البصمة: {exc}")

        threading.Thread(target=work, daemon=True).start()
        self._toast("جارٍ حساب البصمة...")

    def _on_verify_manifest(self, _button: Gtk.Button) -> None:
        def work() -> None:
            ok, issues = security.verify_manifest()
            GLib.idle_add(self._show_integrity_result, ok, issues)

        threading.Thread(target=work, daemon=True).start()

    def _show_integrity_result(self, ok: bool, issues: list[str]) -> bool:
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading("البيانات سليمة" if ok else "وُجدت مشكلات")
        dialog.set_body(
            "كل الملفات المسجّلة في البصمة موجودة ولم تتغيّر."
            if ok
            else "\n".join(issues[:12])
        )
        dialog.add_response("close", "إغلاق")
        dialog.set_close_response("close")
        dialog.present()
        return False

    def _on_backup(self, _button: Gtk.Button) -> None:
        default_name = f"kai-backup-{datetime.now().strftime('%Y%m%d')}.kai"
        self._prompt_password(
            "كلمة مرور النسخة الاحتياطية",
            "ستُشفَّر النسخة بـ AES-256. احتفظ بكلمة المرور؛ لا يمكن استعادتها بدونها.",
            lambda password: self._choose_backup_target(password, default_name),
        )

    def _choose_backup_target(self, password: str, default_name: str) -> None:
        self._choose_file(
            "حفظ النسخة الاحتياطية",
            lambda path: self._backup_worker(password, path),
            save=True,
            initial_name=default_name,
        )

    def _backup_worker(self, password: str, destination: Path) -> None:
        self._toast("جارٍ إنشاء النسخة الاحتياطية...")

        def work() -> None:
            try:
                path = security.create_backup(destination, password)
                GLib.idle_add(self._toast, f"حُفظت النسخة: {path.name}")
            except Exception as exc:
                GLib.idle_add(self._toast, f"تعذّر النسخ الاحتياطي: {exc}")

        threading.Thread(target=work, daemon=True).start()

    def _on_restore(self, _button: Gtk.Button) -> None:
        self._choose_file(
            "اختر نسخة احتياطية",
            lambda path: self._prompt_password(
                "كلمة مرور الاستعادة",
                f"سيُستعاد المحتوى من «{path.name}» فوق البيانات الحالية.",
                lambda password: self._restore_worker(path, password),
            ),
            patterns=("*.kai", "*.sawti", "*.enc", "*.zip", "*"),
        )

    def _restore_worker(self, archive: Path, password: str) -> None:
        self._toast("جارٍ الاستعادة...")

        def work() -> None:
            try:
                count = security.restore_backup(archive, password)
            except Exception as exc:
                GLib.idle_add(self._toast, f"تعذّرت الاستعادة: {exc}")
                return
            GLib.idle_add(self._restore_done, count)

        threading.Thread(target=work, daemon=True).start()

    def _restore_done(self, count: int) -> bool:
        self.config = Config.load()
        self._loading_ui = True
        self._apply_config_to_ui()
        self._loading_ui = False
        self._refresh_all()
        self._toast(f"استُعيدت {count} ملفاً.")
        return False

    # ==================================================================
    # خدمة systemd
    # ==================================================================
    def _refresh_service_ui(self, force: bool = False) -> None:
        if getattr(self, "_service_checking", False):
            return
        self._service_checking = True

        def work() -> None:
            available = service.systemd_available()
            enabled = service.is_enabled() if available else False
            active = service.is_active() if available else False
            GLib.idle_add(self._apply_service_state, available, enabled, active)

        threading.Thread(target=work, daemon=True).start()

    def _apply_service_state(self, available: bool, enabled: bool, active: bool) -> bool:
        self._service_checking = False
        self._service_available = available
        self._service_updating = True
        try:
            self.service_row.set_sensitive(available)
            if not available:
                self.service_row.set_active(False)
                self.service_row.set_subtitle("systemd غير متاح في هذه الجلسة.")
                self.service_status_row.set_title("العامل الدائم غير متاح")
                self.service_status_row.set_subtitle(
                    "سيُستخدم التشغيل التلقائي العادي عبر XDG عند تسجيل الدخول."
                )
            else:
                self.service_row.set_active(enabled)
                if active:
                    self.service_status_row.set_title("العامل الدائم يعمل")
                    self.service_status_row.set_subtitle(
                        "يستمع لأحداث فتح الشاشة والسكون والتذكيرات."
                    )
                elif enabled:
                    self.service_status_row.set_title("العامل الدائم ممكّن لكنه متوقف")
                    self.service_status_row.set_subtitle("أعد التفعيل أو أعد تشغيل الخدمة.")
                else:
                    self.service_status_row.set_title("العامل الدائم غير مفعّل")
                    self.service_status_row.set_subtitle(
                        "فعّله لتبقى التذكيرات وفتح الشاشة تعمل دون فتح التطبيق."
                    )
        finally:
            self._service_updating = False
        return False

    def _on_service_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        if getattr(self, "_service_updating", False) or self._loading_ui:
            return
        enabled = row.get_active()
        row.set_sensitive(False)

        def work() -> None:
            try:
                if enabled:
                    ok = service.install(True)
                else:
                    service.uninstall()
                    ok = True
            except Exception:
                ok = False
            GLib.idle_add(self._service_toggled_done, enabled, ok)

        threading.Thread(target=work, daemon=True).start()

    def _service_toggled_done(self, enabled: bool, ok: bool) -> bool:
        self.service_row.set_sensitive(True)
        if not ok:
            self._toast("تعذّر تعديل خدمة systemd.")
        else:
            self._toast("فُعّل العامل الدائم." if enabled else "أُوقف العامل الدائم.")
        self._refresh_service_ui(force=True)
        return False

    # ==================================================================
    # أدوات الحوار والملفات
    # ==================================================================
    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            self._toast(f"تعذّر حفظ الإعدادات: {exc}")

    def _refresh_all(self) -> None:
        self._apply_theme()
        self._refresh_voice_ui()
        self._refresh_engine_ui()
        self._refresh_status()
        self._refresh_setup_card()
        self._refresh_profiles()
        self._refresh_reminders()
        self._refresh_rules()
        self._refresh_variants()
        self._refresh_occasions()
        self._refresh_pronunciation()
        self._refresh_summary()
        self._refresh_voice_command_ui()
        self._sync_autostart()
        self._apply_agent_config_to_ui()
        self._apply_hub_config_to_ui()
        if hasattr(self, "hub_inbox_group"):
            self._refresh_hub_inbox()

    def _prompt_entry(self, heading: str, body: str, initial: str, on_ok) -> None:
        entry = Gtk.Entry()
        entry.set_text(initial)
        entry.set_activates_default(True)
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading(heading)
        dialog.set_body(body)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("ok", "موافق")
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response == "ok":
                on_ok(entry.get_text().strip())

        dialog.connect("response", on_response)
        dialog.present()

    def _prompt_password(self, heading: str, body: str, on_ok) -> None:
        entry = Gtk.PasswordEntry()
        entry.set_show_peek_icon(True)
        entry.set_activates_default(True)
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading(heading)
        dialog.set_body(body)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "إلغاء")
        dialog.add_response("ok", "متابعة")
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")
        dialog.set_close_response("cancel")

        def on_response(_dialog, response: str) -> None:
            if response != "ok":
                return
            password = entry.get_text()
            if len(password) < 6:
                self._toast("كلمة المرور قصيرة جداً (٦ أحرف على الأقل).")
                return
            on_ok(password)

        dialog.connect("response", on_response)
        dialog.present()

    def _choose_file(
        self,
        title: str,
        callback,
        *,
        save: bool = False,
        initial_name: str = "",
        mime: str = "text",
        patterns: tuple[str, ...] = ("*.txt", "*.md"),
    ) -> None:
        if not hasattr(Gtk, "FileDialog"):
            self._toast("اختيار الملفات يتطلب GTK 4.10 أو أحدث.")
            return
        dialog = Gtk.FileDialog.new()
        dialog.set_title(title)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        file_filter = Gtk.FileFilter()
        file_filter.set_name("الملفات المدعومة")
        if mime == "audio":
            for mime_type in ("audio/x-wav", "audio/mpeg", "audio/ogg", "audio/flac", "audio/*"):
                file_filter.add_mime_type(mime_type)
        else:
            for mime_type in ("text/plain", "text/markdown", "application/json", "text/html"):
                file_filter.add_mime_type(mime_type)
        for pattern in patterns:
            file_filter.add_pattern(pattern)
        filters.append(file_filter)
        if mime != "audio":
            any_filter = Gtk.FileFilter()
            any_filter.set_name("كل الملفات")
            any_filter.add_pattern("*")
            filters.append(any_filter)
        try:
            dialog.set_filters(filters)
            dialog.set_default_filter(file_filter)
        except Exception:
            pass

        def on_done(dialog_ref, result) -> None:
            try:
                file = (
                    dialog_ref.save_finish(result)
                    if save
                    else dialog_ref.open_finish(result)
                )
            except GLib.Error:
                return
            path = file.get_path()
            if not path:
                self._toast("اختر ملفاً محلياً.")
                return
            callback(Path(path))

        if save:
            dialog.set_initial_name(initial_name)
            dialog.save(self, None, on_done)
        else:
            dialog.open(self, None, on_done)

    # ==================================================================
    # قائمة التوليد
    # ==================================================================
    def _queue_synth(
        self,
        out_path: Path,
        text: str,
        label: str,
        *,
        summarize: bool = False,
        encrypt: bool = True,
        on_done=None,
    ) -> None:
        if not self.config.has_voice() or not paths.engine_ready():
            self._toast("سجّل صوتك وثبّت المحرك أولاً.")
            return
        if self._busy:
            self._toast("انتظر انتهاء توليد التحية الحالي.")
            return
        task = {
            "out": Path(out_path),
            "text": text,
            "label": label,
            "summarize": summarize,
            "encrypt": encrypt,
            "on_done": on_done,
        }
        self._synth_queue.append(task)
        if not self._synth_busy and not self._busy:
            self._start_next_synth()

    def _start_next_synth(self) -> None:
        if self._synth_busy or not self._synth_queue:
            return
        task = self._synth_queue.pop(0)
        self._synth_busy = True
        self._toast(f"جارٍ توليد: {task['label']}")
        threading.Thread(target=self._synth_worker, args=(task,), daemon=True).start()

    def _synth_worker(self, task: dict) -> None:
        config = Config.load()
        out_path: Path = task["out"]
        try:
            ok, message, duration = assistant.synthesize(
                task["text"],
                config,
                out_path,
                summarize=bool(task["summarize"]),
            )
        except Exception as exc:
            traceback.print_exc()
            ok, message, duration = False, str(exc), 0.0
        if ok and task.get("encrypt", True) and config.encrypt_data:
            try:
                security.encrypt_file(out_path)
            except Exception:
                pass
        if ok:
            try:
                security.update_manifest()
            except Exception:
                pass
        GLib.idle_add(self._synth_done, task, ok, message, duration)
        return

    def _synth_done(self, task: dict, ok: bool, message: str, duration: float) -> bool:
        self._synth_busy = False
        if ok:
            self._toast(f"اكتمل: {task['label']} ({audio.format_seconds(duration)}).")
            callback = task.get("on_done")
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass
        else:
            self._toast(f"تعذّر التوليد: {message or task['label']}")
        self._start_next_synth()
        return False

    # ==================================================================
    # النوافذ المساعدة
    # ==================================================================
    def _toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)

    def _safe_unlink(self, path: Path | None) -> None:
        if path is None:
            return
        try:
            Path(path).unlink()
        except OSError:
            pass

    def _open_file(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=True)
        except OSError:
            pass
        self._open_uri(path.as_uri())

    def _open_uri(self, uri: str) -> None:
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
        except GLib.Error:
            try:
                subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                self._toast(f"تعذّر فتح الملف: {exc}")

    def _show_error_dialog(
        self,
        heading: str,
        body: str,
        *,
        tail: str = "",
        log_path: Path | None = None,
    ) -> None:
        dialog = Adw.MessageDialog.new(self)
        dialog.set_heading(heading)
        dialog.set_body(body[:900])
        dialog.add_response("close", "إغلاق")
        dialog.set_close_response("close")

        if tail:
            view = Gtk.TextView()
            view.set_editable(False)
            view.set_cursor_visible(False)
            view.set_monospace(True)
            view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            view.get_buffer().set_text(tail[-3500:])
            scrolled = Gtk.ScrolledWindow()
            scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scrolled.set_min_content_height(140)
            scrolled.set_max_content_height(260)
            scrolled.set_child(view)
            dialog.set_extra_child(scrolled)

        if log_path is not None:
            dialog.add_response("log", "فتح السجل")
            dialog.set_response_appearance("log", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect(
                "response",
                lambda _dialog, response: self._open_file(log_path) if response == "log" else None,
            )
        dialog.present()

    def _show_about(self) -> None:
        about = Adw.AboutWindow(transient_for=self)
        about.set_application_name(paths.APP_NAME)
        about.set_application_icon("kai")
        about.set_version(paths.APP_VERSION)
        about.set_developer_name("Kai")
        about.set_comments(
            "وكيل صوتي محلي يسكن سطح مكتبك: يستيقظ بكلمة «يا كاي»، يستنسخ صوتك "
            "بـ XTTS، ويفهم طلباتك عبر LM Studio. المجسم هو الواجهة، والنواة "
            "تعمل على جهازك دون رفع صوتك أو نصوصك. التواصل اختياري بتأكيد يدوي."
        )
        about.set_copyright("© 2026 Kai")
        notices = paths.APP_HOME / "THIRD_PARTY_NOTICES.md"
        if notices.is_file():
            about.add_link("إشعارات الأطراف الثالثة", notices.as_uri())
        docs = paths.APP_HOME / "docs" / "INTEGRATIONS.md"
        if docs.is_file():
            about.add_link("دليل التكاملات", docs.as_uri())
        about.present()

    # ==================================================================
    # الإغلاق
    # ==================================================================
    def _on_close_request(self, _window: Gtk.Window) -> bool:
        if self._recorder is not None:
            self._recorder.abort()
            self._recorder = None
        if self._command_recorder is not None:
            self._command_recorder.abort()
            self._command_recorder = None
        self._stop_record_timer()
        if self._tts_job is not None:
            self._tts_job.cancel()
            self._tts_job = None
        if self._engine_job is not None:
            self._engine_job.cancel()
            self._engine_job = None
        audio.stop_process(self._player)
        self._player = None
        audio.stop_process(self._assistant_proc)
        self._assistant_proc = None
        if self._ai_tool_executor is not None:
            self._ai_tool_executor.stop_media()
            self._ai_tool_executor = None
        if self._save_timeout_id:
            try:
                GLib.source_remove(self._save_timeout_id)
            except Exception:
                pass
            self._save_timeout_id = 0
        try:
            self.config.save()
        except OSError:
            pass
        return False


# ----------------------------------------------------------------------
# التطبيق
# ----------------------------------------------------------------------
class KaiApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=paths.APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: KaiWindow | None = None
        self._light_provider: Gtk.CssProvider | None = None

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about_action)
        self.add_action(about_action)

        agent_action = Gio.SimpleAction.new("agent", None)
        agent_action.connect("activate", lambda *_: self._show_agent())
        self.add_action(agent_action)

        setup_action = Gio.SimpleAction.new("setup", None)
        setup_action.connect("activate", lambda *_: self._show_setup())
        self.add_action(setup_action)

        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<primary>q"])

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        Gtk.Window.set_default_icon_name("kai")

        display = Gdk.Display.get_default()
        if display is not None:
            try:
                icon_theme = Gtk.IconTheme.get_for_display(display)
                icon_theme.add_search_path(str(paths.ASSETS_DIR))
            except Exception:
                pass

            if paths.STYLE_FILE.exists():
                provider = Gtk.CssProvider()
                try:
                    provider.load_from_path(str(paths.STYLE_FILE))
                    Gtk.StyleContext.add_provider_for_display(
                        display,
                        provider,
                        Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
                    )
                except GLib.Error as exc:
                    print(f"تحذير: تعذّر تحميل الأنماط: {exc}", file=sys.stderr)

    def set_light_mode(self, enabled: bool) -> None:
        """يضيف/يزيل لوحة الألوان الفاتحة فوق سمة النظام عند الحاجة."""
        display = Gdk.Display.get_default()
        if display is None:
            return
        if enabled:
            if self._light_provider is not None or not paths.LIGHT_STYLE_FILE.exists():
                return
            provider = Gtk.CssProvider()
            try:
                provider.load_from_path(str(paths.LIGHT_STYLE_FILE))
            except GLib.Error as exc:
                print(f"تحذير: تعذّر تحميل لوحة الوضع الفاتح: {exc}", file=sys.stderr)
                return
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
            )
            self._light_provider = provider
        elif self._light_provider is not None:
            Gtk.StyleContext.remove_provider_for_display(display, self._light_provider)
            self._light_provider = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = KaiWindow(self)
        self.window.present()

    def _show_agent(self) -> None:
        if self.window is None:
            self.window = KaiWindow(self)
        self.window.present()
        self.window._navigate("agent")

    def _show_setup(self) -> None:
        if self.window is None:
            self.window = KaiWindow(self)
        self.window.present()
        self.window._open_onboarding(force=True)

    def _on_about_action(self, *_args) -> None:
        if self.window is not None:
            self.window._show_about()


def main() -> int:
    if "--version" in sys.argv:
        print(f"{paths.APP_NAME} {paths.APP_VERSION}")
        return 0

    Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)
    paths.ensure_dirs()
    paths.cleanup_tmp()
    app = KaiApplication()
    return app.run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
