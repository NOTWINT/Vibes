"""Privacy-safe Screen Rewind visual timeline with dHash deduplication and JPEG compression."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Callable

import numpy as np
from PIL import Image

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.vision.rewind")

PRIVACY_BLOCK_TOKENS = (
    "bitwarden",
    "keepass",
    "1password",
    "bank",
    "netbanking",
    "upi",
    "password",
    "inprivate",
    "incognito",
    "private browsing",
)


def is_privacy_blocked(window_title: str, process_name: str = "") -> bool:
    hay = f"{window_title or ''} {process_name or ''}".lower()
    return any(tok in hay for tok in PRIVACY_BLOCK_TOKENS)


def compute_dhash_8x8(image: Image.Image | np.ndarray) -> int:
    """Compute a 64-bit 8x8 horizontal difference hash (dHash)."""
    if isinstance(image, np.ndarray):
        pil_img = Image.fromarray(image)
    else:
        pil_img = image
    small = pil_img.convert("L").resize((9, 8), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = diff.reshape(-1)
    h = 0
    for b in bits:
        h = (h << 1) | int(bool(b))
    return h


def hamming_distance(h1: int, h2: int) -> int:
    return (h1 ^ h2).bit_count()


class ScreenRewindManager:
    """Opt-in 8s screen timeline storing downscaled JPEGs and FTS5-indexed metadata."""

    def __init__(
        self,
        db_path: Path | None = None,
        frames_dir: Path | None = None,
        retention_hours: int = 24,
        max_disk_mb: int = 150,
        interval_sec: float = 8.0,
        capture_fn: Callable[[], tuple[Image.Image | None, str, str]] | None = None,
        is_game_active_fn: Callable[[], bool] | None = None,
    ) -> None:
        base = get_app_data_dir()
        self.db_path = db_path or (base / "rewind.db")
        self.frames_dir = frames_dir or (base / "rewind_frames")
        self.retention_hours = max(1, int(retention_hours))
        self.max_disk_mb = max(10, int(max_disk_mb))
        self.interval_sec = interval_sec
        self._capture_fn = capture_fn
        self._is_game_active_fn = is_game_active_fn

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_dhash: int | None = None
        self._last_title: str = ""
        self._init_db()

    @property
    def is_running(self) -> bool:
        return self._running

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rewind_frames (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    created_ts REAL NOT NULL,
                    process_name TEXT NOT NULL DEFAULT '',
                    window_title TEXT NOT NULL DEFAULT '',
                    url_hint TEXT NOT NULL DEFAULT '',
                    frame_path TEXT NOT NULL,
                    summary_text TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS rewind_fts
                USING fts5(window_title, process_name, url_hint, summary_text, content='rewind_frames', content_rowid='id')
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rewind_ai AFTER INSERT ON rewind_frames BEGIN
                    INSERT INTO rewind_fts(rowid, window_title, process_name, url_hint, summary_text)
                    VALUES (new.id, new.window_title, new.process_name, new.url_hint, new.summary_text);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS rewind_ad AFTER DELETE ON rewind_frames BEGIN
                    INSERT INTO rewind_fts(rewind_fts, rowid, window_title, process_name, url_hint, summary_text)
                    VALUES ('delete', old.id, old.window_title, old.process_name, old.url_hint, old.summary_text);
                END;
                """
            )

    def maybe_record_frame(
        self,
        image: Image.Image | np.ndarray,
        process_name: str,
        window_title: str,
        url_hint: str = "",
        summary_text: str = "",
        now_ts: float | None = None,
    ) -> bool:
        """Record a compressed snapshot if privacy-safe and visually changed (dHash >= 6 or title changed)."""
        if is_privacy_blocked(window_title, process_name):
            return False
        if self._is_game_active_fn is not None and self._is_game_active_fn():
            return False

        pil_img = Image.fromarray(image) if isinstance(image, np.ndarray) else image
        dhash = compute_dhash_8x8(pil_img)
        if self._last_dhash is not None:
            dist = hamming_distance(dhash, self._last_dhash)
            if dist < 6 and (window_title or "") == self._last_title:
                return False

        ts = now_ts if now_ts is not None else time.time()
        iso = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat()

        # Downscale to max_width=640, quality=45
        w, h = pil_img.size
        if w > 640 and w > 0:
            new_h = max(1, int(round(h * (640.0 / float(w)))))
            pil_img = pil_img.resize((640, new_h), Image.Resampling.LANCZOS)
        if pil_img.mode != "RGB":
            pil_img = pil_img.convert("RGB")

        self.frames_dir.mkdir(parents=True, exist_ok=True)
        fname = f"frame_{int(ts * 1000)}.jpg"
        out_path = self.frames_dir / fname
        pil_img.save(str(out_path), format="JPEG", quality=45, optimize=True)

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rewind_frames (created_at, created_ts, process_name, window_title, url_hint, frame_path, summary_text)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (iso, ts, process_name or "", window_title or "", url_hint or "", str(out_path), summary_text or ""),
            )

        self._last_dhash = dhash
        self._last_title = window_title or ""
        self.prune(now_ts=ts)
        return True

    def prune(self, now_ts: float | None = None) -> int:
        """Remove snapshots older than retention_hours or exceeding max_disk_mb."""
        ts = now_ts if now_ts is not None else time.time()
        cutoff = ts - (self.retention_hours * 3600.0)
        removed = 0

        with self._lock, self._connect() as conn:
            old_rows = conn.execute(
                "SELECT id, frame_path FROM rewind_frames WHERE created_ts < ?",
                (cutoff,),
            ).fetchall()
            for rid, fpath in old_rows:
                try:
                    Path(fpath).unlink(missing_ok=True)
                except Exception:
                    pass
                conn.execute("DELETE FROM rewind_frames WHERE id = ?", (rid,))
                removed += 1

            max_bytes = self.max_disk_mb * 1024 * 1024
            while self.disk_usage_bytes() > max_bytes:
                oldest = conn.execute(
                    "SELECT id, frame_path FROM rewind_frames ORDER BY created_ts ASC LIMIT 1"
                ).fetchone()
                if not oldest:
                    break
                rid, fpath = oldest
                try:
                    Path(fpath).unlink(missing_ok=True)
                except Exception:
                    pass
                conn.execute("DELETE FROM rewind_frames WHERE id = ?", (rid,))
                removed += 1
        return removed

    def disk_usage_bytes(self) -> int:
        if not self.frames_dir.exists():
            return 0
        total = 0
        for p in self.frames_dir.glob("*.jpg"):
            try:
                total += p.stat().st_size
            except OSError:
                pass
        return total

    def query_timeline(
        self,
        query: str = "",
        minutes_ago: int | None = None,
        limit: int = 6,
    ) -> list[dict]:
        with self._lock, self._connect() as conn:
            if minutes_ago is not None:
                target_ts = time.time() - (max(1, int(minutes_ago)) * 60.0)
                rows = conn.execute(
                    """
                    SELECT id, created_at, created_ts, process_name, window_title, url_hint, frame_path, summary_text
                    FROM rewind_frames
                    ORDER BY ABS(created_ts - ?) ASC
                    LIMIT ?
                    """,
                    (target_ts, limit),
                ).fetchall()
            elif query.strip():
                like = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT id, created_at, created_ts, process_name, window_title, url_hint, frame_path, summary_text
                    FROM rewind_frames
                    WHERE window_title LIKE ? OR process_name LIKE ? OR url_hint LIKE ? OR summary_text LIKE ?
                    ORDER BY created_ts DESC
                    LIMIT ?
                    """,
                    (like, like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, created_at, created_ts, process_name, window_title, url_hint, frame_path, summary_text
                    FROM rewind_frames
                    ORDER BY created_ts DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r[0],
                "created_at": r[1],
                "created_ts": r[2],
                "process_name": r[3],
                "window_title": r[4],
                "url_hint": r[5],
                "frame_path": r[6],
                "summary_text": r[7],
            }
            for r in rows
        ]

    def clear_history(self) -> int:
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM rewind_frames").fetchone()[0]
            conn.execute("DELETE FROM rewind_frames")
        if self.frames_dir.exists():
            for p in self.frames_dir.glob("*.jpg"):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
        self._last_dhash = None
        self._last_title = ""
        return int(cnt)

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(self.interval_sec):
                if self._capture_fn is None:
                    continue
                try:
                    img, proc, title = self._capture_fn()
                    if img is not None:
                        self.maybe_record_frame(img, process_name=proc, window_title=title)
                except Exception as exc:
                    logger.debug("ScreenRewind capture tick error: %s", exc)

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesScreenRewind")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

