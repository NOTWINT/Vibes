"""Suit Protocols: Training Wheels Protocol, Instant Kill Mode, and Run Diagnostics."""

from __future__ import annotations

import ctypes
import sys

from vibes.actions.timers import TimerManager
from vibes.windows_control.system_controls import SystemControls

IS_WINDOWS = sys.platform == "win32"
SW_MAXIMIZE = 3


class SuitProtocols:
    """Executes Stark-inspired multi-system Suit Protocols."""

    def __init__(self) -> None:
        self.training_wheels_active = False
        self.instant_kill_active = False
        self._muted_by_instant_kill: list[str] = []

    def activate_training_wheels(
        self,
        system_controls: SystemControls,
        timer_manager: TimerManager,
    ) -> tuple[bool, str]:
        self.training_wheels_active = True
        self.instant_kill_active = False
        system_controls.set_brightness(80)
        system_controls.set_volume(20)
        timer_manager.start_timer(1500, label="Training Wheels")
        return True, "Training Wheels Protocol activated. Focus lock engaged for 25 minutes."

    def deactivate_training_wheels(self, timer_manager: TimerManager) -> tuple[bool, str]:
        self.training_wheels_active = False
        timer_manager.cancel_timer()
        return True, "Training Wheels Protocol deactivated."

    def activate_instant_kill(
        self,
        system_controls: SystemControls,
        hwnd: int = 0,
    ) -> tuple[bool, str]:
        self.instant_kill_active = True
        self.training_wheels_active = False
        self._muted_by_instant_kill.clear()
        for browser in ("chrome", "msedge", "brave", "firefox"):
            try:
                ok, matched = system_controls.set_app_mute(browser, True)
                if ok:
                    self._muted_by_instant_kill.append(matched or browser)
            except Exception:
                pass
        if IS_WINDOWS and hwnd:
            try:
                ctypes.windll.user32.ShowWindow(hwnd, SW_MAXIMIZE)
            except Exception:
                pass
        return True, "Instant Kill Mode activated."

    def unmute_instant_kill_browsers(self, system_controls: SystemControls | None) -> None:
        if system_controls is None or not self._muted_by_instant_kill:
            self._muted_by_instant_kill.clear()
            return
        for browser in list(self._muted_by_instant_kill):
            try:
                system_controls.set_app_mute(browser, False)
            except Exception:
                pass
        self._muted_by_instant_kill.clear()

    def stand_down(self, system_controls: SystemControls | None = None) -> tuple[bool, str]:
        self.instant_kill_active = False
        self.training_wheels_active = False
        self.unmute_instant_kill_browsers(system_controls)
        return True, "Standing down. Returning to normal suit parameters."

    @staticmethod
    def run_diagnostics(
        system_controls: SystemControls,
        persona_name: str,
        stt_status: str,
        wake_status: str,
    ) -> tuple[str, str]:
        """Return (markdown_report, spoken_summary)."""
        stats = system_controls.get_system_stats()
        bat = system_controls.get_battery_status()
        md = (
            "### Suit Diagnostics\n"
            f"- **Telemetry**: {stats}\n"
            f"- **Power**: {bat}\n"
            f"- **Persona**: `{persona_name}`\n"
            f"- **STT Engine**: `{stt_status}`\n"
            f"- **Wake Word**: `{wake_status}`"
        )
        spoken = f"Diagnostics complete. {stats}. All primary suit systems are online."
        return md, spoken

