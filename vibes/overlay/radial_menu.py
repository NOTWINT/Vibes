"""Web-Shooter 6-slice cursor-centered Radial HUD menu (Alt+Space)."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from vibes.overlay.pill_window import apply_no_activate_style

RADIAL_SLICES: list[tuple[str, str]] = [
    ("ask_screen", "Ask Screen"),
    ("click_hints", "Click Hints"),
    ("karen_react", "Karen React"),
    ("clipboard_vault", "Clipboard"),
    ("vibes_vault", "Vibes Vault"),
    ("instant_kill", "Instant Kill"),
]


class RadialMenuWindow(QWidget):
    """6-slice circular radial HUD centered at the mouse cursor."""

    action_triggered = Signal(str)  # slice key

    SIZE = 280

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
        self.setMouseTracking(True)
        self.setFixedSize(self.SIZE, self.SIZE)

        self._hovered_idx: int = -1
        self._accent = QColor("#38BDF8")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def set_accent(self, accent: str) -> None:
        self._accent = QColor(accent)
        self.update()

    def open_at_cursor(self) -> None:
        pos = QCursor.pos()
        self.move(pos.x() - self.SIZE // 2, pos.y() - self.SIZE // 2)
        self._hovered_idx = -1
        self.show()
        self.update()

    def _index_at(self, pt: QPointF) -> int:
        cx, cy = self.SIZE / 2.0, self.SIZE / 2.0
        dx = pt.x() - cx
        dy = pt.y() - cy
        dist = math.hypot(dx, dy)
        if dist < 26.0 or dist > self.SIZE / 2.0:
            return -1
        angle = (math.degrees(math.atan2(-dy, dx)) + 360.0) % 360.0
        return int(angle // 60.0) % len(RADIAL_SLICES)

    def mouseMoveEvent(self, event) -> None:
        idx = self._index_at(event.position())
        if idx != self._hovered_idx:
            self._hovered_idx = idx
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        idx = self._index_at(event.position())
        self.hide()
        if 0 <= idx < len(RADIAL_SLICES):
            self.action_triggered.emit(RADIAL_SLICES[idx][0])

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cx, cy = self.SIZE / 2.0, self.SIZE / 2.0
        outer = QRectF(10, 10, self.SIZE - 20, self.SIZE - 20)

        for i, (_key, label) in enumerate(RADIAL_SLICES):
            start_deg = i * 60.0
            path = QPainterPath()
            path.moveTo(cx, cy)
            path.arcTo(outer, start_deg, 58.0)
            path.closeSubpath()

            is_hov = i == self._hovered_idx
            fill = QColor(self._accent if is_hov else QColor(15, 19, 28))
            fill.setAlpha(185 if is_hov else 225)
            painter.fillPath(path, fill)
            painter.setPen(QPen(self._accent if is_hov else QColor(56, 189, 248, 85), 1.4))
            painter.drawPath(path)

            mid_rad = math.radians(start_deg + 29.0)
            tx = cx + math.cos(mid_rad) * 86.0
            ty = cy - math.sin(mid_rad) * 86.0
            painter.setPen(QColor("#090C14" if is_hov else "#E2E8F0"))
            painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
            painter.drawText(QRectF(tx - 40, ty - 12, 80, 24), Qt.AlignCenter, label)

        # Center hub
        painter.setPen(QPen(self._accent, 1.5))
        painter.setBrush(QColor(9, 12, 20, 240))
        painter.drawEllipse(QRectF(cx - 26, cy - 26, 52, 52))
        painter.setPen(QColor("#E2E8F0"))
        painter.setFont(QFont("Segoe UI", 8, QFont.Bold))
        painter.drawText(QRectF(cx - 24, cy - 10, 48, 20), Qt.AlignCenter, "SUIT")

