"""60 FPS Holographic Suit Core ('SuitOrbWindow') with rotating Stark segmented arcs."""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

from vibes.models import PillState, VibesMode
from vibes.overlay.pill_window import apply_no_activate_style
from vibes.ui.themes import ThemePalette, get_theme


class SuitOrbWindow(QWidget):
    """Frameless, non-focus-stealing holographic Stark arc-reactor orb."""

    mode_cycle_requested = Signal()
    position_changed = Signal(int, int)

    SIZE = 92

    def __init__(self, initial_x: int | None = None, initial_y: int | None = None) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFixedSize(self.SIZE, self.SIZE)

        self._state = PillState.IDLE
        self._mode = VibesMode.AUTO
        self._theme: ThemePalette = get_theme("homecoming_cyan")
        self._instant_kill = False
        self._speaking = False
        self._dance_active = False
        self._dance_style = "chill"
        self._rms = 0.0
        self._timer_text = ""
        self._workshop_live = False
        self._angle = 0.0
        self._drag_offset: QPoint | None = None
        self._drag_moved = False

        screen = QGuiApplication.primaryScreen()
        if initial_x is not None and initial_y is not None:
            self.move(initial_x, initial_y)
        elif screen:
            geo = screen.availableGeometry()
            self.move(geo.x() + geo.width() - self.SIZE - 34, geo.y() + geo.height() - self.SIZE - 34)

        self._anim = QTimer(self)
        self._anim.setInterval(16)  # ~60 FPS
        self._anim.timeout.connect(self._tick)
        self._anim.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def set_theme(self, theme_name: str) -> None:
        self._theme = get_theme(theme_name)
        self.update()

    def set_instant_kill(self, active: bool) -> None:
        self._instant_kill = active
        self.update()

    def set_workshop_live(self, active: bool) -> None:
        self._workshop_live = bool(active)
        self.update()

    def set_speaking(self, speaking: bool) -> None:
        self._speaking = speaking
        self.update()

    def set_dance_mode(self, active: bool, style: str = "chill") -> None:
        self._dance_active = active
        self._dance_style = style if style in ("synth", "hype", "chill") else "chill"
        self.update()

    def set_state(self, state_str: str) -> None:
        try:
            self._state = PillState(state_str)
        except ValueError:
            self._state = PillState.IDLE
        self.update()

    def set_mode(self, mode_str: str) -> None:
        try:
            self._mode = VibesMode(mode_str)
        except ValueError:
            pass
        self.update()

    def update_rms(self, rms: float) -> None:
        self._rms = max(0.0, min(1.0, float(rms)))

    def set_timer_text(self, mm_ss: str) -> None:
        self._timer_text = mm_ss.strip()
        self.update()

    def _tick(self) -> None:
        speed = 1.2
        if self._state == PillState.LISTENING:
            speed = 4.5
        elif self._state in (PillState.THINKING, PillState.EXECUTING):
            speed = 6.0
        elif self._speaking:
            speed = 3.2
        elif self._dance_active:
            speed = 5.2 if self._dance_style == "hype" else (3.6 if self._dance_style == "synth" else 2.2)
        self._angle = (self._angle + speed) % 360.0
        if self.isVisible():
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self._drag_moved = True
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._drag_moved:
                self.position_changed.emit(self.x(), self.y())
            else:
                self.mode_cycle_requested.emit()
            self._drag_offset = None
            self._drag_moved = False

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._instant_kill:
            primary = QColor("#EF4444")
            secondary = QColor("#F59E0B")
        elif self._state in (PillState.THINKING, PillState.EXECUTING):
            primary = QColor("#F59E0B")
            secondary = QColor(self._theme.accent_secondary)
        else:
            primary = QColor(self._theme.accent)
            secondary = QColor(self._theme.accent_secondary)

        # Dark core disc
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(9, 12, 20, 220))
        painter.drawEllipse(QRectF(cx - 38, cy - 38, 76, 76))

        # Outer rotating segmented arcs
        pen_outer = QPen(primary, 2.5)
        painter.setPen(pen_outer)
        r_outer = QRectF(cx - 36, cy - 36, 72, 72)
        for i in range(3):
            start = int((self._angle + i * 120) * 16)
            painter.drawArc(r_outer, start, 70 * 16)

        # Counter-rotating inner ring
        pen_inner = QPen(secondary, 2.0)
        painter.setPen(pen_inner)
        r_inner = QRectF(cx - 26, cy - 26, 52, 52)
        for i in range(2):
            start = int((-self._angle * 1.4 + i * 180) * 16)
            painter.drawArc(r_inner, start, 110 * 16)

        # Voice-reactive / Dance-reactive pulse core
        if self._state == PillState.LISTENING:
            pulse = 12.0 + self._rms * 10.0
        elif self._speaking:
            pulse = 12.0 + 4.0 * abs(math.sin(math.radians(self._angle * 2)))
        elif self._dance_active:
            freq = 4.0 if self._dance_style == "hype" else (3.0 if self._dance_style == "synth" else 1.8)
            pulse = 12.0 + 6.5 * abs(math.sin(math.radians(self._angle * freq)))
        else:
            pulse = 12.0
        glow = QColor(primary)
        glow.setAlpha(140)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(cx - pulse, cy - pulse, pulse * 2, pulse * 2))

        painter.setPen(QColor("#F8FAFC"))
        painter.setFont(QFont("Segoe UI", 7, QFont.Bold))
        label = "WORKSHOP" if self._workshop_live else (self._timer_text or self._mode.value[:4])
        painter.drawText(QRectF(cx - 24, cy - 10, 48, 20), Qt.AlignCenter, label)

