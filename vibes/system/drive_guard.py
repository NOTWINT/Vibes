"""Drive Guard disk-space monitor and safe temp cleaner."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import threading
import time
from typing import Callable

logger = logging.getLogger("vibes.system.drive_guard")


class DriveGuard:
    """Polls C:\\ disk usage every 5m and emits silent low-disk alerts with 30m cooldown."""

    def __init__(
        self,
        drive_path: str = "C:\\",
        low_disk_gb: float = 8.0,
        poll_interval_sec: float = 300.0,
        cooldown_sec: float = 1800.0,
        on_low_disk: Callable[[float], None] | None = None,
    ) -> None:
        self.drive_path = drive_path
        self.low_disk_gb = float(low_disk_gb)
        self.poll_interval_sec = float(poll_interval_sec)
        self.cooldown_sec = float(cooldown_sec)
        self.on_low_disk = on_low_disk

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_alert_ts: float = -1e9
        self._last_free_gb: float = 0.0

    @property
    def last_free_gb(self) -> float:
        return self._last_free_gb

    def get_free_gb(self) -> float:
        try:
            usage = shutil.disk_usage(self.drive_path)
            gb = round(usage.free / (1024 ** 3), 2)
            self._last_free_gb = gb
            return gb
        except Exception:
            return self._last_free_gb

    def evaluate_free_gb(self, free_gb: float, now_ts: float | None = None) -> bool:
        now = float(now_ts if now_ts is not None else time.monotonic())
        self._last_free_gb = float(free_gb)
        if free_gb < self.low_disk_gb and (now - self._last_alert_ts) >= self.cooldown_sec:
            self._last_alert_ts = now
            logger.warning("Low disk space on %s: %.2f GB free (< %.1f GB)", self.drive_path, free_gb, self.low_disk_gb)
            if self.on_low_disk:
                try:
                    self.on_low_disk(free_gb)
                except Exception:
                    pass
            return True
        return False

    def check_now(self, now_ts: float | None = None) -> tuple[float, bool]:
        gb = self.get_free_gb()
        alerted = self.evaluate_free_gb(gb, now_ts=now_ts)
        return gb, alerted

    @staticmethod
    def clean_temp_files(min_age_sec: float = 86400.0) -> tuple[int, float]:
        """Safely delete stale temp files older than min_age_sec in %TEMP%."""
        temp_dir = Path(os.environ.get("TEMP") or os.environ.get("TMP") or "")
        if not temp_dir.exists() or not temp_dir.is_dir():
            return 0, 0.0
        now = time.time()
        removed = 0
        bytes_freed = 0
        for p in temp_dir.iterdir():
            try:
                if p.is_file():
                    st = p.stat()
                    if (now - st.st_mtime) >= min_age_sec:
                        sz = st.st_size
                        p.unlink(missing_ok=True)
                        removed += 1
                        bytes_freed += sz
            except Exception:
                continue
        return removed, round(bytes_freed / (1024 * 1024), 2)

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            self.check_now()
            while not self._stop_event.wait(self.poll_interval_sec):
                self.check_now()

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesDriveGuard")
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()

