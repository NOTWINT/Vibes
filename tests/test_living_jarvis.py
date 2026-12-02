"""Unit tests for the Living JARVIS Companion, cursor-tracking SuitOrbWindow, and QuickChatPopover."""

from __future__ import annotations

from vibes.config import VibesConfig
from vibes.overlay.quick_chat import QuickChatPopover
from vibes.overlay.suit_orb import SuitOrbWindow
from vibes.persona.living_companion import LivingCompanionEngine


def test_living_companion_poke_and_context():
    bubbles: list[str] = []
    comp = LivingCompanionEngine(enabled=True, ambient_cooldown_sec=60.0, on_bubble=bubbles.append)

    reply = comp.handle_poke("jarvis")
    assert isinstance(reply, str) and len(reply) > 5
    assert len(bubbles) == 1

    # Coding at 2 AM triggers late-night nudge
    remark = comp.evaluate_context(
        process_name="Code.exe",
        window_title="main.py - VS Code",
        is_music_playing=False,
        now_ts=100.0,
        hour_override=2,
    )
    assert comp.mood == "focused"
    assert remark is not None and "midnight" in remark.lower()

    # Cooldown prevents spam
    assert (
        comp.evaluate_context(
            process_name="Code.exe",
            window_title="main.py",
            is_music_playing=True,
            now_ts=110.0,
            hour_override=2,
        )
        is None
    )
    assert comp.mood == "vibing"


def test_living_suit_orb_and_quick_chat():
    from PySide6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    orb = SuitOrbWindow()
    orb.set_mood("focused")
    orb.set_speaking(True)
    orb.set_dance_mode(True, "hype")
    orb._tick()

    poked = []
    orb.orb_poked.connect(lambda: poked.append(True))
    orb.orb_poked.emit()
    assert poked == [True]

    qc = QuickChatPopover()
    submitted = []
    qc.command_submitted.connect(submitted.append)
    qc._input.setText("brief me")
    qc._submit()
    assert submitted == ["brief me"]
    orb.close()
    qc.close()


def test_lively_config_defaults():
    cfg = VibesConfig()
    assert cfg.tts.enabled is True
    assert cfg.persona.active_persona == "jarvis"
    assert cfg.ui.show_living_orb is True
    assert cfg.ui.living_companion_enabled is True
