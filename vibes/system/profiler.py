"""Live Pipeline Latency Profiler recording rolling per-stage timings."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
import threading


@dataclass
class LatencySample:
    timestamp: str
    mic_fx_ms: float
    stt_ms: float
    router_ms: float
    action_ms: float
    tts_first_byte_ms: float
    total_ms: float
    route_source: str


class LatencyProfiler:
    """Rolling 50-turn ring buffer of per-stage pipeline latencies."""

    def __init__(self, maxlen: int = 50) -> None:
        self._lock = threading.Lock()
        self._samples: deque[LatencySample] = deque(maxlen=maxlen)

    def record(
        self,
        mic_fx_ms: float = 0.0,
        stt_ms: float = 0.0,
        router_ms: float = 0.0,
        action_ms: float = 0.0,
        tts_first_byte_ms: float = 0.0,
        total_ms: float = 0.0,
        route_source: str = "",
    ) -> LatencySample:
        sample = LatencySample(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            mic_fx_ms=round(float(mic_fx_ms), 1),
            stt_ms=round(float(stt_ms), 1),
            router_ms=round(float(router_ms), 1),
            action_ms=round(float(action_ms), 1),
            tts_first_byte_ms=round(float(tts_first_byte_ms), 1),
            total_ms=round(float(total_ms), 1),
            route_source=route_source,
        )
        with self._lock:
            self._samples.append(sample)
        return sample

    def recent(self, limit: int = 50) -> list[LatencySample]:
        with self._lock:
            items = list(self._samples)
        return list(reversed(items[-limit:]))

