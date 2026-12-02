"""Inception 'The Kick': configurable anti-doomscroll guard with snooze."""

from __future__ import annotations

import time


class TheKickGuard:
    """Tracks continuous time on watched distraction titles and fires a wake-up Kick."""

    def __init__(
        self,
        enabled: bool = False,
        kick_minutes: int = 15,
        watched_titles: list[str] | None = None,
    ) -> None:
        self.enabled = enabled
        self.kick_minutes = max(1, int(kick_minutes))
        self.watched_titles = [t.strip().lower() for t in (watched_titles or ["Shorts", "Reels", "TikTok"]) if t.strip()]
        self._distraction_since: float | None = None
        self._snoozed_until: float = 0.0
        self._kicked_this_streak = False

    def evaluate(self, window_title: str, now_ts: float | None = None) -> str | None:
        if not self.enabled:
            self._distraction_since = None
            return None
        now = now_ts if now_ts is not None else time.monotonic()
        low = (window_title or "").lower()
        is_distracted = any(tok in low for tok in self.watched_titles)
        if not is_distracted:
            self._distraction_since = None
            self._kicked_this_streak = False
            return None

        if self._distraction_since is None:
            self._distraction_since = now
            return None

        if now < self._snoozed_until or self._kicked_this_streak:
            return None

        elapsed = now - self._distraction_since
        if elapsed >= (self.kick_minutes * 60.0):
            self._kicked_this_streak = True
            return "kick"
        return None

    def snooze(self, minutes: float = 5.0, now_ts: float | None = None) -> str:
        now = now_ts if now_ts is not None else time.monotonic()
        self._snoozed_until = now + (max(1.0, float(minutes)) * 60.0)
        self._kicked_this_streak = False
        return f"Snoozed The Kick for {int(minutes)} minutes."

