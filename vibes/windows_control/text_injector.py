"""Clipboard-safe text injection with Win32 SendInput Ctrl+V and Unicode fallback."""

from __future__ import annotations

import logging
import time
from typing import Callable

import pyperclip

from vibes.windows_control.win32_input import release_modifiers, send_hotkey, send_unicode_text

logger = logging.getLogger("vibes.text_injector")


class TextInjector:
    """Injects text into the currently focused Windows control without losing clipboard."""

    def __init__(
        self,
        clipboard_settle_ms: int = 15,
        clipboard_restore_ms: int = 120,
        prefer_unicode_fallback: bool = False,
        clipboard_get: Callable[[], str] | None = None,
        clipboard_set: Callable[[str], None] | None = None,
        hotkey_fn: Callable[[list[str]], bool] | None = None,
        unicode_fn: Callable[[str], bool] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        clipboard_history=None,
    ) -> None:
        self.clipboard_settle_ms = clipboard_settle_ms
        self.clipboard_restore_ms = clipboard_restore_ms
        self.prefer_unicode_fallback = prefer_unicode_fallback
        self._clipboard_get = clipboard_get or pyperclip.paste
        self._clipboard_set = clipboard_set or pyperclip.copy
        self._hotkey_fn = hotkey_fn or send_hotkey
        self._unicode_fn = unicode_fn or send_unicode_text
        self._sleep = sleep_fn or time.sleep
        self._clipboard_history = clipboard_history

    def _pause_history(self) -> None:
        if self._clipboard_history is not None:
            self._clipboard_history.pause()

    def _resume_history(self) -> None:
        if self._clipboard_history is not None:
            self._clipboard_history.resume()

    def inject(
        self,
        text: str,
        submit: bool = False,
        use_unicode_fallback: bool | None = None,
    ) -> bool:
        if not text:
            if submit:
                return self._hotkey_fn(["enter"])
            return True

        use_unicode = (
            self.prefer_unicode_fallback
            if use_unicode_fallback is None
            else use_unicode_fallback
        )

        if use_unicode:
            ok = self._unicode_fn(text)
            if submit and ok:
                self._sleep(0.01)
                self._hotkey_fn(["enter"])
            return ok

        saved_clipboard: str | None = None
        had_clipboard = False
        try:
            saved_clipboard = self._clipboard_get()
            had_clipboard = True
        except Exception as exc:
            logger.debug("Could not read prior clipboard (non-text or empty): %s", exc)

        ok = False
        self._pause_history()
        try:
            release_modifiers()
            self._clipboard_set(text)
            self._sleep(self.clipboard_settle_ms / 1000.0)
            ok = self._hotkey_fn(["ctrl", "v"])
            self._sleep(self.clipboard_restore_ms / 1000.0)
        finally:
            if had_clipboard and saved_clipboard is not None:
                try:
                    self._clipboard_set(saved_clipboard)
                except Exception as exc:
                    logger.debug("Failed to restore clipboard: %s", exc)
            self._resume_history()

        if submit and ok:
            self._sleep(0.01)
            self._hotkey_fn(["enter"])
        return ok

    def capture_selected_text(self, settle_ms: int = 35) -> str | None:
        """Non-destructively capture currently highlighted text via Ctrl+C, restoring clipboard."""
        sentinel = "__VIBES_SEL_SENTINEL__"
        saved_clipboard: str | None = None
        had_clipboard = False
        try:
            saved_clipboard = self._clipboard_get()
            had_clipboard = True
        except Exception as exc:
            logger.debug("Could not read prior clipboard before selection capture: %s", exc)

        captured: str | None = None
        self._pause_history()
        try:
            release_modifiers()
            self._clipboard_set(sentinel)
            self._sleep(0.01)
            self._hotkey_fn(["ctrl", "c"])
            self._sleep(settle_ms / 1000.0)
            current = self._clipboard_get()
            if current and current != sentinel:
                captured = current
        except Exception as exc:
            logger.debug("capture_selected_text failed: %s", exc)
        finally:
            if had_clipboard and saved_clipboard is not None:
                try:
                    self._clipboard_set(saved_clipboard)
                except Exception:
                    pass
            self._resume_history()
        return captured

