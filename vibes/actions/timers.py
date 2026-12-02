"""Thread-safe voice timer and Pomodoro manager with Qt signal updates."""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QObject, Signal


def format_mm_ss(total_seconds: float) -> str:
    secs = max(0, int(math.ceil(total_seconds)))
    mins, rem = divmod(secs, 60)
    return f"{mins:02d}:{rem:02d}"


class TimerManager(QObject):
    """Manages an active countdown timer or Pomodoro session."""

    tick = Signal(str)      # "MM:SS" while running, "" when cleared
    finished = Signal(str)  # label of finished timer

    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._deadline: float = 0.0
        self._label: str = "Timer"
        self._running: bool = False

    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def time_left_seconds(self) -> int:
        with self._lock:
            if not self._running:
                return 0
            return max(0, int(math.ceil(self._deadline - time.monotonic())))

    def time_left_str(self) -> str:
        secs = self.time_left_seconds()
        return format_mm_ss(secs) if secs > 0 else ""

    def start_timer(self, seconds: int, label: str = "Timer") -> str:
        duration = max(1, int(seconds))
        self.cancel_timer(silent=True)

        with self._lock:
            self._cancel_event = threading.Event()
            cancel_ev = self._cancel_event
            self._label = label
            self._deadline = time.monotonic() + duration
            self._running = True

        formatted = format_mm_ss(duration)
        self.tick.emit(formatted)

        def _worker() -> None:
            last_str = formatted
            while not cancel_ev.is_set():
                rem = self._deadline - time.monotonic()
                if rem <= 0:
                    with self._lock:
                        self._running = False
                    self.tick.emit("")
                    self.finished.emit(label)
                    return
                cur_str = format_mm_ss(rem)
                if cur_str != last_str:
                    last_str = cur_str
                    self.tick.emit(cur_str)
                cancel_ev.wait(0.25)

        t = threading.Thread(target=_worker, daemon=True, name="VibesTimer")
        with self._lock:
            self._thread = t
        t.start()
        return formatted

    def cancel_timer(self, silent: bool = False) -> bool:
        with self._lock:
            was_running = self._running
            self._running = False
            self._cancel_event.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=0.5)
        if was_running and not silent:
            self.tick.emit("")
        return was_running

