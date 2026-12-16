"""Fullscreen region selector ('E.D.I.T.H. Lens') for Snip-to-Solve."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget


class SnipOverlayWindow(QWidget):
    """Translucent dark glass fullscreen overlay for DPI-aware region capture."""

    snip_captured = Signal(bytes)  # PNG bytes
    snip_cancelled = Signal()

    def __init__(self, accent_hex: str = "#38BDF8") -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._accent = QColor(accent_hex)
        self._origin = QPoint()
        self._current = QPoint()
        self._selecting = False
        self._frozen_screen: QPixmap | None = None

    def start_snip(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            vg = screen.geometry()
            self.setGeometry(vg)
            try:
                self._frozen_screen = screen.grabWindow(0)
            except Exception:
                self._frozen_screen = None
        else:
            self.resize(1280, 720)
        self._origin = QPoint()
        self._current = QPoint()
        self._selecting = False
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._selecting = False
            self.hide()
            self.snip_cancelled.emit()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self._selecting = True
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self._selecting = False
            self.hide()
            self.snip_cancelled.emit()

    def mouseMoveEvent(self, event) -> None:
        if self._selecting:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            rect = QRect(self._origin, self._current).normalized()
            self.hide()
            if rect.width() < 8 or rect.height() < 8:
                self.snip_cancelled.emit()
                return
            png_bytes = self._capture_rect_png(rect)
            if png_bytes:
                self.snip_captured.emit(png_bytes)
            else:
                self.snip_cancelled.emit()

    def _capture_rect_png(self, rect: QRect) -> bytes:
        pm = self._frozen_screen
        if pm is None or pm.isNull():
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                pm = screen.grabWindow(0)
        if pm is None or pm.isNull():
            return b""
        dpr = pm.devicePixelRatio() or 1.0
        scaled = QRect(
            int(round(rect.x() * dpr)),
            int(round(rect.y() * dpr)),
            max(1, int(round(rect.width() * dpr))),
            max(1, int(round(rect.height() * dpr))),
        ).intersected(pm.rect())
        if scaled.isEmpty():
            return b""
        cropped = pm.copy(scaled)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        cropped.save(buf, "PNG")
        return bytes(buf.data())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = self.rect()

        if self._selecting:
            sel = QRect(self._origin, self._current).normalized()
            outer = QPainterPath()
            outer.addRect(full)
            inner = QPainterPath()
            inner.addRect(sel)
            painter.fillPath(outer.subtracted(inner), QColor(5, 7, 12, 138))

            painter.setPen(QPen(self._accent, 2.0))
            painter.drawRect(sel)

            badge_text = f"{sel.width()} × {sel.height()}"
            bx = min(self.width() - 96, sel.right() + 8)
            by = max(12, sel.top() - 26)
            painter.fillRect(bx, by, 86, 22, QColor(5, 5, 7, 230))
            painter.setPen(QColor("#F8FAFC"))
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            painter.drawText(bx, by, 86, 22, Qt.AlignCenter, badge_text)
        else:
            painter.fillRect(full, QColor(5, 7, 12, 118))
            painter.setPen(QColor("#E2E8F0"))
            painter.setFont(QFont("Segoe UI", 12, QFont.Weight.DemiBold))
            painter.drawText(full, Qt.AlignTop | Qt.AlignHCenter, "\nDrag to snip a region to solve / explain  •  Esc to cancel")

