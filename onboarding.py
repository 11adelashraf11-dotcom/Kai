"""معالج البداية في Kai — خطوات قصيرة لتخصيص كل شيء قبل الاستخدام.

يُعرض تلقائياً في أول تشغيل، ويمكن فتحه لاحقاً من الشريط الجانبي أو الإعدادات.
"""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

import audio  # noqa: E402
import llm  # noqa: E402
import paths  # noqa: E402
import scenes  # noqa: E402
import security  # noqa: E402
import visualizer  # noqa: E402
from config import THEME_CODES, THEME_NAMES  # noqa: E402

STEPS = 7
THEME_MAP = {
    "dark": "داكن",
    "light": "فاتح",
    "system": "حسب النظام",
}


def _label(text: str, css: str = "", *, wrap: bool = False, xalign: float = 0.0) -> Gtk.Label:
    widget = Gtk.Label(label=text, xalign=xalign, wrap=wrap)
    if wrap:
        widget.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    for name in css.split():
        widget.add_css_class(name)
    return widget


class SetupWizard(Adw.Window):
    """نافذة إعداد من سبع خطوات مع معاينة حيّة للمشهد."""

    def __init__(
        self,
        parent: Gtk.Window,
        config,
        *,
        apply_theme,
        apply_scene,
        on_finished,
    ) -> None:
        super().__init__()
        self.host = parent
        self.config = config
        self._apply_theme_cb = apply_theme
        self._apply_scene_cb = apply_scene
        self._on_finished = on_finished
        self._step = 0
        self._recorder: audio.Recorder | None = None
        self._record_timer = 0
        self._record_started = 0.0
        self._recording_path: Path | None = None
        self._ai_models: list[str] = []
        self._ai_busy = False

        self.set_transient_for(parent)
        self.set_modal(True)
        self.set_title("إعداد Kai")
        self.set_default_size(880, 700)
        self.set_size_request(760, 600)
        self.add_css_class("kai-wizard-window")

        self._build()
        self._sync_widgets()
        self.connect("close-request", self._on_close)

    # ------------------------------------------------------------------
    # البناء
    # ------------------------------------------------------------------
    def _build(self) -> None:
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(True)
        title = _label("إعداد Kai", "title-3")
        header.set_title_widget(title)
        skip = Gtk.Button(label="لاحقاً")
        skip.add_css_class("flat")
        skip.connect("clicked", lambda *_: self.close())
        header.pack_start(skip)
        toolbar.add_top_bar(header)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.add_css_class("kai-wizard")

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(220)
        self.stack.set_vexpand(True)
        self.stack.add_named(self._page_welcome(), "welcome")
        self.stack.add_named(self._page_identity(), "identity")
        self.stack.add_named(self._page_look(), "look")
        self.stack.add_named(self._page_wake(), "wake")
        self.stack.add_named(self._page_voice(), "voice")
        self.stack.add_named(self._page_ai(), "ai")
        self.stack.add_named(self._page_done(), "done")
        outer.append(self.stack)

        self.dots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.dots.set_halign(Gtk.Align.CENTER)
        self.dots.set_margin_top(4)
        self.dots.set_margin_bottom(6)
        for _index in range(STEPS):
            dot = Gtk.Label(label="●")
            dot.add_css_class("wizard-dot")
            self.dots.append(dot)
        outer.append(self.dots)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        footer.set_margin_top(8)
        footer.set_margin_bottom(18)
        footer.set_margin_start(22)
        footer.set_margin_end(22)
        self.back_button = Gtk.Button(label="السابق")
        self.back_button.add_css_class("flat")
        self.back_button.connect("clicked", lambda *_: self._go(-1))
        footer.append(self.back_button)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        footer.append(spacer)
        self.next_button = Gtk.Button(label="التالي")
        self.next_button.add_css_class("suggested-action")
        self.next_button.connect("clicked", lambda *_: self._go(1))
        footer.append(self.next_button)
        outer.append(footer)

        toolbar.set_content(outer)
        self.set_content(toolbar)
        self._refresh_footer()

    def _page_shell(self, title: str, subtitle: str) -> tuple[Gtk.Box, Gtk.Box]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(26)
        box.set_margin_bottom(10)
        box.set_margin_start(34)
        box.set_margin_end(34)
        box.append(_label(title, "wizard-title"))
        box.append(_label(subtitle, "wizard-subtitle", wrap=True))
        return box, box

    def _page_welcome(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "أهلاً بك في Kai",
            "وكيلك المحلي الذي يبقى في الخلفية، يستمع لكلمة تنبيه واحدة، ويساعدك دون أن يرسل صوتك أو بياناتك خارج جهازك.",
        )
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=20)
        hero.add_css_class("wizard-hero")
        icon = Gtk.Image.new_from_icon_name("applications-science-symbolic")
        icon.set_pixel_size(76)
        icon.add_css_class("wizard-hero-icon")
        hero.append(icon)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        texts.set_hexpand(True)
        texts.append(_label("Kai v6", "wizard-kicker"))
        texts.append(
            _label(
                "قل «يا كاي» ثم اطلب ما تريد: افتح تطبيقاً، أضف تذكيراً، "
                "اسأل عن الوقت، أو راجع رسائلك. النواة محلية، والتواصل اختياري.",
                "dim-label",
                wrap=True,
            )
        )
        hero.append(texts)
        body.append(hero)

        points = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for icon_name, text in (
            ("security-high-symbolic", "خصوصية كاملة: Vosk للتعرّف، XTTS للصوت، وLM Studio للذكاء."),
            ("audio-input-microphone-symbolic", "كلمة تنبيه قابلة للتغيير وكلمة إيقاف فورية."),
            ("applications-graphics-symbolic", "عشرة مشاهد بصرية 2D و3D تتفاعل مع الصوت."),
        ):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row.add_css_class("wizard-point")
            image = Gtk.Image.new_from_icon_name(icon_name)
            row.append(image)
            row.append(_label(text, "dim-label", wrap=True))
            points.append(row)
        body.append(points)
        body.append(
            _label(
                "لنأخذ دقيقة لضبط الاسم والمظهر والمشهد وكلمة التنبيه. "
                "يمكنك تخطي أي خطوة والعودة لاحقاً من الإعدادات.",
                "wizard-note",
                wrap=True,
            )
        )
        return box

    def _page_identity(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "كيف يناديك Kai؟",
            "يُستخدم الاسم في التحية والتذكيرات. اتركه فارغاً إن كنت تفضّل الصيغة العامة.",
        )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("wizard-card")
        card.append(_label("اسمك", "heading"))
        self.name_entry = Gtk.Entry()
        self.name_entry.set_placeholder_text("مثال: ياسر")
        self.name_entry.set_max_length(80)
        self.name_entry.connect("changed", self._on_name_changed)
        card.append(self.name_entry)
        card.append(
            _label(
                "ستسمع: «أهلاً بعودتك يا ياسر! أتمنى لك يوماً جميلاً.»",
                "dim-label caption",
                wrap=True,
            )
        )
        body.append(card)

        note = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        note.add_css_class("wizard-note")
        note.append(_label("لماذا الاسم؟", "heading"))
        note.append(
            _label(
                "يستخدمه Kai في التحية الصباحية والمسائية، وفي تذكيراتك، "
                "ويمكن تغييره في أي وقت من صفحة الإعدادات.",
                "dim-label caption",
                wrap=True,
            )
        )
        body.append(note)
        return box

    def _page_look(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "المظهر والمشهد",
            "اختر سمة الواجهة ثم واحدة من عشرة مشاهد. المعاينة بالأسفل تتغيّر فوراً.",
        )

        theme_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        theme_row.add_css_class("wizard-theme-row")
        theme_row.append(_label("سمة الواجهة", "heading"))
        self._theme_buttons: dict[str, Gtk.ToggleButton] = {}
        group = None
        for code in ("system", "light", "dark"):
            button = Gtk.ToggleButton(label=THEME_MAP.get(code, code))
            button.add_css_class("wizard-theme")
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.connect("toggled", self._on_theme_toggled, code)
            self._theme_buttons[code] = button
            theme_row.append(button)
        body.append(theme_row)

        self.scene_flow = Gtk.FlowBox()
        self.scene_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.scene_flow.set_max_children_per_line(5)
        self.scene_flow.set_min_children_per_line(2)
        self.scene_flow.set_row_spacing(8)
        self.scene_flow.set_column_spacing(8)
        self.scene_flow.set_homogeneous(True)
        self._scene_buttons: dict[str, Gtk.ToggleButton] = {}
        scene_group = None
        for scene_id, name, dim, description in scenes.SCENES:
            button = Gtk.ToggleButton()
            button.add_css_class("wizard-scene")
            button.set_tooltip_text(description)
            button.set_size_request(120, -1)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            content.set_margin_top(6)
            content.set_margin_bottom(6)
            content.set_margin_start(8)
            content.set_margin_end(8)
            name_label = _label(name, "wizard-scene-name", xalign=0.5)
            name_label.set_wrap(True)
            name_label.set_max_width_chars(10)
            content.append(name_label)
            dim_label = _label(dim, "wizard-badge", xalign=0.5)
            dim_label.set_max_width_chars(6)
            content.append(dim_label)
            button.set_child(content)
            if scene_group is None:
                scene_group = button
            else:
                button.set_group(scene_group)
            button.connect("toggled", self._on_scene_toggled, scene_id)
            self._scene_buttons[scene_id] = button
            self.scene_flow.append(button)
        body.append(self.scene_flow)

        preview_frame = Gtk.Frame()
        preview_frame.add_css_class("wizard-preview")
        preview_frame.set_vexpand(True)
        self.preview = visualizer.VisualizerArea()
        self.preview.set_size_request(-1, 220)
        self.preview.set_quality("balanced")
        self.preview.set_scene(self.config.visual_shape)
        preview_frame.set_child(self.preview)
        body.append(preview_frame)
        return box

    def _page_wake(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "كلمة التنبيه",
            "قل الكلمة ليستيقظ Kai ويستمع لأمرك. قل كلمة الإيقاف في أي وقت ليصمت فوراً.",
        )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("wizard-card")

        self.wake_enabled = Adw.SwitchRow()
        self.wake_enabled.set_title("تشغيل الاستماع الدائم")
        self.wake_enabled.set_subtitle("يعمل الوكيل في الخلفية ويستهلك القليل من المعالج")
        self.wake_enabled.connect("notify::active", self._on_wake_enabled)
        card.append(self.wake_enabled)

        self.wake_word_entry = Gtk.Entry()
        self.wake_word_entry.set_placeholder_text("كاي")
        self.wake_word_entry.set_max_length(60)
        self.wake_word_entry.connect("changed", self._on_wake_word)
        card.append(_label("كلمة التنبيه", "heading"))
        card.append(self.wake_word_entry)

        self.stop_word_entry = Gtk.Entry()
        self.stop_word_entry.set_placeholder_text("توقف")
        self.stop_word_entry.set_max_length(60)
        self.stop_word_entry.connect("changed", self._on_stop_word)
        card.append(_label("كلمة الإيقاف", "heading"))
        card.append(self.stop_word_entry)

        self.wake_autostart = Adw.SwitchRow()
        self.wake_autostart.set_title("التشغيل مع تسجيل الدخول")
        self.wake_autostart.set_subtitle("يبقى Kai جاهزاً بعد كل إعادة تشغيل")
        self.wake_autostart.connect("notify::active", self._on_wake_autostart)
        card.append(self.wake_autostart)
        body.append(card)

        hint = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hint.add_css_class("wizard-note")
        hint.append(_label("كيف يعمل؟", "heading"))
        hint.append(
            _label(
                "يُشغّل Kai محرّك Vosk العربي محلياً على جهازك. لا يُرفع أي صوت، "
                "ولا يحتاج إنترنت بعد تنزيل النموذج مرة واحدة.",
                "dim-label caption",
                wrap=True,
            )
        )
        body.append(hint)
        return box

    def _page_voice(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "عيّنة صوتك",
            "سجّل 15–30 ثانية بصوت طبيعي. يستخدمها XTTS v2 لاستنساخ صوتك في التحية والتذكيرات.",
        )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("wizard-card")

        self.voice_state = _label("لا توجد عيّنة مسجلة بعد.", "heading", wrap=True)
        card.append(self.voice_state)
        self.voice_hint = _label(
            "اضغط «بدء التسجيل» واقرأ أي نص بهدوء ووضوح. يمكنك التسجيل لاحقاً من صفحة الأصوات.",
            "dim-label caption",
            wrap=True,
        )
        card.append(self.voice_hint)

        self.voice_timer = _label("00:00", "wizard-timer", xalign=0.5)
        card.append(self.voice_timer)
        self.voice_level = Gtk.LevelBar()
        self.voice_level.set_min_value(0.0)
        self.voice_level.set_max_value(1.0)
        self.voice_level.set_value(0.0)
        card.append(self.voice_level)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        buttons.set_halign(Gtk.Align.CENTER)
        self.voice_record_button = Gtk.Button(label="بدء التسجيل")
        self.voice_record_button.add_css_class("suggested-action")
        self.voice_record_button.connect("clicked", self._on_voice_record)
        buttons.append(self.voice_record_button)
        self.voice_play_button = Gtk.Button(label="استماع")
        self.voice_play_button.set_sensitive(False)
        self.voice_play_button.connect("clicked", self._on_voice_play)
        buttons.append(self.voice_play_button)
        self.voice_save_button = Gtk.Button(label="حفظ كصوتي")
        self.voice_save_button.set_sensitive(False)
        self.voice_save_button.connect("clicked", self._on_voice_save)
        buttons.append(self.voice_save_button)
        card.append(buttons)
        body.append(card)

        hint = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        hint.add_css_class("wizard-note")
        hint.append(_label("نصيحة", "heading"))
        hint.append(
            _label(
                "سجّل في مكان هادئ، بمسافة 20–30 سم من الميكروفون، دون موسيقى أو ضجيج خلفي. "
                "كل التسجيل يبقى على جهازك.",
                "dim-label caption",
                wrap=True,
            )
        )
        body.append(hint)
        return box

    def _page_ai(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "الذكاء المحلي (اختياري)",
            "يربط Kai بـ LM Studio على جهازك للأوامر الحرة والتلخيص. يمكنك تخطي هذه الخطوة والعودة لاحقاً.",
        )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("wizard-card")
        card.append(_label("عنوان الخادم", "heading"))
        self.ai_url_entry = Gtk.Entry()
        self.ai_url_entry.set_placeholder_text("http://127.0.0.1:1234/v1")
        self.ai_url_entry.connect("changed", self._on_ai_url)
        card.append(self.ai_url_entry)

        card.append(_label("النموذج", "heading"))
        self.ai_model_dropdown = Gtk.DropDown.new_from_strings(["لم يُفحص بعد"])
        self.ai_model_dropdown.set_sensitive(False)
        self.ai_model_dropdown.connect("notify::selected", self._on_ai_model)
        card.append(self.ai_model_dropdown)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.ai_test_button = Gtk.Button(label="اختبار الاتصال")
        self.ai_test_button.add_css_class("suggested-action")
        self.ai_test_button.connect("clicked", lambda *_: self._test_ai())
        row.append(self.ai_test_button)
        self.ai_spinner = Gtk.Spinner()
        row.append(self.ai_spinner)
        card.append(row)

        self.ai_status = _label(
            "شغّل LM Studio ثم ابدأ الخادم (Developer ← Start Server)، ثم اختبر الاتصال.",
            "dim-label caption",
            wrap=True,
        )
        card.append(self.ai_status)
        body.append(card)
        return box

    def _page_done(self) -> Gtk.Widget:
        box, body = self._page_shell(
            "كل شيء جاهز",
            "راجع اختياراتك ثم ابدأ. يمكنك تغيير أي شيء لاحقاً من الإعدادات أو بفتح المعالج مجدداً.",
        )
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("wizard-card")
        self.summary_label = _label("", "dim-label", wrap=True, xalign=0)
        card.append(self.summary_label)
        body.append(card)

        switches = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.finish_agent = Adw.SwitchRow()
        self.finish_agent.set_title("تشغيل الوكيل الآن")
        self.finish_agent.set_subtitle("يبدأ الاستماع لكلمة التنبيه بعد الإغلاق")
        switches.append(self.finish_agent)
        self.finish_speak = Adw.SwitchRow()
        self.finish_speak.set_title("نطق ردود الوكيل")
        self.finish_speak.set_subtitle("يستخدم صوتك المستنسخ للرد")
        switches.append(self.finish_speak)
        body.append(switches)
        body.append(
            _label(
                "يمكنك إغلاق هذه النافذة الآن والبدء باستخدام Kai. "
                "ستجد شارات الحالة في الأعلى ولوحة التحكم أسفل المشهد.",
                "wizard-note",
                wrap=True,
            )
        )
        return box

    # ------------------------------------------------------------------
    # التنقّل والمزامنة
    # ------------------------------------------------------------------
    def _sync_widgets(self) -> None:
        self.name_entry.set_text(self.config.user_name)
        theme = self.config.theme if self.config.theme in self._theme_buttons else "system"
        if theme in self._theme_buttons:
            self._theme_buttons[theme].set_active(True)
        scene_id = scenes.normalize_scene(self.config.visual_shape)
        if scene_id in self._scene_buttons:
            self._scene_buttons[scene_id].set_active(True)
        self.wake_enabled.set_active(bool(self.config.wake_enabled))
        self.wake_word_entry.set_text(self.config.wake_word)
        self.stop_word_entry.set_text(self.config.wake_stop_word)
        self.wake_autostart.set_active(bool(self.config.wake_autostart))
        self.ai_url_entry.set_text(self.config.llm_base_url)
        if self.config.llm_model:
            self.ai_model_dropdown.set_model(
                Gtk.StringList.new([self.config.llm_model])
            )
        self._refresh_voice_state()
        self.finish_agent.set_active(bool(self.config.wake_enabled))
        self.finish_speak.set_active(bool(self.config.wake_speak))
        self._refresh_summary()

    def _refresh_footer(self) -> None:
        self.back_button.set_sensitive(self._step > 0)
        self.next_button.set_label("ابدأ الآن" if self._step == STEPS - 1 else "التالي")
        dots = self.dots
        index = 0
        child = dots.get_first_child()
        while child is not None:
            child.remove_css_class("active")
            if index == self._step:
                child.add_css_class("active")
            child = child.get_next_sibling()
            index += 1

    def _go(self, delta: int) -> None:
        target = max(0, min(STEPS - 1, self._step + delta))
        if target == self._step:
            return
        if delta > 0 and self._step == STEPS - 1:
            self._finish()
            return
        names = ["welcome", "identity", "look", "wake", "voice", "ai", "done"]
        self._step = target
        self.stack.set_visible_child_name(names[target])
        if names[target] == "done":
            self._refresh_summary()
        if names[target] == "look":
            self.preview.set_scene(self.config.visual_shape)
        self._refresh_footer()

    def _save(self) -> None:
        try:
            self.config.save()
        except OSError:
            pass

    def _on_close(self, _window) -> bool:
        self._abort_recording()
        # لا نزعج المستخدم في كل مرة؛ يمكنه فتح المعالج من الإعدادات.
        if not self.config.onboarding_done:
            self.config.onboarding_done = True
            self._save()
        return False

    def _finish(self) -> None:
        self.config.onboarding_done = True
        self.config.onboarding_version = 1
        self.config.wake_enabled = self.finish_agent.get_active()
        self.config.wake_speak = self.finish_speak.get_active()
        self._save()
        try:
            self._on_finished()
        except Exception:  # noqa: BLE001
            pass
        self.close()

    # ------------------------------------------------------------------
    # الخطوات
    # ------------------------------------------------------------------
    def _on_name_changed(self, entry: Gtk.Entry) -> None:
        self.config.user_name = entry.get_text().strip()[:80]
        self._save()

    def _on_theme_toggled(self, button: Gtk.ToggleButton, code: str) -> None:
        if not button.get_active():
            return
        self.config.theme = code
        self._save()
        try:
            self._apply_theme_cb(code)
        except Exception:  # noqa: BLE001
            pass

    def _on_scene_toggled(self, button: Gtk.ToggleButton, scene_id: str) -> None:
        if not button.get_active():
            return
        self.config.visual_shape = scene_id
        self._save()
        self.preview.set_scene(scene_id)
        try:
            self._apply_scene_cb(scene_id)
        except Exception:  # noqa: BLE001
            pass

    def _on_wake_enabled(self, row: Adw.SwitchRow, _pspec) -> None:
        self.config.wake_enabled = row.get_active()
        self._save()

    def _on_wake_word(self, entry: Gtk.Entry) -> None:
        value = entry.get_text().strip()
        if value:
            self.config.wake_word = value[:60]
            self._save()

    def _on_stop_word(self, entry: Gtk.Entry) -> None:
        value = entry.get_text().strip()
        if value:
            self.config.wake_stop_word = value[:60]
            self._save()

    def _on_wake_autostart(self, row: Adw.SwitchRow, _pspec) -> None:
        self.config.wake_autostart = row.get_active()
        self._save()

    # ------------------------------------------------------------------
    # الصوت
    # ------------------------------------------------------------------
    def _refresh_voice_state(self) -> None:
        if self._recording_path is not None:
            self.voice_state.set_text("تسجيل جاهز للحفظ.")
            self.voice_save_button.set_sensitive(True)
            self.voice_play_button.set_sensitive(True)
            return
        if self.config.has_voice():
            self.voice_state.set_text("لديك عيّنة صوت محفوظة. يمكنك إعادة التسجيل إن أردت.")
            self.voice_play_button.set_sensitive(True)
        else:
            self.voice_state.set_text("لا توجد عيّنة مسجلة بعد.")
            self.voice_play_button.set_sensitive(False)
        self.voice_save_button.set_sensitive(False)

    def _on_voice_record(self, _button) -> None:
        if self._recorder is not None:
            self._stop_recording()
            return
        try:
            self._recorder = audio.Recorder(paths.TMP_DIR)
            self._recorder.start()
        except audio.AudioError as exc:
            self._recorder = None
            self.voice_hint.set_text(str(exc))
            return
        self._recording_path = None
        self._record_started = 1.0
        self.voice_record_button.set_label("إيقاف التسجيل")
        self.voice_record_button.remove_css_class("suggested-action")
        self.voice_record_button.add_css_class("destructive-action")
        self.voice_hint.set_text("جارٍ التسجيل… اقرأ بصوت طبيعي لمدة 15–30 ثانية.")
        self._record_timer = GLib.timeout_add(200, self._record_tick)

    def _record_tick(self) -> bool:
        if self._recorder is None:
            return False
        elapsed = self._recorder.elapsed()
        self.voice_timer.set_text(audio.format_seconds(elapsed))
        try:
            self.voice_level.set_value(min(1.0, self._recorder.level() * 2.5))
        except Exception:  # noqa: BLE001
            pass
        if elapsed >= paths.MAX_RECORD_SECONDS:
            self._stop_recording(auto=True)
            return False
        return True

    def _stop_recording(self, auto: bool = False) -> None:
        if self._recorder is None:
            return
        if self._record_timer:
            GLib.source_remove(self._record_timer)
            self._record_timer = 0
        recorder = self._recorder
        self._recorder = None
        self.voice_record_button.set_label("بدء التسجيل")
        self.voice_record_button.remove_css_class("destructive-action")
        self.voice_record_button.add_css_class("suggested-action")
        try:
            recording = recorder.stop()
        except audio.AudioError as exc:
            self.voice_hint.set_text(f"تعذّر إنهاء التسجيل: {exc}")
            return
        self.voice_level.set_value(0.0)
        if recording.duration < paths.MIN_REFERENCE_SECONDS:
            try:
                recording.path.unlink()
            except OSError:
                pass
            self.voice_hint.set_text("التسجيل قصير جداً. سجّل 5 ثوانٍ على الأقل والأفضل 15–30.")
            return
        self._recording_path = recording.path
        self.voice_timer.set_text(audio.format_seconds(recording.duration))
        self.voice_state.set_text("تسجيل جاهز للحفظ.")
        self.voice_hint.set_text(
            "استمع للتسجيل، ثم اضغط «حفظ كصوتي». "
            + ("توقف التسجيل عند الحد الأقصى." if auto else "")
        )
        self.voice_save_button.set_sensitive(True)
        self.voice_play_button.set_sensitive(True)

    def _on_voice_play(self, _button) -> None:
        path = self._recording_path
        if path is None and self.config.has_voice():
            path = self.config.reference_path()
        if path is None or not path.exists():
            self.voice_hint.set_text("لا يوجد تسجيل للاستماع.")
            return
        try:
            audio.play_file(path, self.config.volume)
        except audio.AudioError as exc:
            self.voice_hint.set_text(str(exc))

    def _on_voice_save(self, _button) -> None:
        if self._recording_path is None:
            return
        paths.ensure_dirs()
        target = paths.REFERENCE_WAV
        backup = target.with_name("reference.previous.wav")
        try:
            if target.exists():
                shutil.copyfile(target, backup)
            shutil.copyfile(self._recording_path, target)
            os.chmod(target, 0o600)
            if self.config.encrypt_data:
                security.encrypt_file(target)
        except OSError as exc:
            self.voice_hint.set_text(f"تعذّر حفظ الصوت: {exc}")
            return
        try:
            self._recording_path.unlink()
        except OSError:
            pass
        self._recording_path = None
        self.config.voice_ref = paths.relative_to_data(target)
        self._save()
        try:
            security.update_manifest()
        except Exception:  # noqa: BLE001
            pass
        # حدّث الواجهة الرئيسية فوراً.
        host = self.host
        if host is not None and hasattr(host, "_refresh_voice_ui"):
            try:
                host._refresh_voice_ui()
                host._refresh_status()
                host._refresh_setup_card()
                host._refresh_profiles()
            except Exception:
                pass
        self.voice_state.set_text("تم حفظ صوتك. سيكون جاهزاً للتحية والتذكيرات.")
        self.voice_hint.set_text(
            "يمكنك الآن توليد التحية من صفحة «التحية» بعد إغلاق المعالج."
        )
        self.voice_save_button.set_sensitive(False)
        self.voice_play_button.set_sensitive(True)

    def _abort_recording(self) -> None:
        if self._recorder is not None:
            if self._record_timer:
                GLib.source_remove(self._record_timer)
                self._record_timer = 0
            try:
                self._recorder.abort()
            except Exception:  # noqa: BLE001
                pass
            self._recorder = None
        if self._recording_path is not None:
            try:
                self._recording_path.unlink()
            except OSError:
                pass
            self._recording_path = None

    # ------------------------------------------------------------------
    # الذكاء المحلي
    # ------------------------------------------------------------------
    def _on_ai_url(self, entry: Gtk.Entry) -> None:
        value = llm.normalize_base_url(entry.get_text())
        self.config.llm_base_url = value
        self._save()

    def _on_ai_model(self, dropdown: Gtk.DropDown, _pspec) -> None:
        index = dropdown.get_selected()
        if 0 <= index < len(self._ai_models):
            self.config.llm_model = self._ai_models[index]
            self._save()

    def _test_ai(self) -> None:
        if self._ai_busy:
            return
        self._ai_busy = True
        url = llm.normalize_base_url(self.ai_url_entry.get_text())
        self.ai_url_entry.set_text(url)
        self.config.llm_base_url = url
        self._save()
        self.ai_test_button.set_sensitive(False)
        self.ai_spinner.start()
        self.ai_status.set_text("جارٍ الاتصال بـ LM Studio…")

        def work() -> None:
            try:
                models = llm.LLMClient(url, "", timeout=12).list_models()
            except llm.LLMError as exc:
                GLib.idle_add(self._ai_done, [], str(exc))
                return
            except Exception as exc:  # noqa: BLE001
                GLib.idle_add(self._ai_done, [], f"خطأ غير متوقع: {exc}")
                return
            GLib.idle_add(self._ai_done, models, "")

        threading.Thread(target=work, daemon=True).start()

    def _ai_done(self, models: list, error: str) -> bool:
        self._ai_busy = False
        self.ai_spinner.stop()
        self.ai_test_button.set_sensitive(True)
        if error:
            self.ai_status.set_text(error)
            return False
        self._ai_models = [str(model) for model in models]
        if not self._ai_models:
            self.ai_status.set_text("الخادم يعمل لكن لا يوجد نموذج محمّل. حمّل نموذجاً ثم أعد الاختبار.")
            return False
        wanted = self.config.llm_model if self.config.llm_model in self._ai_models else self._ai_models[0]
        self.ai_model_dropdown.set_model(Gtk.StringList.new(self._ai_models))
        self.ai_model_dropdown.set_selected(self._ai_models.index(wanted))
        self.ai_model_dropdown.set_sensitive(True)
        self.config.llm_model = wanted
        self._save()
        self.ai_status.set_text(f"تم الاتصال. {len(self._ai_models)} نموذج متاح.")
        return False

    # ------------------------------------------------------------------
    def _refresh_summary(self) -> None:
        theme = THEME_MAP.get(self.config.theme, self.config.theme)
        scene_name = scenes.scene_name(self.config.visual_shape)
        voice = "مسجّل" if self.config.has_voice() else "لم يُسجّل بعد"
        ai = self.config.llm_model or "غير مربوط (يمكن ربطه لاحقاً)"
        name = self.config.user_name or "بدون اسم"
        self.summary_label.set_text(
            f"الاسم: {name}\n"
            f"المظهر: {theme}\n"
            f"المشهد: {scene_name}\n"
            f"كلمة التنبيه: «{self.config.wake_word}»  ·  الإيقاف: «{self.config.wake_stop_word}»\n"
            f"عيّنة الصوت: {voice}\n"
            f"الذكاء المحلي: {ai}"
        )


def should_show(config) -> bool:
    """يظهر المعالج في أول تشغيل فقط، مع احترام متغيرات الاختبار."""
    if os.environ.get("KAI_NO_ONBOARDING") or os.environ.get("KAI_TEST_PAGE"):
        return False
    return not bool(config.onboarding_done)
