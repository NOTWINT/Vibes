"""Optional Suit Sentry background camera presence monitor (strictly OFF by default, lazy-imported)."""

from __future__ import annotations

import base64
import importlib.util
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from vibes.windows_control.context_inspector import ContextInspector

logger = logging.getLogger("vibes.sentry")

FLAGGED_PRIVACY_RE = re.compile(
    r"\b(?:whatsapp|telegram|discord|mail|gmail|bank|bitwarden|keepass|1password|notes|pornhub|inprivate)\b",
    re.IGNORECASE,
)

CAMERA_VISION_RE = re.compile(
    r"\b(?:what am i holding|in my hand|look at (?:the )?camera|through (?:the )?camera|on (?:the )?webcam|"
    r"what do you see|who is (?:behind|near|with) me|can you see me|check (?:the )?camera|"
    r"what is this in front of)\b",
    re.IGNORECASE,
)


def is_camera_vision_query(text: str) -> bool:
    """Return True if the user is asking about the live webcam / physical environment."""
    return bool(CAMERA_VISION_RE.search((text or "").strip()))


class SuitSentry:
    """Lazy-imported YOLOv11n background presence monitor (Welcome Back + Shoulder-Surf Guard)."""

    def __init__(
        self,
        enabled: bool = False,
        welcome_back_enabled: bool = True,
        shoulder_surf_enabled: bool = True,
        shoulder_surf_action: str = "notify_only",
        absence_threshold_sec: float = 300.0,
        cooldown_sec: float = 45.0,
        on_welcome_back: Callable[[str], None] | None = None,
        on_shoulder_surf: Callable[[str, str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        sentry_fps: float = 1.5,
        sentry_imgsz: int = 320,
        camera_hub: Any = None,
    ) -> None:
        self.enabled = enabled
        self.welcome_back_enabled = welcome_back_enabled
        self.shoulder_surf_enabled = shoulder_surf_enabled
        self.shoulder_surf_action = shoulder_surf_action
        self.absence_threshold_sec = absence_threshold_sec
        self.cooldown_sec = cooldown_sec
        self.on_welcome_back = on_welcome_back
        self.on_shoulder_surf = on_shoulder_surf
        self.on_error = on_error
        self.sentry_fps = max(0.2, float(sentry_fps))
        self.sentry_imgsz = max(128, int(sentry_imgsz))
        self.camera_hub = camera_hub

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._absent_since: float | None = None
        self._last_surf_alert: float = 0.0
        self._frame_lock = threading.Lock()
        self._latest_frame: Any = None
        self.current_people_count: int = 0
        self.detected_objects: set[str] = set()

    def get_world_state_prompt(self) -> str:
        """Return GYAL-style live ambient visual context string for LLM system prompt injection."""
        if not self.enabled and self.current_people_count == 0 and not self.detected_objects:
            return ""
        people_str = f"{self.current_people_count} person(s)" if self.current_people_count > 0 else "Nobody"
        objects_str = ", ".join(sorted(self.detected_objects)) if self.detected_objects else "Nothing notable"
        return (
            f"[LIVE VISION CONTEXT: Currently visible in camera: {people_str}. "
            f"Objects in scene: {objects_str}.]"
        )

    def get_latest_bgr_frame(self) -> Any:
        """Return a thread-safe copy of the latest webcam BGR frame, or None."""
        with self._frame_lock:
            if self._latest_frame is not None:
                return self._latest_frame.copy()
        if self.camera_hub is not None:
            return self.camera_hub.get_latest_frame()
        return None

    def capture_latest_frame_b64(self, width: int = 384, height: int = 216, quality: int = 65) -> str | None:
        """Return a compressed base64 JPEG of the latest webcam frame (or grab one on demand)."""
        if importlib.util.find_spec("cv2") is None:
            return None
        import cv2  # noqa: PLC0415

        frame = self.get_latest_bgr_frame()

        if frame is None:
            cap = cv2.VideoCapture(0)
            if cap.isOpened():
                ok, grabbed = cap.read()
                cap.release()
                if ok and grabbed is not None:
                    frame = cv2.flip(grabbed, 1)

        if frame is None:
            return None

        small = cv2.resize(frame, (width, height))
        ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            return None
        return base64.b64encode(buf.tobytes()).decode("utf-8")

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
        if self.camera_hub is not None:
            self.camera_hub.subscribe("suit_sentry")
        self.enabled = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SuitSentry")
        self._thread.start()
        logger.info("SuitSentry started.")

    def stop(self) -> None:
        self.enabled = False
        self._stop_event.set()
        if self.camera_hub is not None:
            self.camera_hub.unsubscribe("suit_sentry")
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

        cap = None
        if self.camera_hub is None:
            cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                msg = "Suit Sentry: Webcam unavailable."
                logger.warning(msg)
                if self.on_error:
                    self.on_error(msg)
                self.enabled = False
                return

        try:
            local_weights = Path(__file__).resolve().parents[2] / "yolo11n.pt"
            model_path = str(local_weights) if local_weights.exists() else "yolo11n.pt"
            model = YOLO(model_path)
            interval = 1.0 / max(0.2, self.sentry_fps)
            while not self._stop_event.is_set():
                frame = None
                if self.camera_hub is not None:
                    frame = self.camera_hub.get_latest_frame()
                elif cap is not None:
                    ok, grabbed = cap.read()
                    if ok and grabbed is not None:
                        frame = cv2.flip(grabbed, 1)
                if frame is not None:
                    with self._frame_lock:
                        self._latest_frame = frame
                    results = model.predict(source=frame, device="cpu", verbose=False, imgsz=self.sentry_imgsz)
                    person_count = 0
                    objects: set[str] = set()
                    for r in results:
                        boxes = getattr(r, "boxes", None)
                        if boxes is None:
                            continue
                        for box in boxes:
                            cls_id = int(box.cls[0])
                            cls_name = str(model.names.get(cls_id, ""))
                            if cls_name == "person":
                                person_count += 1
                            elif cls_name:
                                objects.add(cls_name)
                    self.current_people_count = person_count
                    self.detected_objects = objects
                    _hwnd, proc, title = ContextInspector.get_foreground_metadata()
                    self.process_detection_count(person_count, title, proc)
                self._stop_event.wait(interval)
        except Exception as exc:
            logger.warning("SuitSentry error: %s", exc)
            if self.on_error:
                self.on_error(f"Suit Sentry error: {exc}")
        finally:
            if cap is not None:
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

