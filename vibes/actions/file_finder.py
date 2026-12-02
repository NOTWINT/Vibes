"""Instant background-indexed local file finder across Desktop, Documents, Downloads, and extra folders."""

from __future__ import annotations

from difflib import SequenceMatcher
import logging
import os
from pathlib import Path
import sys
import threading

logger = logging.getLogger("vibes.file_finder")

SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache"}


class LocalFileFinder:
    """Indexes user files up to depth 4 and supports latest download/screenshot & fuzzy search."""

    def __init__(
        self,
        roots: list[Path] | None = None,
        extra_folders: list[str] | None = None,
        max_depth: int = 4,
    ) -> None:
        if roots is not None:
            self.roots = list(roots)
        else:
            home = Path.home()
            self.roots = [home / "Desktop", home / "Documents", home / "Downloads"]
        self.extra_folders = list(extra_folders or [])
        self.max_depth = max_depth
        self._lock = threading.Lock()
        self._files: list[tuple[str, Path, float]] = []  # (name_lower, path, mtime)

    def set_extra_folders(self, folders: list[str]) -> None:
        self.extra_folders = list(folders)

    def build_index(self) -> int:
        entries: list[tuple[str, Path, float]] = []
        scan_roots = list(self.roots) + [Path(f) for f in self.extra_folders if f.strip()]

        for root in scan_roots:
            if not root.exists() or not root.is_dir():
                continue
            self._walk_dir(root, 0, entries)

        entries.sort(key=lambda item: item[2], reverse=True)
        with self._lock:
            self._files = entries
        logger.info("LocalFileFinder indexed %d files.", len(entries))
        return len(entries)

    def _walk_dir(self, directory: Path, depth: int, out: list[tuple[str, Path, float]]) -> None:
        if depth > self.max_depth:
            return
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    if entry.name.startswith(".") and entry.name in SKIP_DIRS:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name in SKIP_DIRS:
                            continue
                        self._walk_dir(Path(entry.path), depth + 1, out)
                    elif entry.is_file(follow_symlinks=False):
                        try:
                            mtime = entry.stat().st_mtime
                        except Exception:
                            mtime = 0.0
                        out.append((entry.name.lower(), Path(entry.path), mtime))
        except Exception:
            pass

    @staticmethod
    def get_latest_in_folder(folder: Path) -> Path | None:
        if not folder.exists() or not folder.is_dir():
            return None
        latest_path: Path | None = None
        latest_mtime = -1.0
        try:
            for entry in folder.iterdir():
                if entry.is_file():
                    mt = entry.stat().st_mtime
                    if mt > latest_mtime:
                        latest_mtime = mt
                        latest_path = entry
        except Exception:
            pass
        return latest_path

    def get_latest_download(self) -> Path | None:
        dl = next((r for r in self.roots if r.name.lower() == "downloads"), Path.home() / "Downloads")
        return self.get_latest_in_folder(dl)

    def get_latest_screenshot(self) -> Path | None:
        shots = Path.home() / "Pictures" / "Screenshots"
        return self.get_latest_in_folder(shots)

    def search(self, query: str, limit: int = 8) -> list[Path]:
        q = query.strip().lower()
        if not q:
            return []
        with self._lock:
            if not self._files:
                pass
            snapshot = list(self._files)

        if not snapshot:
            self.build_index()
            with self._lock:
                snapshot = list(self._files)

        scored: list[tuple[float, Path]] = []
        for name_low, path, _mtime in snapshot:
            if q == name_low:
                score = 1.0
            elif q in name_low:
                score = 0.85 + 0.1 * (len(q) / max(1, len(name_low)))
            else:
                score = SequenceMatcher(None, q, name_low).ratio()
            if score >= 0.48:
                scored.append((score, path))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [p for _, p in scored[:limit]]

    @staticmethod
    def launch_path(path: Path) -> tuple[bool, str]:
        if not path.exists():
            return False, f"File not found: {path.name}"
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa: S606
            return True, f"Opened {path.name}"
        return False, "Windows only"

