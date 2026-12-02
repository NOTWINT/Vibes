"""'Multiverse Council': 3-way persona debate with sequential multi-voice playback."""

from __future__ import annotations

import asyncio
import logging
import threading
import time

logger = logging.getLogger("vibes.persona.council")


class MultiverseCouncil:
    """Orchestrates J.A.R.V.I.S., E.D.I.T.H., and Karen 3-way debates."""

    def generate(self, question: str, smart_router=None) -> dict[str, str]:
        debate: dict[str, str] = {}
        if smart_router is not None:
            try:
                debate = asyncio.run(smart_router.generate_council_debate(question))
            except Exception as exc:
                logger.debug("Council LLM fallback: %s", exc)

        if not debate.get("jarvis_take"):
            debate = {
                "jarvis_take": f"From a strategic standpoint, '{question}' merits careful preparation and clean architecture.",
                "edith_take": "Tactically, eliminate unnecessary risks first and ship the smallest verifiable increment.",
                "karen_take": "Honestly, just pick the path that keeps you moving today without burning out.",
                "final_verdict": "Prototype the smallest clean version now and iterate with telemetry.",
            }
        return debate

    @staticmethod
    def build_voice_sequence(debate: dict[str, str]) -> list[tuple[str, str, str]]:
        """Return ordered [(persona, mood, line), ...] for sequential TTS playback."""
        return [
            ("jarvis", "calm", debate.get("jarvis_take", "")),
            ("edith", "urgent", debate.get("edith_take", "")),
            ("karen", "warm", debate.get("karen_take", "")),
            ("karen", "calm", f"Final verdict: {debate.get('final_verdict', '')}"),
        ]

    def speak_sequence(
        self,
        debate: dict[str, str],
        tts_engine,
        cancel_event: threading.Event | None = None,
    ) -> list[tuple[str, str, str]]:
        seq = self.build_voice_sequence(debate)
        if tts_engine is None:
            return seq
        for persona, mood, line in seq:
            if cancel_event is not None and cancel_event.is_set():
                tts_engine.stop()
                break
            if not line.strip():
                continue
            tts_engine.speak(line, force=True, persona=persona, mood_override=mood)
            # Wait briefly for worker to start, then until finished or cancelled
            time.sleep(0.08)
            while getattr(tts_engine, "is_speaking", False):
                if cancel_event is not None and cancel_event.is_set():
                    tts_engine.stop()
                    return seq
                time.sleep(0.05)
        return seq

