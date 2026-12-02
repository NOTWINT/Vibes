"""Android Companion Bridge v2 sync helpers: heartbeat, 256 KB clipboard, and timestamped notes merge."""

from __future__ import annotations

import logging
import time
from typing import Any

import pyperclip

logger = logging.getLogger("vibes.bridge.companion_sync")

MAX_CLIPBOARD_BYTES = 256 * 1024  # 256 KB cap


class CompanionSyncManager:
    """Manages two-way clipboard, timestamp-merged notes, and Android companion heartbeat."""

    def __init__(
        self,
        notes_vault: Any = None,
        clipboard_manager: Any = None,
        heartbeat_ttl_sec: float = 60.0,
    ) -> None:
        self.notes_vault = notes_vault
        self.clipboard_manager = clipboard_manager
        self.heartbeat_ttl_sec = float(heartbeat_ttl_sec)
        self._last_heartbeat_ts: float = 0.0
        self._in_memory_notes: dict[str, dict[str, Any]] = {}
        self._last_clipboard_text: str = ""

    def record_heartbeat(self, now_ts: float | None = None) -> None:
        self._last_heartbeat_ts = float(now_ts if now_ts is not None else time.time())

    def is_connected(self, now_ts: float | None = None) -> bool:
        if self._last_heartbeat_ts <= 0:
            return False
        now = float(now_ts if now_ts is not None else time.time())
        return (now - self._last_heartbeat_ts) <= self.heartbeat_ttl_sec

    def get_clipboard(self) -> str:
        try:
            txt = pyperclip.paste() or ""
            self._last_clipboard_text = txt
            return txt
        except Exception:
            return self._last_clipboard_text

    def set_clipboard(self, text: str) -> tuple[bool, str]:
        raw = text or ""
        if len(raw.encode("utf-8")) > MAX_CLIPBOARD_BYTES:
            return False, "Clipboard payload exceeds 256 KB limit."
        self._last_clipboard_text = raw
        try:
            if self.clipboard_manager is not None and hasattr(self.clipboard_manager, "pause"):
                with self.clipboard_manager.pause():
                    pyperclip.copy(raw)
            else:
                pyperclip.copy(raw)
        except Exception as exc:
            logger.debug("Clipboard copy fallback: %s", exc)
        return True, "ok"

    def get_notes(self, since_ts: float = 0.0) -> list[dict[str, Any]]:
        if self.notes_vault is not None and hasattr(self.notes_vault, "export_since"):
            try:
                return list(self.notes_vault.export_since(since_ts))
            except Exception:
                pass
        if self.notes_vault is not None and hasattr(self.notes_vault, "list_recent"):
            try:
                rows = self.notes_vault.list_recent(limit=200)
                out = []
                for r in rows:
                    if isinstance(r, dict):
                        upd = float(r.get("updated_at", r.get("created_at", 0.0)) or 0.0)
                        if upd >= since_ts:
                            out.append(r)
                return out
            except Exception:
                pass
        return [
            n for n in self._in_memory_notes.values()
            if float(n.get("updated_at", 0.0)) >= since_ts
        ]

    def merge_notes(self, incoming: list[dict[str, Any]]) -> dict[str, int]:
        """Merge incoming notes by updated_at timestamp without clobbering newer edits."""
        accepted = 0
        skipped_older = 0
        for item in incoming or []:
            nid = str(item.get("id") or item.get("title") or "").strip()
            content = str(item.get("content") or item.get("text") or "").strip()
            if not nid and not content:
                continue
            if not nid:
                nid = str(abs(hash(content)))
            inc_ts = float(item.get("updated_at", 0.0) or 0.0)

            existing = self._in_memory_notes.get(nid)
            if existing is not None and float(existing.get("updated_at", 0.0)) >= inc_ts:
                skipped_older += 1
                continue

            entry = {
                "id": nid,
                "title": str(item.get("title") or nid),
                "content": content,
                "updated_at": inc_ts or time.time(),
            }
            self._in_memory_notes[nid] = entry
            if self.notes_vault is not None and hasattr(self.notes_vault, "add_note"):
                try:
                    self.notes_vault.add_note(entry["content"], tags=["companion_sync"])
                except Exception:
                    pass
            accepted += 1
        return {"accepted": accepted, "skipped_older": skipped_older}

