"""Fast active-window / primary-monitor JPEG screenshot capture using mss + Pillow."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import io
import logging
import sys

import mss
from PIL import Image

logger = logging.getLogger("vibes.screen_capture")

IS_WINDOWS = sys.platform == "win32"


class ScreenCapture:
    """Captures active foreground window (or primary monitor) as downscaled base64 JPEG."""

    @staticmethod
    def _get_window_rect(hwnd: int) -> dict[str, int] | None:
        if not IS_WINDOWS or not hwnd:
            return None
        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 40 or h < 40:
            return None
        return {"left": int(rect.left), "top": int(rect.top), "width": int(w), "height": int(h)}

    @classmethod
    def capture_active_window(
        cls,
        hwnd: int = 0,
        max_width: int = 1280,
        quality: int = 75,
    ) -> tuple[str, int, int]:
        """Return (base64_jpeg, width, height) in <80ms."""
        with mss.MSS() as sct:
            region = cls._get_window_rect(hwnd)
            if region is None:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                region = {
                    "left": int(mon["left"]),
                    "top": int(mon["top"]),
                    "width": int(mon["width"]),
                    "height": int(mon["height"]),
                }
            raw = sct.grab(region)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        if img.width > max_width:
            ratio = max_width / float(img.width)
            new_h = max(1, int(img.height * ratio))
            img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=False)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return b64, img.width, img.height
