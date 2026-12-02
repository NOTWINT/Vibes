"""Floating Holocron Burn-After-Reading QR Popup with live countdown."""

from __future__ import annotations

import io

from PIL import Image
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget


class QrPopupWindow(QWidget):
    """Displays a scannable Holocron QR code with live TTL countdown."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setStyleSheet(
            "QWidget { background: #0a0e17; color: #e2e8f0; border: 1px solid #38bdf8; border-radius: 12px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(8)

        self._lbl_title = QLabel("HOLOCRON DROP (1x Burn-After-Reading)")
        self._lbl_title.setStyleSheet("font-weight: 700; color: #38bdf8; border: none;")
        self._lbl_qr = QLabel()
        self._lbl_qr.setAlignment(Qt.AlignCenter)
        self._lbl_qr.setStyleSheet("border: none;")
        self._lbl_url = QLabel("")
        self._lbl_url.setWordWrap(True)
        self._lbl_url.setStyleSheet("font-size: 10px; color: #94a3b8; border: none;")
        self._lbl_ttl = QLabel("")
        self._lbl_ttl.setAlignment(Qt.AlignCenter)
        self._lbl_ttl.setStyleSheet("font-weight: 600; color: #fbbf24; border: none;")
        btn_close = QPushButton("Dismiss")
        btn_close.clicked.connect(self.hide)

        lay.addWidget(self._lbl_title)
        lay.addWidget(self._lbl_qr)
        lay.addWidget(self._lbl_url)
        lay.addWidget(self._lbl_ttl)
        lay.addWidget(btn_close)

        self._remaining = 0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

    def show_qr(self, pil_img: Image.Image, url: str, ttl_sec: int = 300) -> None:
        buf = io.BytesIO()
        pil_img.resize((220, 220), Image.Resampling.NEAREST).save(buf, format="PNG")
        pm = QPixmap()
        pm.loadFromData(buf.getvalue(), "PNG")
        self._lbl_qr.setPixmap(pm)
        self._lbl_url.setText(url)
        self._remaining = max(1, int(ttl_sec))
        self._update_ttl_label()
        self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start()

    def _tick(self) -> None:
        self._remaining -= 1
        if self._remaining <= 0:
            self._timer.stop()
            self.hide()
            return
        self._update_ttl_label()

    def _update_ttl_label(self) -> None:
        m, s = divmod(self._remaining, 60)
        self._lbl_ttl.setText(f"Self-destructs in {m:02d}:{s:02d}")

