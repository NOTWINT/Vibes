"""Apple x Samsung 'Liquid Now Island' with 60 FPS spring morphing, 4-tab Now Bar drawer, and live Pulse telemetry."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import math
from pathlib import Path
import sys
import threading
from typing import Any, Callable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from vibes.models import PillState
from vibes.overlay.file_shelf import FileShelfModel, start_outgoing_file_drag
from vibes.overlay.theme_tokens import BG_ELEVATED, BG_OBSIDIAN, BORDER_SPECULAR, TEXT_MUTED, TEXT_PRIMARY

_GWL_EXSTYLE = -20
_WS_EX_NOACTIVATE = 0x08000000


@dataclass
class IslandGeometry:
    width: int
    height: int
    radius: int
    has_satellite: bool = False
    satellite_size: int = 38
    satellite_gap: int = 8

    @property
    def total_width(self) -> int:
        if self.has_satellite:
            return self.width + self.satellite_gap + self.satellite_size
        return self.width


def compute_island_geometry_target(
    island_mode: str,
    has_secondary: bool = False,
    now_bar: bool = False,
) -> IslandGeometry:
    """Compute target (width, height, radius, satellite) for the fluid Apple x Samsung Island states."""
    if island_mode == "drop_shelf":
        return IslandGeometry(width=430, height=136, radius=28, has_satellite=False)
    if island_mode == "clip_chip":
        return IslandGeometry(width=340, height=44, radius=22, has_satellite=False)
    if island_mode == "expanded":
        if now_bar:
            return IslandGeometry(width=420, height=184, radius=28, has_satellite=False)
        return IslandGeometry(width=420, height=172, radius=32, has_satellite=False)
    if island_mode == "banner":
        w = 360 if now_bar else 350
        return IslandGeometry(width=w, height=54, radius=27, has_satellite=False)
    if island_mode == "live":
        w = 280 if now_bar else 272
        return IslandGeometry(width=w, height=38, radius=19, has_satellite=has_secondary)
    w = 160 if now_bar else 156
    return IslandGeometry(width=w, height=34, radius=17, has_satellite=has_secondary)


class _ShelfChipButton(QPushButton):
    def __init__(self, file_path: Path, parent: QWidget | None = None) -> None:
        fm = QFontMetrics(QFont("Segoe UI", 10))
        elided = fm.elidedText(file_path.name, Qt.TextElideMode.ElideRight, 96)
        super().__init__(elided, parent)
        self.file_path = file_path
        self._press_pos: QPoint | None = None
        self.setToolTip(f"Drag out: {file_path}")
        self.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,14); color: #E2E8F0; border: 0; "
            "border-radius: 8px; padding: 4px 8px; font-size: 10px; }"
            "QPushButton:hover { background: rgba(56,189,248,45); }"
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is not None and (event.position().toPoint() - self._press_pos).manhattanLength() > 8:
            self._press_pos = None
            start_outgoing_file_drag(self, self.file_path)
            return
        super().mouseMoveEvent(event)


class LiquidIslandMixin:
    """Mixin / helper methods providing Liquid Island formatting helpers."""

    @staticmethod
    def _format_mmss(seconds: float) -> str:
        s = max(0, int(round(seconds)))
        m, rem = divmod(s, 60)
        return f"{m}:{rem:02d}"


class LiquidIslandController(QWidget):
    """Standalone Apple x Samsung Liquid Now Island window (top-center y=8px, WS_EX_NOACTIVATE)."""

    media_prev_requested = Signal()
    media_play_pause_requested = Signal()
    media_next_requested = Signal()
    quick_action_requested = Signal(str)     # toggle_quiet | snip_solve | live_captions | pin_window | domain | atlas
    volume_step_requested = Signal(int)      # +4 or -4
    file_dropped_action = Signal(str, list)  # holocron | summarize | pin, list[str]
    app_volume_changed = Signal(str, int)    # app_name, 0..100
    app_mute_toggled = Signal(str)           # app_name
    timer_spare_requested = Signal()
    clipboard_chip_action_requested = Signal(str)
    _telemetry_fetched = Signal(dict)

    TAB_NAMES: tuple[str, ...] = ("Media", "Quick", "Shelf", "Pulse")

    def __init__(
        self,
        hover_expand_enabled: bool = True,
        file_shelf_enabled: bool = True,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAcceptDrops(bool(file_shelf_enabled))
        self.setMouseTracking(True)

        self.hover_expand_enabled = hover_expand_enabled
        self.file_shelf_enabled = file_shelf_enabled
        self.shelf = FileShelfModel(max_items=6)

        self._state = PillState.IDLE
        self._island_mode = "compact"  # compact | live | expanded | banner | drop_shelf
        self._accent = QColor("#38BDF8")
        self._media_accent = QColor("#38BDF8")
        self._persona_name = "Karen"
        self._instant_kill = False
        self._workshop_live = False
        self._captions_live = False
        self._quiet_mode = True
        self._drawer_pinned = False
        self._timer_text = ""
        self._active_tab_idx = 0

        # Live Media State
        self._media_title = ""
        self._media_artist = ""
        self._media_playing = False
        self._album_pixmap = QPixmap()
        self._pos_sec = 0.0
        self._dur_sec = 0.0

        # Active App Mix State
        self._mix_app_name = "Master"
        self._mix_app_vol = 80
        self._mix_app_muted = False

        # Live Pulse Telemetry
        self._cpu_pct = 0.0
        self._ram_pct = 0.0
        self._vram_pct: float | None = None
        self._c_free_gb = 0.0
        self._bridge_linked = False
        self._active_timers: list[Any] = []
        self._telemetry_provider: Callable[[], dict[str, Any]] | None = None
        self._telemetry_busy = False
        self._telemetry_fetched.connect(self._on_telemetry_fetched)

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(2000)
        self._telemetry_timer.timeout.connect(self._on_telemetry_tick)

        # Transient Banner & Clipboard Chip State
        self._banner_title = ""
        self._banner_subtitle = ""
        self._banner_icon = "✦"
        self._clip_chip_label = ""
        self._clip_chip_preview = ""
        self._clip_chip_cmd = ""

        # Inline Volume Flash
        self._vol_flash_pct: int | None = None
        self._vol_flash_timer = QTimer(self)
        self._vol_flash_timer.setSingleShot(True)
        self._vol_flash_timer.timeout.connect(self._clear_vol_flash)

        # Spectrum / Wave phase & glow
        self._phase = 0.0
        self._bars = [0.15] * 8
        self._rms = 0.0
        self._morph_progress = 1.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_visuals)
        self._anim_timer.start()

        # 60 FPS Spring/Overshoot Morph Animation (300ms)
        self._cur_w = 160.0
        self._cur_h = 34.0
        self._cur_r = 17.0
        self._start_geo = (160.0, 34.0, 17.0)
        self._target_geo = compute_island_geometry_target("compact", now_bar=True)
        self._morph_anim = QVariantAnimation(self)
        self._morph_anim.setDuration(300)
        self._morph_anim.valueChanged.connect(self._on_morph_step)

        # Hover expand/collapse timers
        self._hover_open_timer = QTimer(self)
        self._hover_open_timer.setSingleShot(True)
        self._hover_open_timer.setInterval(220)
        self._hover_open_timer.timeout.connect(lambda: self.set_expanded(True))

        self._hover_close_timer = QTimer(self)
        self._hover_close_timer.setSingleShot(True)
        self._hover_close_timer.setInterval(450)
        self._hover_close_timer.timeout.connect(self._auto_collapse_if_unpinned)

        self._banner_timer = QTimer(self)
        self._banner_timer.setSingleShot(True)
        self._banner_timer.timeout.connect(self._end_banner)

        self._deck_buttons: dict[str, QPushButton] = {}
        self._tab_buttons: list[QPushButton] = []

        self._build_drawer_widgets()
        self._build_drop_shelf_widgets()
        self._build_clip_chip_widgets()
        self._reposition_centered(160, 34)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if sys.platform == "win32":
            try:
                hwnd = int(self.winId())
                user32 = ctypes.windll.user32
                ex_style = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
                if not (ex_style & _WS_EX_NOACTIVATE):
                    user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex_style | _WS_EX_NOACTIVATE)
            except Exception:
                pass

    def _build_drawer_widgets(self) -> None:
        self._drawer = QWidget(self)
        self._drawer.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QVBoxLayout(self._drawer)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        # Top Segmented Mini-Tab Bar + Pin
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self._tab_buttons.clear()
        for idx, name in enumerate(self.TAB_NAMES):
            tb = QPushButton(name)
            tb.setCursor(Qt.CursorShape.PointingHandCursor)
            tb.clicked.connect(lambda _c=False, i=idx: self.set_active_tab(i))
            self._tab_buttons.append(tb)
            top_bar.addWidget(tb)

        top_bar.addStretch()
        self._btn_pin_drawer = QPushButton("📌")
        self._btn_pin_drawer.setCheckable(True)
        self._btn_pin_drawer.setFixedSize(24, 22)
        self._btn_pin_drawer.setToolTip("Pin drawer open")
        self._btn_pin_drawer.clicked.connect(self._toggle_drawer_pin)
        self._btn_pin_drawer.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,12); color: #94A3B8; border: 0; border-radius: 8px; font-size: 11px; }"
            "QPushButton:checked { background: rgba(56,189,248,65); color: #F8FAFC; }"
        )
        top_bar.addWidget(self._btn_pin_drawer)
        lay.addLayout(top_bar)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_tab_media())
        self._stack.addWidget(self._build_tab_quick_deck())
        self._stack.addWidget(self._build_tab_file_shelf())
        self._stack.addWidget(self._build_tab_live_pulse())
        lay.addWidget(self._stack, 1)

        self._update_tab_styles()
        self._drawer.hide()

    def _build_tab_media(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)

        media_row = QHBoxLayout()
        media_row.setSpacing(10)
        self._lbl_art = QLabel("♪")
        self._lbl_art.setFixedSize(52, 52)
        self._lbl_art.setAlignment(Qt.AlignCenter)
        self._lbl_art.setStyleSheet(
            "background: rgba(255,255,255,10); color: #38BDF8; border-radius: 12px; font-size: 18px;"
        )

        meta_col = QVBoxLayout()
        meta_col.setSpacing(3)
        self._lbl_track = QLabel("No media playing")
        self._lbl_track.setStyleSheet("color: #F8FAFC; font-weight: 700; font-size: 12px;")
        self._lbl_artist = QLabel("Vibes Suit OS")
        self._lbl_artist.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self._media_progress = QProgressBar()
        self._media_progress.setRange(0, 1000)
        self._media_progress.setValue(0)
        self._media_progress.setTextVisible(False)
        self._media_progress.setFixedHeight(4)
        self._media_progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,22); border: 0; border-radius: 2px; }"
            "QProgressBar::chunk { background: #38BDF8; border-radius: 2px; }"
        )
        self._lbl_time = QLabel("0:00 / 0:00")
        self._lbl_time.setStyleSheet("color: #64748B; font-size: 10px;")
        meta_col.addWidget(self._lbl_track)
        meta_col.addWidget(self._lbl_artist)
        meta_col.addWidget(self._media_progress)
        meta_col.addWidget(self._lbl_time)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(4)
        for icon, sig in (("⏮", self.media_prev_requested), ("⏯", self.media_play_pause_requested), ("⏭", self.media_next_requested)):
            b = QPushButton(icon)
            b.setFixedSize(28, 28)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,16); color: #F8FAFC; border: 0; border-radius: 14px; font-size: 12px; }"
                "QPushButton:hover { background: rgba(255,255,255,34); }"
            )
            b.clicked.connect(sig.emit)
            ctrl_row.addWidget(b)

        media_row.addWidget(self._lbl_art)
        media_row.addLayout(meta_col, 1)
        media_row.addLayout(ctrl_row)
        v.addLayout(media_row)

        # Compact Active App Mix Strip
        mix_row = QHBoxLayout()
        mix_row.setSpacing(8)
        self._lbl_mix_app = QLabel("Master")
        self._lbl_mix_app.setStyleSheet("color: #94A3B8; font-size: 10px; font-weight: 600;")
        self._btn_app_mute = QPushButton("🔊")
        self._btn_app_mute.setFixedSize(24, 20)
        self._btn_app_mute.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,14); color: #F8FAFC; border: 0; border-radius: 7px; font-size: 10px; }"
        )
        self._btn_app_mute.clicked.connect(lambda: self.app_mute_toggled.emit(self._mix_app_name))
        self._slider_app_vol = QSlider(Qt.Orientation.Horizontal)
        self._slider_app_vol.setRange(0, 100)
        self._slider_app_vol.setValue(self._mix_app_vol)
        self._slider_app_vol.setFixedHeight(14)
        self._slider_app_vol.setStyleSheet(
            "QSlider::groove:horizontal { background: rgba(255,255,255,22); height: 4px; border-radius: 2px; }"
            "QSlider::handle:horizontal { background: #38BDF8; width: 10px; margin: -3px 0; border-radius: 5px; }"
        )
        self._slider_app_vol.valueChanged.connect(
            lambda val: self.app_volume_changed.emit(self._mix_app_name, int(val))
        )
        mix_row.addWidget(self._lbl_mix_app)
        mix_row.addWidget(self._btn_app_mute)
        mix_row.addWidget(self._slider_app_vol, 1)
        v.addLayout(mix_row)
        return w

    def _build_tab_quick_deck(self) -> QWidget:
        w = QWidget()
        grid = QGridLayout(w)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setSpacing(8)

        tiles = [
            ("toggle_quiet", "Quiet / Talk", True),
            ("snip_solve", "Snip-to-Solve", False),
            ("live_captions", "Live Captions", True),
            ("pin_window", "Pin Window", False),
            ("domain", "Domain", False),
            ("atlas", "Atlas", False),
        ]
        self._deck_buttons.clear()
        for idx, (key, label, checkable) in enumerate(tiles):
            btn = QPushButton(label)
            btn.setCheckable(checkable)
            btn.setFixedHeight(40)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,12); color: #E2E8F0; border: 0; "
                "border-radius: 12px; font-size: 11px; font-weight: 600; padding: 6px 10px; }"
                "QPushButton:hover { background: rgba(56,189,248,42); }"
                "QPushButton:checked { background: rgba(56,189,248,78); color: #FFFFFF; }"
            )
            btn.clicked.connect(lambda _c=False, k=key: self.quick_action_requested.emit(k))
            self._deck_buttons[key] = btn
            grid.addWidget(btn, idx // 3, idx % 3)

        self._btn_quiet = self._deck_buttons["toggle_quiet"]
        self._btn_quiet.setChecked(self._quiet_mode)
        self._btn_quiet.setText("Quiet" if self._quiet_mode else "Talk")
        return w

    def _build_tab_file_shelf(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)
        hint = QLabel("Drop files onto the Island for Holocron QR, AI Ask, or AirDrop tray")
        hint.setStyleSheet("color: #94A3B8; font-size: 10px;")
        v.addWidget(hint)
        self._tray_row = QHBoxLayout()
        self._tray_row.setSpacing(6)
        v.addLayout(self._tray_row)
        v.addStretch()
        self._refresh_shelf_chips()
        return w

    def _build_tab_live_pulse(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(10)

        # Clean borderless metric pills with clear hierarchy
        tel_row = QHBoxLayout()
        tel_row.setSpacing(8)
        self._lbl_pulse_cpu = QLabel("CPU --%")
        self._lbl_pulse_ram = QLabel("RAM --%")
        self._lbl_pulse_vram = QLabel("VRAM N/A")
        self._lbl_pulse_disk = QLabel("C: -- GB")
        for lbl in (self._lbl_pulse_cpu, self._lbl_pulse_ram, self._lbl_pulse_vram, self._lbl_pulse_disk):
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(
                "background: rgba(255,255,255,10); color: #F1F5F9; "
                "border-radius: 10px; padding: 8px 6px; font-size: 11px; font-weight: 600;"
            )
            tel_row.addWidget(lbl, 1)
        v.addLayout(tel_row)

        bot_row = QHBoxLayout()
        bot_row.setSpacing(8)
        self._lbl_pulse_timer = QLabel("No active countdown")
        self._lbl_pulse_timer.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self._btn_spare_timer = QPushButton("Spare / Cancel")
        self._btn_spare_timer.setFixedHeight(26)
        self._btn_spare_timer.setStyleSheet(
            "QPushButton { background: rgba(239,68,68,48); color: #FECACA; border: 0; "
            "border-radius: 9px; padding: 2px 10px; font-size: 10px; font-weight: 600; }"
            "QPushButton:hover { background: rgba(239,68,68,85); }"
        )
        self._btn_spare_timer.clicked.connect(self._on_spare_clicked)
        self._btn_spare_timer.setVisible(False)

        self._lbl_bridge_badge = QLabel("Standalone")
        self._lbl_bridge_badge.setStyleSheet(
            "background: rgba(255,255,255,10); color: #94A3B8; border-radius: 9px; padding: 4px 10px; font-size: 10px; font-weight: 600;"
        )
        bot_row.addWidget(self._lbl_pulse_timer, 1)
        bot_row.addWidget(self._btn_spare_timer)
        bot_row.addWidget(self._lbl_bridge_badge)
        v.addLayout(bot_row)
        v.addStretch()
        return w

    def _build_drop_shelf_widgets(self) -> None:
        self._drop_panel = QWidget(self)
        self._drop_panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QHBoxLayout(self._drop_panel)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        self._drop_zones: list[tuple[str, QFrame]] = []
        for key, title, sub, color in (
            ("holocron", "Holocron QR", "Beam to phone", "#38BDF8"),
            ("summarize", "Ask / Summarize", "Inspect with AI", "#A855F7"),
            ("pin", "Pin to Shelf", "Hold for drag-out", "#22C55E"),
        ):
            box = QFrame()
            box.setStyleSheet(
                f"QFrame {{ background: rgba(15, 23, 42, 0.92); border: 1px dashed {color}; border-radius: 14px; }}"
            )
            blay = QVBoxLayout(box)
            blay.setAlignment(Qt.AlignCenter)
            t1 = QLabel(title)
            t1.setAlignment(Qt.AlignCenter)
            t1.setStyleSheet(f"color: {color}; font-weight: 700; font-size: 11px; border: none;")
            t2 = QLabel(sub)
            t2.setAlignment(Qt.AlignCenter)
            t2.setStyleSheet("color: #94A3B8; font-size: 9px; border: none;")
            blay.addWidget(t1)
            blay.addWidget(t2)
            lay.addWidget(box, 1)
            self._drop_zones.append((key, box))
        self._drop_panel.hide()

    def _build_clip_chip_widgets(self) -> None:
        self._clip_panel = QWidget(self)
        self._clip_panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QHBoxLayout(self._clip_panel)
        lay.setContentsMargins(14, 6, 10, 6)
        lay.setSpacing(8)
        self._lbl_clip_prev = QLabel("")
        self._lbl_clip_prev.setStyleSheet("color: #CBD5E1; font-size: 11px; font-weight: 500;")
        self._btn_clip_act = QPushButton("Action")
        self._btn_clip_act.setFixedHeight(28)
        self._btn_clip_act.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_clip_act.setStyleSheet(
            "QPushButton { background: rgba(56,189,248,78); color: #FFFFFF; border: 0; "
            "border-radius: 12px; padding: 3px 12px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: rgba(56,189,248,125); }"
        )
        self._btn_clip_act.clicked.connect(self._on_clip_chip_clicked)
        lay.addWidget(self._lbl_clip_prev, 1)
        lay.addWidget(self._btn_clip_act)
        self._clip_panel.hide()

    def _on_clip_chip_clicked(self) -> None:
        cmd = self._clip_chip_cmd
        self._morph_to(self._desired_resting_mode())
        if cmd:
            self.clipboard_chip_action_requested.emit(cmd)

    def show_clipboard_action_chip(
        self,
        label: str,
        preview: str,
        action_cmd: str,
        duration_ms: int = 4500,
    ) -> None:
        self._clip_chip_label = label.strip()
        self._clip_chip_preview = preview.strip()
        self._clip_chip_cmd = action_cmd.strip()
        fm = QFontMetrics(self._lbl_clip_prev.font())
        self._lbl_clip_prev.setText(fm.elidedText(self._clip_chip_preview, Qt.TextElideMode.ElideRight, 180))
        self._btn_clip_act.setText(self._clip_chip_label)
        self._morph_to("clip_chip")
        self._banner_timer.start(max(1500, int(duration_ms)))

    def _update_tab_styles(self) -> None:
        for i, btn in enumerate(self._tab_buttons):
            active = i == self._active_tab_idx
            btn.setStyleSheet(
                "QPushButton { background: rgba(56,189,248,68); color: #FFFFFF; border: 0; "
                "border-radius: 9px; padding: 4px 11px; font-size: 10px; font-weight: 700; }"
                if active
                else "QPushButton { background: rgba(255,255,255,8); color: #94A3B8; border: 0; "
                     "border-radius: 9px; padding: 4px 11px; font-size: 10px; font-weight: 600; }"
            )

    def set_telemetry_provider(self, provider: Callable[[], dict[str, Any]]) -> None:
        """Register a non-blocking telemetry snapshot provider called when Pulse is visible."""
        self._telemetry_provider = provider
        if self._island_mode == "expanded" and self._active_tab_idx == 3:
            self.refresh_telemetry_now()

    def refresh_telemetry_now(self) -> None:
        """Trigger a non-blocking background telemetry fetch."""
        if self._telemetry_provider is None or self._telemetry_busy:
            return
        self._telemetry_busy = True
        provider = self._telemetry_provider

        def _worker() -> None:
            try:
                data = provider() or {}
                if isinstance(data, dict):
                    self._telemetry_fetched.emit(data)
            except Exception:
                pass
            finally:
                self._telemetry_busy = False

        threading.Thread(target=_worker, daemon=True, name="IslandTelemetry").start()

    def _on_telemetry_fetched(self, data: dict[str, Any]) -> None:
        self.update_telemetry(
            cpu_pct=data.get("cpu_pct", 0.0),
            ram_pct=data.get("ram_pct", 0.0),
            vram_pct=data.get("vram_pct"),
            disk_free_gb=data.get("disk_free_gb", data.get("c_free_gb", 0.0)),
            bridge_linked=bool(data.get("bridge_linked", False)),
            active_timers=data.get("active_timers"),
        )

    def _on_telemetry_tick(self) -> None:
        if self._island_mode == "expanded" and (self._active_tab_idx == 3 or self.underMouse()):
            self.refresh_telemetry_now()
        else:
            self._telemetry_timer.stop()

    def _sync_telemetry_polling(self) -> None:
        should_poll = self._island_mode == "expanded" and (self._active_tab_idx == 3 or self.underMouse())
        if should_poll:
            if not self._telemetry_timer.isActive():
                self._telemetry_timer.start()
        elif self._telemetry_timer.isActive():
            self._telemetry_timer.stop()

    def set_active_tab(self, idx: int) -> None:
        self._active_tab_idx = max(0, min(len(self.TAB_NAMES) - 1, int(idx)))
        self._stack.setCurrentIndex(self._active_tab_idx)
        self._update_tab_styles()
        if self._active_tab_idx == 3:
            self.refresh_telemetry_now()
        self._sync_telemetry_polling()

    def _toggle_drawer_pin(self, checked: bool) -> None:
        self._drawer_pinned = bool(checked)
        if not self._drawer_pinned and not self.underMouse():
            self._hover_close_timer.start()

    def _auto_collapse_if_unpinned(self) -> None:
        if not self._drawer_pinned:
            self.set_expanded(False)

    def _refresh_shelf_chips(self) -> None:
        while self._tray_row.count():
            it = self._tray_row.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        items = self.shelf.items()
        if not items:
            lbl = QLabel("No pinned files yet")
            lbl.setStyleSheet("color: #64748B; font-size: 10px;")
            self._tray_row.addWidget(lbl)
            return
        for p in items[:4]:
            self._tray_row.addWidget(_ShelfChipButton(p, self._drawer))
        self._tray_row.addStretch()
        btn_clr = QPushButton("Clear")
        btn_clr.setStyleSheet("background: transparent; color: #94A3B8; font-size: 10px; border: 0;")
        btn_clr.clicked.connect(lambda: (self.shelf.clear(), self._refresh_shelf_chips()))
        self._tray_row.addWidget(btn_clr)

    def _reposition_centered(self, total_w: int, h: int) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            sg = screen.geometry()
            x = sg.x() + (sg.width() - total_w) // 2
            y = sg.y() + 8
            self.setGeometry(x, y, total_w, h)
        else:
            self.resize(total_w, h)

    def _morph_to(self, mode: str) -> None:
        has_sec = self._has_secondary_activity()
        geo = compute_island_geometry_target(mode, has_secondary=has_sec, now_bar=True)
        self._island_mode = mode
        self._drawer.setVisible(mode == "expanded")
        self._drop_panel.setVisible(mode == "drop_shelf")
        self._clip_panel.setVisible(mode == "clip_chip")
        if mode == "expanded":
            self._drawer.setGeometry(0, 0, geo.width, geo.height)
            if self._active_tab_idx == 3:
                self.refresh_telemetry_now()
        elif mode == "drop_shelf":
            self._drop_panel.setGeometry(0, 0, geo.width, geo.height)
        elif mode == "clip_chip":
            self._clip_panel.setGeometry(0, 0, geo.width, geo.height)
        self._sync_telemetry_polling()

        self._start_geo = (self._cur_w, self._cur_h, self._cur_r)
        self._target_geo = geo
        self._morph_progress = 0.0
        self._morph_anim.stop()
        expanding = geo.width >= self._cur_w and geo.height >= self._cur_h
        curve = QEasingCurve(QEasingCurve.Type.OutBack if expanding else QEasingCurve.Type.OutCubic)
        if expanding:
            curve.setOvershoot(1.14)
        self._morph_anim.setEasingCurve(curve)
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.start()

    def _on_morph_step(self, t: float) -> None:
        self._morph_progress = max(0.0, min(1.0, float(t)))
        sw, sh, sr = self._start_geo
        tw, th, tr = float(self._target_geo.width), float(self._target_geo.height), float(self._target_geo.radius)
        self._cur_w = sw + (tw - sw) * t
        self._cur_h = sh + (th - sh) * t
        self._cur_r = sr + (tr - sr) * t
        tot_w = int(round(self._cur_w)) + (
            self._target_geo.satellite_gap + self._target_geo.satellite_size
            if self._target_geo.has_satellite
            else 0
        )
        self._reposition_centered(max(120, tot_w), max(30, int(round(self._cur_h))))
        self.update()

    def _has_secondary_activity(self) -> bool:
        has_media = bool(self._media_playing and self._media_title)
        has_other = (
            self._workshop_live
            or self._captions_live
            or bool(self._timer_text)
            or self._state != PillState.IDLE
        )
        return has_media and has_other

    def _desired_resting_mode(self) -> str:
        if (
            (self._media_playing and self._media_title)
            or self._state != PillState.IDLE
            or bool(self._timer_text)
            or self._captions_live
        ):
            return "live"
        return "compact"

    def set_expanded(self, expanded: bool) -> None:
        if expanded:
            self._morph_to("expanded")
        elif self._island_mode == "expanded":
            self._drawer_pinned = False
            self._btn_pin_drawer.setChecked(False)
            self._morph_to(self._desired_resting_mode())

    def show_island_banner(
        self,
        title: str,
        subtitle: str = "",
        accent: str = "#38BDF8",
        icon: str = "✦",
        duration_ms: int = 3200,
    ) -> None:
        self._banner_title = title.strip()[:36]
        self._banner_subtitle = subtitle.strip()[:64]
        self._banner_icon = icon or "✦"
        self._accent = QColor(accent)
        self._morph_to("banner")
        self._banner_timer.start(max(1200, int(duration_ms)))

    def _end_banner(self) -> None:
        if self._island_mode in ("banner", "clip_chip"):
            self._morph_to(self._desired_resting_mode())

    def set_persona(self, name: str, accent_hex: str | None = None) -> None:
        self._persona_name = (name or "Vibes").strip().title()[:12]
        if accent_hex:
            self._accent = QColor(accent_hex)
        self.update()

    def set_now_playing(self, title: str, playing: bool, artist: str = "") -> None:
        self._media_title = title.strip()
        if artist:
            self._media_artist = artist.strip()
        self._media_playing = bool(playing and self._media_title)
        fm_t = QFontMetrics(self._lbl_track.font())
        fm_a = QFontMetrics(self._lbl_artist.font())
        self._lbl_track.setText(fm_t.elidedText(self._media_title or "No media playing", Qt.TextElideMode.ElideRight, 210))
        self._lbl_artist.setText(fm_a.elidedText(self._media_artist or "Vibes Suit OS", Qt.TextElideMode.ElideRight, 210))
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def set_artwork(self, png_bytes: bytes, accent_hex: str) -> None:
        self._media_accent = QColor(accent_hex)
        if png_bytes:
            pm = QPixmap()
            pm.loadFromData(png_bytes, "PNG")
            self._album_pixmap = pm
            self._lbl_art.setPixmap(
                pm.scaled(52, 52, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            )
        else:
            self._album_pixmap = QPixmap()
            self._lbl_art.setText("♪")
        self.update()

    @staticmethod
    def _format_mmss(seconds: float) -> str:
        try:
            val = float(seconds)
            if not math.isfinite(val) or val < 0:
                val = 0.0
        except (TypeError, ValueError):
            val = 0.0
        total = int(round(val))
        if total >= 3600:
            h, rem = divmod(total, 3600)
            m, s = divmod(rem, 60)
            return f"{h}:{m:02d}:{s:02d}"
        m, s = divmod(total, 60)
        return f"{m}:{s:02d}"

    def set_timeline(self, pos_sec: float, dur_sec: float) -> None:
        self._pos_sec = pos_sec
        self._dur_sec = dur_sec
        self._lbl_time.setText(f"{self._format_mmss(pos_sec)} / {self._format_mmss(dur_sec)}")
        try:
            dur = float(dur_sec)
            pos = float(pos_sec)
            if math.isfinite(dur) and dur > 0 and math.isfinite(pos) and pos >= 0:
                self._media_progress.setValue(max(0, min(1000, int((pos / dur) * 1000))))
            else:
                self._media_progress.setValue(0)
        except (TypeError, ValueError):
            self._media_progress.setValue(0)

    def set_active_app_mix(self, app_name: str, volume_pct: int, muted: bool) -> None:
        self._mix_app_name = (app_name or "Master").strip()
        self._mix_app_vol = max(0, min(100, int(volume_pct)))
        self._mix_app_muted = bool(muted)
        fm = QFontMetrics(self._lbl_mix_app.font())
        self._lbl_mix_app.setText(fm.elidedText(self._mix_app_name, Qt.TextElideMode.ElideRight, 90))
        self._btn_app_mute.setText("🔇" if self._mix_app_muted else "🔊")
        self._slider_app_vol.blockSignals(True)
        self._slider_app_vol.setValue(self._mix_app_vol)
        self._slider_app_vol.blockSignals(False)

    def update_telemetry(
        self,
        cpu_pct: float,
        ram_pct: float,
        vram_pct: float | None,
        disk_free_gb: float,
        bridge_linked: bool = False,
        active_timers: list[Any] | None = None,
    ) -> None:
        self._cpu_pct = float(cpu_pct or 0.0)
        self._ram_pct = float(ram_pct or 0.0)
        self._vram_pct = vram_pct
        self._c_free_gb = float(disk_free_gb or 0.0)
        self._bridge_linked = bool(bridge_linked)

        self._lbl_pulse_cpu.setText(f"CPU {self._cpu_pct:.0f}%")
        self._lbl_pulse_ram.setText(f"RAM {self._ram_pct:.0f}%")
        self._lbl_pulse_vram.setText(f"VRAM {vram_pct:.0f}%" if vram_pct is not None else "VRAM N/A")
        self._lbl_pulse_disk.setText(f"C: {self._c_free_gb:.1f} GB")

        if self._bridge_linked:
            self._lbl_bridge_badge.setText("📱 Linked")
            self._lbl_bridge_badge.setStyleSheet(
                "background: rgba(34,197,94,42); color: #86EFAC; border-radius: 9px; padding: 4px 10px; font-size: 10px; font-weight: 700;"
            )
        else:
            self._lbl_bridge_badge.setText("Standalone")
            self._lbl_bridge_badge.setStyleSheet(
                "background: rgba(255,255,255,10); color: #94A3B8; border-radius: 9px; padding: 4px 10px; font-size: 10px; font-weight: 600;"
            )

        if active_timers is not None:
            self._active_timers = list(active_timers)
            if self._active_timers:
                first = self._active_timers[0]
                label = first.get("label", str(first)) if isinstance(first, dict) else str(first)
                self._lbl_pulse_timer.setText(f"⏱ {label}")
                self._btn_spare_timer.setVisible(True)
            elif not self._timer_text:
                self._lbl_pulse_timer.setText("No active countdown")
                self._btn_spare_timer.setVisible(False)

    def set_pulse_telemetry(
        self,
        cpu_pct: float,
        ram_pct: float,
        vram_pct: float | None,
        c_free_gb: float,
        bridge_linked: bool = False,
        active_timers: list[Any] | None = None,
    ) -> None:
        self.update_telemetry(
            cpu_pct=cpu_pct,
            ram_pct=ram_pct,
            vram_pct=vram_pct,
            disk_free_gb=c_free_gb,
            bridge_linked=bridge_linked,
            active_timers=active_timers,
        )

    def _on_spare_clicked(self) -> None:
        for item in self._active_timers:
            if isinstance(item, dict) and callable(item.get("cancel_cb")):
                try:
                    item["cancel_cb"]()
                except Exception:
                    pass
        self.timer_spare_requested.emit()
        self.refresh_telemetry_now()

    def set_quick_toggle_state(self, key: str, active: bool) -> None:
        btn = self._deck_buttons.get(key)
        if btn is not None and btn.isCheckable():
            btn.setChecked(bool(active))

    def set_quiet_indicator(self, is_quiet: bool) -> None:
        self._quiet_mode = bool(is_quiet)
        self._btn_quiet.setChecked(self._quiet_mode)
        self._btn_quiet.setText("Quiet" if self._quiet_mode else "Talk")

    def set_live_captions_active(self, active: bool) -> None:
        self._captions_live = bool(active)
        self.set_quick_toggle_state("live_captions", self._captions_live)
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def set_state(self, state_str: str) -> None:
        try:
            self._state = PillState(state_str)
        except ValueError:
            self._state = PillState.IDLE
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def set_workshop_live(self, active: bool) -> None:
        self._workshop_live = bool(active)
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def set_timer_text(self, mm_ss: str) -> None:
        self._timer_text = mm_ss.strip()
        if self._timer_text:
            self._lbl_pulse_timer.setText(f"⏱ {self._timer_text}")
            self._btn_spare_timer.setVisible(True)
        elif not self._active_timers:
            self._lbl_pulse_timer.setText("No active countdown")
            self._btn_spare_timer.setVisible(False)
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def update_rms(self, rms: float) -> None:
        self._rms = max(0.0, min(1.0, float(rms)))

    def flash_volume(self, pct: int) -> None:
        self._vol_flash_pct = max(0, min(100, int(pct)))
        self._vol_flash_timer.start(1400)
        self.update()

    def _clear_vol_flash(self) -> None:
        self._vol_flash_pct = None
        self.update()

    def _tick_visuals(self) -> None:
        self._phase += 0.14
        for i in range(len(self._bars)):
            if self._state == PillState.LISTENING:
                target = max(0.15, min(1.0, self._rms * (0.6 + 0.5 * abs(math.sin(self._phase + i * 0.8)))))
            elif self._media_playing:
                target = 0.25 + 0.65 * abs(math.sin(self._phase + i * 1.1))
            else:
                target = 0.12
            self._bars[i] += (target - self._bars[i]) * 0.35
        if self.isVisible():
            self.update()

    def enterEvent(self, _event) -> None:
        self._hover_close_timer.stop()
        if self.hover_expand_enabled and self._island_mode in ("compact", "live"):
            self._hover_open_timer.start()
        self._sync_telemetry_polling()

    def leaveEvent(self, _event) -> None:
        self._hover_open_timer.stop()
        if self._island_mode == "expanded" and not self._drawer_pinned:
            self._hover_close_timer.start()
        self._sync_telemetry_polling()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._island_mode in ("compact", "live", "banner"):
            self.set_expanded(True)

    def wheelEvent(self, event) -> None:
        if self._island_mode == "expanded" and event.angleDelta().x() != 0:
            step = -1 if event.angleDelta().x() > 0 else 1
            self.set_active_tab(self._active_tab_idx + step)
            return
        delta = 4 if event.angleDelta().y() > 0 else -4
        self.volume_step_requested.emit(delta)

    def dragEnterEvent(self, event) -> None:
        if self.file_shelf_enabled and event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._morph_to("drop_shelf")

    def dragLeaveEvent(self, _event) -> None:
        if self._island_mode == "drop_shelf":
            self._morph_to(self._desired_resting_mode())

    def dropEvent(self, event) -> None:
        urls = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if urls:
            pos = event.position().toPoint()
            chosen_key = "pin"
            for key, box in self._drop_zones:
                if box.geometry().contains(pos):
                    chosen_key = key
                    break
            if chosen_key == "pin":
                self.shelf.pin_files(urls)
                self._refresh_shelf_chips()
            self.file_dropped_action.emit(chosen_key, urls)
            event.acceptProposedAction()
        self._morph_to(self._desired_resting_mode())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        main_w = max(120.0, self._cur_w)
        main_h = max(30.0, self._cur_h)
        rad = max(12.0, min(main_h / 2.0, self._cur_r))
        main_rect = QRectF(0.5, 0.5, main_w - 1.0, main_h - 1.0)

        # Clean #07080C deep obsidian surface + subtle ambient glow
        glow_col = QColor(self._media_accent if (self._media_playing and self._media_title) else self._accent)
        pulse_alpha = int(14 + 10 * (0.5 + 0.5 * math.sin(self._phase)))
        glow_grad = QRadialGradient(main_rect.center(), max(main_w, main_h) * 0.6)
        glow_col.setAlpha(pulse_alpha)
        glow_grad.setColorAt(0.0, glow_col)
        glow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))

        path = QPainterPath()
        path.addRoundedRect(main_rect, rad, rad)
        painter.fillPath(path, QColor(7, 8, 12, 246))
        painter.fillPath(path, glow_grad)

        # Crisp 1px top-edge glass rim (rgba(255,255,255,0.14) -> alpha 36)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.drawPath(path)

        # Dual-Activity Split Satellite
        if self._target_geo.has_satellite and self._island_mode in ("compact", "live"):
            sat_x = main_w + self._target_geo.satellite_gap
            sat_s = float(self._target_geo.satellite_size)
            sat_rect = QRectF(sat_x, (main_h - sat_s) / 2.0, sat_s, sat_s)
            painter.setBrush(QColor(7, 8, 12, 246))
            painter.setPen(QPen(self._media_accent, 1.2))
            painter.drawEllipse(sat_rect)
            painter.setPen(QColor("#F8FAFC"))
            if self._captions_live:
                sym = "CC"
            elif self._workshop_live:
                sym = "●"
            elif self._timer_text:
                sym = self._timer_text[:4]
            else:
                sym = "🎙"
            painter.drawText(sat_rect, Qt.AlignCenter, sym)

        painter.setOpacity(max(0.25, min(1.0, self._morph_progress)))

        if self._vol_flash_pct is not None and self._island_mode in ("compact", "live"):
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(main_rect.adjusted(14, 0, -14, 0), Qt.AlignVCenter | Qt.AlignLeft, f"Vol {self._vol_flash_pct}%")
            bar_w = main_w - 92
            if bar_w > 30:
                bx = 76
                by = main_h / 2.0 - 3
                painter.fillRect(QRectF(bx, by, bar_w, 6), QColor(255, 255, 255, 35))
                painter.fillRect(QRectF(bx, by, bar_w * (self._vol_flash_pct / 100.0), 6), self._accent)
            return

        if self._island_mode == "banner":
            fm_b1 = QFontMetrics(QFont("Segoe UI", 11, QFont.Weight.Bold))
            fm_b2 = QFontMetrics(QFont("Segoe UI", 9))
            painter.setPen(self._accent)
            painter.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            t_str = fm_b1.elidedText(f"{self._banner_icon}  {self._banner_title}", Qt.TextElideMode.ElideRight, int(main_w - 32))
            painter.drawText(QRectF(16, 6, main_w - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, t_str)
            painter.setPen(QColor("#CBD5E1"))
            painter.setFont(QFont("Segoe UI", 9))
            s_str = fm_b2.elidedText(self._banner_subtitle, Qt.TextElideMode.ElideRight, int(main_w - 32))
            painter.drawText(QRectF(16, 26, main_w - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, s_str)
            return

        if self._island_mode in ("compact", "live"):
            if self._state == PillState.LISTENING:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#38BDF8"))
                painter.drawEllipse(QRectF(12, (main_h - 8) / 2.0, 8, 8))
                painter.setPen(QColor("#F8FAFC"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
                painter.drawText(QRectF(26, 0, 90, main_h), Qt.AlignVCenter | Qt.AlignLeft, "Listening...")
                for i in range(6):
                    bh = max(4.0, self._bars[i] * 18.0)
                    painter.setBrush(self._accent)
                    painter.setPen(Qt.NoPen)
                    painter.drawRoundedRect(QRectF(main_w - 52 + i * 7, (main_h - bh) / 2.0, 4.0, bh), 2.0, 2.0)
                return

            if self._media_playing and self._media_title:
                if not self._album_pixmap.isNull():
                    art_r = QRectF(8, (main_h - 24) / 2.0, 24, 24)
                    clip_p = QPainterPath()
                    clip_p.addRoundedRect(art_r, 6, 6)
                    painter.save()
                    painter.setClipPath(clip_p)
                    painter.drawPixmap(art_r.toRect(), self._album_pixmap)
                    painter.restore()
                font_m = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
                fm_m = QFontMetrics(font_m)
                painter.setPen(QColor("#F8FAFC"))
                painter.setFont(font_m)
                elided_m = fm_m.elidedText(self._media_title, Qt.TextElideMode.ElideRight, int(main_w - 78))
                painter.drawText(QRectF(38, 0, main_w - 78, main_h), Qt.AlignVCenter | Qt.AlignLeft, elided_m)
                painter.setPen(Qt.NoPen)
                painter.setBrush(self._media_accent)
                for i in range(4):
                    bh = max(4.0, self._bars[i] * 16.0)
                    painter.drawRoundedRect(QRectF(main_w - 32 + i * 6, (main_h - bh) / 2.0, 3.5, bh), 1.5, 1.5)
            else:
                dot_c = QColor("#EF4444") if self._instant_kill else (QColor("#22C55E") if self._workshop_live else self._accent)
                painter.setPen(Qt.NoPen)
                painter.setBrush(dot_c)
                dot_r = 8.0 + 1.4 * math.sin(self._phase * 1.2)
                painter.drawEllipse(QRectF(14, (main_h - dot_r) / 2.0, dot_r, dot_r))
                font_p = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
                fm_p = QFontMetrics(font_p)
                painter.setPen(QColor("#E2E8F0"))
                painter.setFont(font_p)
                if self._state != PillState.IDLE:
                    lbl = self._state.value.title()
                elif self._timer_text:
                    lbl = f"⏱ {self._timer_text}"
                elif self._workshop_live:
                    lbl = "WORKSHOP"
                elif self._captions_live:
                    lbl = "CAPTIONS LIVE"
                else:
                    lbl = self._persona_name
                elided_p = fm_p.elidedText(lbl, Qt.TextElideMode.ElideRight, int(main_w - 54))
                painter.drawText(QRectF(28, 0, main_w - 54, main_h), Qt.AlignVCenter | Qt.AlignLeft, elided_p)
                painter.setPen(QColor("#64748B"))
                painter.setFont(QFont("Segoe UI", 8))
                painter.drawText(QRectF(main_w - 26, 0, 18, main_h), Qt.AlignCenter, "🔇" if self._quiet_mode else "🔊")
