"""Vimium-style transparent, click-through numbered UIA hint overlay."""

from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from vibes.models import UiNode

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000


def apply_clickthrough_overlay_style(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        new_ex = (
            ex
            | WS_EX_TRANSPARENT
            | WS_EX_LAYERED
            | WS_EX_NOACTIVATE
            | WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW
        )
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)
        return True
    except Exception:
        return False


class HintOverlayWindow(QWidget):
    """Full-screen click-through overlay rendering numbered badges 1..60 over UIA nodes."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._node_map: dict[int, UiNode] = {}
        self._target_hwnd: int = 0
        self._origin_x: int = 0
        self._origin_y: int = 0

        self._inactivity_timer = QTimer(self)
        self._inactivity_timer.setSingleShot(True)
        self._inactivity_timer.timeout.connect(self.dismiss)

        self._hwnd_watch_timer = QTimer(self)
        self._hwnd_watch_timer.setInterval(500)
        self._hwnd_watch_timer.timeout.connect(self._check_foreground_changed)

    @property
    def active(self) -> bool:
        return bool(self._node_map) and self.isVisible()

    @property
    def node_map(self) -> dict[int, UiNode]:
        return dict(self._node_map)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_clickthrough_overlay_style(int(self.winId()))

    def show_hints(self, nodes: list[UiNode], hwnd: int = 0) -> int:
        """Display numbered hint badges 1..60 and return count."""
        valid = [
            n
            for n in nodes[:60]
            if len(n.bounds) == 4 and n.bounds[2] > n.bounds[0] and n.bounds[3] > n.bounds[1]
        ]
        if not valid:
            self.dismiss()
            return 0

        self._node_map = {idx + 1: node for idx, node in enumerate(valid)}
        self._target_hwnd = hwnd

        # Span virtual geometry across all screens
        screens = QGuiApplication.screens()
        if screens:
            vrect = screens[0].geometry()
            for s in screens[1:]:
                vrect = vrect.united(s.geometry())
            self._origin_x = vrect.x()
            self._origin_y = vrect.y()
            self.setGeometry(vrect)
        else:
            self._origin_x = 0
            self._origin_y = 0
            self.setGeometry(0, 0, 1920, 1080)

        self.show()
        self.update()
        self._inactivity_timer.start(15000)
        self._hwnd_watch_timer.start()
        return len(self._node_map)

    def resolve_hint(self, number: int) -> UiNode | None:
        return self._node_map.get(int(number))

    def dismiss(self) -> None:
        self._inactivity_timer.stop()
        self._hwnd_watch_timer.stop()
        self._node_map.clear()
        self._target_hwnd = 0
        self.hide()

    def _check_foreground_changed(self) -> None:
        if not IS_WINDOWS or not self._target_hwnd or not self.isVisible():
            return
        fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if fg and fg != self._target_hwnd:
            self.dismiss()

    def paintEvent(self, event) -> None:
        if not self._node_map:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont("Segoe UI", 9, QFont.Bold)
        painter.setFont(font)

        bg = QColor(11, 13, 18, 235)
        border = QPen(QColor("#38BDF8"), 1.5)
        text_color = QColor("#F8FAFC")

        for num, node in self._node_map.items():
            l, t, _r, _b = node.bounds
            x = max(2, l - self._origin_x)
            y = max(2, t - self._origin_y)
            label = str(num)
            w = 22 if len(label) == 1 else 28
            h = 20

            rect = QRectF(x, y, w, h)
            path = QPainterPath()
            path.addRoundedRect(rect, 6, 6)
            painter.fillPath(path, bg)
            painter.setPen(border)
            painter.drawPath(path)

            painter.setPen(text_color)
            painter.drawText(rect, Qt.AlignCenter, label)

