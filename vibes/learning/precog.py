"""Precog Engine: pure-SQLite Markov transition predictor (>=0.70 prob, >=4 obs)."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import threading
import time

from vibes.config import get_app_data_dir


class PrecogEngine:
    """Learns (prev_app/state -> next_app/command) transitions locally in learning.db."""

    def __init__(self, db_path: Path | None = None, cooldown_sec: float = 120.0) -> None:
        self.db_path = db_path or (get_app_data_dir() / "learning.db")
        self.cooldown_sec = cooldown_sec
        self._lock = threading.Lock()
        self._last_suggested: dict[str, float] = {}
        self._pending_action: str = ""
        self._init_db()

    @property
    def pending_action(self) -> str:
        return self._pending_action

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    src_state TEXT NOT NULL,
                    dst_action TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    last_ts REAL NOT NULL,
                    UNIQUE(src_state, dst_action)
                )
                """
            )

    def record_transition(self, src_state: str, dst_action: str) -> None:
        s = (src_state or "").strip().lower()
        d = (dst_action or "").strip()
        if not s or not d or s == d.lower():
            return
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO app_transitions (src_state, dst_action, hit_count, last_ts)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(src_state, dst_action) DO UPDATE SET
                    hit_count = hit_count + 1,
                    last_ts = excluded.last_ts
                """,
                (s, d, now),
            )

    def predict_next(
        self,
        src_state: str,
        min_prob: float = 0.70,
        min_obs: int = 4,
        now_ts: float | None = None,
    ) -> dict | None:
        s = (src_state or "").strip().lower()
        if not s:
            return None
        now = now_ts if now_ts is not None else time.monotonic()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT dst_action, hit_count FROM app_transitions WHERE src_state = ? ORDER BY hit_count DESC",
                (s,),
            ).fetchall()
        if not rows:
            return None
        total = sum(int(r[1]) for r in rows)
        top_action, top_cnt = str(rows[0][0]), int(rows[0][1])
        prob = top_cnt / float(total)
        if total < min_obs or prob < min_prob:
            return None
        last_s = self._last_suggested.get(s, -1e9)
        if (now - last_s) < self.cooldown_sec:
            return None
        self._last_suggested[s] = now
        self._pending_action = top_action
        return {"action": top_action, "probability": round(prob, 2), "count": top_cnt, "total": total}

