"""Live Windows Media Session Monitor using WinRT GlobalSystemMediaTransportControlsSessionManager."""

from __future__ import annotations

import asyncio
import colorsys
import io
import logging
import sys
import threading

import numpy as np
from PIL import Image
from PySide6.QtCore import QObject, Signal

from vibes.windows_control.win32_input import send_hotkey

logger = logging.getLogger("vibes.media_monitor")

IS_WINDOWS = sys.platform == "win32"


def classify_dance_style(title: str, artist: str) -> str:
    """Infer HUD dance animation style ('synth' | 'hype' | 'chill') from track metadata."""
    combined = f"{title} {artist}".lower()
    if any(k in combined for k in ("michael jackson", "weeknd", "daft punk", "synth", "blinding lights", "thriller")):
        return "synth"
    if any(k in combined for k in ("phonk", "eminem", "trap", "rock", "metal", "hype", "remix", "bass")):
        return "hype"
    return "chill"


def extract_dominant_accent_hex(image_bytes: bytes, fallback: str = "#38BDF8") -> tuple[bytes, str]:
    """Resize album art to 128x128 PNG and extract a vibrant, dark-UI-readable accent hex."""
    if not image_bytes:
        return b"", fallback
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        resized = img.resize((128, 128), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="PNG")
        png_bytes = buf.getvalue()

        small = np.asarray(resized.resize((24, 24), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
        pixels = small.reshape(-1, 3)
        best_score = -1.0
        best_rgb = (56, 189, 248)
        for r, g, b in pixels:
            h, s, v = colorsys.rgb_to_hsv(float(r), float(g), float(b))
            if v < 0.20 or v > 0.96:
                continue
            score = s * 1.6 + v * 0.4
            if score > best_score:
                best_score = score
                # Clamp value for dark-UI readability
                v_clamped = max(0.45, min(0.92, v))
                s_clamped = max(0.35, s)
                cr, cg, cb = colorsys.hsv_to_rgb(h, s_clamped, v_clamped)
                best_rgb = (int(cr * 255), int(cg * 255), int(cb * 255))
        return png_bytes, f"#{best_rgb[0]:02X}{best_rgb[1]:02X}{best_rgb[2]:02X}"
    except Exception:
        return b"", fallback


class MediaSessionMonitor(QObject):
    """Polls Windows media sessions every 1.5s and emits track, artwork, and timeline signals."""

    track_changed = Signal(str, str, str, str)  # title, artist, status ("PLAYING"|"PAUSED"|"STOPPED"), source_app
    artwork_ready = Signal(bytes, str)          # png_bytes, accent_hex
    timeline_updated = Signal(float, float)     # position_sec, duration_sec

    def __init__(self, poll_interval_sec: float = 1.5) -> None:
        super().__init__()
        self.poll_interval_sec = poll_interval_sec
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sig: tuple[str, str, str, str] = ("", "", "", "")
        self._current: dict[str, str] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._art_cache: dict[tuple[str, str], tuple[bytes, str]] = {}

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_worker, daemon=True, name="MediaMonitor")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def get_now_playing(self) -> dict[str, str] | None:
        return dict(self._current) if self._current else None

    def _run_worker(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._poll_loop())
        except Exception as exc:
            logger.debug("MediaMonitor loop exited: %s", exc)
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                info, art_tuple, timeline_tuple = await self._fetch_current_session_full()
                changed = self.process_session_info(info)
                if info and art_tuple is not None:
                    png_bytes, accent_hex = art_tuple
                    if changed or png_bytes:
                        self.artwork_ready.emit(png_bytes, accent_hex)
                elif changed and not info:
                    self.artwork_ready.emit(b"", "#38BDF8")
                if timeline_tuple is not None:
                    self.timeline_updated.emit(*timeline_tuple)
            except Exception as exc:
                logger.debug("Media poll error: %s", exc)
            await asyncio.sleep(self.poll_interval_sec)

    def process_session_info(self, info: dict[str, str] | None) -> bool:
        """Update state and emit track_changed if metadata or playback status changed."""
        if not info:
            sig = ("", "", "STOPPED", "")
            self._current = None
        else:
            sig = (
                info.get("title", ""),
                info.get("artist", ""),
                info.get("status", "STOPPED"),
                info.get("source_app", ""),
            )
            self._current = dict(info)

        if sig != self._last_sig:
            self._last_sig = sig
            self.track_changed.emit(*sig)
            return True
        return False

    async def _fetch_current_session_full(
        self,
    ) -> tuple[dict[str, str] | None, tuple[bytes, str] | None, tuple[float, float] | None]:
        if not IS_WINDOWS:
            return None, None, None
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
            )

            mgr = await Manager.request_async()
            sess = mgr.get_current_session()
            if sess is None:
                return None, None, (0.0, 0.0)

            pb = sess.get_playback_info()
            st_enum = pb.playback_status if pb else None
            if st_enum == Status.PLAYING:
                status_str = "PLAYING"
            elif st_enum == Status.PAUSED:
                status_str = "PAUSED"
            else:
                status_str = "STOPPED"

            props = await sess.try_get_media_properties_async()
            title = str(props.title or "").strip() if props else ""
            artist = str(props.artist or "").strip() if props else ""
            source_app = str(sess.source_app_user_model_id or "").strip()

            info = {
                "title": title,
                "artist": artist,
                "status": status_str,
                "source_app": source_app,
            }

            # Timeline extraction (graceful 0, 0 if unsupported)
            pos_sec, dur_sec = 0.0, 0.0
            try:
                tl = sess.get_timeline_properties()
                if tl is not None:
                    pos_sec = max(0.0, float(tl.position.total_seconds()))
                    dur_sec = max(0.0, float(tl.end_time.total_seconds()))
            except Exception:
                pass

            # Cached thumbnail extraction
            art_tuple: tuple[bytes, str] | None = None
            cache_key = (title, artist)
            if cache_key in self._art_cache:
                art_tuple = self._art_cache[cache_key]
            elif props is not None and getattr(props, "thumbnail", None) is not None:
                try:
                    from winrt.windows.storage.streams import DataReader

                    stream = await props.thumbnail.open_read_async()
                    size = int(stream.size)
                    if size > 0:
                        reader = DataReader(stream.get_input_stream_at(0))
                        await reader.load_async(size)
                        raw_buf = bytearray(size)
                        reader.read_bytes(raw_buf)
                        art_tuple = extract_dominant_accent_hex(bytes(raw_buf))
                        self._art_cache[cache_key] = art_tuple
                except Exception:
                    art_tuple = (b"", "#38BDF8")
                    self._art_cache[cache_key] = art_tuple

            return info, art_tuple, (pos_sec, dur_sec)
        except Exception:
            return None, None, None

    @staticmethod
    async def _fetch_current_session() -> dict[str, str] | None:
        if not IS_WINDOWS:
            return None
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
            )

            mgr = await Manager.request_async()
            sess = mgr.get_current_session()
            if sess is None:
                return None

            pb = sess.get_playback_info()
            st_enum = pb.playback_status if pb else None
            if st_enum == Status.PLAYING:
                status_str = "PLAYING"
            elif st_enum == Status.PAUSED:
                status_str = "PAUSED"
            else:
                status_str = "STOPPED"

            props = await sess.try_get_media_properties_async()
            title = str(props.title or "").strip() if props else ""
            artist = str(props.artist or "").strip() if props else ""
            source_app = str(sess.source_app_user_model_id or "").strip()
            return {
                "title": title,
                "artist": artist,
                "status": status_str,
                "source_app": source_app,
            }
        except Exception:
            return None

    @staticmethod
    def play_pause() -> bool:
        return send_hotkey(["media_play_pause"])

    @staticmethod
    def next_track() -> bool:
        return send_hotkey(["media_next_track"])

    @staticmethod
    def previous_track() -> bool:
        return send_hotkey(["media_prev_track"])

