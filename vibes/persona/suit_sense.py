"""Proactive Suit Sense background monitor (startup greeting, low battery, high RAM, hydration nudge)."""

from __future__ import annotations

from datetime import datetime
import threading
import time
from typing import Callable

import psutil


class SuitSenseMonitor:
    """Monitors system health every 30s and emits one-shot proactive nudges."""

    def __init__(
        self,
        startup_greeting: bool = True,
        low_battery_alert: bool = True,
        high_ram_alert: bool = True,
        hydration_nudge: bool = False,
        hydration_minutes: int = 90,
        on_nudge: Callable[[str], None] | None = None,
    ) -> None:
        self.startup_greeting = startup_greeting
        self.low_battery_alert = low_battery_alert
        self.high_ram_alert = high_ram_alert
        self.hydration_nudge = hydration_nudge
        self.hydration_minutes = hydration_minutes
        self.on_nudge = on_nudge

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._battery_alerted = False
        self._ram_high_streak = 0
        self._ram_alerted = False
        self._start_ts = time.monotonic()
        self._last_hydration_ts = self._start_ts

    @staticmethod
    def build_startup_greeting(persona: str = "karen") -> str:
        hr = datetime.now().hour
        tod = "Good morning" if hr < 12 else ("Good afternoon" if hr < 18 else "Good evening")
        if persona == "jarvis":
            return f"{tod}, sir. All suit systems are online."
        if persona == "edith":
            return f"{tod}. E.D.I.T.H. tactical systems online."
        if persona == "homie":
            return f"{tod}. Vibes is locked in and ready."
        return f"{tod}. All suit systems online."

    def start(self, persona: str = "karen") -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        if self.startup_greeting and self.on_nudge:
            self.on_nudge(self.build_startup_greeting(persona))
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SuitSense")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.wait(30.0):
            try:
                self.check_once()
            except Exception:
                pass

    def check_once(
        self,
        battery_percent: float | None = None,
        power_plugged: bool | None = None,
        ram_percent: float | None = None,
        now_ts: float | None = None,
    ) -> list[str]:
        """Run one telemetry evaluation cycle (accepts overrides for deterministic testing)."""
        alerts: list[str] = []

        if battery_percent is None or power_plugged is None:
            bat = psutil.sensors_battery()
            if bat is not None:
                battery_percent = bat.percent
                power_plugged = bat.power_plugged

        if self.low_battery_alert and battery_percent is not None and power_plugged is not None:
            if not power_plugged and battery_percent < 20.0:
                if not self._battery_alerted:
                    self._battery_alerted = True
                    alerts.append(f"Heads up—battery is down to {int(round(battery_percent))}%.")
            elif power_plugged or battery_percent >= 25.0:
                self._battery_alerted = False

        if ram_percent is None:
            ram_percent = psutil.virtual_memory().percent

        if self.high_ram_alert and ram_percent is not None:
            if ram_percent >= 90.0:
                self._ram_high_streak += 1
                if self._ram_high_streak >= 2 and not self._ram_alerted:
                    self._ram_alerted = True
                    alerts.append(f"Memory usage is at {int(round(ram_percent))}%. Want me to trim background tabs?")
            else:
                self._ram_high_streak = 0
                if ram_percent < 85.0:
                    self._ram_alerted = False

        if self.hydration_nudge:
            cur = now_ts if now_ts is not None else time.monotonic()
            if (cur - self._last_hydration_ts) >= (self.hydration_minutes * 60.0):
                self._last_hydration_ts = cur
                alerts.append("You've been locked in for 90 minutes. Grab some water and stretch.")

        if self.on_nudge:
            for msg in alerts:
                self.on_nudge(msg)
        return alerts

