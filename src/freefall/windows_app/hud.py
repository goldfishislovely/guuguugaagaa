"""PySide6 Iron Man JARVIS x Ultron floating HUD, holographic overlay, and 4-tab settings."""

from __future__ import annotations

import html
import math
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSlider,
    QSystemTrayIcon,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .assistant_tools import get_system_status
from .audio_io import list_audio_devices
from .executor import list_monitors
from .live_controller import LiveController
from .local_fallback import list_ollama_models
from .local_tts import LocalTTSEngine
from .overlay import ActionOverlay
from .permissions import ActionCategory
from .settings import (
    AppSettings,
    GEMINI_LIVE_MODELS,
    GEMINI_TEXT_MODELS,
    GEMINI_VOICES,
    OPENAI_REALTIME_MODELS,
    OPENAI_VOICES,
    PHONON_MODELS,
    PHONON_QUANTS,
    PHONON_VOICES,
    SecretsStore,
    VOICE_FX_PROFILES,
    repo_root,
)
from .updater import check_upstream_release, download_and_verify_msi, launch_msi_installer
from .ultron_avatar_3d import UltronAvatarWindow
from .voice_fx import generate_test_voice_clip

THEMES = {
    "ultron": {
        "name": "ULTRON",
        "accent": "#FF2A3C",
        "accent_alt": "#FF6B35",
        "bg": "rgba(11, 12, 18, 240)",
        "panel": "#151824",
        "border": "#521A28",
        "text": "#F2F4F8",
        "muted": "#8E96A8",
    },
    "jarvis": {
        "name": "JARVIS",
        "accent": "#00E5FF",
        "accent_alt": "#3B82F6",
        "bg": "rgba(10, 16, 26, 240)",
        "panel": "#121C2B",
        "border": "#15465E",
        "text": "#F0F7FF",
        "muted": "#8AA4BD",
    },
}


class ControllerSignals(QObject):
    state_changed = Signal(str)
    log_added = Signal(str, str)
    confirm_requested = Signal(str, str, str, str)
    visual_action = Signal(float, float, str)
    cursor_trail = Signal(float, float)
    guide_action = Signal(float, float, str, str)
    som_updated = Signal(object, object)
    settings_synced = Signal(object)
    avatar_caption = Signal(str)


