"""Event-Driven IF-THIS-THEN-THAT Automation Engine evaluated every 5s."""

from __future__ import annotations

from datetime import datetime
import logging
import threading
from typing import Callable

import psutil

from vibes.learning.evolution import get_windows_idle_seconds
from vibes.models import AutomationRule
from vibes.windows_control.context_inspector import get_foreground_process_name

logger = logging.getLogger("vibes.actions.automations")


class AutomationEngine:
    """Evaluates AutomationRule triggers every 5s with edge & once-per-condition cooldowns."""

    def __init__(
        self,
        get_rules_fn: Callable[[], list[AutomationRule]],
        on_trigger: Callable[[AutomationRule], None],
        interval_sec: float = 5.0,
    ) -> None:
        self._get_rules_fn = get_rules_fn
        self._on_trigger = on_trigger
        self.interval_sec = interval_sec

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._last_fg_proc: str = ""
        self._active_conditions: set[str] = set()
        self._daily_fired: dict[str, str] = {}

    @property
    def is_running(self) -> bool:
        return self._running

    def evaluate_once(
        self,
        rules: list[AutomationRule],
        fg_process: str,
        battery_pct: float | None,
        plugged_in: bool | None,
        local_hhmm: str,
        idle_sec: float,
        today_str: str,
    ) -> list[AutomationRule]:
        """Pure evaluation step returning triggered rules and updating edge/cooldown state."""
        triggered: list[AutomationRule] = []
        fg_low = (fg_process or "").strip().lower()
        entered_new_app = bool(fg_low and fg_low != self._last_fg_proc)

        for rule in rules:
            if not rule.enabled:
                continue
            ttype = (rule.trigger_type or "").strip().lower()
            tval = (rule.trigger_value or "").strip()

            if ttype == "app_opened":
                if entered_new_app and tval.lower() in fg_low:
                    triggered.append(rule)

            elif ttype == "battery_above":
                key = f"batt_above:{rule.name}"
                try:
                    thresh = float(tval)
                except ValueError:
                    continue
                plug_ok = rule.plugged_in is None or (plugged_in == rule.plugged_in)
                cond = battery_pct is not None and battery_pct >= thresh and plug_ok
                if cond:
                    if key not in self._active_conditions:
                        self._active_conditions.add(key)
                        triggered.append(rule)
                else:
                    self._active_conditions.discard(key)

            elif ttype == "battery_below":
                key = f"batt_below:{rule.name}"
                try:
                    thresh = float(tval)
                except ValueError:
                    continue
                plug_ok = rule.plugged_in is None or (plugged_in == rule.plugged_in)
                cond = battery_pct is not None and battery_pct <= thresh and plug_ok
                if cond:
                    if key not in self._active_conditions:
                        self._active_conditions.add(key)
                        triggered.append(rule)
                else:
                    self._active_conditions.discard(key)

            elif ttype == "time_daily":
                if local_hhmm == tval and self._daily_fired.get(rule.name) != today_str:
                    self._daily_fired[rule.name] = today_str
                    triggered.append(rule)

            elif ttype == "idle_minutes":
                key = f"idle:{rule.name}"
                try:
                    mins = float(tval)
                except ValueError:
                    continue
                if idle_sec >= mins * 60.0:
                    if key not in self._active_conditions:
                        self._active_conditions.add(key)
                        triggered.append(rule)
                elif idle_sec < 60.0:
                    self._active_conditions.discard(key)

        if fg_low:
            self._last_fg_proc = fg_low
        return triggered

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(self.interval_sec):
                try:
                    rules = self._get_rules_fn()
                    if not any(r.enabled for r in rules):
                        continue
                    fg = get_foreground_process_name() or ""
                    batt = psutil.sensors_battery()
                    batt_pct = float(batt.percent) if batt else None
                    plugged = bool(batt.power_plugged) if batt else None
                    now = datetime.now()
                    fired = self.evaluate_once(
                        rules=rules,
                        fg_process=fg,
                        battery_pct=batt_pct,
                        plugged_in=plugged,
                        local_hhmm=now.strftime("%H:%M"),
                        idle_sec=get_windows_idle_seconds(),
                        today_str=now.strftime("%Y-%m-%d"),
                    )
                    for r in fired:
                        self._on_trigger(r)
                except Exception as exc:
                    logger.debug("AutomationEngine tick error: %s", exc)

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesAutomations")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

