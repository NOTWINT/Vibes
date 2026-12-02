"""Non-Git File Version Guard ('Time Stone'): compressed diffs & instant rewind."""

from __future__ import annotations

from datetime import datetime, timezone
import difflib
import hashlib
import logging
from pathlib import Path
import sqlite3
import threading
import zlib

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.actions.file_guard")

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}
TEXT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".md", ".txt", ".json", ".yaml", ".yml",
    ".html", ".css", ".toml", ".ini", ".cfg", ".csv",
}
MAX_FILE_BYTES = 5 * 1024 * 1024


class TimeStoneGuard:
    """5s polling version guard for non-Git folders backed by %APPDATA%\\Vibes\\timestone.db."""

    def __init__(self, db_path: Path | None = None, folders: list[str] | None = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "timestone.db")
        self.folders: list[str] = list(folders or [])
        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS file_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    file_path TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    saved_at TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    content_zlib BLOB NOT NULL,
                    diff_summary TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ts_path ON file_snapshots(file_path)")

    def add_folder(self, folder: str | Path) -> None:
        s = str(Path(folder).resolve())
        if s not in self.folders:
            self.folders.append(s)

    def scan_once(self, folders: list[str] | None = None) -> int:
        targets = folders if folders is not None else self.folders
        saved = 0
        for root_s in targets:
            root = Path(root_s)
            if not root.exists() or (root / ".git").exists():
                continue
            for p in root.rglob("*"):
                if any(part in SKIP_DIRS for part in p.parts):
                    continue
                if not p.is_file() or p.suffix.lower() not in TEXT_EXTS:
                    continue
                try:
                    if p.stat().st_size > MAX_FILE_BYTES:
                        continue
                    raw_text = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
                spath = str(p.resolve())
                with self._lock, self._connect() as conn:
                    prev = conn.execute(
                        "SELECT sha256, content_zlib FROM file_snapshots WHERE file_path = ? ORDER BY id DESC LIMIT 1",
                        (spath,),
                    ).fetchone()
                    if prev and prev[0] == sha:
                        continue
                    diff_sum = "Initial snapshot"
                    if prev:
                        old_text = zlib.decompress(prev[1]).decode("utf-8", errors="ignore")
                        diff_lines = list(
                            difflib.unified_diff(
                                old_text.splitlines(),
                                raw_text.splitlines(),
                                lineterm="",
                                n=1,
                            )
                        )
                        diff_sum = "\n".join(diff_lines[:18])[:600] or "Modified"
                    conn.execute(
                        """
                        INSERT INTO file_snapshots (file_path, file_name, saved_at, sha256, content_zlib, diff_summary)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            spath,
                            p.name,
                            datetime.now(timezone.utc).astimezone().isoformat(),
                            sha,
                            zlib.compress(raw_text.encode("utf-8"), level=6),
                            diff_sum,
                        ),
                    )
                    saved += 1
        return saved

    def list_versions(self, filename_query: str = "", limit: int = 10) -> list[dict]:
        q = f"%{filename_query.strip()}%"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, file_path, file_name, saved_at, diff_summary
                FROM file_snapshots
                WHERE file_name LIKE ? OR file_path LIKE ?
                ORDER BY id DESC LIMIT ?
                """,
                (q, q, limit),
            ).fetchall()
        return [
            {
                "id": r[0],
                "file_path": r[1],
                "file_name": r[2],
                "saved_at": r[3],
                "diff_summary": r[4],
            }
            for r in rows
        ]

    def restore_version(self, snapshot_id: int) -> tuple[bool, str]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT file_path, file_name, content_zlib FROM file_snapshots WHERE id = ?",
                (int(snapshot_id),),
            ).fetchone()
        if not row:
            return False, f"Snapshot #{snapshot_id} not found."
        fpath, fname, blob = Path(row[0]), str(row[1]), row[2]
        # Back up current state before restoring
        if fpath.exists():
            self.scan_once([str(fpath.parent)])
        restored_text = zlib.decompress(blob).decode("utf-8", errors="ignore")
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(restored_text, encoding="utf-8")
        return True, f"Restored {fname} to snapshot #{snapshot_id}"

    def start(self) -> None:
        if not self.folders:
            return
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(5.0):
                if self.folders:
                    try:
                        self.scan_once()
                    except Exception:
                        pass

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesTimeStone")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