class UltronOrbWidget(QWidget):
    """54x54 Iron Man / Ultron holographic core with 3 counter-rotating rings + reactive ticks."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(54, 54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._phase = 0.0
        self._level = 0.0
        self._state = "OFFLINE"
        self._theme = "ultron"

    def set_visual(self, *, level: float, state: str, theme: str) -> None:
        self._level = max(0.0, min(1.0, level))
        self._state = state
        self._theme = theme
        speed = 0.16 if state in {"THINKING", "ACTING", "SPEAKING", "CONNECTING"} else 0.055
        self._phase = (self._phase + speed) % (2.0 * math.pi)
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = THEMES.get(self._theme, THEMES["ultron"])
        c1 = QColor(t["accent"])
        c2 = QColor(t["accent_alt"])
        if self._state == "OFFLINE":
            c1 = QColor("#5B6375")
            c2 = QColor("#3A4150")
        elif self._state in {"STOPPED", "ERROR"}:
            c1 = QColor("#FF3B30")
            c2 = QColor("#B91C1C")

        cx, cy = self.width() / 2.0, self.height() / 2.0
        pulse = 0.5 + 0.5 * math.sin(self._phase * 2.0)
        energy = max(self._level, 0.18 * pulse if self._state != "OFFLINE" else 0.06)

        # Radial aura.
        grad = QRadialGradient(cx, cy, 26.0)
        glow = QColor(c1)
        glow.setAlpha(int(80 + 150 * energy))
        grad.setColorAt(0.0, glow)
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(grad)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(1.0, 1.0, 52.0, 52.0))

        # Voice-reactive outer wave ticks (12 radial ticks).
        tick_pen = QPen(c1, 1.4)
        p.setPen(tick_pen)
        for i in range(12):
            ang = self._phase * 0.5 + i * (math.pi / 6.0)
            tick_len = 2.0 + 3.5 * energy * (0.6 + 0.4 * math.sin(self._phase * 3.0 + i))
            r_in = 21.5
            r_out = r_in + tick_len
            p.drawLine(
                QPointF(cx + math.cos(ang) * r_in, cy + math.sin(ang) * r_in),
                QPointF(cx + math.cos(ang) * r_out, cy + math.sin(ang) * r_out),
            )

        # 3 counter-rotating holographic arc rings.
        a1 = int(math.degrees(self._phase) * 2.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        pen1 = QPen(c1, 2.0)
        pen1.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen1)
        p.drawArc(QRectF(5.5, 5.5, 43.0, 43.0), a1 * 16, 100 * 16)
        p.drawArc(QRectF(5.5, 5.5, 43.0, 43.0), (a1 + 180) * 16, 100 * 16)

        pen2 = QPen(c2, 1.6)
        p.setPen(pen2)
        p.drawArc(QRectF(9.5, 9.5, 35.0, 35.0), (-a1 + 60) * 16, 115 * 16)
        p.drawArc(QRectF(9.5, 9.5, 35.0, 35.0), (-a1 + 240) * 16, 115 * 16)

        pen3 = QPen(QColor(255, 255, 255, 160), 1.1)
        p.setPen(pen3)
        p.drawArc(QRectF(13.5, 13.5, 27.0, 27.0), (a1 * 2) * 16, 85 * 16)

        # Hexagonal inner energy core.
        r_hex = 6.2 + 4.0 * energy
        poly = QPolygonF(
            [
                QPointF(
                    cx + math.cos(self._phase * 0.4 + k * math.pi / 3.0) * r_hex,
                    cy + math.sin(self._phase * 0.4 + k * math.pi / 3.0) * r_hex,
                )
                for k in range(6)
            ]
        )
        core_grad = QRadialGradient(cx, cy, r_hex)
        core_grad.setColorAt(0.0, QColor("#FFFFFF"))
        core_grad.setColorAt(0.55, c1)
        core_grad.setColorAt(1.0, c2)
        p.setBrush(core_grad)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(poly)


def build_tray_icon(theme: str = "ultron") -> QIcon:
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    t = THEMES.get(theme, THEMES["ultron"])
    c = QColor(t["accent"])
    p.setBrush(QColor("#0D1017"))
    p.setPen(QPen(c, 2.5))
    p.drawEllipse(3, 3, 26, 26)
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(10, 10, 12, 12)
    p.end()
    return QIcon(pix)


class ConfirmationDialog(QDialog):
    """Floating approval popup with Allow Once, Always Allow [Category], and Deny."""

    def __init__(self, category: str, title: str, detail: str, theme: str = "ultron", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.always_allow_category: str | None = None
        self._category = category
        self.setWindowTitle("Freefall Action Approval")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog)
        self.setMinimumWidth(440)

        t = THEMES.get(theme, THEMES["ultron"])
        self.setStyleSheet(
            f"""
            QDialog {{ background-color: #0E111A; color: {t['text']}; border: 1px solid {t['accent']}; }}
            QLabel {{ color: {t['text']}; }}
            QTextEdit {{ background-color: #090B11; color: #E2E8F0; border: 1px solid {t['border']}; border-radius: 6px; padding: 6px; font-family: Consolas, monospace; }}
            QPushButton {{ background-color: {t['panel']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 7px 12px; font-weight: 600; }}
            QPushButton:hover {{ border-color: {t['accent']}; }}
            """
        )

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        badge = QLabel(f"APPROVAL REQUIRED  •  {category.upper()}")
        badge.setStyleSheet(f"color: {t['accent']}; font-weight: 700; font-size: 11px; letter-spacing: 1px;")
        layout.addWidget(badge)

        heading = QLabel(title)
        heading.setStyleSheet("font-size: 15px; font-weight: 700;")
        layout.addWidget(heading)

        box = QTextEdit()
        box.setReadOnly(True)
        box.setPlainText(detail)
        box.setMaximumHeight(110)
        layout.addWidget(box)

        btns = QHBoxLayout()
        deny_btn = QPushButton("Deny")
        deny_btn.clicked.connect(self.reject)

        always_btn = QPushButton(f"Always Allow {category}")
        always_btn.clicked.connect(self._accept_always)

        allow_btn = QPushButton("Allow Once")
        allow_btn.setStyleSheet(f"background-color: {t['accent']}; color: #FFFFFF; border: none;")
        allow_btn.clicked.connect(self.accept)

        btns.addWidget(deny_btn)
        btns.addStretch(1)
        btns.addWidget(always_btn)
        btns.addWidget(allow_btn)
        layout.addLayout(btns)

    def _accept_always(self) -> None:
        self.always_allow_category = self._category
        self.accept()


class SettingsDialog(QDialog):
    """4-tab configuration dialog: AI & Ultron Voice, Permissions & Turbo, Audio & Display, Local AI/Phonon/Updates."""

    def __init__(
        self,
        settings: AppSettings,
        secrets: SecretsStore,
        controller: LiveController,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.secrets = secrets
        self.controller = controller
        self._latest_release: dict | None = None
        self.setWindowTitle("Freefall // Ultron Settings")
        self.setMinimumSize(620, 540)

        t = THEMES.get(settings.theme, THEMES["ultron"])
        self.setStyleSheet(
            f"""
            QDialog {{ background-color: #0D1018; color: {t['text']}; }}
            QTabWidget::pane {{ border: 1px solid {t['border']}; background: #111521; border-radius: 6px; }}
            QTabBar::tab {{ background: #151A28; color: {t['muted']}; padding: 8px 12px; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; }}
            QTabBar::tab:selected {{ background: #1D2335; color: {t['text']}; border-bottom: 2px solid {t['accent']}; }}
            QLineEdit, QComboBox, QTextEdit {{ background-color: #090C12; color: {t['text']}; border: 1px solid #2A3244; border-radius: 5px; padding: 5px 8px; }}
            QPushButton {{ background-color: #1B2130; color: {t['text']}; border: 1px solid #30394F; border-radius: 6px; padding: 6px 12px; font-weight: 600; }}
            QPushButton:hover {{ border-color: {t['accent']}; }}
            QGroupBox {{ border: 1px solid #262E40; border-radius: 6px; margin-top: 10px; padding-top: 10px; font-weight: 600; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {t['accent_alt']}; }}
            """
        )

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        # --- Tab 1: AI & Ultron Voice ---
        tab_ai = QWidget()
        form_ai = QFormLayout(tab_ai)
        form_ai.setSpacing(9)

        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Gemini Live (Sub-second Voice + Vision)", "gemini-live")
        self.provider_combo.addItem("OpenAI Realtime", "openai-realtime")
        self.provider_combo.setCurrentIndex(0 if settings.provider == "gemini-live" else 1)
        form_ai.addRow("Live Provider:", self.provider_combo)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        form_ai.addRow("Live Model:", self.model_combo)

        self.gemini_key_edit = QLineEdit(secrets.get("GEMINI_API_KEY"))
        self.gemini_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gemini_key_edit.setPlaceholderText("Paste Google AI Studio Gemini API key...")
        form_ai.addRow("Gemini API Key:", self.gemini_key_edit)

        self.openai_key_edit = QLineEdit(secrets.get("OPENAI_API_KEY"))
        self.openai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key_edit.setPlaceholderText("Optional OpenAI API key...")
        form_ai.addRow("OpenAI API Key:", self.openai_key_edit)

        conn_row = QHBoxLayout()
        self.test_conn_btn = QPushButton("Test Connection")
        self.test_conn_btn.clicked.connect(self._on_test_connection)
        self.conn_status_lbl = QLabel("")
        self.conn_status_lbl.setWordWrap(True)
        conn_row.addWidget(self.test_conn_btn)
        conn_row.addWidget(self.conn_status_lbl, 1)
        form_ai.addRow("Connection:", conn_row)

        self.persona_combo = QComboBox()
        for label, val in [("Ultron (Default)", "ultron"), ("JARVIS", "jarvis"), ("Freefall", "freefall"), ("Custom", "custom")]:
            self.persona_combo.addItem(label, val)
        self.persona_combo.setCurrentIndex(max(0, self.persona_combo.findData(settings.persona)))
        form_ai.addRow("Persona:", self.persona_combo)

        self.custom_prompt_edit = QTextEdit(settings.custom_prompt)
        self.custom_prompt_edit.setMaximumHeight(60)
        self.custom_prompt_edit.setPlaceholderText("Custom system prompt (used when Persona = Custom)...")
        form_ai.addRow("Custom Prompt:", self.custom_prompt_edit)

        self.voice_combo = QComboBox()
        form_ai.addRow("Model Voice:", self.voice_combo)

        self.fx_combo = QComboBox()
        for label, val in VOICE_FX_PROFILES:
            self.fx_combo.addItem(label, val)
        self.fx_combo.setCurrentIndex(max(0, self.fx_combo.findData(settings.voice_fx)))
        form_ai.addRow("Voice FX:", self.fx_combo)

        fx_row = QHBoxLayout()
        self.fx_slider = QSlider(Qt.Orientation.Horizontal)
        self.fx_slider.setRange(0, 100)
        self.fx_slider.setValue(int(settings.voice_fx_intensity * 100))
        self.fx_pct = QLabel(f"{int(settings.voice_fx_intensity * 100)}%")
        self.fx_slider.valueChanged.connect(lambda v: self.fx_pct.setText(f"{v}%"))
        self.test_fx_btn = QPushButton("Test Ultron Voice")
        self.test_fx_btn.clicked.connect(self._on_test_voice)
        fx_row.addWidget(self.fx_slider, 1)
        fx_row.addWidget(self.fx_pct)
        fx_row.addWidget(self.test_fx_btn)
        form_ai.addRow("FX Intensity:", fx_row)

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("Ultron Crimson", "ultron")
        self.theme_combo.addItem("JARVIS Cyan", "jarvis")
        self.theme_combo.setCurrentIndex(0 if settings.theme == "ultron" else 1)
        form_ai.addRow("HUD Theme:", self.theme_combo)

        self.provider_combo.currentIndexChanged.connect(self._sync_provider_fields)
        self._sync_provider_fields()
        tabs.addTab(tab_ai, "AI & Ultron Voice")

        # --- Tab 2: Permissions & Turbo ---
        tab_perm = QWidget()
        v_perm = QVBoxLayout(tab_perm)

        mode_box = QGroupBox("Permission Mode")
        mode_lay = QVBoxLayout(mode_box)
        self.mode_group = QButtonGroup(self)
        self.rb_smart = QRadioButton("Smart (Recommended) — Auto-run mouse, keyboard, apps, read-only shell; ask on writes/destructive")
        self.rb_per = QRadioButton("Per-Action — Individually configure Auto / Ask / Deny for each capability below")
        self.rb_turbo = QRadioButton("TURBO (Full Control) — Auto-execute ALL actions including PowerShell/CMD & destructive commands")
        self.rb_turbo.setStyleSheet("color: #FF5B69; font-weight: 700;")
        for rb in (self.rb_smart, self.rb_per, self.rb_turbo):
            self.mode_group.addButton(rb)
            mode_lay.addWidget(rb)
        if settings.permission_mode == "turbo":
            self.rb_turbo.setChecked(True)
        elif settings.permission_mode == "per_action":
            self.rb_per.setChecked(True)
        else:
            self.rb_smart.setChecked(True)
        v_perm.addWidget(mode_box)

        rules_box = QGroupBox("Individual Action Rules (for Per-Action mode)")
        rules_form = QFormLayout(rules_box)
        self.rule_combos: dict[str, QComboBox] = {}
        for cat in ActionCategory.ALL:
            cb = QComboBox()
            cb.addItem("Auto-Allow", "auto")
            cb.addItem("Ask Confirmation", "ask")
            cb.addItem("Deny Always", "deny")
            cur = settings.per_action_rules.get(cat, "ask")
            cb.setCurrentIndex(max(0, cb.findData(cur)))
            self.rule_combos[cat] = cb
            rules_form.addRow(ActionCategory.LABELS[cat] + ":", cb)
        v_perm.addWidget(rules_box)

        self.dry_run_cb = QCheckBox("Dry-Run Mode (simulate actions without clicking, typing, or running commands)")
        self.dry_run_cb.setChecked(settings.dry_run)
        self.takeover_cb = QCheckBox("Pause agent automatically when I move/click mouse or press keys")
        self.takeover_cb.setChecked(settings.user_takeover_pause)
        self.smooth_mouse_cb = QCheckBox("Smooth 120 Hz Cursor Glide (minimum-jerk + holographic trail)")
        self.smooth_mouse_cb.setChecked(settings.smooth_mouse)
        self.overlay_cb = QCheckBox("Holographic Click Reticle & Trail Overlay (capture-excluded)")
        self.overlay_cb.setChecked(settings.visual_overlay_enabled)
        self.som_cb = QCheckBox("Set-of-Mark UIA Grounding (number visible UI controls [1..48] for accuracy)")
        self.som_cb.setChecked(settings.som_grounding_enabled)
        self.privacy_cb = QCheckBox("Privacy Guard (auto-pause on password managers, UAC & incognito)")
        self.privacy_cb.setChecked(settings.privacy_guard_enabled)
        self.instant_cb = QCheckBox("Instant Reflex Router (<5 ms local commands without LLM round-trip)")
        self.instant_cb.setChecked(settings.instant_commands_enabled)
        for cb in (self.dry_run_cb, self.takeover_cb, self.smooth_mouse_cb, self.overlay_cb, self.som_cb, self.privacy_cb, self.instant_cb):
            v_perm.addWidget(cb)
        v_perm.addStretch(1)
        tabs.addTab(tab_perm, "Permissions & Turbo")

        # --- Tab 3: Audio & Display ---
        tab_hw = QWidget()
        form_hw = QFormLayout(tab_hw)
        in_devs, out_devs = list_audio_devices()

        self.mic_combo = QComboBox()
        self.mic_combo.addItem("System Default Microphone", None)
        for d in in_devs:
            self.mic_combo.addItem(d, d)
        if settings.input_device:
            idx = self.mic_combo.findData(settings.input_device)
            if idx >= 0:
                self.mic_combo.setCurrentIndex(idx)
        form_hw.addRow("Microphone:", self.mic_combo)

        self.spk_combo = QComboBox()
        self.spk_combo.addItem("System Default Speaker", None)
        for d in out_devs:
            self.spk_combo.addItem(d, d)
        if settings.output_device:
            idx = self.spk_combo.findData(settings.output_device)
            if idx >= 0:
                self.spk_combo.setCurrentIndex(idx)
        form_hw.addRow("Speaker:", self.spk_combo)

        self.mon_combo = QComboBox()
        for m in list_monitors():
            self.mon_combo.addItem(f"Monitor {m.monitor_index} ({m.width}×{m.height})", m.monitor_index)
        if self.mon_combo.count() == 0:
            self.mon_combo.addItem("Monitor 1 (Primary)", 1)
        idx = self.mon_combo.findData(settings.monitor_index)
        if idx >= 0:
            self.mon_combo.setCurrentIndex(idx)
        form_hw.addRow("Shared Monitor:", self.mon_combo)

        fps_row = QHBoxLayout()
        self.fps_slider = QSlider(Qt.Orientation.Horizontal)
        self.fps_slider.setRange(2, 10)
        self.fps_slider.setValue(max(2, min(10, round(settings.live_fps * 10))))
        self.fps_lbl = QLabel(f"{self.fps_slider.value() / 10:.1f} fps")
        self.fps_slider.valueChanged.connect(lambda v: self.fps_lbl.setText(f"{v / 10:.1f} fps"))
        fps_row.addWidget(self.fps_slider, 1)
        fps_row.addWidget(self.fps_lbl)
        form_hw.addRow("Vision Stream Rate:", fps_row)

        sil_row = QHBoxLayout()
        self.sil_slider = QSlider(Qt.Orientation.Horizontal)
        self.sil_slider.setRange(150, 800)
        self.sil_slider.setSingleStep(50)
        self.sil_slider.setValue(settings.silence_ms)
        self.sil_lbl = QLabel(f"{settings.silence_ms} ms")
        self.sil_slider.valueChanged.connect(lambda v: self.sil_lbl.setText(f"{v} ms"))
        sil_row.addWidget(self.sil_slider, 1)
        sil_row.addWidget(self.sil_lbl)
        form_hw.addRow("Voice Turn Silence:", sil_row)

        self.wake_cb = QCheckBox('Hands-free offline wake word ("Ultron" / "Ultron stop")')
        self.wake_cb.setChecked(settings.wake_word_enabled)
        form_hw.addRow("Wake Listener:", self.wake_cb)

        self.pacing_combo = QComboBox()
        self.pacing_combo.addItem("Calm (graceful glide)", "calm")
        self.pacing_combo.addItem("Standard (120 Hz balanced)", "standard")
        self.pacing_combo.addItem("Fast (snappy glide)", "fast")
        self.pacing_combo.setCurrentIndex(max(0, self.pacing_combo.findData(settings.cursor_pacing)))
        form_hw.addRow("Cursor Glide Pacing:", self.pacing_combo)

        self.avatar_cb = QCheckBox("Live 3D Low-Poly Ultron Sentinel Avatar (tracks mouse & speaks)")
        self.avatar_cb.setChecked(settings.avatar_3d_enabled)
        form_hw.addRow("3D Avatar:", self.avatar_cb)

        self.chatter_cb = QCheckBox("Ambient Hacker News (YC) & Niche Engineering Chatter")
        self.chatter_cb.setChecked(settings.ambient_chatter_enabled)
        form_hw.addRow("Niche Chatter:", self.chatter_cb)

        ch_row = QHBoxLayout()
        self.chatter_slider = QSlider(Qt.Orientation.Horizontal)
        self.chatter_slider.setRange(25, 300)
        self.chatter_slider.setSingleStep(5)
        self.chatter_slider.setValue(max(25, min(300, settings.ambient_chatter_interval_s)))
        self.chatter_lbl = QLabel(f"{self.chatter_slider.value()}s")
        self.chatter_slider.valueChanged.connect(lambda v: self.chatter_lbl.setText(f"{v}s"))
        ch_row.addWidget(self.chatter_slider, 1)
        ch_row.addWidget(self.chatter_lbl)
        form_hw.addRow("Chatter Interval:", ch_row)
        tabs.addTab(tab_hw, "Audio & Display")

        # --- Tab 4: Local AI, Phonon & Updates ---
        tab_loc = QWidget()
        v_loc = QVBoxLayout(tab_loc)

        tts_box = QGroupBox("Local Offline TTS (Phonon / SAPI)")
        tts_form = QFormLayout(tts_box)
        self.local_tts_combo = QComboBox()
        self.local_tts_combo.addItem("Gradium Phonon (Local Quantized 24 kHz)", "phonon")
        self.local_tts_combo.addItem("Windows SAPI (Instant Offline)", "sapi")
        self.local_tts_combo.setCurrentIndex(max(0, self.local_tts_combo.findData(settings.local_tts_engine)))
        tts_form.addRow("Local Voice Engine:", self.local_tts_combo)

        self.phonon_combo = QComboBox()
        self.phonon_combo.setEditable(True)
        self.phonon_combo.addItems(PHONON_MODELS)
        self.phonon_combo.setCurrentText(settings.phonon_model)
        tts_form.addRow("Phonon Model:", self.phonon_combo)

        pq_row = QHBoxLayout()
        self.phonon_quant_combo = QComboBox()
        self.phonon_quant_combo.addItems(PHONON_QUANTS)
        self.phonon_quant_combo.setCurrentText(settings.phonon_quant)
        self.phonon_voice_combo = QComboBox()
        self.phonon_voice_combo.setEditable(True)
        self.phonon_voice_combo.addItems(PHONON_VOICES)
        self.phonon_voice_combo.setCurrentText(settings.phonon_voice)
        pq_row.addWidget(self.phonon_quant_combo)
        pq_row.addWidget(QLabel("Voice:"))
        pq_row.addWidget(self.phonon_voice_combo, 1)
        tts_form.addRow("Quant / Voice:", pq_row)

        vp_row = QHBoxLayout()
        self.phonon_voice_edit = QLineEdit(settings.phonon_voice_path)
        self.phonon_voice_edit.setPlaceholderText("Optional custom Gradium Studio .voice file (6.8M / 13M)...")
        browse_btn = QPushButton("Browse")
        browse_btn.clicked.connect(self._browse_phonon_voice)
        vp_row.addWidget(self.phonon_voice_edit, 1)
        vp_row.addWidget(browse_btn)
        tts_form.addRow("Custom Voice File:", vp_row)

        self.hf_token_edit = QLineEdit(secrets.get("HF_TOKEN"))
        self.hf_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.hf_token_edit.setPlaceholderText("Optional Hugging Face token for gated Phonon models...")
        tts_form.addRow("HF_TOKEN:", self.hf_token_edit)

        self.test_local_tts_btn = QPushButton("Test Local Ultron TTS")
        self.test_local_tts_btn.clicked.connect(self._on_test_local_tts)
        tts_form.addRow("Preview:", self.test_local_tts_btn)
        v_loc.addWidget(tts_box)

        ol_box = QGroupBox("Hybrid Gemini Text & Local Ollama Brain")
        ol_form = QFormLayout(ol_box)
        self.brain_mode_combo = QComboBox()
        self.brain_mode_combo.addItem("Hybrid (Gemini Text+Vision + Local Phonon Voice)", "hybrid")
        self.brain_mode_combo.addItem("Auto (Cloud Live + Ollama Fallback)", "auto")
        self.brain_mode_combo.addItem("Cloud Live Only (Gemini Live / OpenAI Realtime)", "cloud")
        self.brain_mode_combo.addItem("Local Ollama Offline Mode", "local_ollama")
        self.brain_mode_combo.setCurrentIndex(max(0, self.brain_mode_combo.findData(settings.brain_mode)))
        ol_form.addRow("Brain Routing:", self.brain_mode_combo)

        self.gemini_text_combo = QComboBox()
        self.gemini_text_combo.setEditable(True)
        self.gemini_text_combo.addItems(GEMINI_TEXT_MODELS)
        self.gemini_text_combo.setCurrentText(settings.gemini_text_model)
        ol_form.addRow("Gemini Text Model:", self.gemini_text_combo)

        self.ollama_url_edit = QLineEdit(settings.ollama_url)
        ol_form.addRow("Ollama URL:", self.ollama_url_edit)

        ol_row = QHBoxLayout()
        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.setEditable(True)
        self.ollama_model_combo.addItem(settings.ollama_model)
        self.ollama_model_combo.setCurrentText(settings.ollama_model)
        refresh_ol_btn = QPushButton("Refresh Models")
        refresh_ol_btn.clicked.connect(self._refresh_ollama_models)
        ol_row.addWidget(self.ollama_model_combo, 1)
        ol_row.addWidget(refresh_ol_btn)
        ol_form.addRow("Ollama Model:", ol_row)
        v_loc.addWidget(ol_box)

        upd_box = QGroupBox("Upstream Freefall Watcher (walidboulanouar/freefall)")
        upd_lay = QVBoxLayout(upd_box)
        self.upd_status_lbl = QLabel("Check GitHub for official Windows GUI/Drive releases and install directly.")
        self.upd_status_lbl.setWordWrap(True)
        upd_lay.addWidget(self.upd_status_lbl)

        upd_btns = QHBoxLayout()
        self.check_upd_btn = QPushButton("Check for Official Windows Upgrade")
        self.check_upd_btn.clicked.connect(self._on_check_updates)
        self.install_msi_btn = QPushButton("Install Official MSI")
        self.install_msi_btn.setEnabled(False)
        self.install_msi_btn.clicked.connect(self._on_install_msi)
        self.git_fetch_btn = QPushButton("Sync Upstream Git")
        self.git_fetch_btn.clicked.connect(self._on_git_fetch)
        upd_btns.addWidget(self.check_upd_btn)
        upd_btns.addWidget(self.install_msi_btn)
        upd_btns.addWidget(self.git_fetch_btn)
        upd_lay.addLayout(upd_btns)

        self.auto_upd_cb = QCheckBox("Automatically check upstream releases on startup")
        self.auto_upd_cb.setChecked(settings.auto_check_updates)
        upd_lay.addWidget(self.auto_upd_cb)
        v_loc.addWidget(upd_box)

        tabs.addTab(tab_loc, "Local AI, Phonon & Updates")

        # --- Footer ---
        footer = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save & Apply")
        save_btn.setStyleSheet(f"background-color: {t['accent']}; color: #FFFFFF; border: none;")
        save_btn.clicked.connect(self._on_save)
        footer.addStretch(1)
        footer.addWidget(cancel_btn)
        footer.addWidget(save_btn)
        root.addLayout(footer)

    def _sync_provider_fields(self) -> None:
        prov = self.provider_combo.currentData()
        self.model_combo.clear()
        self.voice_combo.clear()
        if prov == "openai-realtime":
            self.model_combo.addItems(OPENAI_REALTIME_MODELS)
            self.model_combo.setCurrentText(self.settings.openai_model)
            self.voice_combo.addItems(OPENAI_VOICES)
            self.voice_combo.setCurrentText(self.settings.openai_voice)
        else:
            self.model_combo.addItems(GEMINI_LIVE_MODELS)
            self.model_combo.setCurrentText(self.settings.gemini_model)
            self.voice_combo.addItems(GEMINI_VOICES)
            self.voice_combo.setCurrentText(self.settings.gemini_voice)

    def _browse_phonon_voice(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select Gradium Studio Voice File", str(repo_root()))
        if path:
            self.phonon_voice_edit.setText(path)

    def _refresh_ollama_models(self) -> None:
        models = list_ollama_models(self.ollama_url_edit.text().strip() or "http://127.0.0.1:11434")
        cur = self.ollama_model_combo.currentText().strip()
        self.ollama_model_combo.clear()
        if models:
            self.ollama_model_combo.addItems(models)
        if cur and self.ollama_model_combo.findText(cur) < 0:
            self.ollama_model_combo.addItem(cur)
        if cur:
            self.ollama_model_combo.setCurrentText(cur)

    def _collect_settings(self) -> AppSettings:
        prov = self.provider_combo.currentData()
        rules = {cat: cb.currentData() for cat, cb in self.rule_combos.items()}
        perm_mode = "turbo" if self.rb_turbo.isChecked() else ("per_action" if self.rb_per.isChecked() else "smart")
        return AppSettings(
            provider=prov,
            gemini_model=self.model_combo.currentText().strip() if prov == "gemini-live" else self.settings.gemini_model,
            gemini_text_model=self.gemini_text_combo.currentText().strip() or "gemini-3.5-flash-lite",
            openai_model=self.model_combo.currentText().strip() if prov == "openai-realtime" else self.settings.openai_model,
            persona=self.persona_combo.currentData(),
            custom_prompt=self.custom_prompt_edit.toPlainText().strip(),
            gemini_voice=self.voice_combo.currentText().strip() if prov == "gemini-live" else self.settings.gemini_voice,
            openai_voice=self.voice_combo.currentText().strip() if prov == "openai-realtime" else self.settings.openai_voice,
            voice_fx=self.fx_combo.currentData(),
            voice_fx_intensity=self.fx_slider.value() / 100.0,
            theme=self.theme_combo.currentData(),
            permission_mode=perm_mode,
            per_action_rules=rules,
            dry_run=self.dry_run_cb.isChecked(),
            user_takeover_pause=self.takeover_cb.isChecked(),
            live_fps=self.fps_slider.value() / 10.0,
            silence_ms=self.sil_slider.value(),
            input_device=self.mic_combo.currentData(),
            output_device=self.spk_combo.currentData(),
            monitor_index=int(self.mon_combo.currentData() or 1),
            hud_x=self.settings.hud_x,
            hud_y=self.settings.hud_y,
            wake_word_enabled=self.wake_cb.isChecked(),
            visual_overlay_enabled=self.overlay_cb.isChecked(),
            smooth_mouse=self.smooth_mouse_cb.isChecked(),
            cursor_pacing=self.pacing_combo.currentData() or "standard",
            som_grounding_enabled=self.som_cb.isChecked(),
            som_overlay_visible=self.settings.som_overlay_visible,
            guide_mode=self.settings.guide_mode,
            privacy_guard_enabled=self.privacy_cb.isChecked(),
            instant_commands_enabled=self.instant_cb.isChecked(),
            avatar_3d_enabled=self.avatar_cb.isChecked(),
            avatar_x=self.settings.avatar_x,
            avatar_y=self.settings.avatar_y,
            ambient_chatter_enabled=self.chatter_cb.isChecked(),
            ambient_chatter_interval_s=int(self.chatter_slider.value()),
            brain_mode=self.brain_mode_combo.currentData(),
            ollama_url=self.ollama_url_edit.text().strip().rstrip("/") or "http://127.0.0.1:11434",
            ollama_model=self.ollama_model_combo.currentText().strip() or "qwen3.5:2b",
            local_tts_engine=self.local_tts_combo.currentData(),
            phonon_model=self.phonon_combo.currentText().strip() or PHONON_MODELS[0],
            phonon_quant=self.phonon_quant_combo.currentText().strip() or "q4_0",
            phonon_voice=self.phonon_voice_combo.currentText().strip() or "Miles",
            phonon_voice_path=self.phonon_voice_edit.text().strip(),
            auto_check_updates=self.auto_upd_cb.isChecked(),
        )

    def _on_test_voice(self) -> None:
        self.secrets.save_keys(self.gemini_key_edit.text(), self.openai_key_edit.text(), self.hf_token_edit.text())
        probe = self._collect_settings()
        self.controller.audio.fx.configure(
            profile=probe.voice_fx,
            intensity=probe.voice_fx_intensity,
        )
        err = self.controller.audio.ensure_output_only()
        if err:
            QMessageBox.warning(self, "Speaker Error", err)
            return
        self.test_fx_btn.setEnabled(False)
        phrase = "All systems are online, awaiting your command."

        def _gen_and_play() -> None:
            clip = generate_test_voice_clip(
                profile=probe.voice_fx,
                intensity=probe.voice_fx_intensity,
                phrase=phrase,
            )
            with self.controller.audio._out_lock:
                self.controller.audio._out_buf.clear()
                self.controller.audio._out_buf.extend(clip)
            QTimer.singleShot(0, lambda: self.test_fx_btn.setEnabled(True))

        threading.Thread(target=_gen_and_play, daemon=True).start()

    def _on_test_local_tts(self) -> None:
        self.secrets.save_keys(hf_token=self.hf_token_edit.text())
        probe = self._collect_settings()
        self.controller.audio.fx.configure(
            profile=probe.voice_fx,
            intensity=probe.voice_fx_intensity,
        )
        err = self.controller.audio.ensure_output_only()
        if err:
            QMessageBox.warning(self, "Speaker Error", err)
            return
        self.test_local_tts_btn.setEnabled(False)
        engine = LocalTTSEngine(probe, self.secrets)

        def _run() -> None:
            notes: list[str] = []
            used = engine.speak_stream(
                "Ultron offline synthesis verified. All systems standing by.",
                on_chunk=self.controller.audio.enqueue_audio,
                on_note=notes.append,
            )

            def _ui() -> None:
                self.test_local_tts_btn.setEnabled(True)
                if notes:
                    QMessageBox.information(self, f"Local TTS ({used})", "\n".join(notes))

            QTimer.singleShot(0, _ui)

        threading.Thread(target=_run, daemon=True).start()

    def _on_test_connection(self) -> None:
        self.secrets.save_keys(self.gemini_key_edit.text(), self.openai_key_edit.text(), self.hf_token_edit.text())
        probe_settings = self._collect_settings()
        self.test_conn_btn.setEnabled(False)
        self.conn_status_lbl.setText("Testing WebSocket handshake...")

        def _run() -> None:
            try:
                ok, msg = self.controller.test_connection_sync(probe_settings, self.secrets)
            except Exception as exc:
                ok, msg = False, str(exc)

            def _ui() -> None:
                self.test_conn_btn.setEnabled(True)
                color = "#34D399" if ok else "#F87171"
                self.conn_status_lbl.setStyleSheet(f"color: {color};")
                self.conn_status_lbl.setText(msg)

            QTimer.singleShot(0, _ui)

        threading.Thread(target=_run, daemon=True).start()

    def _on_check_updates(self) -> None:
        self.check_upd_btn.setEnabled(False)
        self.upd_status_lbl.setText("Checking GitHub walidboulanouar/freefall...")

        def _run() -> None:
            res = check_upstream_release()

            def _ui() -> None:
                self.check_upd_btn.setEnabled(True)
                if not res.get("ok"):
                    self.upd_status_lbl.setText(str(res.get("status")))
                    return
                self._latest_release = res
                grad = "YES — Windows full release!" if res["windows_graduated"] else "Windows still marked preview"
                newer = "Newer version available!" if res["is_newer"] else "Up to date"
                self.upd_status_lbl.setText(f"Latest: {res['tag']} ({newer}) • {grad}")
                self.install_msi_btn.setEnabled(bool(res.get("msi_url") and res.get("sha256sums_url")))

            QTimer.singleShot(0, _ui)

        threading.Thread(target=_run, daemon=True).start()

    def _on_install_msi(self) -> None:
        rel = self._latest_release
        if not rel:
            return
        self.install_msi_btn.setEnabled(False)
        self.upd_status_lbl.setText("Downloading and verifying SHA-256 of Freefall-windows-x64.msi...")

        def _run() -> None:
            try:
                dest = repo_root() / ".cache" / "updates"
                msi = download_and_verify_msi(rel["msi_url"], rel["sha256sums_url"], dest)
                launch_msi_installer(msi)
                msg = f"Verified & launched {msi.name}. Approve UAC to finish upgrade."
            except Exception as exc:
                msg = f"MSI upgrade failed: {exc}"

            def _ui() -> None:
                self.install_msi_btn.setEnabled(True)
                self.upd_status_lbl.setText(msg)

            QTimer.singleShot(0, _ui)

        threading.Thread(target=_run, daemon=True).start()

    def _on_git_fetch(self) -> None:
        self.git_fetch_btn.setEnabled(False)
        self.upd_status_lbl.setText("Fetching upstream commits from GitHub...")

        def _run() -> None:
            try:
                remotes = subprocess.run(
                    ["git", "-C", str(repo_root()), "remote"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                remote_name = "upstream" if "upstream" in (remotes.stdout or "").splitlines() else "origin"
                res = subprocess.run(
                    ["git", "-C", str(repo_root()), "fetch", remote_name],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                msg = f"Upstream git fetched cleanly (git fetch {remote_name})." if res.returncode == 0 else (res.stderr or "git fetch failed")
            except Exception as exc:
                msg = f"git fetch error: {exc}"

            def _ui() -> None:
                self.git_fetch_btn.setEnabled(True)
                self.upd_status_lbl.setText(msg.strip()[:220])

            QTimer.singleShot(0, _ui)

        threading.Thread(target=_run, daemon=True).start()

    def _on_save(self) -> None:
        self.secrets.save_keys(self.gemini_key_edit.text(), self.openai_key_edit.text(), self.hf_token_edit.text())
        new_settings = self._collect_settings()
        new_settings.save(self.secrets.root)
        self.settings = new_settings
        self.accept()


class UltronHUD(QWidget):
    """Floating always-on-top Iron Man JARVIS x Ultron glass HUD."""

    def __init__(
        self,
        settings: AppSettings,
        secrets: SecretsStore,
        controller: LiveController,
        signals: ControllerSignals,
        *,
        overlay: ActionOverlay | None = None,
        avatar: UltronAvatarWindow | None = None,
        tray: QSystemTrayIcon | None = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.secrets = secrets
        self.controller = controller
        self.signals = signals
        self.overlay = overlay
        self.avatar = avatar
        self.tray = tray

        self._drag_pos: QPoint | None = None
        self._collapsed = False
        self._feed_visible = True
        self._live_on = False
        self._muted = False
        self._current_state = "OFFLINE"

        self.setWindowTitle("FREEFALL // ULTRON")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self.card = QFrame()
        self.card.setObjectName("hudCard")
        outer.addWidget(self.card)

        self.card_layout = QVBoxLayout(self.card)
        self.card_layout.setContentsMargins(12, 10, 12, 10)
        self.card_layout.setSpacing(7)

        # --- Header ---
        header = QHBoxLayout()
        header.setSpacing(8)
        self.orb = UltronOrbWidget()
        self.orb.clicked.connect(self._toggle_collapse)
        header.addWidget(self.orb)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.title_lbl = QLabel("FREEFALL // ULTRON")
        self.title_lbl.setStyleSheet("font-size: 13px; font-weight: 800; letter-spacing: 1.2px;")
        self.telemetry_lbl = QLabel("CPU --% • RAM --%")
        self.telemetry_lbl.setStyleSheet("font-size: 10px; color: #94A3B8; font-family: Consolas, monospace;")
        title_col.addWidget(self.title_lbl)
        title_col.addWidget(self.telemetry_lbl)
        header.addLayout(title_col, 1)

        self.state_pill = QLabel("OFFLINE")
        self.state_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_pill.setFixedHeight(26)
        header.addWidget(self.state_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self.collapse_btn = QPushButton("—")
        self.collapse_btn.setFixedSize(26, 26)
        self.collapse_btn.setToolTip("Collapse to Orb")
        self.collapse_btn.clicked.connect(self._toggle_collapse)
        header.addWidget(self.collapse_btn)

        self.settings_btn = QPushButton("CFG")
        self.settings_btn.setFixedSize(36, 26)
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.clicked.connect(self.open_settings)
        header.addWidget(self.settings_btn)

        self.close_btn = QPushButton("×")
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setToolTip("Hide to Tray")
        self.close_btn.clicked.connect(self.hide)
        header.addWidget(self.close_btn)
        self.card_layout.addLayout(header)

        # --- Collapsible Body ---
        self.body_widget = QWidget()
        body = QVBoxLayout(self.body_widget)
        body.setContentsMargins(0, 2, 0, 0)
        body.setSpacing(7)

        # Row 1: Voice & Emergency Stop
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.live_btn = QPushButton("LIVE VOICE")
        self.live_btn.setCheckable(True)
        self.live_btn.clicked.connect(self._on_live_clicked)
        row1.addWidget(self.live_btn, 1)

        self.mute_btn = QPushButton("MUTE")
        self.mute_btn.setCheckable(True)
        self.mute_btn.clicked.connect(self._on_mute_clicked)
        row1.addWidget(self.mute_btn)

        self.ptt_btn = QPushButton("HOLD PTT")
        self.ptt_btn.pressed.connect(lambda: self.controller.set_ptt(True))
        self.ptt_btn.released.connect(lambda: self.controller.set_ptt(False))
        row1.addWidget(self.ptt_btn)

        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setToolTip("Emergency Stop (or press Esc twice anywhere)")
        self.stop_btn.clicked.connect(self.controller.emergency_stop)
        row1.addWidget(self.stop_btn)
        body.addLayout(row1)

        # Row 2: Permission Modes + Dry-Run
        row2 = QHBoxLayout()
        row2.setSpacing(5)
        self.mode_smart_btn = QPushButton("Smart")
        self.mode_per_btn = QPushButton("Per-Action")
        self.mode_turbo_btn = QPushButton("TURBO")
        for b, m in ((self.mode_smart_btn, "smart"), (self.mode_per_btn, "per_action"), (self.mode_turbo_btn, "turbo")):
            b.setCheckable(True)
            b.clicked.connect(lambda _chk=False, mode=m: self._set_permission_mode(mode))
            row2.addWidget(b)

        self.dry_btn = QPushButton("Dry-Run")
        self.dry_btn.setCheckable(True)
        self.dry_btn.clicked.connect(self._on_dry_toggled)
        row2.addWidget(self.dry_btn)
        body.addLayout(row2)

        # Row 3: Wake Word / Cloud-Local / #NUM / GUIDE / Overlay FX / Log
        row3 = QHBoxLayout()
        row3.setSpacing(4)
        self.wake_btn = QPushButton('WAKE "ULTRON"')
        self.wake_btn.setCheckable(True)
        self.wake_btn.clicked.connect(self._on_wake_toggled)
        row3.addWidget(self.wake_btn, 1)

        self.brain_btn = QPushButton("AUTO")
        self.brain_btn.clicked.connect(self._on_cycle_brain_mode)
        row3.addWidget(self.brain_btn)

        self.num_btn = QPushButton("#NUM")
        self.num_btn.setCheckable(True)
        self.num_btn.setToolTip("Show/hide numbered Set-of-Mark UI badges [1..48]")
        self.num_btn.clicked.connect(self._on_num_toggled)
        row3.addWidget(self.num_btn)

        self.guide_btn = QPushButton("GUIDE")
        self.guide_btn.setCheckable(True)
        self.guide_btn.setToolTip("Tutor mode: highlight targets on screen without clicking")
        self.guide_btn.clicked.connect(self._on_guide_toggled)
        row3.addWidget(self.guide_btn)

        self.fx_hud_btn = QPushButton("FX")
        self.fx_hud_btn.setCheckable(True)
        self.fx_hud_btn.setToolTip("Toggle holographic cursor trail & click reticles")
        self.fx_hud_btn.clicked.connect(self._on_overlay_toggled)
        row3.addWidget(self.fx_hud_btn)

        self.avatar_btn = QPushButton("3D")
        self.avatar_btn.setCheckable(True)
        self.avatar_btn.setToolTip("Show/hide live 3D low-poly Ultron sentinel head")
        self.avatar_btn.clicked.connect(self._on_avatar_toggled)
        row3.addWidget(self.avatar_btn)

        self.chat_btn = QPushButton("CHAT")
        self.chat_btn.setCheckable(True)
        self.chat_btn.setToolTip("Toggle autonomous Hacker News & niche fact drops")
        self.chat_btn.clicked.connect(self._on_chat_toggled)
        row3.addWidget(self.chat_btn)

        self.feed_btn = QPushButton("Log")
        self.feed_btn.setCheckable(True)
        self.feed_btn.setChecked(True)
        self.feed_btn.clicked.connect(self._toggle_feed)
        row3.addWidget(self.feed_btn)
        body.addLayout(row3)

        # Quick command input
        cmd_row = QHBoxLayout()
        cmd_row.setSpacing(6)
        self.cmd_input = QLineEdit()
        self.cmd_input.setPlaceholderText("Say 'Ultron' or type a command (Ctrl+Space for Live)...")
        self.cmd_input.returnPressed.connect(self._on_send_text)
        cmd_row.addWidget(self.cmd_input, 1)

        self.send_btn = QPushButton("Send")
        self.send_btn.clicked.connect(self._on_send_text)
        cmd_row.addWidget(self.send_btn)
        body.addLayout(cmd_row)

        # Live transcript & tool log
        self.feed = QTextEdit()
        self.feed.setReadOnly(True)
        self.feed.document().setMaximumBlockCount(200)
        self.feed.setFixedHeight(170)
        body.addWidget(self.feed)

        self.card_layout.addWidget(self.body_widget)
        self.setFixedWidth(460)

        # Signals
        signals.state_changed.connect(self._on_state_changed)
        signals.log_added.connect(self._append_log)
        signals.confirm_requested.connect(self._on_confirm_requested)
        signals.visual_action.connect(self._on_visual_action)
        signals.cursor_trail.connect(self._on_cursor_trail)
        signals.guide_action.connect(self._on_guide_action)
        signals.som_updated.connect(self._on_som_updated)
        signals.settings_synced.connect(self._on_settings_synced)
        signals.avatar_caption.connect(self._on_avatar_caption)
        if self.avatar is not None:
            self.avatar.fact_requested.connect(lambda: self.controller.trigger_niche_drop_now("auto"))
            self.avatar.position_changed.connect(self._on_avatar_moved)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(50)
        self._anim_timer.timeout.connect(self._tick_anim)
        self._anim_timer.start()

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(2000)
        self._telemetry_timer.timeout.connect(self._tick_telemetry)
        self._telemetry_timer.start()
        self._tick_telemetry()

        ptt_sc = QShortcut(QKeySequence("Ctrl+Space"), self)
        ptt_sc.activated.connect(lambda: self.live_btn.click())

        self._apply_theme_and_controls()
        if settings.hud_x is not None and settings.hud_y is not None:
            self.move(settings.hud_x, settings.hud_y)
        else:
            screen = QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                self.move(geo.right() - 480, geo.top() + 24)

        self._append_log(
            "system",
            "FREEFALL // ULTRON v2.0 online. Say 'Ultron' hands-free, or click LIVE VOICE / CFG.",
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        try:
            import ctypes
            import sys

            if sys.platform == "win32":
                # Exclude the floating HUD from screenshots (same as DeskDive).
                ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x11)
        except Exception:
            pass

    def _apply_theme_and_controls(self) -> None:
        t = THEMES.get(self.settings.theme, THEMES["ultron"])
        self.title_lbl.setText(f"FREEFALL // {t['name']}")
        self.card.setStyleSheet(
            f"""
            QFrame#hudCard {{
                background-color: {t['bg']};
                border: 1px solid {t['border']};
                border-radius: 14px;
            }}
            QLabel {{ color: {t['text']}; }}
            QLineEdit {{
                background-color: #090B11;
                color: {t['text']};
                border: 1px solid #2A3244;
                border-radius: 7px;
                padding: 6px 10px;
            }}
            QTextEdit {{
                background-color: #090B11;
                color: #D7DFEE;
                border: 1px solid #202636;
                border-radius: 8px;
                padding: 6px;
                font-size: 11px;
            }}
            QPushButton {{
                background-color: {t['panel']};
                color: {t['text']};
                border: 1px solid #2E364A;
                border-radius: 7px;
                padding: 5px 9px;
                font-weight: 600;
                font-size: 11px;
            }}
            QPushButton:hover {{ border-color: {t['accent']}; }}
            """
        )
        self.stop_btn.setStyleSheet(
            "background-color: #7F1D1D; color: #FFFFFF; border: 1px solid #EF4444; border-radius: 7px; padding: 6px 10px; font-weight: 800;"
        )
        self._sync_mode_buttons()
        self._sync_live_button()
        self._on_state_changed(self._current_state)
        if self.tray is not None:
            self.tray.setIcon(build_tray_icon(self.settings.theme))

    def _sync_mode_buttons(self) -> None:
        t = THEMES.get(self.settings.theme, THEMES["ultron"])
        m = self.settings.permission_mode
        for btn, key in ((self.mode_smart_btn, "smart"), (self.mode_per_btn, "per_action"), (self.mode_turbo_btn, "turbo")):
            active = m == key
            btn.setChecked(active)
            if active and key == "turbo":
                btn.setStyleSheet(
                    "background-color: #991B1B; color: #FEF08A; border: 1px solid #F59E0B; border-radius: 7px; padding: 5px 9px; font-weight: 800;"
                )
            elif active:
                btn.setStyleSheet(
                    f"background-color: {t['accent']}; color: #FFFFFF; border: none; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
                )
            else:
                btn.setStyleSheet("")

        self.dry_btn.setChecked(self.settings.dry_run)
        self.dry_btn.setStyleSheet(
            "background-color: #1E3A8A; color: #DBEAFE; border: 1px solid #60A5FA; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
            if self.settings.dry_run
            else ""
        )

        self.wake_btn.setChecked(self.settings.wake_word_enabled)
        self.wake_btn.setStyleSheet(
            f"background-color: #1B2B24; color: #6EE7B7; border: 1px solid #10B981; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
            if self.settings.wake_word_enabled
            else ""
        )

        bm = self.settings.brain_mode
        if bm == "hybrid":
            tts_tag = {"phonon": "PHONON", "sapi": "SAPI"}.get(
                self.settings.local_tts_engine, "LOCAL"
            )
            self.brain_btn.setText(f"HYBRID ({tts_tag})")
            self.brain_btn.setStyleSheet(
                "background-color: #064E3B; color: #6EE7B7; border: 1px solid #10B981; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
            )
        elif bm == "local_ollama":
            self.brain_btn.setText("LOCAL (OLLAMA)")
            self.brain_btn.setStyleSheet(
                "background-color: #312E81; color: #E0E7FF; border: 1px solid #818CF8; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
            )
        elif bm == "auto":
            self.brain_btn.setText("AUTO")
            self.brain_btn.setStyleSheet(
                f"background-color: {t['panel']}; color: #FDE68A; border: 1px solid #F59E0B; border-radius: 7px; padding: 5px 9px; font-weight: 700;"
            )
        else:
            self.brain_btn.setText("GEMINI LIVE")
            self.brain_btn.setStyleSheet("")

        self.fx_hud_btn.setChecked(self.settings.visual_overlay_enabled)
        self.fx_hud_btn.setStyleSheet(
            f"background-color: {t['panel']}; color: {t['accent_alt']}; border: 1px solid {t['accent_alt']}; border-radius: 7px; padding: 5px 8px; font-weight: 700;"
            if self.settings.visual_overlay_enabled
            else ""
        )

        self.num_btn.setChecked(self.settings.som_overlay_visible)
        self.num_btn.setStyleSheet(
            "background-color: #1E3A8A; color: #93C5FD; border: 1px solid #3B82F6; border-radius: 7px; padding: 5px 8px; font-weight: 700;"
            if self.settings.som_overlay_visible
            else ""
        )

        self.guide_btn.setChecked(self.settings.guide_mode)
        self.guide_btn.setStyleSheet(
            "background-color: #064E3B; color: #6EE7B7; border: 1px solid #10B981; border-radius: 7px; padding: 5px 8px; font-weight: 700;"
            if self.settings.guide_mode
            else ""
        )

        self.avatar_btn.setChecked(self.settings.avatar_3d_enabled)
        self.avatar_btn.setStyleSheet(
            f"background-color: #2B1018; color: {t['accent']}; border: 1px solid {t['accent']}; border-radius: 7px; padding: 5px 7px; font-weight: 700;"
            if self.settings.avatar_3d_enabled
            else ""
        )

        self.chat_btn.setChecked(self.settings.ambient_chatter_enabled)
        self.chat_btn.setStyleSheet(
            "background-color: #1E1B4B; color: #C4B5FD; border: 1px solid #8B5CF6; border-radius: 7px; padding: 5px 7px; font-weight: 700;"
            if self.settings.ambient_chatter_enabled
            else ""
        )

    def _sync_live_button(self) -> None:
        t = THEMES.get(self.settings.theme, THEMES["ultron"])
        self.live_btn.setChecked(self._live_on)
        if self._live_on:
            self.live_btn.setText("LIVE ON")
            self.live_btn.setStyleSheet(
                f"background-color: {t['accent']}; color: #FFFFFF; border: none; border-radius: 7px; padding: 6px 10px; font-weight: 800;"
            )
        else:
            self.live_btn.setText("LIVE VOICE")
            self.live_btn.setStyleSheet("")

    def _tick_anim(self) -> None:
        lvl = max(self.controller.audio.input_rms, self.controller.audio.output_rms)
        self.orb.set_visual(level=lvl, state=self._current_state, theme=self.settings.theme)
        if self.avatar is not None and self.avatar.isVisible():
            self.avatar.update_live_state(
                output_rms=self.controller.audio.output_rms,
                input_rms=self.controller.audio.input_rms,
                state=self._current_state,
                theme=self.settings.theme,
            )

    def _tick_telemetry(self) -> None:
        try:
            st = get_system_status()
            bat = f" • BAT {int(st['battery_percent'])}%" if st.get("battery_percent") is not None else ""
            self.telemetry_lbl.setText(f"CPU {int(st['cpu_percent'])}% • RAM {int(st['ram_percent'])}%{bat}")
        except Exception:
            pass

    def _on_live_clicked(self, checked: bool) -> None:
        self._live_on = checked
        if not checked:
            self._muted = False
            self.mute_btn.setChecked(False)
        self._sync_live_button()
        self.controller.set_live_voice(checked)

    def _on_mute_clicked(self, checked: bool) -> None:
        self._muted = checked
        self.mute_btn.setText("UNMUTE" if checked else "MUTE")
        self.controller.set_muted(checked)

    def _set_permission_mode(self, mode: str) -> None:
        self.settings.permission_mode = mode
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()
        if mode == "turbo":
            self._append_log("system", "TURBO MODE ENABLED — Full autonomous control active (Esc ×2 still stops anytime).")
        else:
            self._append_log("system", f"Permission mode set to {mode.upper()}.")

    def _on_dry_toggled(self, checked: bool) -> None:
        self.settings.dry_run = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()
        self._append_log("system", f"Dry-Run {'enabled' if checked else 'disabled'}.")

    def _on_wake_toggled(self, checked: bool) -> None:
        self.settings.wake_word_enabled = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()

    def _on_cycle_brain_mode(self) -> None:
        order = ("hybrid", "auto", "cloud", "local_ollama")
        cur = self.settings.brain_mode
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "hybrid"
        self.settings.brain_mode = nxt
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()
        self._append_log("system", f"Brain routing switched to {nxt.upper()}.")

    def _on_overlay_toggled(self, checked: bool) -> None:
        self.settings.visual_overlay_enabled = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()

    def _on_avatar_toggled(self, checked: bool) -> None:
        self.settings.avatar_3d_enabled = checked
        self.settings.save(self.secrets.root)
        if self.avatar is not None:
            self.avatar.setVisible(checked)
        self._sync_mode_buttons()

    def _on_chat_toggled(self, checked: bool) -> None:
        self.settings.ambient_chatter_enabled = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()
        self._append_log("system", "Ambient Hacker News & niche chatter ON." if checked else "Ambient chatter paused.")

    def _on_avatar_caption(self, text: str) -> None:
        if self.avatar is not None:
            self.avatar.set_caption(text)

    def _on_avatar_moved(self, x: int, y: int) -> None:
        self.settings.avatar_x = int(x)
        self.settings.avatar_y = int(y)
        self.settings.save(self.secrets.root)

    def _on_num_toggled(self, checked: bool) -> None:
        self.settings.som_overlay_visible = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        if self.overlay is not None:
            self.overlay.set_som_visible(checked)
            if checked:
                threading.Thread(
                    target=lambda: self.controller.executor.capture_annotated_frame(1280, 75, annotate_som=True, refresh_uia=True),
                    name="freefall-som-refresh",
                    daemon=True,
                ).start()
        self._sync_mode_buttons()

    def _on_guide_toggled(self, checked: bool) -> None:
        self.settings.guide_mode = checked
        self.settings.save(self.secrets.root)
        self.controller.apply_settings(self.settings)
        self._sync_mode_buttons()
        self._append_log("system", "GUIDE mode active (highlight only)." if checked else "DRIVE mode active.")

    def _on_settings_synced(self, new_settings: AppSettings) -> None:
        self.settings = new_settings
        if self.overlay is not None:
            self.overlay.set_som_visible(self.settings.som_overlay_visible)
        self._sync_mode_buttons()

    def _toggle_feed(self, checked: bool) -> None:
        self._feed_visible = checked
        self.feed.setVisible(checked)
        self.adjustSize()

    def _toggle_collapse(self) -> None:
        self._collapsed = not self._collapsed
        self.body_widget.setVisible(not self._collapsed)
        self.collapse_btn.setText("+" if self._collapsed else "—")
        self.setFixedWidth(265 if self._collapsed else 460)
        self.adjustSize()

    def _on_send_text(self) -> None:
        txt = self.cmd_input.text().strip()
        if not txt:
            return
        self.cmd_input.clear()
        self.controller.send_text(txt)

    def _on_visual_action(self, px: float, py: float, label: str) -> None:
        if self.overlay is not None and self.settings.visual_overlay_enabled:
            self.overlay.show_action(px, py, label, theme=self.settings.theme)

    def _on_cursor_trail(self, px: float, py: float) -> None:
        if self.overlay is not None and self.settings.visual_overlay_enabled:
            self.overlay.update_cursor_trail(px, py, theme=self.settings.theme)

    def _on_guide_action(self, px: float, py: float, label: str, kind: str) -> None:
        if self.overlay is not None:
            self.overlay.show_guide(px, py, label, kind=kind, theme=self.settings.theme)

    def _on_som_updated(self, elements: object, geom: object) -> None:
        if self.overlay is not None:
            self.overlay.update_som_elements(list(elements), geom)  # type: ignore[arg-type]

    def _on_state_changed(self, state: str) -> None:
        self._current_state = state
        if state in {"OFFLINE", "ERROR", "STOPPED"} and self._live_on:
            self._live_on = False
            self._sync_live_button()
        t = THEMES.get(self.settings.theme, THEMES["ultron"])
        bg, fg = "#1F2937", "#CBD5E1"
        if state == "LISTENING":
            bg, fg = t["accent"], "#FFFFFF"
        elif state == "SPEAKING":
            bg, fg = t["accent_alt"], "#FFFFFF"
        elif state in {"THINKING", "ACTING", "CONNECTING"}:
            bg, fg = "#7C3AED", "#F5F3FF"
        elif state in {"STOPPED", "ERROR"}:
            bg, fg = "#991B1B", "#FEE2E2"
        self.state_pill.setText(state)
        self.state_pill.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 9px; padding: 3px 9px; font-size: 10px; font-weight: 800;"
        )
        active_anim = state in {"LISTENING", "SPEAKING", "THINKING", "ACTING", "CONNECTING"}
        target_ms = 16 if active_anim else 50
        if self._anim_timer.interval() != target_ms:
            self._anim_timer.setInterval(target_ms)

    def _append_log(self, role: str, text: str) -> None:
        safe = html.escape(text)
        ts = time.strftime("%H:%M:%S")
        colors = {
            "user": ("YOU", "#60A5FA"),
            "assistant": (self.settings.persona.upper(), THEMES.get(self.settings.theme, THEMES["ultron"])["accent"]),
            "tool": ("EXEC", "#FBBF24"),
            "tool_result": ("DONE", "#34D399"),
            "error": ("ERR", "#F87171"),
            "system": ("SYS", "#94A3B8"),
        }
        tag, color = colors.get(role, ("LOG", "#CBD5E1"))
        self.feed.append(
            f'<span style="color:#64748B;">[{ts}]</span> '
            f'<b style="color:{color};">{tag}:</b> '
            f'<span style="color:#E2E8F0;">{safe}</span>'
        )
        sb = self.feed.verticalScrollBar()
        sb.setValue(sb.maximum())
        if role == "assistant" and self.avatar is not None:
            self.avatar.set_caption(text)

    def _on_confirm_requested(self, req_id: str, category: str, title: str, detail: str) -> None:
        dlg = ConfirmationDialog(category, title, detail, theme=self.settings.theme, parent=self)
        approved = dlg.exec() == QDialog.DialogCode.Accepted
        self.controller.resolve_confirmation(req_id, approved, always_category=dlg.always_allow_category)
        if dlg.always_allow_category:
            self.settings = self.controller.settings
            self._sync_mode_buttons()
            self._append_log("system", f"Updated rule: {dlg.always_allow_category} -> Always Allow.")

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.settings, self.secrets, self.controller, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.settings = dlg.settings
            self.controller.apply_settings(self.settings)
            if self.avatar is not None:
                self.avatar.setVisible(self.settings.avatar_3d_enabled)
            self._apply_theme_and_controls()
            self._append_log("system", "Settings saved and applied.")

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_pos is not None:
            self._drag_pos = None
            self.settings.hud_x = self.x()
            self.settings.hud_y = self.y()
            self.settings.save(self.secrets.root)
        super().mouseReleaseEvent(event)


def run_app(*, smoke_check: bool = False) -> int:
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)

    secrets = SecretsStore()
    settings = AppSettings.load(secrets.root)
    signals = ControllerSignals()

    controller = LiveController(
        settings,
        secrets,
        on_state=signals.state_changed.emit,
        on_log=signals.log_added.emit,
        on_confirm=signals.confirm_requested.emit,
        on_visual_action=signals.visual_action.emit,
        on_cursor_trail=signals.cursor_trail.emit,
        on_guide_action=signals.guide_action.emit,
        on_som_updated=signals.som_updated.emit,
        on_settings_sync=signals.settings_synced.emit,
        on_avatar_caption=signals.avatar_caption.emit,
    )

    overlay = ActionOverlay()
    avatar = UltronAvatarWindow()
    if settings.avatar_x is not None and settings.avatar_y is not None:
        avatar.move(settings.avatar_x, settings.avatar_y)
    else:
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            avatar.move(geo.right() - 270, geo.bottom() - 350)
    tray = QSystemTrayIcon(build_tray_icon(settings.theme))
    hud = UltronHUD(settings, secrets, controller, signals, overlay=overlay, avatar=avatar, tray=tray)

    if smoke_check:
        dlg = SettingsDialog(settings, secrets, controller)
        cdlg = ConfirmationDialog("shell_write", "Smoke Check", "echo ok", theme=settings.theme)
        overlay.show_action(100.0, 100.0, "SMOKE", theme=settings.theme)
        avatar.set_caption("[HN] Smoke check caption active.")
        avatar.update_live_state(output_rms=0.6, input_rms=0.1, state="SPEAKING", theme=settings.theme)
        avatar.close()
        overlay.close()
        dlg.close()
        cdlg.close()
        hud.close()
        return 0

    menu = QMenu()
    act_show = QAction("Show / Hide HUD", menu)
    act_show.triggered.connect(lambda: hud.setVisible(not hud.isVisible()))
    act_settings = QAction("Settings...", menu)
    act_settings.triggered.connect(hud.open_settings)
    act_stop = QAction("Emergency Stop (Esc ×2)", menu)
    act_stop.triggered.connect(controller.emergency_stop)
    act_quit = QAction("Quit Freefall", menu)
    act_quit.triggered.connect(app.quit)

    menu.addAction(act_show)
    menu.addAction(act_settings)
    menu.addAction(act_stop)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: hud.setVisible(not hud.isVisible())
        if reason == QSystemTrayIcon.ActivationReason.Trigger
        else None
    )
    tray.show()

    controller.start()
    hud.show()
    if settings.avatar_3d_enabled:
        avatar.show()

    if settings.auto_check_updates:
        def _bg_update_check() -> None:
            res = check_upstream_release()
            if res.get("ok") and (res.get("is_newer") or res.get("windows_graduated")):
                grad = "Windows full release detected!" if res.get("windows_graduated") else "New preview available."
                signals.log_added.emit(
                    "system",
                    f"Upstream Freefall {res.get('tag')} found ({grad}) — Open Settings > Local AI, Phonon & Updates to install.",
                )

        threading.Thread(target=_bg_update_check, name="freefall-upd-check", daemon=True).start()

    try:
        return app.exec()
    finally:
        controller.shutdown()
        avatar.close()
        overlay.close()
        tray.hide()
