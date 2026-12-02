"""Translucent bottom-center Apple-style Live Caption Bar ('Babel Fish')."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from vibes.overlay.pill_window import apply_no_activate_style
from vibes.overlay.theme_tokens import BG_ELEVATED, BG_OBSIDIAN, BORDER_SPECULAR, TEXT_MUTED, TEXT_PRIMARY


class CaptionBarWindow(QWidget):
    """Floating bottom-center subtitle pill showing the last 2 live caption lines."""

    summarize_requested = Signal()
    closed_requested = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._drag_offset: QPoint | None = None
        self.resize(620, 74)

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 10, 12, 10)
        root.setSpacing(10)

        self._lbl_drag = QLabel("⋮⋮")
        self._lbl_drag.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 13px; font-weight: 700;")
        self._lbl_drag.setCursor(Qt.CursorShape.SizeAllCursor)
        root.addWidget(self._lbl_drag)

        self._lbl_text = QLabel("Listening for system audio...")
        self._lbl_text.setWordWrap(True)
        self._lbl_text.setStyleSheet(f"color: {TEXT_PRIMARY}; font-family: 'Segoe UI'; font-size: 13px; font-weight: 600;")
        root.addWidget(self._lbl_text, 1)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(4)
        btn_sum = QPushButton("Summarize")
        btn_sum.setFixedSize(74, 22)
        btn_sum.setStyleSheet(
            "QPushButton { background: rgba(56,189,248,55); color: #E0F2FE; border: 1px solid #38BDF8; "
            "border-radius: 8px; font-size: 10px; font-weight: 700; }"
        )
        btn_sum.clicked.connect(self.summarize_requested.emit)

        btn_close = QPushButton("Close")
        btn_close.setFixedSize(74, 20)
        btn_close.setStyleSheet(
            f"QPushButton {{ background: {BG_ELEVATED}; color: {TEXT_MUTED}; "
            f"border: 1px solid {BORDER_SPECULAR}; border-radius: 8px; font-size: 10px; }}"
        )
        btn_close.clicked.connect(self._on_close)
        btn_col.addWidget(btn_sum)
        btn_col.addWidget(btn_close)
        root.addLayout(btn_col)
        self._reposition_bottom_center()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def _reposition_bottom_center(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            sg = screen.availableGeometry()
            x = sg.x() + (sg.width() - self.width()) // 2
            y = sg.y() + sg.height() - self.height() - 28
            self.move(x, y)

    def set_lines(self, lines: list[str]) -> None:
        text = "\n".join(lines[-2:]).strip()
        self._lbl_text.setText(text or "Listening for system audio...")

    def _on_close(self) -> None:
        self.hide()
        self.closed_requested.emit()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag_offset = None

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 20.0, 20.0)
        painter.fillPath(path, QColor(5, 5, 7, 209))  # #050507 @ ~82% opacity
        painter.setPen(QPen(QColor(255, 255, 255, 32), 1.0))
        painter.drawPath(path)

