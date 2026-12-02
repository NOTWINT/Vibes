"""Frameless, translucent, non-focus-stealing VibesPillWindow and ToastChip."""

from __future__ import annotations

import ctypes
import math
import sys

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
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
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget

from vibes.models import PillState, VibesMode
from vibes.ui.themes import ThemePalette, get_theme

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


def apply_no_activate_style(hwnd: int) -> bool:
    """Apply WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW to a Win32 window."""
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_style = ex_style | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        return True
    except Exception:
        return False


class ToastChip(QWidget):
    """Floating non-focus-stealing toast chip positioned above the pill."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self._label = QLabel(self)
        self._label.setStyleSheet(
            "color: #E2E8F0; font-family: 'Segoe UI'; font-size: 12px; font-weight: 500; padding: 6px 12px;"
        )
        self._label.setWordWrap(False)

        self._opacity = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity)

        self._fade_anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade_anim.setDuration(350)
        self._fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._fade_anim.finished.connect(self._on_fade_finished)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._start_fade_out)

        self._meter_mode = False
        self._meter_percent = 0
        self._meter_accent = "#38BDF8"

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def show_message(self, text: str, total_ms: float, anchor_center: QPoint) -> None:
        display = text.strip()
        if len(display) > 72:
            display = display[:69] + "..."
        if total_ms > 0:
            display = f"{display}  ·  {int(round(total_ms))} ms"

        self._meter_mode = False
        self._hide_timer.stop()
        self._fade_anim.stop()
        self._opacity.setOpacity(1.0)

        self._label.setText(display)
        self._label.adjustSize()
        w = max(140, min(520, self._label.width() + 8))
        h = self._label.height() + 4
        self._label.setGeometry(4, 2, w - 8, h - 4)
        self.resize(w, h)

        x = anchor_center.x() - w // 2
        y = anchor_center.y() - h - 10
        self.move(x, max(8, y))
        self.show()
        self.update()
        self._hide_timer.start(2500)

    def show_meter(self, label: str, percent: int, anchor_center: QPoint, accent: str = "#38BDF8") -> None:
        """Display an animated OSD progress meter above the pill (auto-fades after 2s)."""
        self._meter_mode = True
        self._meter_percent = max(0, min(100, int(percent)))
        self._meter_accent = accent

        self._hide_timer.stop()
        self._fade_anim.stop()
        self._opacity.setOpacity(1.0)

        self._label.setText(f"{label}  {self._meter_percent}%")
        self._label.adjustSize()
        w = 240
        h = 46
        self._label.setGeometry(10, 4, w - 20, 22)
        self.resize(w, h)

        x = anchor_center.x() - w // 2
        y = anchor_center.y() - h - 10
        self.move(x, max(8, y))
        self.show()
        self.update()
        self._hide_timer.start(2000)

    def _start_fade_out(self) -> None:
        self._fade_anim.setStartValue(1.0)
        self._fade_anim.setEndValue(0.0)
        self._fade_anim.start()

    def _on_fade_finished(self) -> None:
        if self._opacity.opacity() <= 0.01:
            self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor(15, 19, 28, 232))
        painter.setPen(QPen(QColor(56, 189, 248, 95), 1.0))
        painter.drawPath(path)

        if self._meter_mode:
            bar_x, bar_y, bar_w, bar_h = 12.0, 31.0, self.width() - 24.0, 7.0
            track = QPainterPath()
            track.addRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 3.5, 3.5)
            painter.fillPath(track, QColor(30, 41, 59, 210))

            fill_w = max(0.0, bar_w * (self._meter_percent / 100.0))
            if fill_w > 0:
                fill_path = QPainterPath()
                fill_path.addRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 3.5, 3.5)
                grad = QLinearGradient(bar_x, bar_y, bar_x + bar_w, bar_y)
                grad.setColorAt(0.0, QColor(self._meter_accent))
                grad.setColorAt(1.0, QColor("#A855F7"))
                painter.fillPath(fill_path, grad)


class SpeechBubble(QWidget):
    """5-second auto-fading non-focus-stealing Suit Speech Bubble for Karen/ScreenWatch quips."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self._accent = QColor("#38BDF8")
        self._label = QLabel(self)
        self._label.setWordWrap(True)
        self._label.setStyleSheet(
            "color: #F8FAFC; font-family: 'Segoe UI'; font-size: 12px; font-weight: 500; padding: 8px 14px;"
        )
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def mousePressEvent(self, event) -> None:
        self.hide()

    def show_quip(self, text: str, anchor_center: QPoint, below: bool = True, accent: str = "#38BDF8") -> None:
        self._accent = QColor(accent)
        self._label.setText(text.strip())
        self._label.setFixedWidth(320)
        self._label.adjustSize()
        w = max(180, min(360, self._label.width() + 12))
        h = self._label.height() + 8
        self._label.setGeometry(6, 4, w - 12, h - 8)
        self.resize(w, h)

        x = max(10, anchor_center.x() - w // 2)
        y = (anchor_center.y() + 12) if below else max(10, anchor_center.y() - h - 12)
        self.move(x, y)
        self.show()
        self.update()
        self._hide_timer.start(5000)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor(9, 12, 20, 236))
        c = QColor(self._accent)
        c.setAlpha(140)
        painter.setPen(QPen(c, 1.25))
        painter.drawPath(path)


