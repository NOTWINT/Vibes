"""'The Matrix' Instant Skill Cartridges: <100ms profile hot-swapping."""

from __future__ import annotations

from vibes.config import SkillCartridge


class CartridgeManager:
    """Hot-swaps STT vocab, RAG folders, HUD theme, and SmartRouter framing."""

    def __init__(self) -> None:
        self._active: SkillCartridge | None = None

    @property
    def active(self) -> SkillCartridge | None:
        return self._active

    @property
    def active_name(self) -> str:
        return self._active.name if self._active else "default"

    def load(
        self,
        name: str,
        cartridges: list[SkillCartridge],
    ) -> tuple[bool, SkillCartridge | None, str]:
        q = (name or "").strip().lower()
        for c in cartridges:
            if c.name.strip().lower() == q:
                self._active = c
                return True, c, f"Loaded '{c.name.upper()}' cartridge"
        return False, None, f"Cartridge '{name}' not found"

    def unload(self) -> str:
        self._active = None
        return "Unloaded skill cartridge (back to default)"

    def get_prompt_hint(self) -> str:
        if self._active and self._active.persona_system_hint:
            return self._active.persona_system_hint
        return ""

    def get_vocab_terms(self) -> list[str]:
        if self._active:
            return list(self._active.stt_vocab_terms)
        return []

    def get_rag_folders(self) -> list[str]:
        if self._active:
            return list(self._active.rag_folders)
        return []

    @staticmethod
    def list_markdown(cartridges: list[SkillCartridge], active_name: str) -> str:
        lines = ["### Matrix Skill Cartridges"]
        for c in cartridges:
            tag = " **[ACTIVE]**" if c.name.lower() == active_name.lower() else ""
            lines.append(f"- **{c.name}**{tag}: {c.persona_system_hint or 'Custom profile'}")
        return "\n".join(lines)

