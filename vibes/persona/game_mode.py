"""Auto Game Mode: detects fullscreen games and pauses heavy background watchers."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys
import threading
from typing import Callable

from vibes.windows_control.context_inspector import get_foreground_process_name

logger = logging.getLogger("vibes.persona.game_mode")

IS_WINDOWS = sys.platform == "win32"

NON_GAME_FULLSCREEN_PROCS = {
    "msedge.exe",
    "chrome.exe",
    "firefox.exe",
    "code.exe",
    "pycharm64.exe",
    "vlc.exe",
    "mpv.exe",
    "windowsterminal.exe",
    "wt.exe",
    "explorer.exe",
    "powershell.exe",
    "cmd.exe",
}


def _get_foreground_bounds_and_screen() -> tuple[tuple[int, int, int, int] | None, tuple[int, int] | None]:
    if not IS_WINDOWS:
        return None, None
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None, None
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None, None
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        return (rect.left, rect.top, rect.right, rect.bottom), (sw, sh)
    except Exception:
        return None, None


def is_fullscreen_game(
    process_name: str,
    win_rect: tuple[int, int, int, int] | None,
    screen_size: tuple[int, int] | None,
    game_processes: list[str] | None = None,
) -> bool:
    """Detect whether process_name is a fullscreen game (excluding browsers/IDEs/media players)."""
    proc = (process_name or "").strip().lower()
    if not proc or proc in NON_GAME_FULLSCREEN_PROCS:
        return False
    if not win_rect or not screen_size:
        return False
    l, t, r, b = win_rect
    sw, sh = screen_size
    if sw <= 0 or sh <= 0:
        return False
    covers_screen = (r - l) >= (sw - 4) and (b - t) >= (sh - 4)
    if not covers_screen:
        return False
    known = {g.strip().lower() for g in (game_processes or []) if g.strip()}
    if proc in known:
        return True
    # Heuristic: unknown non-browser/non-IDE fullscreen process
    return True


class GameModeController:
    """Monitors fullscreen games and pauses/restores heavy background loops cleanly."""

    def __init__(
        self,
        auto_enabled: bool = True,
        game_processes: list[str] | None = None,
        on_pause_heavy: Callable[[], None] | None = None,
        on_restore_heavy: Callable[[], None] | None = None,
        on_state_changed: Callable[[bool], None] | None = None,
    ) -> None:
        self.auto_enabled = auto_enabled
        self.game_processes = list(game_processes or [])
        self._on_pause_heavy = on_pause_heavy
        self._on_restore_heavy = on_restore_heavy
        self._on_state_changed = on_state_changed

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False
        self._manual_override: bool | None = None

    @property
    def is_active(self) -> bool:
        return self._active

    def set_manual_override(self, enabled: bool | None) -> bool:
        self._manual_override = enabled
        if enabled is not None:
            self._apply_state(bool(enabled))
        return self._active

    def evaluate_state(
        self,
        process_name: str,
        win_rect: tuple[int, int, int, int] | None,
        screen_size: tuple[int, int] | None,
    ) -> bool:
        if self._manual_override is not None:
            return self._apply_state(self._manual_override)
        if not self.auto_enabled:
            return self._apply_state(False)
        detected = is_fullscreen_game(process_name, win_rect, screen_size, self.game_processes)
        return self._apply_state(detected)

    def _apply_state(self, want_active: bool) -> bool:
        with self._lock:
            if want_active == self._active:
                return self._active
            self._active = want_active
        if want_active:
            logger.info("Game Mode ACTIVATED — pausing heavy background watchers.")
            if self._on_pause_heavy:
                self._on_pause_heavy()
        else:
            logger.info("Game Mode DEACTIVATED — restoring background watchers.")
            if self._on_restore_heavy:
                self._on_restore_heavy()
        if self._on_state_changed:
            self._on_state_changed(want_active)
        return self._active

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(4.0):
                try:
                    proc = get_foreground_process_name() or ""
                    rect, scr = _get_foreground_bounds_and_screen()
                    self.evaluate_state(proc, rect, scr)
                except Exception:
                    pass

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesGameMode")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

