"""60 FPS Living Holographic Suit Core ('SuitOrbWindow') with cursor-tracking iris, blinking, and interactive menu."""

from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from vibes.models import PillState, VibesMode
from vibes.overlay.pill_window import apply_no_activate_style
from vibes.ui.themes import ThemePalette, get_theme


class SuitOrbWindow(QWidget):
    """Frameless, non-focus-stealing living holographic Stark arc-reactor orb."""

    mode_cycle_requested = Signal()
    position_changed = Signal(int, int)
    orb_poked = Signal()
    quick_chat_requested = Signal()
    action_requested = Signal(str)
    control_center_requested = Signal()

    SIZE = 96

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
        self.setToolTip("JARVIS Core — Click to interact • Double-click to chat • Right-click for menu")

        self._state = PillState.IDLE
        self._mode = VibesMode.AUTO
        self._theme: ThemePalette = get_theme("homecoming_cyan")
        self._instant_kill = False
        self._speaking = False
        self._dance_active = False
        self._dance_style = "chill"
        self._mood = "curious"
        self._rms = 0.0
        self._timer_text = ""
        self._workshop_live = False
        self._angle = 0.0
        self._tick_count = 0
        self._look_x = 0.0
        self._look_y = 0.0
        self._blink_until = 0.0
        self._next_blink_at = time.monotonic() + random.uniform(2.5, 5.0)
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

    def set_mood(self, mood: str) -> None:
        self._mood = (mood or "curious").strip().lower()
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
        self._tick_count += 1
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

        now = time.monotonic()
        if now >= self._next_blink_at:
            self._blink_until = now + 0.14
            self._next_blink_at = now + random.uniform(2.8, 5.5)

        if self.isVisible():
            # Smoothly track cursor for living holographic iris
            cursor = QCursor.pos()
            center = self.frameGeometry().center()
            dx = cursor.x() - center.x()
            dy = cursor.y() - center.y()
            dist = math.hypot(dx, dy) or 1.0
            max_offset = 4.5
            target_x = (dx / dist) * min(max_offset, dist / 45.0)
            target_y = (dy / dist) * min(max_offset, dist / 45.0)
            self._look_x += (target_x - self._look_x) * 0.18
            self._look_y += (target_y - self._look_y) * 0.18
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
                self.orb_poked.emit()
            self._drag_offset = None
            self._drag_moved = False

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self.quick_chat_requested.emit()

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #0f172a; color: #e2e8f0; border: 1px solid #334155; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 4px; }"
            "QMenu::item:selected { background: #0284c7; color: #ffffff; }"
        )
        act_chat = menu.addAction("Quick Chat / Command...")
        act_screen = menu.addAction("Ask Screen")
        act_cam = menu.addAction("Look Through Camera")
        act_brief = menu.addAction("Tactical Briefing")
        menu.addSeparator()
        act_mode = menu.addAction(f"Cycle Mode ({self._mode.value})")
        act_cc = menu.addAction("Open Control Center")

        chosen = menu.exec(event.globalPos())
        if chosen == act_chat:
            self.quick_chat_requested.emit()
        elif chosen == act_screen:
            self.action_requested.emit("ask screen what is on my screen")
        elif chosen == act_cam:
            self.action_requested.emit("what do you see on the webcam")
        elif chosen == act_brief:
            self.action_requested.emit("brief me")
        elif chosen == act_mode:
            self.mode_cycle_requested.emit()
        elif chosen == act_cc:
            self.control_center_requested.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._instant_kill or self._state == PillState.ERROR:
            primary = QColor("#EF4444")
            secondary = QColor("#F59E0B")
        elif self._state in (PillState.THINKING, PillState.EXECUTING):
            primary = QColor("#F59E0B")
            secondary = QColor(self._theme.accent_secondary)
        elif self._dance_active:
            hue = int((self._tick_count * 4) % 360)
            primary = QColor.fromHsv(hue, 230, 255)
            secondary = QColor.fromHsv((hue + 60) % 360, 210, 255)
        else:
            primary = QColor(self._theme.accent)
            secondary = QColor(self._theme.accent_secondary)

        # Dark core disc
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(9, 12, 20, 228))
        painter.drawEllipse(QRectF(cx - 40, cy - 40, 80, 80))

        # Outer rotating segmented arcs
        pen_outer = QPen(primary, 2.5)
        painter.setPen(pen_outer)
        r_outer = QRectF(cx - 38, cy - 38, 76, 76)
        for i in range(3):
            start = int((self._angle + i * 120) * 16)
            painter.drawArc(r_outer, start, 70 * 16)

        # Counter-rotating inner ring
        pen_inner = QPen(secondary, 2.0)
        painter.setPen(pen_inner)
        r_inner = QRectF(cx - 28, cy - 28, 56, 56)
        for i in range(2):
            start = int((-self._angle * 1.4 + i * 180) * 16)
            painter.drawArc(r_inner, start, 110 * 16)

        # Breathing / Voice-reactive / Dance-reactive pulse core
        if self._state == PillState.LISTENING:
            pulse = 13.0 + self._rms * 11.0
        elif self._speaking:
            pulse = 13.0 + 4.5 * abs(math.sin(math.radians(self._angle * 2)))
        elif self._dance_active:
            freq = 4.0 if self._dance_style == "hype" else (3.0 if self._dance_style == "synth" else 1.8)
            pulse = 13.0 + 6.5 * abs(math.sin(math.radians(self._angle * freq)))
        else:
            pulse = 12.0 + 1.5 * math.sin(self._tick_count * 0.06)

        glow = QColor(primary)
        glow.setAlpha(135)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(cx - pulse, cy - pulse, pulse * 2, pulse * 2))

        # Living cursor-tracking iris (blinks periodically unless speaking/thinking)
        is_blinking = time.monotonic() < self._blink_until and not self._speaking
        ix = cx + self._look_x
        iy = cy + self._look_y
        if self._speaking:
            # Mini animated voice equalizer bars
            painter.setBrush(QColor("#F8FAFC"))
            for bar_idx in range(-2, 3):
                bar_h = 4.0 + 8.0 * abs(math.sin(math.radians(self._angle * 2.5 + bar_idx * 45)))
                bx = cx + bar_idx * 4.5 - 1.5
                painter.drawRoundedRect(QRectF(bx, cy - bar_h / 2.0, 3.0, bar_h), 1.5, 1.5)
        elif is_blinking:
            painter.setPen(QPen(QColor("#F8FAFC"), 2.0))
            painter.drawLine(int(ix - 6), int(iy), int(ix + 6), int(iy))
        else:
            painter.setBrush(QColor("#F8FAFC"))
            painter.drawEllipse(QRectF(ix - 4.5, iy - 4.5, 9.0, 9.0))
            painter.setBrush(QColor(9, 12, 20))
            painter.drawEllipse(QRectF(ix - 2.0, iy - 2.0, 4.0, 4.0))

        # Subtle bottom badge for Workshop / Timer
        if self._workshop_live or self._timer_text:
            painter.setPen(QColor("#F8FAFC"))
            painter.setFont(QFont("Segoe UI", 6, QFont.Bold))
            label = "WORKSHOP" if self._workshop_live else self._timer_text
            painter.drawText(QRectF(cx - 26, cy + 15, 52, 14), Qt.AlignCenter, label)
