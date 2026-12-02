"""Living Companion Engine: mood state, interactive poke reactions, and ambient desktop awareness."""

from __future__ import annotations

from datetime import datetime
import random
import time
from typing import Callable


_POKE_QUIPS: dict[str, list[str]] = {
    "jarvis": [
        "At your service, sir. All systems nominal.",
        "Yes? I'm right here — give me a task or ask me anything.",
        "Diagnostics look sharp. What are we building next?",
        "Standing by. Double-click me anytime to type a command, or hold Right Ctrl to talk.",
    ],
    "karen": [
        "Hey! Need a hand with anything on screen?",
        "I'm awake and watching your back. What's the plan?",
        "All suit sensors green! Want a quick briefing?",
    ],
    "edith": [
        "Tactical HUD locked and ready. Specify target.",
        "Systems armed. Awaiting your directive.",
        "Scanning active workspace. Ready when you are.",
    ],
    "homie": [
        "Yo! What's good? Ready to roll whenever you are.",
        "Still vibing here. Hit me with a command!",
        "Locked in! Need music, code help, or a quick search?",
    ],
}

_MOOD_BY_PROCESS: dict[str, str] = {
    "code.exe": "focused",
    "pycharm64.exe": "focused",
    "devenv.exe": "focused",
    "windowsterminal.exe": "focused",
    "cmd.exe": "focused",
    "powershell.exe": "focused",
    "spotify.exe": "vibing",
    "vlc.exe": "vibing",
    "discord.exe": "playful",
    "steam.exe": "playful",
}


class LivingCompanionEngine:
    """Gives the assistant a lively, context-aware personality with respectful cooldowns."""

    def __init__(
        self,
        enabled: bool = True,
        ambient_cooldown_sec: float = 240.0,
        on_bubble: Callable[[str], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.ambient_cooldown_sec = ambient_cooldown_sec
        self.on_bubble = on_bubble
        self.mood: str = "curious"
        self.energy: float = 0.85
        self._last_ambient_ts: float = 0.0
        self._last_proc: str = ""
        self._interaction_count: int = 0

    def record_interaction(self) -> None:
        self._interaction_count += 1
        self.energy = min(1.0, self.energy + 0.08)

    def handle_poke(self, persona: str = "jarvis") -> str:
        """Return a lively, persona-aware response when the user clicks/pokes the orb."""
        self.record_interaction()
        pool = _POKE_QUIPS.get(persona, _POKE_QUIPS["jarvis"])
        reply = random.choice(pool)
        if self.on_bubble:
            self.on_bubble(reply)
        return reply

    def evaluate_context(
        self,
        process_name: str = "",
        window_title: str = "",
        is_music_playing: bool = False,
        now_ts: float | None = None,
        hour_override: int | None = None,
    ) -> str | None:
        """Update mood from active context and optionally emit a non-spammy ambient remark."""
        proc = (process_name or "").strip().lower()
        if is_music_playing:
            self.mood = "vibing"
        elif proc in _MOOD_BY_PROCESS:
            self.mood = _MOOD_BY_PROCESS[proc]
        else:
            self.mood = "curious"

        if not self.enabled:
            return None

        now = now_ts if now_ts is not None else time.monotonic()
        if self._last_ambient_ts and (now - self._last_ambient_ts) < self.ambient_cooldown_sec:
            self._last_proc = proc
            return None

        hr = hour_override if hour_override is not None else datetime.now().hour
        remark: str | None = None

        if hr >= 0 and hr < 5 and proc in ("code.exe", "pycharm64.exe", "devenv.exe", "windowsterminal.exe"):
            remark = "Burning the midnight oil? Don't forget to hydrate."
        elif proc and proc != self._last_proc:
            if proc in ("code.exe", "pycharm64.exe", "devenv.exe") and self._last_proc:
                remark = "Back in the IDE — let me know if you hit any tracebacks."
            elif "youtube" in (window_title or "").lower() and not is_music_playing:
                remark = "Spotted YouTube — say 'play' or ask me to summarize anytime."

        self._last_proc = proc
        if remark:
            self._last_ambient_ts = now
            if self.on_bubble:
                self.on_bubble(remark)
        return remark

