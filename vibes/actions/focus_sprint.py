"""Pomodoro & Focus Block Guard ('Focus Sprint') with Island countdown, Kick guard, and Notes logging."""

from __future__ import annotations

from datetime import datetime
import logging
import threading
import time
from typing import Any, Callable

logger = logging.getLogger("vibes.actions.focus_sprint")


class FocusSprintManager:
    """Manages Island-native Pomodoro / Focus Sprint blocks."""

    def __init__(
        self,
        notes_vault: Any = None,
        kick_guard: Any = None,
        on_tick: Callable[[str], None] | None = None,
        on_complete: Callable[[str], None] | None = None,
    ) -> None:
        self.notes_vault = notes_vault
        self.kick_guard = kick_guard
        self.on_tick = on_tick
        self.on_complete = on_complete

        self._lock = threading.Lock()
        self._active = False
        self._label = "Focus Sprint"
        self._duration_sec = 25 * 60
        self._end_ts = 0.0
        self._prior_kick_enabled: bool | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_active(self) -> bool:
        return self._active

    def remaining_seconds(self, now_ts: float | None = None) -> int:
        if not self._active:
            return 0
        now = float(now_ts if now_ts is not None else time.monotonic())
        return max(0, int(round(self._end_ts - now)))

    @staticmethod
    def _fmt(sec: int) -> str:
        m, s = divmod(max(0, sec), 60)
        return f"{m}:{s:02d}"

    def start(self, minutes: int = 25, label: str = "Focus Sprint", now_ts: float | None = None) -> str:
        mins = max(1, min(180, int(minutes)))
        now = float(now_ts if now_ts is not None else time.monotonic())
        with self._lock:
            self._active = True
            self._label = label
            self._duration_sec = mins * 60
            self._end_ts = now + self._duration_sec
            self._stop_event.clear()

        if self.kick_guard is not None:
            self._prior_kick_enabled = getattr(self.kick_guard, "enabled", None)
            try:
                self.kick_guard.enabled = True
            except Exception:
                pass

        if self.on_tick:
            self.on_tick(self._fmt(self._duration_sec))

        if now_ts is None:
            self._ensure_loop()

        return f"Focus Sprint started ({mins}m)."

    def stop(self, completed: bool = False) -> str:
        with self._lock:
            was_active = self._active
            mins = max(1, self._duration_sec // 60)
            label = self._label
            self._active = False
            self._stop_event.set()

        if self.kick_guard is not None and self._prior_kick_enabled is not None:
            try:
                self.kick_guard.enabled = self._prior_kick_enabled
            except Exception:
                pass
            self._prior_kick_enabled = None

        if self.on_tick:
            self.on_tick("")

        if not was_active:
            return "No active Focus Sprint."

        if completed:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
            msg = f"Completed {mins}m {label} at {stamp}."
            if self.notes_vault is not None and hasattr(self.notes_vault, "add_note"):
                try:
                    self.notes_vault.add_note(msg, tags=["focus_sprint"])
                except Exception:
                    pass
            if self.on_complete:
                self.on_complete(msg)
            return msg
        return f"Cancelled {label}."

    def step(self, now_ts: float | None = None) -> dict[str, Any]:
        if not self._active:
            return {"active": False, "remaining_sec": 0, "formatted": "", "completed": False}
        rem = self.remaining_seconds(now_ts=now_ts)
        if rem <= 0:
            self.stop(completed=True)
            return {"active": False, "remaining_sec": 0, "formatted": "", "completed": True}
        fmt = self._fmt(rem)
        if self.on_tick:
            self.on_tick(fmt)
        return {"active": True, "remaining_sec": rem, "formatted": fmt, "completed": False}

    def _ensure_loop(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return

        def _worker() -> None:
            while not self._stop_event.wait(1.0):
                res = self.step()
                if not res["active"]:
                    break

        self._thread = threading.Thread(target=_worker, daemon=True, name="VibesFocusSprint")
        self._thread.start()

