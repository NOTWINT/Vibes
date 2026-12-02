"""Workspace Snapshots ('Sacred Timeline'): save, restore, and prune multi-window layouts."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import logging
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

import psutil

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.windows.workspaces")

IS_WINDOWS = sys.platform == "win32"


def get_workspaces_path() -> Path:
    return get_app_data_dir() / "workspaces.json"


def capture_visible_windows() -> list[dict[str, Any]]:
    """Snapshot visible non-minimized top-level windows with exe_path and geometry."""
    if not IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    items: list[dict[str, Any]] = []

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in {"Program Manager", "Settings"} or "vibes" in title.lower():
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname, exe_path = "", ""
        try:
            proc = psutil.Process(pid.value)
            pname = proc.name().lower()
            exe_path = proc.exe()
        except Exception:
            pass
        maximized = bool(user32.IsZoomed(hwnd))
        items.append(
            {
                "hwnd": int(hwnd),
                "process_name": pname,
                "exe_path": exe_path,
                "title": title,
                "x": int(rect.left),
                "y": int(rect.top),
                "w": int(max(100, rect.right - rect.left)),
                "h": int(max(100, rect.bottom - rect.top)),
                "maximized": maximized,
            }
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return items


class WorkspaceSnapshotManager:
    """Persists and restores named multi-window layouts in workspaces.json."""

    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = storage_path or get_workspaces_path()

    def _read_all(self) -> dict[str, list[dict[str, Any]]]:
        if not self.storage_path.exists():
            return {}
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_all(self, data: dict[str, list[dict[str, Any]]]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def save_workspace(self, name: str, windows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
        key = (name or "baseline").strip().lower()
        snap = windows if windows is not None else capture_visible_windows()
        all_ws = self._read_all()
        all_ws[key] = snap
        self._write_all(all_ws)
        return snap

    def get_workspace(self, name: str) -> list[dict[str, Any]] | None:
        return self._read_all().get((name or "").strip().lower())

    def load_workspace(self, name: str) -> tuple[bool, str]:
        key = (name or "baseline").strip().lower()
        snap = self.get_workspace(key)
        if not snap:
            return False, f"Workspace '{name}' not found."
        if not IS_WINDOWS:
            return True, f"Loaded workspace '{name}' ({len(snap)} windows)"

        user32 = ctypes.windll.user32
        current = capture_visible_windows()
        restored = 0
        for item in snap:
            pname = str(item.get("process_name", "")).lower()
            exe_path = str(item.get("exe_path", ""))
            match = next((c for c in current if c["process_name"] == pname), None)
            if match is None and exe_path and Path(exe_path).exists():
                try:
                    subprocess.Popen([exe_path])
                    time.sleep(0.8)
                    current = capture_visible_windows()
                    match = next((c for c in current if c["process_name"] == pname), None)
                except Exception:
                    pass
            if match is not None:
                hwnd = match["hwnd"]
                user32.ShowWindow(hwnd, 3 if item.get("maximized") else 9)
                if not item.get("maximized"):
                    user32.SetWindowPos(
                        hwnd,
                        0,
                        int(item.get("x", 0)),
                        int(item.get("y", 0)),
                        int(item.get("w", 800)),
                        int(item.get("h", 600)),
                        0x0010,  # SWP_NOACTIVATE
                    )
                restored += 1
        return True, f"Restored workspace '{name}' ({restored} windows)"

    def prune_branch(self, baseline_name: str = "baseline") -> tuple[bool, str]:
        snap = self.get_workspace(baseline_name)
        if not snap:
            return False, f"No '{baseline_name}' workspace saved yet."
        keep_procs = {str(w.get("process_name", "")).lower() for w in snap}
        if IS_WINDOWS:
            user32 = ctypes.windll.user32
            for win in capture_visible_windows():
                if win["process_name"] not in keep_procs:
                    user32.ShowWindow(win["hwnd"], 6)  # SW_MINIMIZE
        return self.load_workspace(baseline_name)

