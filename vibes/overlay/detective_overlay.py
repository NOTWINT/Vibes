"""DetectiveOverlay: Scouter Eyes OCR boxes, Detective Vision wireframes, and Enhance! Loupe."""

from __future__ import annotations

import io
from typing import Callable

from PIL import Image
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class DetectiveOverlay(QWidget):
    """Multi-mode tactical overlay for Scouter Eyes, Detective Vision, and Enhance! Loupe."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._mode = "none"  # "scouter" | "detective" | "enhance"
        self._ocr_lines: list[dict] = []
        self._uia_nodes: list = []
        self._cursor_hex: str = "#000000"
        self._connections: list[str] = []

        self._on_copy: Callable[[str], None] | None = None
        self._on_translate: Callable[[str], None] | None = None
        self._on_explain: Callable[[str], None] | None = None

        # Floating mini action bar for Scouter clicked box
        self._action_bar = QFrame(self)
        self._action_bar.setStyleSheet(
            "QFrame { background: #0f172a; border: 1px solid #38bdf8; border-radius: 8px; padding: 4px; }"
        )
        ab_lay = QHBoxLayout(self._action_bar)
        ab_lay.setContentsMargins(6, 4, 6, 4)
        ab_lay.setSpacing(6)
        self._selected_text = ""
        for lbl, fn in (
            ("Copy", lambda: self._fire_scouter_action(self._on_copy)),
            ("Translate", lambda: self._fire_scouter_action(self._on_translate)),
            ("Explain", lambda: self._fire_scouter_action(self._on_explain)),
            ("Close", self.dismiss),
        ):
            b = QPushButton(lbl)
            b.setStyleSheet("background: #1e293b; color: #e2e8f0; border: 0; border-radius: 5px; padding: 4px 8px;")
            b.clicked.connect(fn)
            ab_lay.addWidget(b)
        self._action_bar.hide()

        # Enhance! Loupe card
        self._loupe_card = QFrame(self)
        self._loupe_card.setStyleSheet(
            "QFrame { background: rgba(10, 15, 28, 0.95); border: 2px solid #38bdf8; border-radius: 10px; padding: 8px; }"
        )
        lc_lay = QVBoxLayout(self._loupe_card)
        self._loupe_img = QLabel()
        self._loupe_txt = QLabel("")
        self._loupe_txt.setWordWrap(True)
        self._loupe_txt.setStyleSheet("color: #e2e8f0; font-size: 11px; border: none;")
        btn_close_l = QPushButton("Close (Esc)")
        btn_close_l.clicked.connect(self.dismiss)
        lc_lay.addWidget(self._loupe_img)
        lc_lay.addWidget(self._loupe_txt)
        lc_lay.addWidget(btn_close_l)
        self._loupe_card.hide()

    def _fire_scouter_action(self, cb: Callable[[str], None] | None) -> None:
        txt = self._selected_text
        self.dismiss()
        if cb and txt:
            cb(txt)

    def show_scouter(
        self,
        lines: list[dict],
        on_copy: Callable[[str], None] | None = None,
        on_translate: Callable[[str], None] | None = None,
        on_explain: Callable[[str], None] | None = None,
    ) -> None:
        self._mode = "scouter"
        self._ocr_lines = list(lines)
        self._on_copy = on_copy
        self._on_translate = on_translate
        self._on_explain = on_explain
        self._action_bar.hide()
        self._loupe_card.hide()
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        self.raise_()
        self.activateWindow()
        self.update()

    def show_detective(self, uia_nodes: list, cursor_hex: str, connections: list[str]) -> None:
        self._mode = "detective"
        self._uia_nodes = list(uia_nodes)
        self._cursor_hex = cursor_hex
        self._connections = list(connections[:8])
        self._action_bar.hide()
        self._loupe_card.hide()
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        self.raise_()
        self.activateWindow()
        self.update()

    def show_enhance(self, pil_crop: Image.Image, ocr_text: str, cursor_pos: QPoint) -> None:
        self._mode = "enhance"
        self._action_bar.hide()
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())

        zoomed = pil_crop.resize((260, 260), Image.Resampling.NEAREST)
        buf = io.BytesIO()
        zoomed.save(buf, format="PNG")
        pm = QPixmap()
        pm.loadFromData(buf.getvalue(), "PNG")
        self._loupe_img.setPixmap(pm)
        self._loupe_txt.setText(ocr_text[:280] or "(No text detected in crop)")
        self._loupe_card.adjustSize()
        px = min(self.width() - self._loupe_card.width() - 20, max(10, cursor_pos.x() + 20))
        py = min(self.height() - self._loupe_card.height() - 20, max(10, cursor_pos.y() + 20))
        self._loupe_card.move(px, py)
        self._loupe_card.show()
        self.show()
        self.raise_()
        self.activateWindow()
        self.update()

    def dismiss(self) -> None:
        self._mode = "none"
        self._action_bar.hide()
        self._loupe_card.hide()
        self.hide()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()

    def mousePressEvent(self, event) -> None:
        if self._mode == "scouter":
            pos = event.position().toPoint()
            gx, gy = pos.x() + self.x(), pos.y() + self.y()
            for ln in self._ocr_lines:
                r = QRect(ln["x"], ln["y"], ln["w"], ln["h"])
                if r.contains(gx, gy):
                    self._selected_text = ln["text"]
                    self._action_bar.adjustSize()
                    self._action_bar.move(
                        max(8, min(self.width() - self._action_bar.width() - 8, pos.x())),
                        max(8, pos.y() - self._action_bar.height() - 6),
                    )
                    self._action_bar.show()
                    return
        self.dismiss()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._mode == "scouter":
            painter.fillRect(self.rect(), QColor(5, 10, 20, 45))
            pen = QPen(QColor("#38BDF8"), 1.5)
            painter.setPen(pen)
            for ln in self._ocr_lines:
                painter.drawRoundedRect(
                    QRect(ln["x"] - self.x(), ln["y"] - self.y(), ln["w"], ln["h"]),
                    4,
                    4,
                )
        elif self._mode == "detective":
            painter.fillRect(self.rect(), QColor(6, 12, 22, 85))
            pen = QPen(QColor("#22D3EE"), 1.2)
            painter.setPen(pen)
            for n in self._uia_nodes[:60]:
                if len(n.bounds) == 4:
                    l, t, r, b = n.bounds
                    painter.drawRect(QRect(l - self.x(), t - self.y(), max(2, r - l), max(2, b - t)))
            # HUD info box top-right
            info_rect = QRect(self.width() - 360, 24, 336, 180)
            painter.fillRect(info_rect, QColor(10, 15, 28, 220))
            painter.drawRect(info_rect)
            painter.setPen(QColor("#E2E8F0"))
            lines = [f"DETECTIVE VISION (Esc to close)", f"Cursor Color: {self._cursor_hex}", "Active Sockets:"]
            lines.extend(f"  {c}" for c in (self._connections or ["(none)"]))
            painter.drawText(info_rect.adjusted(10, 10, -10, -10), Qt.TextWordWrap, "\n".join(lines))

