"""SelfLearningEngine: Correction auto-learning, Reflex Compilation, Adaptive STT, and Sleep Cycle."""

from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import sqlite3
import sys
import threading
import time
from typing import TYPE_CHECKING

import numpy as np

from vibes.config import get_app_data_dir

if TYPE_CHECKING:
    from vibes.actions.notes import NotesVault

logger = logging.getLogger("vibes.learning")

_CORRECTION_PATTERNS = [
    re.compile(r"^(?:no[\s,]+)?i\s+meant\s+(.+)$", re.I),
    re.compile(r"^wrong[\s,]+(?:i\s+meant\s+)?(.+)$", re.I),
    re.compile(r"^that'?s\s+wrong[\s,]+(.+)$", re.I),
    re.compile(r"^i\s+said\s+(.+)$", re.I),
]


def _normalize_phrase(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def get_windows_idle_seconds() -> float:
    """Return user idle seconds via Win32 GetLastInputInfo (0.0 on non-Windows)."""
    if sys.platform != "win32":
        return 0.0
    try:
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            tick = ctypes.windll.kernel32.GetTickCount()
            elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
            return elapsed_ms / 1000.0
    except Exception:
        pass
    return 0.0


class SelfLearningEngine:
    """Closed-loop self-improvement backed by %APPDATA%\\Vibes\\learning.db."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "learning.db")
        self._lock = threading.Lock()
        self._last_turn: tuple[str, str, float] | None = None
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS corrections (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    raw_transcript TEXT NOT NULL,
                    failed_action TEXT NOT NULL,
                    corrected_text TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS learned_aliases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    raw_phrase TEXT NOT NULL UNIQUE,
                    target_command TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'command'
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_patterns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    normalized_pattern TEXT NOT NULL UNIQUE,
                    raw_example TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
                    compiled_skill TEXT NOT NULL DEFAULT '',
                    last_seen_at TEXT NOT NULL,
                    suggested INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sleep_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ran_at TEXT NOT NULL,
                    ran_ts REAL NOT NULL,
                    duplicates_removed INTEGER NOT NULL DEFAULT 0,
                    embeddings_refreshed INTEGER NOT NULL DEFAULT 0,
                    summary TEXT NOT NULL
                )
                """
            )

    @staticmethod
    def extract_correction_phrase(text: str) -> str | None:
        raw = (text or "").strip()
        for pat in _CORRECTION_PATTERNS:
            m = pat.match(raw)
            if m:
                val = m.group(1).strip(" .,!?")
                if val:
                    return val
        return None

    def record_turn(
        self,
        raw_transcript: str,
        routed_action: str,
        latency_ms: float = 0.0,
        source: str = "",
    ) -> dict | None:
        """Record last turn for corrections and track slow multi-step patterns for Reflex Compilation."""
        now_iso = datetime.now(timezone.utc).isoformat()
        clean_raw = (raw_transcript or "").strip()
        if clean_raw:
            self._last_turn = (clean_raw, routed_action or "", time.monotonic())

        if source not in {"smart", "web_agent", "desktop_agent"} or not clean_raw:
            return None

        norm = _normalize_phrase(clean_raw)
        if not norm or len(norm.split()) < 2:
            return None

        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT id, hit_count, avg_latency_ms, compiled_skill, suggested FROM usage_patterns WHERE normalized_pattern = ?",
                (norm,),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO usage_patterns (normalized_pattern, raw_example, hit_count, avg_latency_ms, compiled_skill, last_seen_at, suggested)
                    VALUES (?, ?, 1, ?, '', ?, 0)
                    """,
                    (norm, clean_raw, float(latency_ms), now_iso),
                )
                return None

            pid, hits, avg_ms, compiled_skill, suggested = row
            new_hits = int(hits) + 1
            new_avg = ((float(avg_ms) * int(hits)) + float(latency_ms)) / new_hits
            should_suggest = new_hits >= 3 and not compiled_skill and not suggested
            conn.execute(
                """
                UPDATE usage_patterns
                SET hit_count = ?, avg_latency_ms = ?, last_seen_at = ?, suggested = ?
                WHERE id = ?
                """,
                (new_hits, new_avg, now_iso, 1 if (suggested or should_suggest) else 0, pid),
            )
            if should_suggest:
                return {
                    "pattern": norm,
                    "raw_example": clean_raw,
                    "hit_count": new_hits,
                    "avg_latency_ms": round(new_avg, 1),
                }
        return None

    def apply_correction(self, corrected_text: str, kind: str = "command") -> dict:
        """Log failed turn + correction and promote a permanent alias."""
        now_iso = datetime.now(timezone.utc).isoformat()
        raw_transcript, failed_action, _ts = self._last_turn or ("", "", 0.0)
        clean_corr = (corrected_text or "").strip()
        norm_raw = _normalize_phrase(raw_transcript)

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO corrections (created_at, raw_transcript, failed_action, corrected_text)
                VALUES (?, ?, ?, ?)
                """,
                (now_iso, raw_transcript, failed_action, clean_corr),
            )
            if norm_raw and clean_corr and norm_raw != _normalize_phrase(clean_corr):
                conn.execute(
                    """
                    INSERT INTO learned_aliases (created_at, raw_phrase, target_command, kind)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(raw_phrase) DO UPDATE SET
                        target_command = excluded.target_command,
                        kind = excluded.kind,
                        created_at = excluded.created_at
                    """,
                    (now_iso, norm_raw, clean_corr, kind),
                )
        return {
            "raw_transcript": raw_transcript,
            "failed_action": failed_action,
            "corrected_text": clean_corr,
            "alias_promoted": bool(norm_raw and clean_corr),
        }

    def lookup_alias(self, text: str) -> str | None:
        norm = _normalize_phrase(text)
        if not norm:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT target_command FROM learned_aliases WHERE raw_phrase = ?",
                (norm,),
            ).fetchone()
        return str(row[0]) if row else None

    def list_aliases(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, created_at, raw_phrase, target_command, kind FROM learned_aliases ORDER BY id DESC"
            ).fetchall()
        return [
            {
                "id": r[0],
                "created_at": r[1],
                "raw_phrase": r[2],
                "target_command": r[3],
                "kind": r[4],
            }
            for r in rows
        ]

    def delete_alias(self, alias_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM learned_aliases WHERE id = ?", (int(alias_id),))
            return cur.rowcount > 0

    def get_reflex_candidates(self, min_hits: int = 3) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, normalized_pattern, raw_example, hit_count, avg_latency_ms
                FROM usage_patterns
                WHERE hit_count >= ? AND (compiled_skill IS NULL OR compiled_skill = '')
                ORDER BY hit_count DESC, avg_latency_ms DESC
                """,
                (int(min_hits),),
            ).fetchall()
        return [
            {
                "id": r[0],
                "pattern": r[1],
                "raw_example": r[2],
                "hit_count": r[3],
                "avg_latency_ms": round(float(r[4]), 1),
            }
            for r in rows
        ]

    def mark_pattern_compiled(self, pattern: str, skill_name: str) -> None:
        norm = _normalize_phrase(pattern)
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE usage_patterns SET compiled_skill = ? WHERE normalized_pattern = ?",
                (skill_name, norm),
            )

    def build_adaptive_stt_prompt(
        self,
        bookmarks: dict[str, str] | None = None,
        workspace_names: list[str] | None = None,
        max_chars: int = 190,
    ) -> str:
        """Build <=190 char Whisper initial_prompt from corrections, bookmarks, and projects."""
        terms: list[str] = []
        seen: set[str] = set()

        def _add(item: str) -> None:
            t = " ".join((item or "").strip().split())
            low = t.lower()
            if t and low not in seen:
                seen.add(low)
                terms.append(t)

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT target_command FROM learned_aliases ORDER BY id DESC LIMIT 12"
            ).fetchall()
        for (cmd,) in rows:
            _add(str(cmd))

        for name in (workspace_names or []):
            _add(Path(name).name if ("\\" in name or "/" in name) else name)

        for key in (bookmarks or {}).keys():
            _add(key)

        for core in ("Hey Jarvis", "Workshop mode", "Brief me", "VS Code", "Edge"):
            _add(core)

        out = ""
        for term in terms:
            cand = f"{out}, {term}" if out else term
            if len(cand) > max_chars:
                break
            out = cand
        return out[:max_chars]

    def run_sleep_cycle(self, notes_vault: NotesVault | None = None) -> dict:
        """Deduplicate near-identical NotesVault entries, refresh embeddings, and log report."""
        from vibes.actions.notes import compute_ngram_vector

        duplicates_removed = 0
        embeddings_refreshed = 0

        if notes_vault is not None:
            with notes_vault._lock, notes_vault._connect() as conn:
                rows = conn.execute(
                    "SELECT id, content, embedding FROM notes ORDER BY id ASC"
                ).fetchall()
                kept_vecs: list[np.ndarray] = []
                kept_texts: set[str] = set()
                to_delete: list[int] = []
                to_update: list[tuple[bytes, int]] = []

                for nid, content, emb_blob in rows:
                    norm_txt = _normalize_phrase(content)
                    if emb_blob:
                        vec = np.frombuffer(emb_blob, dtype=np.float32)
                    else:
                        vec = compute_ngram_vector(content)
                        to_update.append((vec.tobytes(), nid))
                        embeddings_refreshed += 1

                    is_dup = norm_txt in kept_texts
                    if not is_dup and kept_vecs and vec.size > 0:
                        for kv in kept_vecs:
                            if kv.size == vec.size and float(np.dot(kv, vec)) >= 0.94:
                                is_dup = True
                                break
                    if is_dup:
                        to_delete.append(nid)
                    else:
                        kept_texts.add(norm_txt)
                        kept_vecs.append(vec)

                for blob, nid in to_update:
                    if nid not in to_delete:
                        conn.execute("UPDATE notes SET embedding = ? WHERE id = ?", (blob, nid))
                for nid in to_delete:
                    conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
                duplicates_removed = len(to_delete)

        now_iso = datetime.now(timezone.utc).isoformat()
        now_ts = time.time()
        summary = (
            f"Sleep cycle complete: {duplicates_removed} duplicate notes pruned, "
            f"{embeddings_refreshed} embeddings refreshed."
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sleep_reports (ran_at, ran_ts, duplicates_removed, embeddings_refreshed, summary)
                VALUES (?, ?, ?, ?, ?)
                """,
                (now_iso, now_ts, duplicates_removed, embeddings_refreshed, summary),
            )
        return {
            "duplicates_removed": duplicates_removed,
            "embeddings_refreshed": embeddings_refreshed,
            "summary": summary,
        }

    def should_run_idle_sleep_cycle(
        self,
        idle_threshold_sec: float = 900.0,
        cooldown_sec: float = 21600.0,
    ) -> bool:
        if get_windows_idle_seconds() < idle_threshold_sec:
            return False
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT MAX(ran_ts) FROM sleep_reports").fetchone()
        last_ts = float(row[0]) if row and row[0] is not None else 0.0
        return (time.time() - last_ts) >= cooldown_sec

    def get_stats(self) -> dict:
        with self._lock, self._connect() as conn:
            corr_cnt = conn.execute("SELECT COUNT(*) FROM corrections").fetchone()[0]
            alias_cnt = conn.execute("SELECT COUNT(*) FROM learned_aliases").fetchone()[0]
            cand_cnt = conn.execute(
                "SELECT COUNT(*) FROM usage_patterns WHERE hit_count >= 3 AND (compiled_skill IS NULL OR compiled_skill = '')"
            ).fetchone()[0]
            last_sleep = conn.execute(
                "SELECT ran_at, summary FROM sleep_reports ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return {
            "corrections": int(corr_cnt),
            "aliases": int(alias_cnt),
            "reflex_candidates": int(cand_cnt),
            "last_sleep": {"ran_at": last_sleep[0], "summary": last_sleep[1]} if last_sleep else None,
        }

