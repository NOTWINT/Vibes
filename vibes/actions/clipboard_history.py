"""Clipboard Time Machine tracking the last 25 unique text clips with pause/resume isolation."""

from __future__ import annotations

from contextlib import contextmanager
import threading
from typing import Callable

import pyperclip
from PySide6.QtCore import QObject, QTimer, Signal


class ClipboardHistoryManager(QObject):
    """Polls clipboard every 400ms on Qt main thread and stores last 25 unique clips."""

    MAX_CLIPS = 25
    clip_added = Signal(str)

    def __init__(
        self,
        clipboard_get: Callable[[], str] | None = None,
        poll_interval_ms: int = 400,
    ) -> None:
        super().__init__()
        self._clipboard_get = clipboard_get or pyperclip.paste
        self._lock = threading.Lock()
        self._clips: list[str] = []
        self._pause_depth = 0
        self._last_seen = ""

        self._timer = QTimer(self)
        self._timer.setInterval(poll_interval_ms)
        self._timer.timeout.connect(self.poll_once)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def pause(self) -> None:
        with self._lock:
            self._pause_depth += 1

    def resume(self) -> None:
        with self._lock:
            self._pause_depth = max(0, self._pause_depth - 1)
            try:
                cur = self._clipboard_get()
                if isinstance(cur, str):
                    self._last_seen = cur
            except Exception:
                pass

    @contextmanager
    def paused(self):
        self.pause()
        try:
            yield
        finally:
            self.resume()

    def poll_once(self) -> None:
        with self._lock:
            if self._pause_depth > 0:
                return
        try:
            text = self._clipboard_get()
        except Exception:
            return
        if not isinstance(text, str) or not text.strip():
            return
        with self._lock:
            if self._pause_depth > 0 or text == self._last_seen:
                return
            self._last_seen = text
            if text in self._clips:
                self._clips.remove(text)
            self._clips.insert(0, text)
            if len(self._clips) > self.MAX_CLIPS:
                self._clips = self._clips[: self.MAX_CLIPS]
        self.clip_added.emit(text)

    def add_clip(self, text: str) -> None:
        if not text or not text.strip():
            return
        with self._lock:
            self._last_seen = text
            if text in self._clips:
                self._clips.remove(text)
            self._clips.insert(0, text)
            if len(self._clips) > self.MAX_CLIPS:
                self._clips = self._clips[: self.MAX_CLIPS]
        self.clip_added.emit(text)

    def get_clips(self, limit: int = 25) -> list[str]:
        with self._lock:
            return list(self._clips[:limit])

    def get_clip(self, index_1_based: int) -> str | None:
        with self._lock:
            idx = int(index_1_based) - 1
            if 0 <= idx < len(self._clips):
                return self._clips[idx]
            return None

