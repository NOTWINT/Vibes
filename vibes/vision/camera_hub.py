"""Shared lazy-imported 12 FPS CameraHub with fullscreen-app auto-pause and clean LED release."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import importlib.util
import logging
import sys
import threading
import time
from typing import Any, Callable

logger = logging.getLogger("vibes.vision.camera_hub")


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def is_foreground_fullscreen() -> bool:
    """Return True if the active foreground window covers an entire monitor (e.g. game/video)."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False

        cls_buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, cls_buf, 128)
        if cls_buf.value in ("Progman", "WorkerW", "Shell_TrayWnd", ""):
            return False

        rect = _RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False

        hmon = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False

        mon = mi.rcMonitor
        return (
            rect.left <= mon.left
            and rect.top <= mon.top
            and rect.right >= mon.right
            and rect.bottom >= mon.bottom
        )
    except Exception:
        return False


class CameraHub:
    """Owns cv2.VideoCapture(0) at 12 FPS while >=1 vision consumer is subscribed."""

    def __init__(
        self,
        fps: float = 12.0,
        camera_index: int = 0,
        capture_factory: Callable[[int], Any] | None = None,
        fullscreen_fn: Callable[[], bool] | None = None,
    ) -> None:
        self.fps = max(1.0, float(fps))
        self.camera_index = int(camera_index)
        self._capture_factory = capture_factory
        self._fullscreen_fn = fullscreen_fn or is_foreground_fullscreen

        self._lock = threading.Lock()
        self._frame_lock = threading.Lock()
        self._consumers: set[str] = set()
        self._latest_frame: Any = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._paused_fullscreen = False

    @property
    def consumer_count(self) -> int:
        with self._lock:
            return len(self._consumers)

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused_fullscreen(self) -> bool:
        return self._paused_fullscreen

    def subscribe(self, consumer_id: str) -> bool:
        """Register a vision consumer and start capture if not already running."""
        with self._lock:
            self._consumers.add(consumer_id)
            should_start = not self.is_running
        if should_start:
            return self._start_loop()
        return True

    def unsubscribe(self, consumer_id: str) -> None:
        """Unregister a consumer; stops capture & releases webcam when 0 remain."""
        with self._lock:
            self._consumers.discard(consumer_id)
            empty = len(self._consumers) == 0
        if empty:
            self._stop_loop()

    def get_latest_frame(self) -> Any:
        """Return a thread-safe copy of the latest BGR frame, or None."""
        with self._frame_lock:
            if self._latest_frame is not None:
                return self._latest_frame.copy()
        return None

    def _start_loop(self) -> bool:
        if self._capture_factory is None and importlib.util.find_spec("cv2") is None:
            logger.info("CameraHub dormant: 'opencv-python' not installed.")
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="VibesCameraHub")
        self._thread.start()
        return True

    def _stop_loop(self) -> None:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=1.5)
        with self._frame_lock:
            self._latest_frame = None

    def stop(self) -> None:
        with self._lock:
            self._consumers.clear()
        self._stop_loop()

    def _loop(self) -> None:
        cv2 = None
        if self._capture_factory is None:
            import cv2 as _cv2  # noqa: PLC0415

            cv2 = _cv2

        cap = None
        interval = 1.0 / self.fps
        try:
            while not self._stop_event.is_set():
                if self.consumer_count == 0:
                    break

                if self._fullscreen_fn():
                    self._paused_fullscreen = True
                    if cap is not None:
                        try:
                            cap.release()
                        except Exception:
                            pass
                        cap = None
                    self._stop_event.wait(0.5)
                    continue

                self._paused_fullscreen = False
                if cap is None:
                    cap = (
                        self._capture_factory(self.camera_index)
                        if self._capture_factory is not None
                        else cv2.VideoCapture(self.camera_index)
                    )
                    if cap is None or not cap.isOpened():
                        cap = None
                        self._stop_event.wait(0.5)
                        continue

                ok, frame = cap.read()
                if ok and frame is not None:
                    if cv2 is not None:
                        frame = cv2.flip(frame, 1)
                    with self._frame_lock:
                        self._latest_frame = frame
                self._stop_event.wait(interval)
        except Exception as exc:
            logger.warning("CameraHub loop error: %s", exc)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

