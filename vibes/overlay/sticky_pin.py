"""Floating always-on-top Screen-Pin Sticky Card with drag & wheel ghost-opacity."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget


class StickyPinWindow(QWidget):
    """Draggable, wheel-opacity-adjustable floating screenshot pin."""

    closed = Signal(object)

    def __init__(self, png_bytes: bytes) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._pixmap = QPixmap()
        if png_bytes:
            self._pixmap.loadFromData(png_bytes, "PNG")

        self._opacity = 1.0
        self._drag_offset: QPoint | None = None

        w = max(140, min(640, self._pixmap.width() + 12 if not self._pixmap.isNull() else 240))
        h = max(90, min(480, self._pixmap.height() + 12 if not self._pixmap.isNull() else 140))
        self.resize(w, h)

        self._btn_close = QPushButton("×", self)
        self._btn_close.setFixedSize(22, 22)
        self._btn_close.move(w - 28, 6)
        self._btn_close.setStyleSheet(
            "QPushButton { background: rgba(7,8,12,210); color: #E2E8F0; border: 1px solid rgba(255,255,255,36); "
            "border-radius: 11px; font-weight: 700; font-size: 12px; }"
            "QPushButton:hover { background: #EF4444; color: #FFFFFF; }"
        )
        self._btn_close.clicked.connect(self.close)

    def adjust_opacity(self, delta: float) -> float:
        self._opacity = max(0.35, min(1.0, self._opacity + delta))
        self.setWindowOpacity(self._opacity)
        return self._opacity

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_offset = None

    def wheelEvent(self, event) -> None:
        self.adjust_opacity(0.08 if event.angleDelta().y() > 0 else -0.08)

    def closeEvent(self, event) -> None:
        self.closed.emit(self)
        super().closeEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 14.0, 14.0)
        painter.fillPath(path, QColor(7, 8, 12, 240))

        if not self._pixmap.isNull():
            img_rect = rect.adjusted(6, 6, -6, -6)
            clip = QPainterPath()
            clip.addRoundedRect(img_rect, 10.0, 10.0)
            painter.save()
            painter.setClipPath(clip)
            painter.drawPixmap(
                img_rect.toRect(),
                self._pixmap.scaled(
                    img_rect.size().toSize(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ),
            )
            painter.restore()

        painter.setPen(QPen(QColor(255, 255, 255, 40), 1.0))
        painter.drawPath(path)


class StickyPinManager:
    """Manages active floating screenshot pins."""

    def __init__(self) -> None:
        self._pins: list[StickyPinWindow] = []

    def create_pin(self, png_bytes: bytes) -> StickyPinWindow:
        win = StickyPinWindow(png_bytes)
        win.closed.connect(lambda w: self._pins.remove(w) if w in self._pins else None)
        self._pins.append(win)
        win.show()
        return win

    def close_all(self) -> None:
        for w in list(self._pins):
            try:
                w.close()
            except Exception:
                pass
        self._pins.clear()

