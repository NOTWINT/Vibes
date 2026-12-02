"""'Domain Expansion': radial shockwave, procedural sub-bass, ambient drone, & wallpaper restore."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from typing import Callable

import numpy as np
import sounddevice as sd
from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

logger = logging.getLogger("vibes.persona.domain")

IS_WINDOWS = sys.platform == "win32"
SPI_GETDESKWALLPAPER = 0x0073
SPI_SETDESKWALLPAPER = 0x0014
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


def get_current_wallpaper() -> str:
    if not IS_WINDOWS:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 512, buf, 0):
            return buf.value
    except Exception:
        pass
    return ""


def set_wallpaper(path: str) -> bool:
    if not IS_WINDOWS or not path:
        return False
    try:
        return bool(
            ctypes.windll.user32.SystemParametersInfoW(
                SPI_SETDESKWALLPAPER,
                0,
                str(path),
                SPIF_UPDATEINIFILE | SPIF_SENDCHANGE,
            )
        )
    except Exception:
        return False


class DomainShockwaveOverlay(QWidget):
    """600ms expanding radial shockwave overlay."""

    def __init__(self) -> None:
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
        self._progress = 0.0
        self._color = QColor("#38BDF8")
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)

    def trigger(self, color_hex: str = "#38BDF8") -> None:
        self._color = QColor(color_hex)
        self._progress = 0.0
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.geometry())
        self.show()
        self._timer.start()

    def _step(self) -> None:
        self._progress += 0.032
        if self._progress >= 1.0:
            self._timer.stop()
            self.hide()
            return
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        max_r = max(self.width(), self.height()) * 0.65
        r = max(10.0, max_r * self._progress)
        c = QColor(self._color)
        c.setAlpha(int(200 * (1.0 - self._progress)))
        painter.setPen(QPen(c, 5.0))
        painter.drawEllipse(QRectF(cx - r, cy - r, 2 * r, 2 * r))


class DomainExpansionManager:
    """Manages Domain Expansion focus environments with guaranteed wallpaper restoration."""

    def __init__(self) -> None:
        self._active_domain: str = ""
        self._saved_wallpaper: str = ""
        self._ambient_stop = threading.Event()
        self._ambient_thread: threading.Thread | None = None

    @property
    def is_active(self) -> bool:
        return bool(self._active_domain)

    @property
    def saved_wallpaper(self) -> str:
        return self._saved_wallpaper

    def expand(
        self,
        domain_name: str,
        theme_cb: Callable[[str], None] | None = None,
        ambient_audio: bool = True,
        wallpaper_path: str = "",
        get_wp_fn: Callable[[], str] = get_current_wallpaper,
        set_wp_fn: Callable[[str], bool] = set_wallpaper,
    ) -> tuple[bool, str]:
        if not self._saved_wallpaper:
            self._saved_wallpaper = get_wp_fn()
        self._active_domain = domain_name.strip().lower()
        target_theme = "iron_spider" if "shrine" in self._active_domain else "stealth_obsidian"
        if theme_cb:
            theme_cb(target_theme)
        if wallpaper_path:
            set_wp_fn(wallpaper_path)
        if ambient_audio:
            self._start_sub_bass_and_ambient()
        return True, f"Domain Expansion: {domain_name.title()}"

    def collapse(
        self,
        restore_theme: str = "homecoming_cyan",
        theme_cb: Callable[[str], None] | None = None,
        set_wp_fn: Callable[[str], bool] = set_wallpaper,
    ) -> tuple[bool, str]:
        self._stop_ambient()
        if self._saved_wallpaper:
            set_wp_fn(self._saved_wallpaper)
            self._saved_wallpaper = ""
        was = self._active_domain
        self._active_domain = ""
        if theme_cb:
            theme_cb(restore_theme)
        return True, f"Collapsed Domain ({was or 'none'})"

    def _start_sub_bass_and_ambient(self) -> None:
        self._stop_ambient()
        self._ambient_stop.clear()

        def _worker() -> None:
            sr = 24000
            # Sub-bass drop (55Hz -> 32Hz)
            try:
                t = np.linspace(0.0, 0.55, int(sr * 0.55), endpoint=False, dtype=np.float32)
                freqs = np.linspace(55.0, 32.0, t.size, dtype=np.float32)
                phase = 2.0 * np.pi * np.cumsum(freqs) / sr
                drop = (0.16 * np.sin(phase) * np.exp(-t * 3.5)).astype(np.float32)
                sd.play(drop, samplerate=sr, blocking=True)
            except Exception:
                return

            # Gentle low brown-noise / drone loop
            rng = np.random.default_rng(42)
            while not self._ambient_stop.is_set():
                try:
                    white = rng.normal(0.0, 0.012, size=sr).astype(np.float32)
                    brown = np.cumsum(white)
                    brown -= np.mean(brown)
                    max_v = float(np.max(np.abs(brown))) or 1.0
                    brown = (brown / max_v) * 0.025
                    sd.play(brown.astype(np.float32), samplerate=sr, blocking=True)
                except Exception:
                    break

        self._ambient_thread = threading.Thread(target=_worker, daemon=True, name="VibesDomainAudio")
        self._ambient_thread.start()

    def _stop_ambient(self) -> None:
        self._ambient_stop.set()
        try:
            sd.stop()
        except Exception:
            pass

