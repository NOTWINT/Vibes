"""WebSocket bridge for the 3D Holographic Core Electron HUD + pycaw system audio peak monitor."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from typing import Any, Callable

logger = logging.getLogger("vibes.overlay.holo_bridge")


class HoloBridgeServer:
    """Broadcasts JARVIS state events (IDLE, LISTENING, THINKING, SPEAKING, DANCE, ALERT) over WebSocket."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8080,
        on_command: Callable[[str], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.on_command = on_command
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._clients: set[Any] = set()
        self._stop_event: asyncio.Event | None = None
        self._running = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def start(self) -> bool:
        """Start the WebSocket server in a background daemon thread."""
        if self._running:
            return True
        ready = threading.Event()
        started_ok = [False]

        def _runner() -> None:
            try:
                import websockets  # noqa: PLC0415
            except ImportError:
                logger.warning("HoloBridgeServer dormant: 'websockets' package not installed.")
                ready.set()
                return

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            self._stop_event = asyncio.Event()

            async def _handler(websocket: Any) -> None:
                self._clients.add(websocket)
                try:
                    async for raw in websocket:
                        if self.on_command and isinstance(raw, str):
                            try:
                                payload = json.loads(raw)
                                if isinstance(payload, dict) and payload.get("type") == "command":
                                    cmd_text = str(payload.get("text") or "").strip()
                                    if cmd_text:
                                        self.on_command(cmd_text)
                            except Exception:
                                pass
                except Exception:
                    pass
                finally:
                    self._clients.discard(websocket)

            async def _serve() -> None:
                assert self._stop_event is not None
                try:
                    async with websockets.serve(_handler, self.host, self.port):
                        self._running = True
                        started_ok[0] = True
                        ready.set()
                        logger.info("HoloBridgeServer listening on ws://%s:%d", self.host, self.port)
                        await self._stop_event.wait()
                except OSError as exc:
                    logger.warning("HoloBridgeServer failed to bind %s:%d (%s)", self.host, self.port, exc)
                    ready.set()
                finally:
                    self._running = False

            try:
                loop.run_until_complete(_serve())
            finally:
                loop.close()

        self._thread = threading.Thread(target=_runner, daemon=True, name="VibesHoloBridge")
        self._thread.start()
        ready.wait(timeout=3.0)
        return started_ok[0]

    def stop(self) -> None:
        if self._loop and self._stop_event:
            try:
                self._loop.call_soon_threadsafe(self._stop_event.set)
            except Exception:
                pass
        self._running = False

    def broadcast(self, event_type: str, data: Any = "") -> None:
        """Send a JSON event to all connected 3D Holographic Core clients (non-blocking)."""
        if not self._running or not self._loop or not self._clients:
            return
        msg = json.dumps({"type": str(event_type).upper(), "data": data})

        async def _send_all() -> None:
            dead = []
            for ws in list(self._clients):
                try:
                    await ws.send(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._clients.discard(ws)

        try:
            asyncio.run_coroutine_threadsafe(_send_all(), self._loop)
        except Exception:
            pass


class SystemAudioPeakMonitor:
    """Polls Windows WASAPI session peak meters via pycaw to detect active music/media playback."""

    def __init__(
        self,
        threshold: float = 0.05,
        poll_interval_sec: float = 0.6,
        on_music_state: Callable[[bool], None] | None = None,
    ) -> None:
        self.threshold = threshold
        self.poll_interval_sec = poll_interval_sec
        self.on_music_state = on_music_state
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._is_playing = False

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="SystemAudioPeakMonitor")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def evaluate_peak(self, max_peak: float) -> bool | None:
        """Evaluate peak level and return new state if changed, else None (unit-testable)."""
        playing = max_peak > self.threshold
        if playing != self._is_playing:
            self._is_playing = playing
            if self.on_music_state:
                self.on_music_state(playing)
            return playing
        return None

    def _loop(self) -> None:
        if sys.platform != "win32":
            return
        try:
            import comtypes  # noqa: PLC0415
            from pycaw.pycaw import AudioUtilities, IAudioMeterInformation  # noqa: PLC0415
        except ImportError:
            logger.debug("pycaw/comtypes unavailable; SystemAudioPeakMonitor dormant.")
            return

        comtypes.CoInitialize()
        try:
            while not self._stop_event.is_set():
                max_peak = 0.0
                try:
                    sessions = AudioUtilities.GetAllSessions()
                    for session in sessions:
                        try:
                            if session.Process and session.Process.name() not in ("System Sounds", "audiodg.exe"):
                                meter = session._ctl.QueryInterface(IAudioMeterInformation)
                                peak = float(meter.GetPeakValue())
                                if peak > max_peak:
                                    max_peak = peak
                        except Exception:
                            continue
                except Exception:
                    pass
                self.evaluate_peak(max_peak)
                self._stop_event.wait(self.poll_interval_sec)
        finally:
            try:
                comtypes.CoUninitialize()
            except Exception:
                pass