class VibesPillWindow(QWidget):
    """Always-on-top glassmorphic floating pill that never steals keyboard focus."""

    mode_cycle_requested = Signal()
    position_changed = Signal(int, int)

    IDLE_WIDTH = 176
    ACTIVE_WIDTH = 280
    PILL_HEIGHT = 44
    NUM_BARS = 14

    def __init__(
        self,
        initial_x: int | None = None,
        initial_y: int | None = None,
        hud_style: str = "dynamic_island",
    ) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self._state = PillState.IDLE
        self._mode = VibesMode.AUTO
        self._hud_style = hud_style
        self._theme: ThemePalette = get_theme("homecoming_cyan")
        self._instant_kill = False
        self._timer_text = ""
        self._now_playing_title = ""
        self._workshop_live = False
        self._eq_phase = 0.0
        self._bars = [0.08] * self.NUM_BARS
        self._shimmer_phase = 0.0
        self._drag_offset: QPoint | None = None
        self._drag_moved = False

        self._toast = ToastChip()
        self._speech_bubble = SpeechBubble()

        self.resize(self.IDLE_WIDTH, self.PILL_HEIGHT)
        self._place_initial(initial_x, initial_y)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(33)
        self._anim_timer.timeout.connect(self._tick_animation)
        self._anim_timer.start()

        self._width_anim = QPropertyAnimation(self, b"minimumWidth", self)
        self._width_anim.setDuration(180)
        self._width_anim.setEasingCurve(QEasingCurve.OutCubic)

    def _place_initial(self, x: int | None, y: int | None) -> None:
        screen = QGuiApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080).toRect()
        if x is not None and y is not None:
            self.move(x, y)
        elif self._hud_style == "dynamic_island":
            cx = geo.x() + (geo.width() - self.width()) // 2
            cy = geo.y() + 10
            self.move(cx, cy)
        else:
            cx = geo.x() + (geo.width() - self.width()) // 2
            cy = geo.y() + geo.height() - self.height() - 28
            self.move(cx, cy)

    def set_hud_style(self, style: str) -> None:
        self._hud_style = style
        self._place_initial(None, None)
        self.update()

    def set_theme(self, theme_name: str) -> None:
        self._theme = get_theme(theme_name)
        self.update()

    def set_instant_kill(self, active: bool) -> None:
        self._instant_kill = active
        self.update()

    def set_workshop_live(self, active: bool) -> None:
        self._workshop_live = bool(active)
        self.update()

    def show_speech_bubble(self, text: str) -> None:
        is_top = self._hud_style == "dynamic_island" or self.y() < 160
        anchor = QPoint(self.x() + self.width() // 2, self.y() + self.height() if is_top else self.y())
        accent = "#EF4444" if self._instant_kill else self._theme.accent
        self._speech_bubble.show_quip(text, anchor, below=is_top, accent=accent)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def set_state(self, state_str: str) -> None:
        try:
            new_state = PillState(state_str)
        except ValueError:
            new_state = PillState.IDLE
        self._state = new_state

        target_w = (
            self.ACTIVE_WIDTH
            if new_state in (PillState.LISTENING, PillState.THINKING, PillState.EXECUTING)
            else self.IDLE_WIDTH
        )
        if self._timer_text:
            target_w += 58
        center_x = self.x() + self.width() // 2
        self.setFixedSize(target_w, self.PILL_HEIGHT)
        self.move(center_x - target_w // 2, self.y())
        self.update()

    def set_timer_text(self, mm_ss: str) -> None:
        self._timer_text = mm_ss.strip()
        self.set_state(self._state.value)

    def set_now_playing(self, title: str, playing: bool) -> None:
        self._now_playing_title = title.strip()[:22] if (playing and title.strip()) else ""
        self.update()

    def show_meter(self, label: str, percent: int, accent: str = "#38BDF8") -> None:
        anchor = QPoint(self.x() + self.width() // 2, self.y())
        self._toast.show_meter(label, percent, anchor, accent=accent)

    def set_mode(self, mode_str: str) -> None:
        try:
            self._mode = VibesMode(mode_str)
        except ValueError:
            pass
        self.update()

    def update_rms(self, rms: float) -> None:
        val = max(0.06, min(1.0, float(rms)))
        self._bars.pop(0)
        self._bars.append(val)
        if self._state == PillState.LISTENING:
            self.update()

    def show_toast(self, message: str, total_ms: float) -> None:
        anchor = QPoint(self.x() + self.width() // 2, self.y())
        self._toast.show_message(message, total_ms, anchor)

    def _tick_animation(self) -> None:
        if self._state in (PillState.THINKING, PillState.EXECUTING):
            self._shimmer_phase = (self._shimmer_phase + 0.08) % 1.0
            self.update()
        elif self._state == PillState.IDLE:
            if self._now_playing_title:
                self._eq_phase = (self._eq_phase + 0.18) % (2.0 * math.pi)
                self.update()
            # Gentle decay of waveform bars
            changed = False
            for i in range(len(self._bars)):
                if self._bars[i] > 0.09:
                    self._bars[i] *= 0.82
                    changed = True
            if changed:
                self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.LeftButton):
            self._drag_moved = True
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            self.move(new_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            if self._drag_moved:
                self.position_changed.emit(self.x(), self.y())
            else:
                # Click on the right-side mode badge cycles mode without stealing focus
                if event.position().x() >= self.width() - 78:
                    self.mode_cycle_requested.emit()
            self._drag_offset = None
            self._drag_moved = False
            event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        radius = h / 2.0
        rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

        # Frosted obsidian capsule (#0B0D12 at ~85% opacity = 217)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.fillPath(path, QColor(11, 13, 18, 217))

        # Subtle border glow
        if self._state == PillState.LISTENING:
            border_color = QColor(56, 189, 248, 175)
        elif self._state in (PillState.THINKING, PillState.EXECUTING):
            border_color = QColor(168, 85, 247, 175)
        elif self._state == PillState.ERROR:
            border_color = QColor(239, 68, 68, 190)
        else:
            border_color = QColor(148, 163, 184, 55)
        painter.setPen(QPen(border_color, 1.25))
        painter.drawPath(path)

        # Shimmer sweep during Thinking/Executing
        if self._state in (PillState.THINKING, PillState.EXECUTING):
            sx = w * self._shimmer_phase
            shimmer = QLinearGradient(sx - 60, 0, sx + 60, 0)
            shimmer.setColorAt(0.0, QColor(56, 189, 248, 0))
            shimmer.setColorAt(0.5, QColor(168, 85, 247, 70))
            shimmer.setColorAt(1.0, QColor(56, 189, 248, 0))
            painter.save()
            painter.setClipPath(path)
            painter.fillRect(rect, shimmer)
            painter.restore()

        # Left glowing status dot
        dot_colors = {
            VibesMode.AUTO: QColor(56, 189, 248),     # Cyan
            VibesMode.DICTATE: QColor(52, 211, 153),  # Emerald
            VibesMode.NAVIGATE: QColor(168, 85, 247), # Violet
        }
        dot_color = dot_colors.get(self._mode, QColor(56, 189, 248))
        if self._state == PillState.ERROR:
            dot_color = QColor(239, 68, 68)

        dot_cx, dot_cy = 20.0, h / 2.0
        glow = QColor(dot_color)
        glow.setAlpha(75)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow)
        painter.drawEllipse(QRectF(dot_cx - 8, dot_cy - 8, 16, 16))
        painter.setBrush(dot_color)
        painter.drawEllipse(QRectF(dot_cx - 4.5, dot_cy - 4.5, 9, 9))

        # Center area: waveform bars (Listening) or status text (Idle/Thinking)
        mode_badge_w = 72
        timer_badge_w = 54 if self._timer_text else 0
        center_left = 36
        center_right = w - mode_badge_w - timer_badge_w - 14

        if self._state == PillState.LISTENING:
            avail_w = max(40, center_right - center_left)
            bar_w = 4.0
            gap = (avail_w - self.NUM_BARS * bar_w) / max(1, self.NUM_BARS - 1)
            grad = QLinearGradient(center_left, 0, center_right, 0)
            grad.setColorAt(0.0, QColor("#38BDF8"))
            grad.setColorAt(1.0, QColor("#A855F7"))
            painter.setBrush(grad)
            for i, amp in enumerate(self._bars):
                bh = max(4.0, amp * (h - 16.0))
                bx = center_left + i * (bar_w + gap)
                by = (h - bh) / 2.0
                painter.drawRoundedRect(QRectF(bx, by, bar_w, bh), 2.0, 2.0)
        else:
            if self._state == PillState.IDLE and self._workshop_live:
                painter.setBrush(QColor("#22C55E"))
                painter.setPen(Qt.NoPen)
                painter.drawEllipse(QRectF(center_left + 2, (h - 8.0) / 2.0, 8.0, 8.0))
                label_text = "WORKSHOP LIVE"
                text_x = center_left + 15
            elif self._state == PillState.IDLE and self._now_playing_title:
                # Compact ♪ <Title> with 3 subtle animated equalizer bars
                painter.setBrush(QColor(self._theme.accent))
                painter.setPen(Qt.NoPen)
                for i in range(3):
                    eh = 5.0 + 7.0 * abs(math.sin(self._eq_phase + i * 1.1))
                    painter.drawRoundedRect(QRectF(center_left + i * 5, (h - eh) / 2.0, 3.0, eh), 1.5, 1.5)
                label_text = f"♪ {self._now_playing_title}"
                text_x = center_left + 18
            else:
                label_text = {
                    PillState.IDLE: "Vibes",
                    PillState.THINKING: "Thinking...",
                    PillState.EXECUTING: "Executing...",
                    PillState.ERROR: "Error",
                }.get(self._state, "Vibes")
                text_x = center_left
            painter.setPen(QColor(226, 232, 240, 225))
            font = QFont("Segoe UI", 9, QFont.DemiBold)
            painter.setFont(font)
            painter.drawText(
                QRectF(text_x, 0, max(20, center_right - text_x), h),
                Qt.AlignVCenter | Qt.AlignLeft,
                label_text,
            )

        # Optional live timer badge beside mode pill
        if self._timer_text:
            t_rect = QRectF(w - mode_badge_w - timer_badge_w - 12, 9, timer_badge_w, h - 18)
            t_path = QPainterPath()
            t_path.addRoundedRect(t_rect, 11, 11)
            painter.fillPath(t_path, QColor(56, 189, 248, 30))
            painter.setPen(QPen(QColor(56, 189, 248, 120), 1.0))
            painter.drawPath(t_path)
            painter.setPen(QColor("#38BDF8"))
            painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
            painter.drawText(t_rect, Qt.AlignCenter, self._timer_text)

        # Right mode indicator badge
        badge_rect = QRectF(w - mode_badge_w - 8, 9, mode_badge_w, h - 18)
        badge_path = QPainterPath()
        badge_path.addRoundedRect(badge_rect, 11, 11)
        painter.fillPath(badge_path, QColor(255, 255, 255, 20))
        painter.setPen(QPen(QColor(255, 255, 255, 35), 1.0))
        painter.drawPath(badge_path)

        painter.setPen(dot_color)
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        painter.drawText(badge_rect, Qt.AlignCenter, self._mode.value)

