"""Global keyboard hotkey manager using pynput with filter-first Win32 suppression."""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Callable

from pynput import keyboard

logger = logging.getLogger("vibes.hotkeys")

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    try:
        from pynput._util.win32 import SystemHook

        SuppressException = SystemHook.SuppressException
    except Exception:
        class SuppressException(Exception):  # type: ignore[no-redef]
            pass
else:
    class SuppressException(Exception):  # type: ignore[no-redef]
        pass

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_V = 0x56
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_OEM_3 = 0xC0  # Tilde / Backtick (` / ~)

LLKHF_INJECTED = 0x10

PTT_PRESETS: dict[str, str] = {
    "tilde": "tilde",
    "backtick": "tilde",
    "`": "tilde",
    "oem_3": "tilde",
    "vk_oem_3": "tilde",
    "alt_gr": "alt_gr",
    "alt_r": "alt_gr",
    "right_alt": "alt_gr",
    "ctrl_l+win": "ctrl_l+win",
    "left_ctrl+win": "ctrl_l+win",
    "lctrl+win": "ctrl_l+win",
    "caps_lock": "caps_lock",
    "ctrl_r": "ctrl_r",
    "right_ctrl": "ctrl_r",
    "rctrl": "ctrl_r",
    "ctrl_l": "ctrl_l",
    "left_ctrl": "ctrl_l",
    "lctrl": "ctrl_l",
}


def extract_vk(key) -> int | None:
    """Extract Win32 virtual key code from both pynput Key and KeyCode objects."""
    if key is None:
        return None
    vk = getattr(key, "vk", None)
    if vk is not None:
        return int(vk)
    val = getattr(key, "value", None)
    if val is not None:
        vk = getattr(val, "vk", None)
        if vk is not None:
            return int(vk)
    return None


def normalize_ptt_name(name: str) -> str:
    norm = (name or "").strip().lower().replace("-", "_").replace(" ", "")
    return PTT_PRESETS.get(norm, norm or "tilde")


