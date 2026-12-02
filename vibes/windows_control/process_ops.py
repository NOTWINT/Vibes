"""Quick Process Ops ('Netrunner Quickhacks'): freeze/resume, overclock, kill, and ping."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from typing import Callable

import psutil

logger = logging.getLogger("vibes.windows.process_ops")

CRITICAL_PROCESSES = {
    "explorer.exe",
    "csrss.exe",
    "dwm.exe",
    "lsass.exe",
    "system",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "smss.exe",
    "svchost.exe",
}


def is_critical_process(name: str) -> bool:
    return (name or "").strip().lower() in CRITICAL_PROCESSES


def get_target_pid(hwnd: int = 0) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        target_hwnd = hwnd or user32.GetForegroundWindow()
        if not target_hwnd:
            return None
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid))
        return int(pid.value) if pid.value else None
    except Exception:
        return None


class ProcessOpsManager:
    """Safely suspends, resumes, overclocks, pings, or terminates target processes."""

    def __init__(self) -> None:
        self._suspended_pids: set[int] = set()

    @property
    def suspended_pids(self) -> set[int]:
        return set(self._suspended_pids)

    def freeze_pid(self, pid: int) -> tuple[bool, str]:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            if is_critical_process(name) or pid == os.getpid():
                return False, f"Refusing to freeze critical process {name}"
            proc.suspend()
            self._suspended_pids.add(pid)
            return True, f"Froze {name} (PID {pid})"
        except Exception as exc:
            return False, f"Freeze failed: {exc}"

    def resume_pid(self, pid: int | None = None) -> tuple[bool, str]:
        targets = [pid] if pid is not None else sorted(self._suspended_pids)
        if not targets:
            return False, "No frozen apps to resume"
        resumed = 0
        for p_id in targets:
            try:
                psutil.Process(p_id).resume()
                self._suspended_pids.discard(p_id)
                resumed += 1
            except Exception:
                self._suspended_pids.discard(p_id)
        return resumed > 0, f"Resumed {resumed} app(s)"

    def resume_all_on_shutdown(self) -> None:
        if self._suspended_pids:
            self.resume_pid(None)

    def overclock_pid(self, pid: int) -> tuple[bool, str]:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            if is_critical_process(name):
                return False, f"Refusing to alter priority of {name}"
            if sys.platform == "win32":
                proc.nice(psutil.HIGH_PRIORITY_CLASS)
            else:
                proc.nice(-10)
            return True, f"Overclocked {name} to HIGH priority"
        except Exception as exc:
            return False, f"Overclock failed: {exc}"

    def kill_pid(
        self,
        pid: int,
        confirm_fn: Callable[[str, str], bool] | None = None,
    ) -> tuple[bool, str]:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            if is_critical_process(name) or pid == os.getpid():
                return False, f"Blocked termination of critical process '{name}'"
            if confirm_fn is not None:
                if not confirm_fn(f"Terminate {name}?", f"Kill process {name} (PID {pid})?"):
                    return False, "Termination cancelled"
            proc.terminate()
            self._suspended_pids.discard(pid)
            return True, f"Terminated {name} (PID {pid})"
        except Exception as exc:
            return False, f"Kill failed: {exc}"

    def ping_pid(self, pid: int) -> tuple[bool, str]:
        try:
            proc = psutil.Process(pid)
            name = proc.name()
            cpu = proc.cpu_percent(interval=0.05)
            ram_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
            handles = proc.num_handles() if hasattr(proc, "num_handles") else 0
            conns = []
            try:
                for c in proc.net_connections(kind="inet")[:6]:
                    if c.raddr:
                        conns.append(f"{c.raddr.ip}:{c.raddr.port}")
            except Exception:
                pass
            md = (
                f"### Process Telemetry: {name} (PID {pid})\n"
                f"- **CPU**: {cpu:.1f}% | **RAM**: {ram_mb} MB | **Handles**: {handles}\n"
                f"- **Remote Sockets**: {', '.join(conns) if conns else 'None'}"
            )
            return True, md
        except Exception as exc:
            return False, f"Ping failed: {exc}"

