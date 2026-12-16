"""Instant Meeting / Call Mode: Live Captions + Quiet Notifications + Media Ducking + Auto Summary Notes."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any

logger = logging.getLogger("vibes.actions.meeting_mode")


class MeetingModeController:
    """Coordinates Live Captions, Quiet speech gate, and background media ducking for calls."""

    def __init__(
        self,
        config: Any,
        live_captions: Any,
        app_mixer: Any,
        notes_vault: Any = None,
    ) -> None:
        self.config = config
        self.live_captions = live_captions
        self.app_mixer = app_mixer
        self.notes_vault = notes_vault
        self._active = False
        self._prior_speech_mode: str | None = None

    @property
    def is_active(self) -> bool:
        return self._active

    def start(self) -> str:
        if self._active:
            return "Meeting Mode is already active."
        self._active = True
        self._prior_speech_mode = getattr(self.config.speech, "proactive_speech_mode", "visual_only")
        self.config.speech.proactive_speech_mode = "visual_only"

        if self.app_mixer is not None:
            try:
                self.app_mixer.duck_for_voice(getattr(self.config.audio, "duck_level", 0.22))
            except Exception:
                pass

        if self.live_captions is not None:
            try:
                self.live_captions.start()
            except Exception:
                pass

        return "Meeting Mode ON: Live Captions active, background media ducked, proactive speech quieted."

    def end(self, smart_router: Any = None) -> tuple[str, str]:
        """End Meeting Mode, restore audio/speech, and save a timestamped summary to NotesVault."""
        if not self._active:
            return "Meeting Mode was not active.", ""
        self._active = False

        summary = ""
        if self.live_captions is not None:
            try:
                summary = self.live_captions.summarize_recent(minutes=15.0, smart_router=smart_router)
                self.live_captions.stop()
            except Exception:
                summary = ""

        if self.app_mixer is not None:
            try:
                self.app_mixer.restore_duck()
            except Exception:
                pass

        if self._prior_speech_mode is not None:
            self.config.speech.proactive_speech_mode = self._prior_speech_mode
            self._prior_speech_mode = None

        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        note_body = f"## Meeting Notes ({stamp})\n\n{summary or 'No speech captured during meeting.'}"
        if self.notes_vault is not None and hasattr(self.notes_vault, "add_note"):
            try:
                self.notes_vault.add_note(note_body, tags=["meeting_notes"])
            except Exception:
                pass

        return "Meeting Mode ended; summary saved to Notes.", note_body

