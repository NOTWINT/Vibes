"""Sleek frameless Obsidian Glass Quick-Chat Popover for direct interactive typing to JARVIS."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

from vibes.overlay.theme_tokens import input_qss, primary_button_qss


class QuickChatPopover(QWidget):
    """Floating obsidian command input bar triggered from the Living JARVIS Orb."""

    command_submitted = Signal(str)

    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(376, 50)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(6)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Ask JARVIS anything or give a command...")
        self._input.setStyleSheet(input_qss())
        self._input.returnPressed.connect(self._submit)

        self._send_btn = QPushButton("Go")
        self._send_btn.setFixedWidth(48)
        self._send_btn.setStyleSheet(primary_button_qss())
        self._send_btn.clicked.connect(self._submit)

        layout.addWidget(self._input, 1)
        layout.addWidget(self._send_btn)

    def open_near(self, anchor_pos: QPoint) -> None:
        x = max(12, anchor_pos.x() - self.width() - 12)
        y = max(12, anchor_pos.y() + 24)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()
        self._input.selectAll()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.hide()
        super().changeEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def _submit(self) -> None:
        text = self._input.text().strip()
        self._input.clear()
        self.hide()
        if text:
            self.command_submitted.emit(text)
