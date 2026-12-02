"""Cached Start Menu and system binary fuzzy launcher for Windows with destructive-shortcut filtering."""

from __future__ import annotations

from difflib import SequenceMatcher
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

logger = logging.getLogger("vibes.app_launcher")

BLOCKED_SHORTCUT_TOKENS: tuple[str, ...] = (
    "uninstall",
    "unins",
    "remove",
    "repair",
    "reset",
    "setup",
    "installer",
    "update",
    "updater",
    "readme",
    "manual",
    "help",
    "documentation",
    "license",
    "release notes",
    "command prompt",
    "website",
)

SYSTEM_APPS: dict[str, str] = {
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "wt": "wt.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell": "powershell.exe",
    "notepad": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "mspaint": "mspaint.exe",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "task manager": "taskmgr.exe",
    "taskmgr": "taskmgr.exe",
    "control panel": "control.exe",
    "snipping tool": "snippingtool.exe",
}

COMMON_ALIASES: dict[str, list[str]] = {
    "vscode": ["visual studio code", "code"],
    "vs code": ["visual studio code", "code"],
    "chrome": ["google chrome"],
    "edge": ["microsoft edge"],
    "word": ["microsoft word", "word"],
    "excel": ["microsoft excel", "excel"],
    "outlook": ["outlook", "outlook (new)"],
}


def is_blocked_shortcut(name_or_path: str) -> bool:
    """Return True if shortcut name/target contains any destructive or non-app token."""
    low = (name_or_path or "").lower()
    return any(tok in low for tok in BLOCKED_SHORTCUT_TOKENS)


class AppLauncher:
    """Indexes Start Menu shortcuts & system binaries for safe fuzzy launching."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._index: dict[str, str] = dict(SYSTEM_APPS)
        self._indexed = False

    def build_index(self, roots: list[Path] | None = None) -> int:
        entries: dict[str, str] = dict(SYSTEM_APPS)
        scan_roots: list[Path] = []
        if roots is not None:
            scan_roots = list(roots)
        elif sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            progdata = os.environ.get("ProgramData")
            if appdata:
                scan_roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
            if progdata:
                scan_roots.append(Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")

        for root in scan_roots:
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if path.suffix.lower() in {".lnk", ".url", ".exe"}:
                    if is_blocked_shortcut(path.stem) or is_blocked_shortcut(path.name):
                        continue
                    key = path.stem.lower().strip()
                    if key and key not in entries:
                        entries[key] = str(path)

        with self._lock:
            self._index = entries
            self._indexed = True
        logger.info("AppLauncher indexed %d applications.", len(entries))
        return len(entries)

    def has_exact(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return False
        with self._lock:
            if q in self._index:
                return True
            for alias in COMMON_ALIASES.get(q, []):
                if alias in self._index:
                    return True
        return False

    def resolve(self, query: str) -> tuple[str, str] | None:
        """Return (matched_name, target_path_or_cmd) or None using strict matching."""
        q = query.strip().lower()
        if not q:
            return None

        with self._lock:
            index_snapshot = dict(self._index)

        if q in index_snapshot:
            return q, index_snapshot[q]

        candidates = [q] + COMMON_ALIASES.get(q, [])
        best_name = ""
        best_target = ""
        best_score = 0.0

        for cand in candidates:
            for name, target in index_snapshot.items():
                if is_blocked_shortcut(name) or is_blocked_shortcut(target):
                    continue
                if cand == name:
                    return name, target
                if abs(len(cand) - len(name)) > max(6, len(cand)):
                    continue

                score = SequenceMatcher(None, cand, name).ratio()
                if len(cand) >= 3 and re.search(rf"\b{re.escape(cand)}\b", name):
                    score = max(score, 0.88)
                elif len(cand) >= 4 and name.startswith(cand):
                    score = max(score, 0.85)

                if score > best_score:
                    best_score = score
                    best_name = name
                    best_target = target

        if best_score >= 0.78 and best_target:
            return best_name, best_target
        return None

    def find(self, query: str) -> tuple[str, str] | None:
        """Alias for resolve()."""
        return self.resolve(query)

    def launch(self, query: str) -> tuple[bool, str]:
        if not self._indexed:
            self.build_index()
        resolved = self.resolve(query)
        if not resolved:
            return False, f"App not found: {query}"

        matched_name, target = resolved
        if sys.platform != "win32":
            return False, f"Cannot launch {matched_name} on non-Windows"

        try:
            if target.startswith("ms-"):
                os.startfile(target)  # noqa: S606
            elif Path(target).exists():
                os.startfile(target)  # noqa: S606
            else:
                subprocess.Popen(target, shell=False)
            return True, f"Opened {matched_name}"
        except Exception as exc:
            logger.error("Failed to launch %s (%s): %s", matched_name, target, exc)
            return False, f"Failed to open {matched_name}: {exc}"
