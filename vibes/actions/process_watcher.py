"""Background Process & Build Watcher using psutil (exit or CPU drop detection)."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from typing import Callable

import psutil

logger = logging.getLogger("vibes.actions.process_watcher")

_BUILD_PROCESS_HINTS = ("python.exe", "pip.exe", "node.exe", "cargo.exe", "ollama.exe", "pytest.exe", "npm.exe")


def _foreground_pid() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) if pid.value else None
    except Exception:
        return None


class ProcessWatcher:
    """Monitors a target process every 2s for exit or sustained CPU drop (<2% for 10s after >15%)."""

    def __init__(
        self,
        on_notify: Callable[[str, str, str], None] | None = None,
        poll_interval_sec: float = 2.0,
        idle_drop_sec: float = 10.0,
    ) -> None:
        self.on_notify = on_notify
        self.poll_interval_sec = poll_interval_sec
        self.idle_drop_sec = idle_drop_sec
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._watching_name: str = ""
        self._watching_pid: int | None = None

    @property
    def is_watching(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def resolve_target_pid(self, target_name: str = "") -> tuple[int | None, str]:
        q = (target_name or "").strip().lower()
        if q:
            for proc in psutil.process_iter(["pid", "name"]):
                try:
                    pname = (proc.info.get("name") or "").lower()
                    if q in pname or pname.replace(".exe", "") == q.replace(".exe", ""):
                        return int(proc.info["pid"]), str(proc.info["name"])
                except Exception:
                    continue

        fg_pid = _foreground_pid()
        if fg_pid:
            try:
                fg_proc = psutil.Process(fg_pid)
                # Prefer an active build/script child inside a terminal window
                for child in fg_proc.children(recursive=True):
                    cname = (child.name() or "").lower()
                    if cname in _BUILD_PROCESS_HINTS:
                        return int(child.pid), child.name()
                return int(fg_proc.pid), fg_proc.name()
            except Exception:
                pass
        return None, ""

    def evaluate_sample(
        self,
        alive: bool,
        cpu_pct: float,
        was_busy: bool,
        low_cpu_since: float | None,
        now: float,
    ) -> tuple[bool, float | None, str | None]:
        """Pure state-machine step: returns (new_was_busy, new_low_cpu_since, completion_reason)."""
        if not alive:
            return was_busy, low_cpu_since, "exited"
        if cpu_pct > 15.0:
            return True, None, None
        if was_busy and cpu_pct < 2.0:
            since = low_cpu_since if low_cpu_since is not None else now
            if (now - since) >= self.idle_drop_sec:
                return True, since, "idle"
            return True, since, None
        return was_busy, None, None

    def start_watching(self, target_name: str = "", pid: int | None = None) -> tuple[bool, str]:
        self.stop_watching()
        if pid is not None:
            try:
                p = psutil.Process(pid)
                resolved_pid, resolved_name = pid, p.name()
            except Exception:
                return False, f"Process PID {pid} not found."
        else:
            resolved_pid, resolved_name = self.resolve_target_pid(target_name)
            if resolved_pid is None:
                return False, f"Could not find process '{target_name or 'foreground'}'."

        self._stop_event.clear()
        self._watching_pid = resolved_pid
        self._watching_name = resolved_name

        def _worker() -> None:
            was_busy = False
            low_since: float | None = None
            try:
                proc = psutil.Process(resolved_pid)
                proc.cpu_percent(interval=None)
            except Exception:
                if self.on_notify:
                    self.on_notify("Process Exited", f"Heads up — {resolved_name} exited.", resolved_name)
                return

            while not self._stop_event.wait(self.poll_interval_sec):
                now = time.monotonic()
                alive = proc.is_running()
                cpu_pct = 0.0
                if alive:
                    try:
                        cpu_pct = float(proc.cpu_percent(interval=None))
                        if proc.status() == psutil.STATUS_ZOMBIE:
                            alive = False
                    except Exception:
                        alive = False
                was_busy, low_since, reason = self.evaluate_sample(alive, cpu_pct, was_busy, low_since, now)
                if reason == "exited":
                    if self.on_notify:
                        self.on_notify(
                            "Process Finished",
                            f"Heads up — {resolved_name} exited.",
                            resolved_name,
                        )
                    return
                if reason == "idle":
                    if self.on_notify:
                        self.on_notify(
                            "Build / Task Finished",
                            f"Your {resolved_name} task finished.",
                            resolved_name,
                        )
                    return

        t = threading.Thread(target=_worker, daemon=True, name="VibesProcessWatcher")
        with self._lock:
            self._thread = t
        t.start()
        return True, f"Watching {resolved_name} (PID {resolved_pid})"

    def stop_watching(self) -> None:
        self._stop_event.set()
        self._watching_pid = None
        self._watching_name = ""

