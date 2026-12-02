"""PersonaEngine managing Karen, E.D.I.T.H., J.A.R.V.I.S., Homie, and Minimal personalities."""

from __future__ import annotations

import random

from vibes.models import VibesMode

PERSONA_LABELS: dict[str, str] = {
    "karen": "Karen (Suit AI)",
    "edith": "E.D.I.T.H. (Tactical)",
    "jarvis": "J.A.R.V.I.S. (British)",
    "homie": "Homie (Unfiltered)",
    "minimal": "Minimal (Silent)",
}

_PERSONA_SWITCH_LINES: dict[str, str] = {
    "karen": "Karen online. It's good to hear your voice—what are we working on today?",
    "edith": "E.D.I.T.H. online. Tactical HUD and target acquisition ready.",
    "jarvis": "J.A.R.V.I.S. at your service. All systems nominal.",
    "homie": "Yo, we're live. No filter today—let's get stuff done.",
    "minimal": "Minimal mode enabled.",
}

_REACTIONS: dict[str, dict[str, list[str]]] = {
    "karen": {
        "open_url": [
            "On it — pulling up {detail} for you now.",
            "Alright, opening {detail}. Should I keep Instant Kill ready, or are we just browsing?",
            "Hold on... there we go, {detail} is up.",
        ],
        "open_app": [
            "On it — launching {detail}. Try not to open forty tabs this time.",
            "Right away, bringing up {detail}.",
            "Got it — {detail} is spinning up now.",
        ],
        "timer": [
            "Got it — timer set for {detail}. I'll keep an eye on the clock.",
            "Alright, counting down {detail} for you.",
        ],
        "screenshot": [
            "Snapped it — copied straight to your clipboard.",
            "Done, frame captured and ready on your clipboard.",
        ],
        "briefing": [
            "Alright, check this out — here's where things stand.",
            "Morning systems check complete. Here's your briefing.",
        ],
        "process_done": [
            "Heads up — {detail} just finished.",
            "Hey, good news — {detail} is all done.",
        ],
    },
    "edith": {
        "open_url": [
            "On it — target locked: {detail}.",
            "Routing browser vector to {detail} now.",
        ],
        "open_app": [
            "Deploying {detail} now.",
            "On it — bringing {detail} online.",
        ],
        "timer": [
            "Chronometer armed for {detail}.",
        ],
        "screenshot": [
            "Visual frame archived to clipboard.",
        ],
        "briefing": [
            "Tactical telemetry compiled. Standing by.",
        ],
        "process_done": [
            "Heads up — {detail} has exited.",
        ],
    },
    "jarvis": {
        "open_url": [
            "Right away, sir — navigating to {detail}.",
            "Certainly — bringing up {detail} for you now.",
        ],
        "open_app": [
            "On it, sir — initializing {detail} now.",
            "Very good, launching {detail}.",
        ],
        "timer": [
            "Certainly — timer configured for {detail}.",
        ],
        "screenshot": [
            "Screen capture secured and placed on your clipboard.",
        ],
        "briefing": [
            "Good to have you back, sir. Here is your tactical briefing.",
        ],
        "process_done": [
            "Just a quick note, sir — {detail} has finished.",
        ],
    },
    "homie": {
        "open_url": [
            "Say less — pulling up {detail}. Don't get distracted.",
            "Alright, check this out — {detail} is up.",
        ],
        "open_app": [
            "On it — firing up {detail}. Let's lock in.",
            "Bet, {detail} is opening right now.",
        ],
        "timer": [
            "Clock's ticking — {detail} on the board.",
        ],
        "screenshot": [
            "Snapped it — on your clipboard.",
        ],
        "briefing": [
            "Alright, check this out — here's the rundown.",
        ],
        "process_done": [
            "Yo, heads up — {detail} just finished.",
        ],
    },
}


class PersonaEngine:
    """Generates character-consistent reactions respecting mode, banter_level, humor dial, and mood."""

    def __init__(self, active_persona: str = "karen", banter_level: int = 2, humor_dial: int = 75) -> None:
        self.active_persona = active_persona if active_persona in PERSONA_LABELS else "karen"
        self.banter_level = max(0, min(3, int(banter_level)))
        self.humor_dial = max(0, min(100, int(humor_dial)))
        self._soften_for_mood = False

    def switch_persona(self, persona: str) -> str:
        norm = persona.strip().lower()
        if norm in PERSONA_LABELS:
            self.active_persona = norm
        return _PERSONA_SWITCH_LINES.get(self.active_persona, "Persona updated.")

    def set_banter_level(self, level: int) -> int:
        self.banter_level = max(0, min(3, int(level)))
        return self.banter_level

    def set_humor_dial(self, humor: int) -> int:
        self.humor_dial = max(0, min(100, int(humor)))
        return self.humor_dial

    def set_mood_softener(self, soften: bool) -> None:
        self._soften_for_mood = bool(soften)

    def react_to_event(
        self,
        event_type: str,
        detail: str = "",
        mode: VibesMode = VibesMode.AUTO,
    ) -> str | None:
        """Return a short reaction or None (always silent in DICTATE mode, level 0, or humor 0)."""
        if mode == VibesMode.DICTATE or self.banter_level <= 0 or self.active_persona == "minimal" or self.humor_dial <= 0:
            return None
        if self._soften_for_mood and event_type in ("roast", "banter"):
            return None
        pool = _REACTIONS.get(self.active_persona, {}).get(event_type)
        if not pool:
            return None
        template = random.choice(pool)
        return template.format(detail=detail or "that")

