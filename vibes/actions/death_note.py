"""Death Note Timed Killer: countdown timer with 10s final warning chime & spare cancel."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import threading
import time
from typing import Callable

import psutil

from vibes.windows_control.process_ops import is_critical_process

logger = logging.getLogger("vibes.actions.death_note")


@dataclass
class DeathNoteEntry:
    target_app: str
    deadline_ts: float
    warned: bool = False


class DeathNoteManager:
    """Schedules timed app termination with 10s warning chime and spare cancellation."""

    def __init__(
        self,
        on_tick: Callable[[str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
        on_executed: Callable[[str], None] | None = None,
    ) -> None:
        self.on_tick = on_tick
        self.on_warning = on_warning
        self.on_executed = on_executed

        self._lock = threading.Lock()
        self._entries: dict[str, DeathNoteEntry] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def add_entry(self, app_name: str, minutes: float, now_ts: float | None = None) -> tuple[bool, str]:
        clean = (app_name or "").strip().lower()
        if not clean:
            return False, "Specify an app name for Death Note."
        if is_critical_process(clean) or is_critical_process(f"{clean}.exe"):
            return False, f"Refusing to schedule critical process '{clean}'."
        now = now_ts if now_ts is not None else time.time()
        secs = max(5.0, float(minutes) * 60.0)
        with self._lock:
            self._entries[clean] = DeathNoteEntry(target_app=clean, deadline_ts=now + secs)
        self._ensure_loop()
        return True, f"Written '{clean}' in Death Note ({int(round(secs // 60))}m)"

    def spare(self, app_name: str = "") -> tuple[bool, str]:
        q = (app_name or "").strip().lower()
        with self._lock:
            if not self._entries:
                return False, "Death Note is empty."
            if not q:
                cnt = len(self._entries)
                self._entries.clear()
                if self.on_tick:
                    self.on_tick("")
                return True, f"Spared all ({cnt}) Death Note entries"
            matched = [k for k in self._entries if q in k]
            for k in matched:
                self._entries.pop(k, None)
            if not self._entries and self.on_tick:
                self.on_tick("")
        return bool(matched), f"Spared '{q}'" if matched else f"'{q}' not found in Death Note"

    def list_entries(self) -> list[DeathNoteEntry]:
        with self._lock:
            return list(self._entries.values())

    def step(self, now_ts: float | None = None, kill_fn: Callable[[str], int] | None = None) -> list[str]:
        """Advance countdowns; returns list of executed app names."""
        now = now_ts if now_ts is not None else time.time()
        executed: list[str] = []
        to_warn: list[str] = []
        to_kill: list[str] = []
        min_rem: float | None = None

        with self._lock:
            for key, entry in list(self._entries.items()):
                rem = entry.deadline_ts - now
                if rem <= 0:
                    to_kill.append(key)
                    self._entries.pop(key, None)
                else:
                    if min_rem is None or rem < min_rem:
                        min_rem = rem
                    if rem <= 10.0 and not entry.warned:
                        entry.warned = True
                        to_warn.append(entry.target_app)

        if self.on_tick:
            if min_rem is not None:
                m, s = divmod(int(round(min_rem)), 60)
                self.on_tick(f"☠ {m:02d}:{s:02d}")
            else:
                self.on_tick("")

        for app in to_warn:
            if self.on_warning:
                self.on_warning(f"Death Note warning: closing {app} in 10 seconds.")

        for app in to_kill:
            if kill_fn is not None:
                kill_fn(app)
            else:
                self._terminate_by_name(app)
            executed.append(app)
            if self.on_executed:
                self.on_executed(f"Death Note executed: closed {app}")

        return executed

    @staticmethod
    def _terminate_by_name(app_name: str) -> int:
        q = app_name.lower().replace(".exe", "")
        closed = 0
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pname = (proc.info.get("name") or "").lower()
                if is_critical_process(pname):
                    continue
                if q in pname.replace(".exe", ""):
                    proc.terminate()
                    closed += 1
            except Exception:
                pass
        return closed

    def _ensure_loop(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _worker() -> None:
            while not self._stop_event.wait(1.0):
                with self._lock:
                    has_any = bool(self._entries)
                if not has_any:
                    return
                self.step()

        self._thread = threading.Thread(target=_worker, daemon=True, name="VibesDeathNote")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._entries.clear()

