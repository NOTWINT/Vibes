"""Privacy Lock ('Ghost Protocol') & Named Stealth Playbooks ('Plan Valencia')."""

from __future__ import annotations

import logging
from typing import Any

from vibes.config import PlaybookConfig
from vibes.models import ActionStep, ActionType

logger = logging.getLogger("vibes.persona.privacy_playbook")


class GhostProtocolManager:
    """Instant <100ms privacy lockdown saving/restoring watchers, banter, and HUD state."""

    def __init__(self) -> None:
        self._active = False
        self._snapshot: dict[str, Any] = {}

    @property
    def is_active(self) -> bool:
        return self._active

    def engage(self, orchestrator) -> tuple[bool, str]:
        if self._active:
            return True, "Ghost Protocol already active"
        self._snapshot = {
            "screen_watch": orchestrator.screen_watcher.is_running,
            "rewind": orchestrator.rewind_manager.is_running,
            "system_audio": orchestrator.system_audio.is_running,
            "banter_level": orchestrator.persona_engine.banter_level,
            "overlay_enabled": orchestrator.config.overlay.enabled,
        }
        self._active = True
        if orchestrator.screen_watcher.is_running:
            orchestrator.screen_watcher.stop()
        if orchestrator.rewind_manager.is_running:
            orchestrator.rewind_manager.stop()
        if orchestrator.system_audio.is_running:
            orchestrator.system_audio.stop()
        orchestrator.persona_engine.set_banter_level(0)
        orchestrator.clipboard_history.clear()
        orchestrator.theme_changed.emit("stealth_obsidian")
        return True, "Ghost Protocol engaged"

    def disengage(self, orchestrator) -> tuple[bool, str]:
        if not self._active:
            return True, "Ghost Protocol is not active"
        snap = dict(self._snapshot)
        self._active = False
        self._snapshot.clear()
        if snap.get("screen_watch"):
            orchestrator.screen_watcher.start()
        if snap.get("rewind"):
            orchestrator.rewind_manager.start()
        if snap.get("system_audio"):
            orchestrator.system_audio.start()
        orchestrator.persona_engine.set_banter_level(int(snap.get("banter_level", 2)))
        orchestrator.theme_changed.emit(orchestrator.config.ui.theme)
        return True, "Ghost Protocol disengaged"


def execute_playbook(
    playbook: PlaybookConfig,
    orchestrator,
) -> tuple[bool, str]:
    """Execute a named stealth contingency playbook (e.g. Plan Valencia)."""
    if playbook.mute_browsers:
        for b in ("msedge.exe", "chrome.exe", "firefox.exe", "brave.exe"):
            try:
                ok, _, _ = orchestrator.system_controls.mute_app(b, True)
                if ok:
                    orchestrator.suit_protocols._muted_by_instant_kill.add(b)
            except Exception:
                pass
    if playbook.target_theme:
        orchestrator.theme_changed.emit(playbook.target_theme)
    if playbook.next_virtual_desktop:
        try:
            orchestrator.action_executor.execute_step(
                ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "right"]})
            )
        except Exception:
            pass
    return True, f"Executed Playbook: {playbook.name.title()}"

