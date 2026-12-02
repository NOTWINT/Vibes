"""Episodic Story Arc: daily ongoing thread memory in %APPDATA%\\Vibes\\learning.db."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading

from vibes.config import get_app_data_dir


class EpisodicMemory:
    """Tracks ongoing multi-day work threads (active/resolved) in learning.db."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "learning.db")
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'active',
                    last_seen_at TEXT NOT NULL,
                    last_seen_date TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def record_episode(
        self,
        topic: str,
        summary: str = "",
        status: str = "active",
        date_str: str | None = None,
    ) -> None:
        clean_topic = " ".join((topic or "").strip().split())[:100]
        if not clean_topic:
            return
        now = datetime.now(timezone.utc).astimezone()
        d_str = date_str or now.strftime("%Y-%m-%d")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodes (topic, status, last_seen_at, last_seen_date, summary)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(topic) DO UPDATE SET
                    status = excluded.status,
                    last_seen_at = excluded.last_seen_at,
                    last_seen_date = excluded.last_seen_date,
                    summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE episodes.summary END
                """,
                (clean_topic, status, now.isoformat(), d_str, summary[:400]),
            )

    def resolve_episode(self, topic: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE episodes SET status = 'resolved' WHERE lower(topic) = ?", (topic.strip().lower(),))

    def recall_open_threads(
        self,
        exclude_today: bool = False,
        today_str: str | None = None,
        limit: int = 5,
    ) -> list[dict]:
        t_str = today_str or datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        with self._lock, self._connect() as conn:
            if exclude_today:
                rows = conn.execute(
                    """
                    SELECT id, topic, status, last_seen_at, last_seen_date, summary
                    FROM episodes
                    WHERE status = 'active' AND last_seen_date != ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (t_str, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, topic, status, last_seen_at, last_seen_date, summary
                    FROM episodes
                    WHERE status = 'active'
                    ORDER BY id DESC LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r[0],
                "topic": r[1],
                "status": r[2],
                "last_seen_at": r[3],
                "last_seen_date": r[4],
                "summary": r[5],
            }
            for r in rows
        ]

