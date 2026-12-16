"""Optional Suit Sentry background camera presence monitor (strictly OFF by default, lazy-imported)."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
import re
import threading
import time
from typing import Callable

from vibes.config import get_app_data_dir, get_bundle_dir
from vibes.windows_control.context_inspector import ContextInspector

logger = logging.getLogger("vibes.sentry")

FLAGGED_PRIVACY_RE = re.compile(
    r"\b(?:whatsapp|telegram|discord|mail|gmail|bank|bitwarden|keepass|1password|notes|pornhub|inprivate)\b",
    re.IGNORECASE,
)


class SuitSentry:
    """Lazy-imported YOLOv11n background presence monitor (Welcome Back + Shoulder-Surf Guard)."""

    def __init__(
        self,
        enabled: bool = False,
        welcome_back_enabled: bool = True,
        shoulder_surf_enabled: bool = True,
        shoulder_surf_action: str = "notify_only",
        camera_index: int = 0,
        absence_threshold_sec: float = 300.0,
        cooldown_sec: float = 45.0,
        on_welcome_back: Callable[[str], None] | None = None,
        on_shoulder_surf: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.welcome_back_enabled = welcome_back_enabled
        self.shoulder_surf_enabled = shoulder_surf_enabled
        self.shoulder_surf_action = shoulder_surf_action
        self.camera_index = int(camera_index)
        self.absence_threshold_sec = absence_threshold_sec
        self.cooldown_sec = cooldown_sec
        self.on_welcome_back = on_welcome_back
        self.on_shoulder_surf = on_shoulder_surf
        self.on_error = on_error

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._absent_since: float | None = None
        self._last_surf_alert: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        if importlib.util.find_spec("cv2") is None or importlib.util.find_spec("ultralytics") is None:
            self.enabled = False
            logger.info("SuitSentry dormant: optional 'opencv-python' / 'ultralytics' packages not installed.")
            return
        self.enabled = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SuitSentry")
        self._thread.start()
        logger.info("SuitSentry started.")

    def stop(self) -> None:
        self.enabled = False
        self._stop_event.set()
        logger.info("SuitSentry stopped.")

    def _loop(self) -> None:
        try:
            import cv2  # noqa: PLC0415
            from ultralytics import YOLO  # noqa: PLC0415
        except ImportError:
            msg = "Suit Sentry requires 'opencv-python' and 'ultralytics' installed."
            logger.warning(msg)
            if self.on_error:
                self.on_error(msg)
            self.enabled = False
            return

        cap = cv2.VideoCapture(self.camera_index)
        if not cap or not cap.isOpened():
            msg = f"Suit Sentry: Webcam (index {self.camera_index}) unavailable."
            logger.warning(msg)
            if self.on_error:
                self.on_error(msg)
            self.enabled = False
            return

        try:
            bundled = get_bundle_dir() / "models" / "yolo11n.pt"
            appdata_dir = get_app_data_dir() / "models"
            appdata_dir.mkdir(parents=True, exist_ok=True)
            yolo_path = bundled if bundled.exists() else (appdata_dir / "yolo11n.pt")
            model = YOLO(str(yolo_path))
            while not self._stop_event.is_set():
                ok, frame = cap.read()
                if ok and frame is not None:
                    results = model(frame, classes=[0], verbose=False)
                    person_count = sum(len(r.boxes) for r in results if getattr(r, "boxes", None) is not None)
                    _hwnd, proc, title = ContextInspector.get_foreground_metadata()
                    self.process_detection_count(person_count, title, proc)
                self._stop_event.wait(2.0)
        except Exception as exc:
            logger.warning("SuitSentry error: %s", exc)
            if self.on_error:
                self.on_error(f"Suit Sentry error: {exc}")
        finally:
            cap.release()

    def process_detection_count(
        self,
        person_count: int,
        active_title: str = "",
        active_proc: str = "",
        now_ts: float | None = None,
    ) -> str | None:
        """Evaluate person_count for Welcome Back or Shoulder-Surf Guard (unit-testable)."""
        now = now_ts if now_ts is not None else time.monotonic()

        # 1. Absence / Welcome Back
        if person_count == 0:
            if self._absent_since is None:
                self._absent_since = now
            return None

        if self._absent_since is not None:
            away_sec = now - self._absent_since
            self._absent_since = None
            if self.welcome_back_enabled and away_sec >= self.absence_threshold_sec:
                msg = "Welcome back. Ready to pick up where we left off?"
                if self.on_welcome_back:
                    self.on_welcome_back(msg)
                return msg

        # 2. Shoulder-Surf Guard ("Protector Mode")
        if self.shoulder_surf_enabled and person_count >= 2:
            haystack = f"{active_title} {active_proc}".lower()
            if FLAGGED_PRIVACY_RE.search(haystack) and (now - self._last_surf_alert) >= self.cooldown_sec:
                self._last_surf_alert = now
                warn = "Company detected"
                if self.on_shoulder_surf:
                    self.on_shoulder_surf(warn, self.shoulder_surf_action)
                return warn

        return None

