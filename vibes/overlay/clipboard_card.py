"""Floating non-focus-stealing ClipboardVaultCard listing clips 1..9 with click-to-paste."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from vibes.overlay.pill_window import apply_no_activate_style


class ClipboardVaultCard(QWidget):
    """Dark glassmorphic card showing clips 1..9 above the pill; auto-dismisses after 15s."""

    clip_selected = Signal(int)  # 1-based clip index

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
        self.resize(440, 320)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(14, 12, 14, 12)
        self._root.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("Clipboard Time Machine")
        title.setStyleSheet("color: #38BDF8; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700;")
        btn_close = QPushButton("×")
        btn_close.setFixedSize(24, 24)
        btn_close.setStyleSheet(
            "QPushButton { background: #1E2536; color: #E2E8F0; border: 1px solid #2E374D; border-radius: 12px; font-weight: 700; }"
            "QPushButton:hover { border-color: #38BDF8; }"
        )
        btn_close.clicked.connect(self.dismiss)
        header.addWidget(title)
        header.addStretch()
        header.addWidget(btn_close)
        self._root.addLayout(header)

        self._list_layout = QVBoxLayout()
        self._list_layout.setSpacing(4)
        self._root.addLayout(self._list_layout)
        self._root.addStretch()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def show_clips(self, clips: list[str], anchor_center: QPoint) -> None:
        while self._list_layout.count():
            item = self._list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        display = clips[:9]
        if not display:
            lbl = QLabel("Clipboard history is empty.")
            lbl.setStyleSheet("color: #94A3B8; font-size: 12px;")
            self._list_layout.addWidget(lbl)
        else:
            for idx, text in enumerate(display, start=1):
                preview = " ".join(text.split())
                if len(preview) > 52:
                    preview = preview[:49] + "..."
                btn = QPushButton(f"[{idx}]  {preview}")
                btn.setStyleSheet(
                    "QPushButton { text-align: left; background: #151924; color: #E2E8F0; "
                    "border: 1px solid #252D40; border-radius: 7px; padding: 6px 10px; font-size: 12px; }"
                    "QPushButton:hover { border-color: #38BDF8; color: #38BDF8; }"
                )
                btn.clicked.connect(lambda _chk, n=idx: self._on_pick(n))
                self._list_layout.addWidget(btn)

        h = max(110, 56 + len(display) * 34)
        self.resize(440, h)
        x = max(12, anchor_center.x() - self.width() // 2)
        y = max(12, anchor_center.y() - self.height() - 14)
        self.move(x, y)
        self.show()
        self._timer.start(15000)

    def _on_pick(self, idx: int) -> None:
        self.dismiss()
        self.clip_selected.emit(idx)

    def dismiss(self) -> None:
        self._timer.stop()
        self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.fillPath(path, QColor(11, 13, 18, 240))
        painter.setPen(QPen(QColor(56, 189, 248, 120), 1.25))
        painter.drawPath(path)

