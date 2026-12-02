"""Ambient top-right corner telemetry strip that auto-hides on fullscreen windows."""

from __future__ import annotations

import ctypes
import sys

import psutil
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from vibes.overlay.pill_window import apply_no_activate_style
from vibes.vision.screen_watcher import is_fullscreen_window

IS_WINDOWS = sys.platform == "win32"


class TelemetryStripWindow(QWidget):
    """Ultra-thin translucent top-right HUD strip showing Persona, CPU%, RAM%, Battery%, Timer."""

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

        self._persona = "KAREN"
        self._timer_text = ""
        self._accent = "#38BDF8"
        self._enabled = True

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 4, 12, 4)
        self._lbl = QLabel("KAREN · CPU 0% · RAM 0%")
        self._lbl.setStyleSheet(
            "color: #E2E8F0; font-family: 'Segoe UI'; font-size: 11px; font-weight: 600;"
        )
        lay.addWidget(self._lbl)

        self._timer = QTimer(self)
        self._timer.setInterval(2000)
        self._timer.timeout.connect(self._refresh)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def start(self) -> None:
        self._enabled = True
        self._refresh()
        self._timer.start()

    def stop(self) -> None:
        self._enabled = False
        self._timer.stop()
        self.hide()

    def set_persona(self, persona: str) -> None:
        self._persona = persona.upper()
        self._refresh()

    def set_timer_text(self, mm_ss: str) -> None:
        self._timer_text = mm_ss.strip()
        self._refresh()

    def set_accent(self, accent: str) -> None:
        self._accent = accent
        self.update()

    def _refresh(self) -> None:
        if not self._enabled:
            return
        if IS_WINDOWS:
            fg = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            if fg and is_fullscreen_window(fg):
                self.hide()
                return

        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory().percent
        bat = psutil.sensors_battery()
        parts = [self._persona, f"CPU {cpu:.0f}%", f"RAM {ram:.0f}%"]
        if bat is not None:
            parts.append(f"BAT {int(round(bat.percent))}%")
        if self._timer_text:
            parts.append(f"⏱ {self._timer_text}")

        self._lbl.setText("  ·  ".join(parts))
        self.adjustSize()

        screen = QGuiApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            self.move(geo.x() + geo.width() - self.width() - 14, geo.y() + 10)
        if not self.isVisible():
            self.show()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, QColor(9, 12, 20, 185))
        c = QColor(self._accent)
        c.setAlpha(85)
        painter.setPen(QPen(c, 1.0))
        painter.drawPath(path)