class HotkeyManager:
    """Tracks Hold-to-Talk, double-tap Hands-Free Lock, Ctrl+Shift+V, and Esc abort."""

    def __init__(
        self,
        ptt_key_name: str = "tilde",
        double_tap_ms: int = 320,
        on_ptt_start: Callable[[], None] | None = None,
        on_ptt_stop: Callable[[], None] | None = None,
        on_mode_cycle: Callable[[], None] | None = None,
        on_abort: Callable[[], None] | None = None,
        on_radial_menu: Callable[[], None] | None = None,
    ) -> None:
        self._ptt_name = normalize_ptt_name(ptt_key_name)
        self.double_tap_ms = double_tap_ms
        self.on_ptt_start = on_ptt_start
        self.on_ptt_stop = on_ptt_stop
        self.on_mode_cycle = on_mode_cycle
        self.on_abort = on_abort
        self.on_radial_menu = on_radial_menu

        self._lock = threading.Lock()
        self._listener: keyboard.Listener | None = None
        self._paused = False
        self._ptt_physical_down = False
        self._ptt_active = False
        self._hands_free_locked = False
        self._last_tap_ts = 0.0
        self._pressed_vks: set[int] = set()
        self._mode_combo_fired = False

    def set_ptt_key(self, key_name: str) -> None:
        normalized = normalize_ptt_name(key_name)
        with self._lock:
            if normalized == self._ptt_name:
                return
            self._ptt_name = normalized
            self._ptt_physical_down = False
            self._ptt_active = False
            self._hands_free_locked = False
            self._last_tap_ts = 0.0
            self._pressed_vks.clear()
        logger.info("[HOTKEY] Switched PTT preset=%s", self._ptt_name)

    @property
    def is_paused(self) -> bool:
        return self._paused

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
            if paused:
                self._ptt_physical_down = False
                self._ptt_active = False
                self._hands_free_locked = False
                self._pressed_vks.clear()

    def start(self) -> None:
        if self._listener is not None:
            return
        kwargs: dict = {
            "on_press": self._handle_press,
            "on_release": self._handle_release,
        }
        if IS_WINDOWS:
            kwargs["win32_event_filter"] = self._win32_event_filter
        self._listener = keyboard.Listener(**kwargs)
        self._listener.start()
        logger.info("[HOTKEY] Listening with PTT preset=%s", self._ptt_name)

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

    def _ctrl_down(self) -> bool:
        return bool(self._pressed_vks & {VK_CONTROL, VK_LCONTROL, VK_RCONTROL})

    def _shift_down(self) -> bool:
        return bool(self._pressed_vks & {VK_SHIFT, VK_LSHIFT, VK_RSHIFT})

    def _alt_down(self) -> bool:
        return bool(self._pressed_vks & {VK_MENU, VK_LMENU, VK_RMENU})

    def _win_down(self) -> bool:
        return bool(self._pressed_vks & {VK_LWIN, VK_RWIN})

    def _fire_cb(self, cb: Callable[[], None] | None) -> None:
        if cb:
            threading.Thread(target=cb, daemon=True).start()

    def _trigger_ptt_down(self) -> None:
        if self._ptt_physical_down:
            return  # Deduplicate OS key auto-repeat while held
        self._ptt_physical_down = True

        now = time.monotonic()
        dt_ms = (now - self._last_tap_ts) * 1000.0
        self._last_tap_ts = now

        if self._hands_free_locked:
            self._hands_free_locked = False
            self._ptt_active = False
            logger.info("[HOTKEY] PTT STOP (hands-free unlocked)")
            self._fire_cb(self.on_ptt_stop)
            return

        if dt_ms <= self.double_tap_ms:
            self._hands_free_locked = True
            self._ptt_active = True
            logger.info("[HOTKEY] PTT START (hands-free locked)")
            self._fire_cb(self.on_ptt_start)
            return

        self._ptt_active = True
        logger.info("[HOTKEY] PTT START")
        self._fire_cb(self.on_ptt_start)

    def _trigger_ptt_up(self) -> None:
        if not self._ptt_physical_down:
            return
        self._ptt_physical_down = False
        if self._paused or self._hands_free_locked:
            return
        if self._ptt_active:
            self._ptt_active = False
            logger.info("[HOTKEY] PTT STOP")
            self._fire_cb(self.on_ptt_stop)

    def _suppress(self) -> None:
        if self._listener is not None:
            self._listener.suppress_event()

    def _win32_event_filter(self, msg: int, data) -> bool:
        """Handle PTT, mode cycle, and abort directly in the Win32 hook before suppress_event()."""
        try:
            vk = int(getattr(data, "vkCode", 0) or 0)
            flags = int(getattr(data, "flags", 0) or 0)
            scan = int(getattr(data, "scanCode", 0) or 0)

            is_down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
            is_up = msg in (WM_KEYUP, WM_SYSKEYUP)
            if not (is_down or is_up):
                return True

            with self._lock:
                # Ignore synthetic AltGr Left-Ctrl prefix when Right Alt is active PTT
                if self._ptt_name == "alt_gr" and vk == VK_LCONTROL and (
                    scan == 0x21D or (flags & LLKHF_INJECTED)
                ):
                    self._suppress()
                    return True

                # Ignore injected SendInput events so our own paste/hotkeys never re-trigger
                if flags & LLKHF_INJECTED:
                    return True

                # Track modifier state for Shift/Ctrl/Win
                if is_down:
                    if not (self._ptt_name == "alt_gr" and vk == VK_LCONTROL):
                        self._pressed_vks.add(vk)
                else:
                    self._pressed_vks.discard(vk)

                # Esc -> Emergency abort (pass through)
                if vk == VK_ESCAPE and is_down:
                    self._hands_free_locked = False
                    self._ptt_physical_down = False
                    self._ptt_active = False
                    self._fire_cb(self.on_abort)
                    return True

                if self._paused:
                    return True

                # Alt + Space -> Radial Menu
                if is_down and vk == VK_SPACE and self._alt_down() and self.on_radial_menu is not None:
                    self._fire_cb(self.on_radial_menu)
                    self._suppress()
                    return True

                # Ctrl + Shift + V -> Cycle mode (pass through)
                if is_down and vk == VK_V and self._ctrl_down() and self._shift_down():
                    if not self._mode_combo_fired:
                        self._mode_combo_fired = True
                        self._fire_cb(self.on_mode_cycle)
                    return True
                if is_up and (vk == VK_V or not self._ctrl_down() or not self._shift_down()):
                    self._mode_combo_fired = False

                # --- Suppressed PTT Presets ---
                if self._ptt_name == "tilde" and vk == VK_OEM_3:
                    if is_down:
                        # If Shift is held (typing '~'), do not trigger PTT and pass through
                        if self._shift_down() and not self._ptt_physical_down:
                            return True
                        self._trigger_ptt_down()
                        self._suppress()
                        return True
                    if is_up and self._ptt_physical_down:
                        self._trigger_ptt_up()
                        self._suppress()
                        return True
                    return True

                if self._ptt_name == "alt_gr" and vk == VK_RMENU:
                    self._pressed_vks.discard(VK_LCONTROL)
                    if is_down:
                        self._trigger_ptt_down()
                    else:
                        self._trigger_ptt_up()
                    self._suppress()
                    return True

                if self._ptt_name == "caps_lock" and vk == VK_CAPITAL:
                    if is_down:
                        self._trigger_ptt_down()
                    else:
                        self._trigger_ptt_up()
                    self._suppress()
                    return True

                if self._ptt_name == "ctrl_l+win":
                    if is_down and vk in (VK_LWIN, VK_RWIN) and (VK_LCONTROL in self._pressed_vks):
                        self._trigger_ptt_down()
                        self._suppress()
                        return True
                    if is_up and self._ptt_physical_down and vk in (VK_LWIN, VK_RWIN, VK_LCONTROL):
                        self._trigger_ptt_up()
                        if vk in (VK_LWIN, VK_RWIN):
                            self._suppress()
                        return True
                    return True

                if self._ptt_name == "ctrl_r" and vk == VK_RCONTROL:
                    if is_down:
                        self._trigger_ptt_down()
                    else:
                        self._trigger_ptt_up()
                    return True

                if self._ptt_name == "ctrl_l" and vk == VK_LCONTROL:
                    if is_down:
                        self._trigger_ptt_down()
                    else:
                        self._trigger_ptt_up()
                    return True

        except SuppressException:
            raise
        except Exception:
            logger.exception("Error in _win32_event_filter")
        return True

    # Non-Windows fallback / direct unit-test compatibility
    def _handle_press(self, key, injected: bool = False) -> None:
        if IS_WINDOWS and self._listener is not None:
            return  # Handled in _win32_event_filter on Windows
        try:
            with self._lock:
                if injected:
                    return
                vk = extract_vk(key)
                if vk is not None:
                    self._pressed_vks.add(vk)
                if vk == VK_ESCAPE:
                    self._hands_free_locked = False
                    self._ptt_physical_down = False
                    self._ptt_active = False
                    self._fire_cb(self.on_abort)
                    return
                if self._paused:
                    return
                if vk == VK_V and self._ctrl_down() and self._shift_down():
                    if not self._mode_combo_fired:
                        self._mode_combo_fired = True
                        self._fire_cb(self.on_mode_cycle)
                    return
                if self._ptt_name == "tilde" and vk == VK_OEM_3 and not self._shift_down():
                    self._trigger_ptt_down()
                elif self._ptt_name == "alt_gr" and vk == VK_RMENU:
                    self._trigger_ptt_down()
                elif self._ptt_name == "caps_lock" and vk == VK_CAPITAL:
                    self._trigger_ptt_down()
                elif self._ptt_name == "ctrl_r" and vk == VK_RCONTROL:
                    self._trigger_ptt_down()
                elif self._ptt_name == "ctrl_l+win" and (VK_LCONTROL in self._pressed_vks) and self._win_down():
                    self._trigger_ptt_down()
        except Exception:
            logger.exception("Error in _handle_press")

    def _handle_release(self, key, injected: bool = False) -> None:
        if IS_WINDOWS and self._listener is not None:
            return
        try:
            with self._lock:
                if injected:
                    return
                vk = extract_vk(key)
                if vk is not None:
                    self._pressed_vks.discard(vk)
                if vk == VK_V or not self._ctrl_down() or not self._shift_down():
                    self._mode_combo_fired = False
                if self._ptt_name == "tilde" and vk == VK_OEM_3:
                    self._trigger_ptt_up()
                elif self._ptt_name == "alt_gr" and vk == VK_RMENU:
                    self._trigger_ptt_up()
                elif self._ptt_name == "caps_lock" and vk == VK_CAPITAL:
                    self._trigger_ptt_up()
                elif self._ptt_name == "ctrl_r" and vk == VK_RCONTROL:
                    self._trigger_ptt_up()
                elif self._ptt_name == "ctrl_l+win" and self._ptt_physical_down and (
                    (VK_LCONTROL not in self._pressed_vks) or not self._win_down()
                ):
                    self._trigger_ptt_up()
        except Exception:
            logger.exception("Error in _handle_release")
