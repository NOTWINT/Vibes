"""Opt-in Tony Stark Air-Gestures via lazy-imported cv2 + mediapipe (12 FPS)."""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable

logger = logging.getLogger("vibes.vision.gestures")


def classify_hand_gesture(landmarks: list[tuple[float, float]]) -> dict:
    """Classify 21 hand landmarks into open_palm, pinch, peace, or none."""
    if not landmarks or len(landmarks) < 21:
        return {"gesture": "none", "x": 0.5, "y": 0.5}

    wrist_x, wrist_y = landmarks[0]
    thumb_x, thumb_y = landmarks[4]
    idx_x, idx_y = landmarks[8]

    pinch_dist = math.hypot(thumb_x - idx_x, thumb_y - idx_y)
    if pinch_dist < 0.055:
        return {"gesture": "pinch", "x": float(wrist_x), "y": float(idx_y)}

    idx_ext = landmarks[8][1] < landmarks[6][1] - 0.02
    mid_ext = landmarks[12][1] < landmarks[10][1] - 0.02
    ring_ext = landmarks[16][1] < landmarks[14][1] - 0.02
    pinky_ext = landmarks[20][1] < landmarks[18][1] - 0.02

    if idx_ext and mid_ext and ring_ext and pinky_ext:
        return {"gesture": "open_palm", "x": float(wrist_x), "y": float(wrist_y)}

    if idx_ext and mid_ext and (not ring_ext) and (not pinky_ext):
        return {"gesture": "peace", "x": float(wrist_x), "y": float(wrist_y)}

    return {"gesture": "none", "x": float(wrist_x), "y": float(wrist_y)}


class AirGestureController:
    """12 FPS webcam hand gesture recognizer with hold & swipe debounce."""

    def __init__(
        self,
        on_palm_hold: Callable[[], None] | None = None,
        on_pinch_drag: Callable[[float], None] | None = None,
        on_swipe: Callable[[str], None] | None = None,
        on_peace_hold: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        can_capture_fn: Callable[[], bool] | None = None,
        camera_index: int = 0,
    ) -> None:
        self.on_palm_hold = on_palm_hold
        self.on_pinch_drag = on_pinch_drag
        self.on_swipe = on_swipe
        self.on_peace_hold = on_peace_hold
        self.on_error = on_error
        self._can_capture_fn = can_capture_fn
        self.camera_index = int(camera_index)

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._palm_since: float | None = None
        self._peace_since: float | None = None
        self._last_pinch_y: float | None = None
        self._last_discrete_ts: float = 0.0
        self._wrist_anchor: tuple[float, float] | None = None  # (x, ts)

    @property
    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def dependencies_available() -> bool:
        try:
            import cv2  # type: ignore  # noqa: F401
            import mediapipe  # type: ignore  # noqa: F401
            return True
        except ImportError:
            return False

    def process_landmarks(self, landmarks: list[tuple[float, float]], now_ts: float | None = None) -> str | None:
        """Evaluate 21 landmarks and fire callbacks with 0.6s hold & 1.0s discrete cooldown."""
        now = now_ts if now_ts is not None else time.monotonic()
        info = classify_hand_gesture(landmarks)
        g = info["gesture"]
        wx = info["x"]
        wy = info["y"]

        # 1. Pinch + vertical drag -> continuous volume delta
        if g == "pinch":
            self._palm_since = None
            self._peace_since = None
            if self._last_pinch_y is not None:
                dy = self._last_pinch_y - wy  # moving hand UP -> positive delta
                if abs(dy) >= 0.015 and self.on_pinch_drag:
                    self.on_pinch_drag(dy * 120.0)
            self._last_pinch_y = wy
            return "pinch"
        self._last_pinch_y = None

        # 2. Horizontal Air Swipe (independent of hold)
        if self._wrist_anchor is None or (now - self._wrist_anchor[1]) > 0.45:
            self._wrist_anchor = (wx, now)
        else:
            dx = wx - self._wrist_anchor[0]
            if abs(dx) >= 0.18 and (now - self._last_discrete_ts) >= 1.0:
                direction = "right" if dx > 0 else "left"
                self._last_discrete_ts = now
                self._wrist_anchor = None
                if self.on_swipe:
                    self.on_swipe(direction)
                return f"swipe_{direction}"

        # 3. Open Palm hold >= 0.6s
        if g == "open_palm":
            self._peace_since = None
            if self._palm_since is None:
                self._palm_since = now
            elif (now - self._palm_since) >= 0.6 and (now - self._last_discrete_ts) >= 1.0:
                self._last_discrete_ts = now
                self._palm_since = None
                if self.on_palm_hold:
                    self.on_palm_hold()
                return "open_palm_hold"
            return None
        self._palm_since = None

        # 4. Peace sign hold >= 0.6s
        if g == "peace":
            if self._peace_since is None:
                self._peace_since = now
            elif (now - self._peace_since) >= 0.6 and (now - self._last_discrete_ts) >= 1.0:
                self._last_discrete_ts = now
                self._peace_since = None
                if self.on_peace_hold:
                    self.on_peace_hold()
                return "peace_hold"
            return None
        self._peace_since = None
        return None

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
        try:
            import cv2  # type: ignore
            import mediapipe as mp  # type: ignore
        except ImportError:
            msg = "Install opencv-python and mediapipe (`pip install opencv-python mediapipe`) for Air-Gestures."
            logger.warning(msg)
            if self.on_error:
                self.on_error(msg)
            return False

        self._stop_event.clear()
        self._running = True

        def _loop() -> None:
            cap = None
            hands = None
            try:
                cap = cv2.VideoCapture(self.camera_index)
                if not cap or not cap.isOpened():
                    msg = f"Air-Gestures: Webcam (index {self.camera_index}) unavailable."
                    logger.warning(msg)
                    if self.on_error:
                        self.on_error(msg)
                    return
                hands = mp.solutions.hands.Hands(
                    max_num_hands=1,
                    min_detection_confidence=0.6,
                    min_tracking_confidence=0.5,
                )
                while not self._stop_event.wait(1.0 / 12.0):
                    if self._can_capture_fn is not None and not self._can_capture_fn():
                        continue
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        continue
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    res = hands.process(rgb)
                    if res.multi_hand_landmarks:
                        lm = [(pt.x, pt.y) for pt in res.multi_hand_landmarks[0].landmark]
                        self.process_landmarks(lm)
            except Exception as exc:
                logger.warning("AirGesture loop error: %s", exc)
                if self.on_error:
                    self.on_error(f"Air-Gestures error: {exc}")
            finally:
                self._running = False
                if hands is not None:
                    try:
                        hands.close()
                    except Exception:
                        pass
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesAirGestures")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

