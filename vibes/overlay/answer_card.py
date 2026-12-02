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
from vibes.overlay.theme_tokens import (
    BG_ELEVATED,
    BG_OBSIDIAN,
    BORDER_SPECULAR,
    TEXT_PRIMARY,
    browser_qss,
    button_qss,
    primary_button_qss,
)


class AskScreenCard(QWidget):
    """Floating answer card docked above the Vibes pill with Copy / Copy OCR / Save to Notes / Insert / Close."""

    insert_requested = Signal(str)
    save_notes_requested = Signal(str)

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
        self._ocr_text = ""
        self.resize(480, 310)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("Ask Screen")
        title.setStyleSheet("color: #38BDF8; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700;")
        btn_close = QPushButton("×")
        btn_close.setFixedSize(26, 26)
        btn_close.setStyleSheet(
            f"QPushButton {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_SPECULAR}; border-radius: 13px; font-weight: 700; }}"
            "QPushButton:hover { border-color: #38BDF8; color: #FFFFFF; }"
        )
        btn_close.clicked.connect(self.hide)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(btn_close)
        root.addLayout(header)

        self._viewer = QTextBrowser()
        self._viewer.setOpenExternalLinks(True)
        self._viewer.setStyleSheet(browser_qss())
        root.addWidget(self._viewer)

        footer = QHBoxLayout()
        btn_copy = QPushButton("Copy")
        self._btn_copy_ocr = QPushButton("Copy OCR")
        self._btn_copy_ocr.setVisible(False)
        btn_notes = QPushButton("Save to Notes")
        btn_insert = QPushButton("Insert at Cursor")
        btn_style = button_qss()
        btn_copy.setStyleSheet(btn_style)
        self._btn_copy_ocr.setStyleSheet(btn_style)
        btn_notes.setStyleSheet(btn_style)
        btn_insert.setStyleSheet(primary_button_qss())
        btn_copy.clicked.connect(lambda: pyperclip.copy(self._answer_text))
        self._btn_copy_ocr.clicked.connect(lambda: pyperclip.copy(self._ocr_text))
        btn_notes.clicked.connect(lambda: self.save_notes_requested.emit(self._answer_text) if self._answer_text else None)
        btn_insert.clicked.connect(self._on_insert)
        footer.addStretch()
        footer.addWidget(btn_copy)
        footer.addWidget(self._btn_copy_ocr)
        footer.addWidget(btn_notes)
        footer.addWidget(btn_insert)
        root.addLayout(footer)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def set_ocr_text(self, ocr_text: str) -> None:
        self._ocr_text = (ocr_text or "").strip()
        self._btn_copy_ocr.setVisible(bool(self._ocr_text))

    def show_answer(self, markdown_text: str, anchor_center: QPoint, ocr_text: str = "") -> None:
        self.set_ocr_text(ocr_text)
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

