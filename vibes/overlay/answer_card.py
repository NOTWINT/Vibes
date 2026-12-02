"""Frameless dark glassmorphic floating card for Ask Screen multimodal answers."""

from __future__ import annotations

import pyperclip
from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from vibes.overlay.pill_window import apply_no_activate_style


class AskScreenCard(QWidget):
    """Floating answer card docked above the Vibes pill with Copy / Insert / Close."""

    insert_requested = Signal(str)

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

        self._answer_text = ""
        self.resize(460, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Ask Screen")
        title.setStyleSheet("color: #38BDF8; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700;")
        btn_close = QPushButton("×")
        btn_close.setFixedSize(26, 26)
        btn_close.setStyleSheet(
            "QPushButton { background: #1E2536; color: #E2E8F0; border: 1px solid #2E374D; border-radius: 13px; font-weight: 700; }"
            "QPushButton:hover { border-color: #38BDF8; color: #FFFFFF; }"
        )
        btn_close.clicked.connect(self.hide)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(btn_close)
        root.addLayout(header)

        self._viewer = QTextBrowser()
        self._viewer.setOpenExternalLinks(True)
        self._viewer.setStyleSheet(
            "QTextBrowser { background: #0F131C; color: #E2E8F0; border: 1px solid #232A3B; "
            "border-radius: 8px; padding: 8px; font-family: 'Segoe UI'; font-size: 13px; }"
        )
        root.addWidget(self._viewer)

        footer = QHBoxLayout()
        btn_copy = QPushButton("Copy")
        btn_insert = QPushButton("Insert at Cursor")
        btn_style = (
            "QPushButton { background: #1E2536; color: #E2E8F0; border: 1px solid #2E374D; "
            "border-radius: 7px; padding: 6px 12px; font-weight: 600; }"
            "QPushButton:hover { border-color: #38BDF8; color: #FFFFFF; }"
        )
        btn_copy.setStyleSheet(btn_style)
        btn_insert.setStyleSheet(
            "QPushButton { background: #0284C7; color: #FFFFFF; border: 1px solid #38BDF8; "
            "border-radius: 7px; padding: 6px 12px; font-weight: 600; }"
            "QPushButton:hover { background: #0EA5E9; }"
        )
        btn_copy.clicked.connect(lambda: pyperclip.copy(self._answer_text))
        btn_insert.clicked.connect(self._on_insert)
        footer.addStretch()
        footer.addWidget(btn_copy)
        footer.addWidget(btn_insert)
        root.addLayout(footer)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def show_answer(self, markdown_text: str, anchor_center: QPoint) -> None:
        self._answer_text = markdown_text.strip()
        self._viewer.setMarkdown(self._answer_text)
        x = max(12, anchor_center.x() - self.width() // 2)
        y = max(12, anchor_center.y() - self.height() - 16)
        self.move(x, y)
        self.show()

    def _on_insert(self) -> None:
        if self._answer_text:
            text = self._answer_text
            self.hide()
            self.insert_requested.emit(text)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.fillPath(path, QColor(11, 13, 18, 240))
        painter.setPen(QPen(QColor(56, 189, 248, 120), 1.25))
        painter.drawPath(path)

