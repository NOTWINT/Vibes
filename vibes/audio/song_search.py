"""Song Search & Identification Engine (Shazam-style audio + iTunes Search + Lyrics/SMTC)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import importlib.util
import io
import logging
from typing import Any
from urllib.parse import quote_plus
import wave

import httpx
import numpy as np

logger = logging.getLogger("vibes.audio.song_search")


@dataclass
class SongMatch:
    title: str
    artist: str
    album: str = ""
    artwork_url: str = ""
    track_url: str = ""
    youtube_search_url: str = ""
    source: str = "itunes"  # "shazam" | "itunes" | "smtc" | "llm_lyrics"

    def to_markdown(self) -> str:
        yt_url = self.youtube_search_url or (
            f"https://music.youtube.com/search?q={quote_plus(f'{self.title} {self.artist}')}"
        )
        lines = [
            f"### 🎵 {self.title}",
            f"**Artist:** {self.artist}",
        ]
        if self.album:
            lines.append(f"**Album:** {self.album}")
        lines.append(f"**Matched via:** `{self.source}`")
        links = [f"[Search on YouTube Music]({yt_url})"]
        if self.track_url:
            links.append(f"[Apple Music]({self.track_url})")
        lines.append(" • ".join(links))
        return "\n\n".join(lines)


def encode_pcm_to_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode float32 [-1, 1] mono/stereo numpy array to in-memory PCM16 WAV bytes."""
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 2:
        arr = np.mean(arr, axis=1)
    pcm16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


class SongSearchEngine:
    """Identifies songs from live audio (WASAPI/mic), lyrics, or text queries."""

    ITUNES_SEARCH_URL = "https://itunes.apple.com/search"

    def search_itunes(self, query: str, limit: int = 5, timeout_sec: float = 8.0) -> list[SongMatch]:
        q = (query or "").strip()
        if not q:
            return []
        try:
            with httpx.Client(timeout=timeout_sec) as client:
                resp = client.get(
                    self.ITUNES_SEARCH_URL,
                    params={"term": q, "media": "music", "entity": "song", "limit": limit},
                )
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:
            logger.debug("iTunes song search failed: %s", exc)
            return []

        matches: list[SongMatch] = []
        for item in data.get("results", []):
            title = str(item.get("trackName") or "").strip()
            artist = str(item.get("artistName") or "").strip()
            if not title or not artist:
                continue
            matches.append(
                SongMatch(
                    title=title,
                    artist=artist,
                    album=str(item.get("collectionName") or "").strip(),
                    artwork_url=str(item.get("artworkUrl100") or "").strip(),
                    track_url=str(item.get("trackViewUrl") or "").strip(),
                    youtube_search_url=f"https://music.youtube.com/search?q={quote_plus(f'{title} {artist}')}",
                    source="itunes",
                )
            )
        return matches

    def recognize_audio_shazam(self, audio: np.ndarray, sample_rate: int = 16000) -> SongMatch | None:
        """Use optional shazamio fingerprint recognition if installed."""
        if audio is None or np.asarray(audio).size < int(sample_rate * 1.5):
            return None
        if importlib.util.find_spec("shazamio") is None:
            return None
        try:
            from shazamio import Shazam  # type: ignore[import-not-found]

            wav_bytes = encode_pcm_to_wav_bytes(audio, sample_rate=sample_rate)

            async def _rec():
                shazam = Shazam()
                return await shazam.recognize(wav_bytes)

            res = asyncio.run(_rec())
            track = (res or {}).get("track") or {}
            title = str(track.get("title") or "").strip()
            artist = str(track.get("subtitle") or "").strip()
            if title and artist:
                return SongMatch(
                    title=title,
                    artist=artist,
                    album=str(
                        next(
                            (
                                m.get("text", "")
                                for s in track.get("sections", [])
                                for m in s.get("metadata", [])
                                if m.get("title") == "Album"
                            ),
                            "",
                        )
                    ),
                    track_url=str(track.get("url") or ""),
                    source="shazam",
                )
        except Exception as exc:
            logger.debug("shazamio recognition skipped/failed: %s", exc)
        return None

    def identify_from_lyrics_or_query(
        self,
        text_query: str,
        smart_router: Any = None,
    ) -> list[SongMatch]:
        """Identify a song from spoken lyrics or a title/artist query."""
        q = (text_query or "").strip()
        if not q:
            return []

        # 1. Direct iTunes search first
        direct = self.search_itunes(q, limit=5)
        if direct:
            return direct

        # 2. If SmartRouter is available, ask it to infer "Title - Artist" from partial lyrics
        if smart_router is not None and hasattr(smart_router, "route"):
            try:
                r = smart_router.route(
                    "Identify the exact song title and artist from these lyrics or description. "
                    "Reply ONLY with 'Title - Artist' on one line, or 'UNKNOWN'.\n"
                    f"Lyrics/Query: {q}"
                )
                ans = str(getattr(r, "answer", "") or "").strip()
                if ans and "UNKNOWN" not in ans.upper() and "-" in ans:
                    refined = self.search_itunes(ans, limit=3)
                    if refined:
                        return refined
                    parts = [p.strip() for p in ans.split("-", 1)]
                    if len(parts) == 2 and parts[0] and parts[1]:
                        return [SongMatch(title=parts[0], artist=parts[1], source="llm_lyrics")]
            except Exception as exc:
                logger.debug("LLM lyrics fallback failed: %s", exc)
        return []

    def identify_from_audio(
        self,
        audio: np.ndarray,
        sample_rate: int = 16000,
        stt_engine: Any = None,
        smart_router: Any = None,
        media_monitor: Any = None,
    ) -> tuple[list[SongMatch], str]:
        """Identify a playing/hummed song from audio -> Shazam -> SMTC -> Whisper lyrics + iTunes."""
        # 1. Shazam audio fingerprint (if shazamio installed)
        shaz = self.recognize_audio_shazam(audio, sample_rate=sample_rate)
        if shaz is not None:
            return [shaz], ""

        # 2. Transcribe audio snippet via Whisper to catch lyrics/singing
        transcript = ""
        if stt_engine is not None and audio is not None and np.asarray(audio).size >= int(sample_rate * 0.5):
            try:
                transcript = str(stt_engine.transcribe(np.asarray(audio, dtype=np.float32), sample_rate) or "").strip()
            except Exception as exc:
                logger.debug("Song search STT failed: %s", exc)

        if transcript:
            matches = self.identify_from_lyrics_or_query(transcript, smart_router=smart_router)
            if matches:
                return matches, transcript

        # 3. Check active Windows SMTC media session as fallback
        if media_monitor is not None:
            try:
                np_info = media_monitor.get_now_playing() or {}
                title = str(np_info.get("title") or "").strip()
                artist = str(np_info.get("artist") or "").strip()
                if title:
                    return [
                        SongMatch(
                            title=title,
                            artist=artist or "Unknown Artist",
                            source="smtc",
                        )
                    ], transcript
            except Exception:
                pass

        return [], transcript

