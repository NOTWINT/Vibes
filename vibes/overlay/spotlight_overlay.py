"""Stark Spotlight Focus Dimmer: click-through overlay dimming everything except active window."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

IS_WINDOWS = sys.platform == "win32"


def _apply_click_through_win32(hwnd: int) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    try:
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_LAYERED = 0x00080000
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        user32 = ctypes.windll.user32
        cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            cur | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
        )
    except Exception:
        pass


def _get_foreground_rect() -> tuple[int, int, int, int] | None:
    if not IS_WINDOWS:
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    return None


class SpotlightOverlay(QWidget):
    """Transparent click-through dimmer with a cutout hole for the active foreground window."""

    def __init__(self, opacity: float = 0.55) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._opacity = max(0.15, min(0.85, float(opacity)))
        self._cutout = QRect()
        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._sync_foreground_cutout)

    def set_dim_opacity(self, opacity: float) -> None:
        self._opacity = max(0.15, min(0.85, float(opacity)))
        if self.isVisible():
            self.update()

    def activate(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.availableGeometry())
        self._sync_foreground_cutout()
        self.show()
        _apply_click_through_win32(int(self.winId()))
        self._timer.start()

    def deactivate(self) -> None:
        self._timer.stop()
        self.hide()

    def _sync_foreground_cutout(self) -> None:
        rect = _get_foreground_rect()
        if rect is None:
            return
        l, t, r, b = rect
        w = max(0, r - l)
        h = max(0, b - t)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            sg = screen.geometry()
            # Auto-hide on fullscreen foreground app
            if w >= sg.width() - 4 and h >= sg.height() - 4:
                self.deactivate()
                return
            geo = self.geometry()
            local_rect = QRect(l - geo.x(), t - geo.y(), w, h)
        else:
            local_rect = QRect(l, t, w, h)

        if local_rect != self._cutout:
            self._cutout = local_rect
            self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full_path = QPainterPath()
        full_path.addRect(self.rect())

        if not self._cutout.isEmpty():
            hole = QPainterPath()
            hole.addRoundedRect(self._cutout, 10, 10)
            full_path = full_path.subtracted(hole)

        alpha = int(round(self._opacity * 255))
        painter.fillPath(full_path, QColor(5, 8, 16, alpha))

