"""VRAM & Memory Guard: shifts local STT to CPU int8 and throttles vision under GPU/RAM pressure."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from typing import Callable

import psutil

from vibes.windows_control.context_inspector import get_foreground_process_name

logger = logging.getLogger("vibes.system.vram_guard")

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def query_nvidia_vram_pct() -> float | None:
    """Query NVIDIA GPU VRAM usage % via nvidia-smi (returns None if unavailable)."""
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return None
        first_line = res.stdout.strip().splitlines()[0]
        used_s, total_s = [x.strip() for x in first_line.split(",")[:2]]
        used, total = float(used_s), float(total_s)
        if total <= 0:
            return None
        return round((used / total) * 100.0, 1)
    except Exception:
        return None


class VramMemoryGuard:
    """Monitors RAM & NVIDIA VRAM every 15s and shifts STT to CPU int8 under pressure."""

    def __init__(
        self,
        enabled: bool = True,
        vram_threshold_pct: float = 82.0,
        ram_threshold_pct: float = 88.0,
        heavy_apps: list[str] | None = None,
        on_pressure_enter: Callable[[str], None] | None = None,
        on_pressure_exit: Callable[[], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.vram_threshold_pct = float(vram_threshold_pct)
        self.ram_threshold_pct = float(ram_threshold_pct)
        self.heavy_apps = {a.strip().lower() for a in (heavy_apps or ["resolve.exe", "lm studio.exe"])}
        self._on_pressure_enter = on_pressure_enter
        self._on_pressure_exit = on_pressure_exit

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._under_pressure = False
        self._cached_vram: tuple[float, float | None] = (0.0, None)

    @property
    def under_pressure(self) -> bool:
        return self._under_pressure

    def peek_vram_pct(self) -> float | None:
        """Return last cached VRAM % immediately without spawning nvidia-smi."""
        return self._cached_vram[1]

    def get_vram_pct_cached(self, ttl_sec: float = 15.0) -> float | None:
        now = time.monotonic()
        if (now - self._cached_vram[0]) < ttl_sec and self._cached_vram[0] > 0:
            return self._cached_vram[1]
        val = query_nvidia_vram_pct()
        self._cached_vram = (now, val)
        return val

    def evaluate_pressure(
        self,
        vram_pct: float | None,
        ram_pct: float,
        fg_process: str = "",
    ) -> bool:
        """Evaluate pressure state with hysteresis and trigger callbacks on transitions."""
        if not self.enabled:
            if self._under_pressure:
                self._under_pressure = False
                if self._on_pressure_exit:
                    self._on_pressure_exit()
            return False

        reasons: list[str] = []
        if vram_pct is not None and vram_pct >= self.vram_threshold_pct:
            reasons.append(f"VRAM {vram_pct:.0f}%")
        if ram_pct >= self.ram_threshold_pct:
            reasons.append(f"RAM {ram_pct:.0f}%")
        if (fg_process or "").strip().lower() in self.heavy_apps:
            reasons.append(f"Heavy app {fg_process}")

        if reasons:
            if not self._under_pressure:
                self._under_pressure = True
                reason_str = ", ".join(reasons)
                logger.info("VRAM/Memory Guard engaged (%s) -> shifting to low-VRAM mode.", reason_str)
                if self._on_pressure_enter:
                    self._on_pressure_enter(reason_str)
            return True

        # Hysteresis: exit only when comfortably below thresholds
        vram_clear = vram_pct is None or vram_pct < (self.vram_threshold_pct - 6.0)
        ram_clear = ram_pct < (self.ram_threshold_pct - 6.0)
        if self._under_pressure and vram_clear and ram_clear:
            self._under_pressure = False
            logger.info("VRAM/Memory pressure cleared -> restoring normal mode.")
            if self._on_pressure_exit:
                self._on_pressure_exit()
        return self._under_pressure

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        def _loop() -> None:
            try:
                self.get_vram_pct_cached(15.0)
            except Exception:
                pass
            while not self._stop_event.wait(15.0):
                try:
                    vram = self.get_vram_pct_cached(15.0)
                    ram = float(psutil.virtual_memory().percent)
                    fg = get_foreground_process_name()
                    self.evaluate_pressure(vram, ram, fg)
                except Exception:
                    pass

        self._thread = threading.Thread(target=_loop, daemon=True, name="VibesVramGuard")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False

