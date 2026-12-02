"""Apple-grade 'Liquid' Dynamic Island with 60 FPS spring morphing, dual-activity satellite, and AirDrop shelf."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from vibes.models import PillState
from vibes.overlay.file_shelf import FileShelfModel, start_outgoing_file_drag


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
) -> IslandGeometry:
    """Compute target (width, height, radius, satellite) for the 5+ fluid Apple-like states."""
    if island_mode == "drop_shelf":
        return IslandGeometry(width=430, height=136, radius=28, has_satellite=False)
    if island_mode == "expanded":
        return IslandGeometry(width=420, height=172, radius=32, has_satellite=False)
    if island_mode == "banner":
        return IslandGeometry(width=350, height=54, radius=27, has_satellite=False)
    if island_mode == "live":
        return IslandGeometry(width=272, height=38, radius=19, has_satellite=has_secondary)
    return IslandGeometry(width=156, height=34, radius=17, has_satellite=has_secondary)


class _ShelfChipButton(QPushButton):
    def __init__(self, file_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(file_path.name[:16], parent)
        self.file_path = file_path
        self._press_pos: QPoint | None = None
        self.setToolTip(f"Drag out: {file_path}")
        self.setStyleSheet(
            "QPushButton { background: #1e293b; color: #e2e8f0; border: 1px solid #334155; "
            "border-radius: 6px; padding: 2px 7px; font-size: 10px; }"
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
    """Mixin / helper methods providing Liquid Island state, spring morphing, and drawer widgets."""

    @staticmethod
    def _format_mmss(seconds: float) -> str:
        s = max(0, int(round(seconds)))
        m, rem = divmod(s, 60)
        return f"{m}:{rem:02d}"


class LiquidIslandController(QWidget):
    """Standalone Apple-style Liquid Dynamic Island window (top-center y=8px)."""

    media_prev_requested = Signal()
    media_play_pause_requested = Signal()
    media_next_requested = Signal()
    quick_action_requested = Signal(str)     # "toggle_quiet" | "react" | "scouter" | "workshop" | "atlas"
    volume_step_requested = Signal(int)      # +4 or -4
    file_dropped_action = Signal(str, list)  # "holocron" | "summarize" | "pin", list[str]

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
        self._island_mode = "compact"  # "compact" | "live" | "expanded" | "banner" | "drop_shelf"
        self._accent = QColor("#38BDF8")
        self._media_accent = QColor("#38BDF8")
        self._instant_kill = False
        self._workshop_live = False
        self._quiet_mode = True
        self._timer_text = ""

        # Live Media State
        self._media_title = ""
        self._media_artist = ""
        self._media_playing = False
        self._album_pixmap = QPixmap()
        self._pos_sec = 0.0
        self._dur_sec = 0.0

        # Transient Banner State
        self._banner_title = ""
        self._banner_subtitle = ""
        self._banner_icon = "✦"

        # Inline Volume Flash
        self._vol_flash_pct: int | None = None
        self._vol_flash_timer = QTimer(self)
        self._vol_flash_timer.setSingleShot(True)
        self._vol_flash_timer.timeout.connect(self._clear_vol_flash)

        # Spectrum / Wave phase
        self._phase = 0.0
        self._bars = [0.15] * 8
        self._rms = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_visuals)
        self._anim_timer.start()

        # Spring/Overshoot Morph Animation
        self._cur_w = 156.0
        self._cur_h = 34.0
        self._cur_r = 17.0
        self._start_geo = (156.0, 34.0, 17.0)
        self._target_geo = compute_island_geometry_target("compact")
        self._morph_anim = QVariantAnimation(self)
        self._morph_anim.setDuration(320)
        self._morph_anim.valueChanged.connect(self._on_morph_step)

        # Hover expand/collapse timers
        self._hover_open_timer = QTimer(self)
        self._hover_open_timer.setSingleShot(True)
        self._hover_open_timer.setInterval(220)
        self._hover_open_timer.timeout.connect(lambda: self.set_expanded(True))

        self._hover_close_timer = QTimer(self)
        self._hover_close_timer.setSingleShot(True)
        self._hover_close_timer.setInterval(450)
        self._hover_close_timer.timeout.connect(lambda: self.set_expanded(False))

        self._banner_timer = QTimer(self)
        self._banner_timer.setSingleShot(True)
        self._banner_timer.timeout.connect(self._end_banner)

        self._build_drawer_widgets()
        self._build_drop_shelf_widgets()
        self._reposition_centered(156, 34)

    def _build_drawer_widgets(self) -> None:
        self._drawer = QWidget(self)
        self._drawer.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QVBoxLayout(self._drawer)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)

        # Media Deck Row
        media_row = QHBoxLayout()
        media_row.setSpacing(10)
        self._lbl_art = QLabel()
        self._lbl_art.setFixedSize(56, 56)
        self._lbl_art.setStyleSheet("background: #111827; border-radius: 10px; border: 1px solid #1e293b;")
        self._lbl_art.setAlignment(Qt.AlignCenter)
        self._lbl_art.setText("♪")

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        self._lbl_track = QLabel("No media playing")
        self._lbl_track.setStyleSheet("color: #F8FAFC; font-weight: 700; font-size: 12px;")
        self._lbl_artist = QLabel("Vibes Suit OS")
        self._lbl_artist.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self._lbl_time = QLabel("0:00 / 0:00")
        self._lbl_time.setStyleSheet("color: #64748B; font-size: 10px;")
        meta_col.addWidget(self._lbl_track)
        meta_col.addWidget(self._lbl_artist)
        meta_col.addWidget(self._lbl_time)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(4)
        for icon, sig in (("⏮", self.media_prev_requested), ("⏯", self.media_play_pause_requested), ("⏭", self.media_next_requested)):
            b = QPushButton(icon)
            b.setFixedSize(30, 30)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,18); color: #F8FAFC; border: 0; border-radius: 15px; font-size: 13px; }"
                "QPushButton:hover { background: rgba(255,255,255,38); }"
            )
            b.clicked.connect(sig.emit)
            ctrl_row.addWidget(b)

        media_row.addWidget(self._lbl_art)
        media_row.addLayout(meta_col, 1)
        media_row.addLayout(ctrl_row)
        lay.addLayout(media_row)

        # Quick Action Bar
        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        self._btn_quiet = QPushButton("Quiet")
        self._btn_quiet.setCheckable(True)
        self._btn_quiet.setChecked(self._quiet_mode)
        self._btn_quiet.clicked.connect(lambda: self.quick_action_requested.emit("toggle_quiet"))
        act_row.addWidget(self._btn_quiet)

        for lbl, key in (("React", "react"), ("Scouter", "scouter"), ("Workshop", "workshop"), ("Atlas", "atlas")):
            b = QPushButton(lbl)
            b.setStyleSheet(
                "QPushButton { background: rgba(255,255,255,14); color: #E2E8F0; border: 1px solid rgba(255,255,255,22); "
                "border-radius: 10px; padding: 4px 9px; font-size: 10px; font-weight: 600; }"
                "QPushButton:hover { background: rgba(56,189,248,55); }"
            )
            b.clicked.connect(lambda _c, k=key: self.quick_action_requested.emit(k))
            act_row.addWidget(b)
        lay.addLayout(act_row)

        # Pinned File Tray
        self._tray_row = QHBoxLayout()
        self._tray_row.setSpacing(4)
        lay.addLayout(self._tray_row)
        self._refresh_shelf_chips()
        self._drawer.hide()

    def _build_drop_shelf_widgets(self) -> None:
        self._drop_panel = QWidget(self)
        self._drop_panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        lay = QHBoxLayout(self._drop_panel)
        lay.setContentsMargins(16, 16, 16, 16)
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

    def _refresh_shelf_chips(self) -> None:
        while self._tray_row.count():
            it = self._tray_row.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        items = self.shelf.items()
        if not items:
            lbl = QLabel("Drop files here for Holocron / Ask / AirDrop tray")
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
        geo = compute_island_geometry_target(mode, has_secondary=has_sec)
        self._island_mode = mode
        self._drawer.setVisible(mode == "expanded")
        self._drop_panel.setVisible(mode == "drop_shelf")
        if mode == "expanded":
            self._drawer.setGeometry(0, 0, geo.width, geo.height)
        elif mode == "drop_shelf":
            self._drop_panel.setGeometry(0, 0, geo.width, geo.height)

        self._start_geo = (self._cur_w, self._cur_h, self._cur_r)
        self._target_geo = geo
        self._morph_anim.stop()
        expanding = geo.width >= self._cur_w and geo.height >= self._cur_h
        self._morph_anim.setEasingCurve(
            QEasingCurve(QEasingCurve.Type.OutBack if expanding else QEasingCurve.Type.OutCubic)
        )
        self._morph_anim.setStartValue(0.0)
        self._morph_anim.setEndValue(1.0)
        self._morph_anim.start()

    def _on_morph_step(self, t: float) -> None:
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
        has_other = self._workshop_live or bool(self._timer_text) or self._state != PillState.IDLE
        return has_media and has_other

    def _desired_resting_mode(self) -> str:
        if (self._media_playing and self._media_title) or self._state != PillState.IDLE or self._timer_text:
            return "live"
        return "compact"

    def set_expanded(self, expanded: bool) -> None:
        if expanded:
            self._morph_to("expanded")
        elif self._island_mode == "expanded":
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
        if self._island_mode == "banner":
            self._morph_to(self._desired_resting_mode())

    def set_now_playing(self, title: str, playing: bool, artist: str = "") -> None:
        self._media_title = title.strip()
        if artist:
            self._media_artist = artist.strip()
        self._media_playing = bool(playing and self._media_title)
        self._lbl_track.setText(self._media_title[:28] or "No media playing")
        self._lbl_artist.setText(self._media_artist[:30] or "Vibes Suit OS")
        if self._island_mode in ("compact", "live"):
            self._morph_to(self._desired_resting_mode())
        self.update()

    def set_artwork(self, png_bytes: bytes, accent_hex: str) -> None:
        self._media_accent = QColor(accent_hex)
        if png_bytes:
            pm = QPixmap()
            pm.loadFromData(png_bytes, "PNG")
            self._album_pixmap = pm
            self._lbl_art.setPixmap(pm.scaled(56, 56, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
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

    def set_quiet_indicator(self, is_quiet: bool) -> None:
        self._quiet_mode = bool(is_quiet)
        self._btn_quiet.setChecked(self._quiet_mode)
        self._btn_quiet.setText("Quiet" if self._quiet_mode else "Talk")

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

    def leaveEvent(self, _event) -> None:
        self._hover_open_timer.stop()
        if self._island_mode == "expanded":
            self._hover_close_timer.start()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._island_mode in ("compact", "live", "banner"):
            self.set_expanded(True)

    def wheelEvent(self, event) -> None:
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

        main_w = max(120.0, self._cur_w)
        main_h = max(30.0, self._cur_h)
        rad = max(12.0, min(main_h / 2.0, self._cur_r))
        main_rect = QRectF(0.5, 0.5, main_w - 1.0, main_h - 1.0)

        # Deep Apple Obsidian fill + 1px specular glass rim
        path = QPainterPath()
        path.addRoundedRect(main_rect, rad, rad)
        painter.fillPath(path, QColor(5, 5, 7, 244))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawPath(path)

        if self._target_geo.has_satellite and self._island_mode in ("compact", "live"):
            sat_x = main_w + self._target_geo.satellite_gap
            sat_s = float(self._target_geo.satellite_size)
            sat_rect = QRectF(sat_x, (main_h - sat_s) / 2.0, sat_s, sat_s)
            painter.setBrush(QColor(5, 5, 7, 244))
            painter.setPen(QPen(self._media_accent, 1.2))
            painter.drawEllipse(sat_rect)
            painter.setPen(QColor("#F8FAFC"))
            sym = "●" if self._workshop_live else (self._timer_text[:4] or "🎙")
            painter.drawText(sat_rect, Qt.AlignCenter, sym)

        if self._vol_flash_pct is not None and self._island_mode in ("compact", "live"):
            painter.setPen(QColor("#F8FAFC"))
            painter.drawText(main_rect.adjusted(14, 0, -14, 0), Qt.AlignVCenter | Qt.AlignLeft, f"Volume {self._vol_flash_pct}%")
            bar_w = main_w - 120
            if bar_w > 30:
                bx = 104
                by = main_h / 2.0 - 3
                painter.fillRect(QRectF(bx, by, bar_w, 6), QColor(255, 255, 255, 35))
                painter.fillRect(QRectF(bx, by, bar_w * (self._vol_flash_pct / 100.0), 6), self._accent)
            return

        if self._island_mode == "banner":
            painter.setPen(self._accent)
            painter.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
            painter.drawText(QRectF(16, 6, main_w - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, f"{self._banner_icon}  {self._banner_title}")
            painter.setPen(QColor("#CBD5E1"))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectF(16, 26, main_w - 32, 20), Qt.AlignLeft | Qt.AlignVCenter, self._banner_subtitle)
            return

        if self._island_mode in ("compact", "live"):
            if self._media_playing and self._media_title:
                if not self._album_pixmap.isNull():
                    art_r = QRectF(8, (main_h - 24) / 2.0, 24, 24)
                    clip_p = QPainterPath()
                    clip_p.addRoundedRect(art_r, 6, 6)
                    painter.save()
                    painter.setClipPath(clip_p)
                    painter.drawPixmap(art_r.toRect(), self._album_pixmap)
                    painter.restore()
                painter.setPen(QColor("#F8FAFC"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
                painter.drawText(QRectF(38, 0, main_w - 78, main_h), Qt.AlignVCenter | Qt.AlignLeft, self._media_title[:24])
                # 4-bar visualizer
                painter.setPen(Qt.NoPen)
                painter.setBrush(self._media_accent)
                for i in range(4):
                    bh = max(4.0, self._bars[i] * 16.0)
                    painter.drawRoundedRect(QRectF(main_w - 32 + i * 6, (main_h - bh) / 2.0, 3.5, bh), 1.5, 1.5)
            else:
                dot_c = QColor("#EF4444") if self._instant_kill else (QColor("#22C55E") if self._workshop_live else self._accent)
                painter.setPen(Qt.NoPen)
                painter.setBrush(dot_c)
                painter.drawEllipse(QRectF(14, (main_h - 8) / 2.0, 8, 8))
                painter.setPen(QColor("#E2E8F0"))
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
                lbl = self._state.value.title() if self._state != PillState.IDLE else ("WORKSHOP" if self._workshop_live else (self._timer_text or "Vibes"))
                painter.drawText(QRectF(28, 0, main_w - 38, main_h), Qt.AlignVCenter | Qt.AlignLeft, lbl)

