"""Windows OS controls: pycaw audio/per-app mixer, brightness, telemetry, theme, screenshots, and power."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
from datetime import datetime
from difflib import SequenceMatcher
import io
import logging
import os
from pathlib import Path
import sys
import threading
from typing import Callable

import mss
from PIL import Image
import psutil

logger = logging.getLogger("vibes.system_controls")

IS_WINDOWS = sys.platform == "win32"

QUICK_TARGETS: dict[str, str] = {
    "downloads": str(Path.home() / "Downloads"),
    "desktop": str(Path.home() / "Desktop"),
    "documents": str(Path.home() / "Documents"),
    "pictures": str(Path.home() / "Pictures"),
    "videos": str(Path.home() / "Videos"),
    "recycle bin": "shell:RecycleBinFolder",
    "bluetooth settings": "ms-settings:bluetooth",
    "wifi settings": "ms-settings:network-wifi",
    "display settings": "ms-settings:display",
    "sound settings": "ms-settings:sound",
    "battery settings": "ms-settings:powersleep",
}


@contextmanager
def _com_context():
    """Initialize and uninitialize COM safely on worker threads."""
    if not IS_WINDOWS:
        yield
        return
    import comtypes

    comtypes.CoInitialize()
    try:
        yield
    finally:
        try:
            comtypes.CoUninitialize()
        except Exception:
            pass


class SystemControls:
    """Windows hardware, audio mixer, theme, screenshot, telemetry, and power controller."""

    def __init__(self) -> None:
        self._sleep_cancel = threading.Event()
        self._sleep_thread: threading.Thread | None = None

    # ------------------------------------------------------------------
    # Master Volume (pycaw)
    # ------------------------------------------------------------------
    @staticmethod
    def _get_endpoint_volume():
        from pycaw.pycaw import AudioUtilities

        device = AudioUtilities.GetSpeakers()
        return device.EndpointVolume

    def get_volume(self) -> tuple[int, bool]:
        if not IS_WINDOWS:
            return 50, False
        with _com_context():
            vol = self._get_endpoint_volume()
            pct = int(round(vol.GetMasterVolumeLevelScalar() * 100.0))
            muted = bool(vol.GetMute())
            return max(0, min(100, pct)), muted

    def set_volume(self, percent: int) -> int:
        pct = max(0, min(100, int(percent)))
        if not IS_WINDOWS:
            return pct
        with _com_context():
            vol = self._get_endpoint_volume()
            vol.SetMasterVolumeLevelScalar(pct / 100.0, None)
            if pct > 0:
                vol.SetMute(0, None)
        return pct

    def adjust_volume(self, delta: int) -> int:
        cur, _ = self.get_volume()
        return self.set_volume(cur + int(delta))

    def set_mute(self, muted: bool | None) -> bool:
        if not IS_WINDOWS:
            return bool(muted)
        with _com_context():
            vol = self._get_endpoint_volume()
            target = (not bool(vol.GetMute())) if muted is None else bool(muted)
            vol.SetMute(1 if target else 0, None)
            return target

    # ------------------------------------------------------------------
    # Per-App Volume Mixer (pycaw)
    # ------------------------------------------------------------------
    @staticmethod
    def _match_audio_sessions(app_query: str):
        from pycaw.pycaw import AudioUtilities

        q = app_query.strip().lower()
        # Map common web/media aliases to browser sessions if needed
        aliases = [q]
        if q in ("youtube", "twitch", "netflix"):
            aliases.extend(["chrome", "msedge", "brave", "firefox"])

        matched = []
        sessions = AudioUtilities.GetAllSessions()
        for sess in sessions:
            if not sess.Process:
                continue
            pname = sess.Process.name().lower()
            stem = Path(pname).stem.lower()
            for cand in aliases:
                if cand in stem or SequenceMatcher(None, cand, stem).ratio() >= 0.72:
                    matched.append((stem, sess))
                    break
        return matched

    def set_app_volume(self, app_query: str, percent: int) -> tuple[bool, str, int]:
        pct = max(0, min(100, int(percent)))
        if not IS_WINDOWS:
            return True, app_query, pct
        with _com_context():
            matches = self._match_audio_sessions(app_query)
            if not matches:
                return False, app_query, pct
            matched_name = matches[0][0]
            for _name, sess in matches:
                iface = sess.SimpleAudioVolume
                iface.SetMasterVolume(pct / 100.0, None)
                if pct > 0:
                    iface.SetMute(0, None)
            return True, matched_name.title(), pct

    def set_app_mute(self, app_query: str, muted: bool) -> tuple[bool, str]:
        if not IS_WINDOWS:
            return True, app_query
        with _com_context():
            matches = self._match_audio_sessions(app_query)
            if not matches:
                return False, app_query
            matched_name = matches[0][0]
            for _name, sess in matches:
                sess.SimpleAudioVolume.SetMute(1 if muted else 0, None)
            return True, matched_name.title()

    # ------------------------------------------------------------------
    # Screen Brightness (screen-brightness-control)
    # ------------------------------------------------------------------
    def get_brightness(self) -> int:
        if not IS_WINDOWS:
            return 80
        with _com_context():
            import screen_brightness_control as sbc

            vals = sbc.get_brightness()
            if isinstance(vals, list) and vals:
                return int(vals[0])
            return int(vals)

    def set_brightness(self, percent: int, allow_zero: bool = False) -> tuple[bool, int, str]:
        low = 0 if allow_zero else 5
        pct = max(low, min(100, int(percent)))
        if not IS_WINDOWS:
            return True, pct, ""
        with _com_context():
            import screen_brightness_control as sbc

            try:
                sbc.set_brightness(pct)
                return True, pct, ""
            except Exception as exc:
                logger.warning("Brightness control unavailable: %s", exc)
                return False, pct, "Display does not support brightness control"

    def adjust_brightness(self, delta: int) -> tuple[bool, int, str]:
        try:
            cur = self.get_brightness()
        except Exception as exc:
            logger.warning("Failed to read brightness: %s", exc)
            return False, 0, "Display does not support brightness control"
        return self.set_brightness(cur + int(delta), allow_zero=False)

    # ------------------------------------------------------------------
    # Telemetry (psutil)
    # ------------------------------------------------------------------
    @staticmethod
    def get_battery_status() -> str:
        bat = psutil.sensors_battery()
        if bat is None:
            return "No battery detected (AC Desktop)"
        pct = int(round(bat.percent))
        status = "Charging" if bat.power_plugged else "Discharging"
        if bat.secsleft > 0 and not bat.power_plugged:
            hrs, rem = divmod(bat.secsleft, 3600)
            mins = rem // 60
            return f"Battery {pct}% ({status}, {hrs}h {mins}m left)"
        return f"Battery {pct}% ({status})"

    @staticmethod
    def get_system_stats() -> str:
        cpu = psutil.cpu_percent(interval=0.1)
        vm = psutil.virtual_memory()
        used_gb = vm.used / (1024 ** 3)
        total_gb = vm.total / (1024 ** 3)
        bat = psutil.sensors_battery()
        bat_str = f" · Bat {int(round(bat.percent))}%" if bat else ""
        return f"CPU {cpu:.0f}% · RAM {used_gb:.1f}/{total_gb:.0f} GB ({vm.percent:.0f}%){bat_str}"

    # ------------------------------------------------------------------
    # Windows Theme (Dark / Light)
    # ------------------------------------------------------------------
    @staticmethod
    def set_theme_mode(mode: str) -> tuple[bool, str]:
        if not IS_WINDOWS:
            return False, "Windows only"
        import winreg

        light_val = 1 if mode.lower() == "light" else 0
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            winreg.SetValueEx(key, "AppsUseLightTheme", 0, winreg.REG_DWORD, light_val)
            winreg.SetValueEx(key, "SystemUsesLightTheme", 0, winreg.REG_DWORD, light_val)

        # Broadcast WM_SETTINGCHANGE ("ImmersiveColorSet")
        HWND_BROADCAST = 0xFFFF
        WM_SETTINGCHANGE = 0x001A
        SMTO_ABORTIFHUNG = 0x0002
        ctypes.windll.user32.SendMessageTimeoutW(
            HWND_BROADCAST, WM_SETTINGCHANGE, 0, "ImmersiveColorSet", SMTO_ABORTIFHUNG, 1000, None
        )
        return True, f"Switched to {mode.title()} Mode"

    # ------------------------------------------------------------------
    # Screenshot (Save PNG + Copy CF_DIB to Clipboard)
    # ------------------------------------------------------------------
    @staticmethod
    def take_screenshot() -> tuple[bool, str]:
        shots_dir = Path.home() / "Pictures" / "Screenshots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        fname = datetime.now().strftime("Vibes_%Y%m%d_%H%M%S.png")
        out_path = shots_dir / fname

        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

        img.save(out_path, format="PNG")

        if IS_WINDOWS:
            try:
                import win32clipboard

                bmp_buf = io.BytesIO()
                img.convert("RGB").save(bmp_buf, "BMP")
                dib_data = bmp_buf.getvalue()[14:]  # Strip 14-byte BMP file header -> CF_DIB
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_data)
                finally:
                    win32clipboard.CloseClipboard()
            except Exception as exc:
                logger.warning("Screenshot saved, clipboard copy failed: %s", exc)
                return True, f"Saved {fname}"

        return True, "Screenshot saved & copied"

    # ------------------------------------------------------------------
    # Quick Folders & Settings
    # ------------------------------------------------------------------
    @staticmethod
    def open_quick_target(target_name: str) -> tuple[bool, str]:
        key = target_name.strip().lower()
        target = QUICK_TARGETS.get(key)
        if not target:
            return False, f"Unknown folder/setting: {target_name}"
        if not IS_WINDOWS:
            return False, "Windows only"
        os.startfile(target)  # noqa: S606
        return True, f"Opened {key.title()}"

    # ------------------------------------------------------------------
    # Safe Power Controls
    # ------------------------------------------------------------------
    @staticmethod
    def lock_pc() -> tuple[bool, str]:
        if not IS_WINDOWS:
            return False, "Windows only"
        ctypes.windll.user32.LockWorkStation()
        return True, "Locked PC"

    def request_sleep(
        self,
        on_toast: Callable[[str, float], None],
        delay_sec: float = 3.0,
        suspend_fn: Callable[[], None] | None = None,
    ) -> None:
        """Start a 3-second cancelable countdown before suspending the PC."""
        self._sleep_cancel.clear()
        on_toast(f"Sleeping in {int(delay_sec)}s... press Esc to cancel", 0.0)

        def _worker() -> None:
            cancelled = self._sleep_cancel.wait(timeout=delay_sec)
            if cancelled:
                on_toast("Sleep cancelled", 0.0)
                return
            if suspend_fn is not None:
                suspend_fn()
            elif IS_WINDOWS:
                ctypes.windll.powrprof.SetSuspendState(0, 1, 0)

        self._sleep_thread = threading.Thread(target=_worker, daemon=True, name="SleepCountdown")
        self._sleep_thread.start()

    def cancel_sleep(self) -> bool:
        if self._sleep_thread is not None and self._sleep_thread.is_alive():
            self._sleep_cancel.set()
            return True
        return False

