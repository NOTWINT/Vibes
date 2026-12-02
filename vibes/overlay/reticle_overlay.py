"""Click-through full-screen tactical targeting reticles and scanner sweep overlay."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

from vibes.overlay.hint_overlay import apply_clickthrough_overlay_style


class ReticleOverlayWindow(QWidget):
    """Renders 450ms glowing corner brackets or a cyan scanner laser sweep over target rects."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._target_rect: QRectF | None = None
        self._label = "TARGET LOCKED"
        self._accent = QColor("#38BDF8")
        self._sweep_mode = False
        self._sweep_y = 0.0
        self._origin_x = 0
        self._origin_y = 0

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._clear)

        self._sweep_timer = QTimer(self)
        self._sweep_timer.setInterval(16)
        self._sweep_timer.timeout.connect(self._tick_sweep)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_clickthrough_overlay_style(int(self.winId()))

    def _span_screens(self) -> None:
        screens = QGuiApplication.screens()
        if screens:
            vrect = screens[0].geometry()
            for s in screens[1:]:
                vrect = vrect.united(s.geometry())
            self._origin_x = vrect.x()
            self._origin_y = vrect.y()
            self.setGeometry(vrect)
        else:
            self._origin_x = 0
            self._origin_y = 0
            self.setGeometry(0, 0, 1920, 1080)

    def flash_target(self, bounds: list[int], label: str = "TARGET LOCKED", accent: str = "#38BDF8") -> None:
        if len(bounds) != 4 or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            return
        self._span_screens()
        self._sweep_timer.stop()
        self._sweep_mode = False
        self._target_rect = QRectF(
            bounds[0] - self._origin_x,
            bounds[1] - self._origin_y,
            bounds[2] - bounds[0],
            bounds[3] - bounds[1],
        )
        self._label = label
        self._accent = QColor(accent)
        self.show()
        self.update()
        self._hide_timer.start(450)

    def run_scanner_sweep(self, bounds: list[int] | None = None, accent: str = "#38BDF8") -> None:
        self._span_screens()
        self._hide_timer.stop()
        if bounds and len(bounds) == 4 and bounds[2] > bounds[0] and bounds[3] > bounds[1]:
            self._target_rect = QRectF(
                bounds[0] - self._origin_x,
                bounds[1] - self._origin_y,
                bounds[2] - bounds[0],
                bounds[3] - bounds[1],
            )
        else:
            self._target_rect = QRectF(0, 0, self.width(), self.height())
        self._accent = QColor(accent)
        self._sweep_mode = True
        self._sweep_y = self._target_rect.top()
        self.show()
        self._sweep_timer.start()

    def _tick_sweep(self) -> None:
        if not self._target_rect:
            self._clear()
            return
        step = max(12.0, self._target_rect.height() / 22.0)
        self._sweep_y += step
        if self._sweep_y >= self._target_rect.bottom():
            self._clear()
            return
        self.update()

    def _clear(self) -> None:
        self._sweep_timer.stop()
        self._hide_timer.stop()
        self._sweep_mode = False
        self._target_rect = None
        self.hide()

    def paintEvent(self, event) -> None:
        if not self._target_rect:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        r = self._target_rect

        if self._sweep_mode:
            grad = QLinearGradient(r.left(), self._sweep_y - 24, r.left(), self._sweep_y + 4)
            c0 = QColor(self._accent)
            c0.setAlpha(0)
            c1 = QColor(self._accent)
            c1.setAlpha(150)
            grad.setColorAt(0.0, c0)
            grad.setColorAt(1.0, c1)
            painter.fillRect(QRectF(r.left(), max(r.top(), self._sweep_y - 24), r.width(), 24), grad)
            painter.setPen(QPen(self._accent, 2.5))
            painter.drawLine(int(r.left()), int(self._sweep_y), int(r.right()), int(self._sweep_y))
            return

        # Corner brackets
        pen = QPen(self._accent, 2.5)
        painter.setPen(pen)
        cl = min(16.0, r.width() / 3.0, r.height() / 3.0)
        l, t, ri, b = r.left(), r.top(), r.right(), r.bottom()
        painter.drawLine(int(l), int(t), int(l + cl), int(t))
        painter.drawLine(int(l), int(t), int(l), int(t + cl))
        painter.drawLine(int(ri), int(t), int(ri - cl), int(t))
        painter.drawLine(int(ri), int(t), int(ri), int(t + cl))
        painter.drawLine(int(l), int(b), int(l + cl), int(b))
        painter.drawLine(int(l), int(b), int(l), int(b - cl))
        painter.drawLine(int(ri), int(b), int(ri - cl), int(b))
        painter.drawLine(int(ri), int(b), int(ri), int(b - cl))

        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        painter.drawText(int(l), max(12, int(t - 6)), self._label)

