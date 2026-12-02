"""Expressive 4-backend TTS Engine (Edge Neural, Kokoro DNA Blend, Local API, Windows SAPI)."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
import io
import logging
from pathlib import Path
import sys
import threading
from typing import Callable

import httpx
import numpy as np
import sounddevice as sd

from vibes.audio.prosody import ProsodyEngine
from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.audio.tts")

IS_WINDOWS = sys.platform == "win32"
SVS_FLAGS_ASYNC = 1
SVS_FPURGE_BEFORE_SPEAK = 2

KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx"
)
KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin"
)

PERSONA_DEFAULT_VOICES: dict[str, str] = {
    "karen": "af_bella",
    "edith": "af_sarah",
    "jarvis": "bm_george",
    "homie": "am_michael",
    "minimal": "af_bella",
}

PERSONA_KOKORO_BLENDS: dict[str, str] = {
    "karen": "af_heart:65,af_bella:35",
    "edith": "af_sarah:70,af_nicole:30",
    "jarvis": "bm_george:65,bm_lewis:35",
    "homie": "am_michael:60,am_puck:40",
    "minimal": "af_bella:100",
}

PERSONA_EDGE_VOICES: dict[str, str] = {
    "karen": "en-US-AvaMultilingualNeural",
    "edith": "en-US-EmmaMultilingualNeural",
    "jarvis": "en-GB-RyanNeural",
    "homie": "en-US-AndrewMultilingualNeural",
    "minimal": "en-US-AvaMultilingualNeural",
}


def get_kokoro_dir() -> Path:
    d = get_app_data_dir() / "models" / "kokoro"
    d.mkdir(parents=True, exist_ok=True)
    return d


def kokoro_models_exist(models_dir: Path | None = None) -> bool:
    d = models_dir or get_kokoro_dir()
    return (d / "kokoro-v1.0.onnx").exists() and (d / "voices-v1.0.bin").exists()


def download_kokoro_models(
    progress_cb: Callable[[str, int], None] | None = None,
    models_dir: Path | None = None,
) -> tuple[bool, str]:
    """Download kokoro-v1.0.onnx and voices-v1.0.bin into %APPDATA%\\Vibes\\models\\kokoro\\."""
    target_dir = models_dir or get_kokoro_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    files = [
        ("kokoro-v1.0.onnx", KOKORO_MODEL_URL),
        ("voices-v1.0.bin", KOKORO_VOICES_URL),
    ]
    try:
        with httpx.Client(
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=5.0),
            follow_redirects=True,
        ) as client:
            for idx, (fname, url) in enumerate(files):
                dest = target_dir / fname
                tmp = target_dir / f"{fname}.part"
                if dest.exists() and dest.stat().st_size > 1000:
                    if progress_cb:
                        progress_cb(f"{fname} ready", 50 * (idx + 1))
                    continue
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with tmp.open("wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            fh.write(chunk)
                            done += len(chunk)
                            if progress_cb and total > 0:
                                pct = int(((idx + (done / total)) / len(files)) * 100)
                                progress_cb(f"Downloading {fname}...", min(99, pct))
                tmp.replace(dest)
        if progress_cb:
            progress_cb("Kokoro Neural Voice ready", 100)
        return True, "Kokoro models downloaded"
    except Exception as exc:
        logger.warning("Kokoro model download failed: %s", exc)
        if progress_cb:
            progress_cb(f"Download failed: {exc}", 0)
        return False, f"Download failed: {exc}"


def apply_warmth_filter(samples: np.ndarray) -> np.ndarray:
    """Gentle 3-tap zero-phase de-harshing warmth filter for 24kHz audio."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size < 4:
        return arr
    kernel = np.array([0.14, 0.72, 0.14], dtype=np.float32)
    return np.convolve(arr, kernel, mode="same").astype(np.float32)


def decode_audio_bytes_to_float32(audio_bytes: bytes, fmt: str = "mp3", target_rate: int = 24000) -> tuple[np.ndarray, int]:
    """Decode MP3/WAV/OGG bytes in memory using PyAV (zero external binaries)."""
    import av

    container = av.open(io.BytesIO(audio_bytes), format=fmt)
    resampler = av.audio.resampler.AudioResampler(format="flt", layout="mono", rate=target_rate)
    chunks: list[np.ndarray] = []
    for frame in container.decode(audio=0):
        for resampled in resampler.resample(frame):
            arr = resampled.to_ndarray().reshape(-1).astype(np.float32)
            if arr.size > 0:
                chunks.append(arr)
    for resampled in resampler.resample(None):
        arr = resampled.to_ndarray().reshape(-1).astype(np.float32)
        if arr.size > 0:
            chunks.append(arr)
    if not chunks:
        return np.zeros(0, dtype=np.float32), target_rate
    return np.concatenate(chunks), target_rate


class OfflineTtsEngine:
    """4-backend expressive TTS engine with sentence streaming and instant barge-in."""

    def __init__(
        self,
        enabled: bool = False,
        engine: str = "auto",
        kokoro_voice: str = "af_bella",
        kokoro_blend: str = "",
        expressive_prosody: bool = True,
        local_api_url: str = "http://localhost:8000/v1/audio/speech",
        local_api_voice: str = "",
        local_api_ref_wav: str = "",
        rate: int = 1,
        volume: int = 85,
        max_chars: int = 280,
        models_dir: Path | None = None,
        on_mute_wake: Callable[[float], None] | None = None,
        on_speaking_changed: Callable[[bool], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.engine = engine
        self.kokoro_voice = kokoro_voice
        self.kokoro_blend = kokoro_blend
        self.expressive_prosody = expressive_prosody
        self.local_api_url = local_api_url
        self.local_api_voice = local_api_voice
        self.local_api_ref_wav = local_api_ref_wav
        self.rate = rate
        self.volume = volume
        self.max_chars = max_chars
        self.models_dir = models_dir or get_kokoro_dir()
        self._on_mute_wake = on_mute_wake
        self._on_speaking_changed = on_speaking_changed

        self.prosody = ProsodyEngine()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._is_speaking = False
        self._kokoro = None
        self._pocket_model = None

    @property
    def is_speaking(self) -> bool:
        return self._is_speaking

    def _get_kokoro(self):
        if self._kokoro is not None:
            return self._kokoro
        if not kokoro_models_exist(self.models_dir):
            return None
        try:
            from kokoro_onnx import Kokoro

            model_path = str(self.models_dir / "kokoro-v1.0.onnx")
            voices_path = str(self.models_dir / "voices-v1.0.bin")
            self._kokoro = Kokoro(model_path, voices_path)
            return self._kokoro
        except Exception as exc:
            logger.warning("Failed to load Kokoro ONNX, falling back: %s", exc)
            return None

    def resolve_kokoro_voice_vector(self, kokoro, persona: str = "karen", voice_override: str | None = None):
        """Return blended voice embedding array if possible, or fallback string voice ID."""
        blend_spec = self.kokoro_blend.strip() or PERSONA_KOKORO_BLENDS.get(persona, "")
        if voice_override and ":" in voice_override:
            blend_spec = voice_override
        pairs = self.prosody.parse_voice_blend(blend_spec)
        if len(pairs) >= 1 and hasattr(kokoro, "get_voice_style"):
            try:
                acc = None
                for v_name, weight in pairs:
                    vec = np.asarray(kokoro.get_voice_style(v_name), dtype=np.float32) * float(weight)
                    acc = vec if acc is None else (acc + vec)
                if acc is not None:
                    return acc
            except Exception as exc:
                logger.debug("Kokoro voice blend fallback to single voice: %s", exc)
        return voice_override or self.kokoro_voice or PERSONA_DEFAULT_VOICES.get(persona, "af_bella")

    def speak(
        self,
        text: str,
        force: bool = False,
        voice_override: str | None = None,
        persona: str = "karen",
        event_type: str = "",
        mood_override: str | None = None,
    ) -> None:
        if (not self.enabled and not force) or not text or not text.strip():
            return

        clean = self.prosody.humanize_text(text) if self.expressive_prosody else " ".join(text.replace("*", "").replace("`", "").split())
        if not clean:
            return
        if len(clean) > self.max_chars:
            clean = clean[: self.max_chars - 3] + "..."

        mood = mood_override or (self.prosody.classify_mood(clean, persona=persona, event_type=event_type) if self.expressive_prosody else "warm")
        chunks = self.prosody.split_sentences(clean) if self.expressive_prosody else [clean]
        if not chunks:
            chunks = [clean]

        self.stop()
        self._stop_event.clear()

        def _worker() -> None:
            self._is_speaking = True
            if self._on_speaking_changed:
                self._on_speaking_changed(True)
            try:
                self._speak_chunks(chunks, persona=persona, mood=mood, voice_override=voice_override)
            finally:
                self._is_speaking = False
                if self._on_speaking_changed:
                    self._on_speaking_changed(False)

        t = threading.Thread(target=_worker, daemon=True, name="VibesTTS")
        with self._lock:
            self._thread = t
        t.start()

    def _speak_chunks(self, chunks: list[str], persona: str, mood: str, voice_override: str | None) -> None:
        """Synthesize chunk N+1 in parallel while chunk N plays."""
        if len(chunks) == 1:
            audio_tuple = self._synthesize_chunk(chunks[0], persona=persona, mood=mood, voice_override=voice_override)
            if audio_tuple is not None:
                self._play_pcm(*audio_tuple)
            elif IS_WINDOWS:
                self._speak_sapi(chunks[0])
            return

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="TtsSynth") as pool:
            next_fut: Future | None = pool.submit(
                self._synthesize_chunk, chunks[0], persona, mood, voice_override
            )
            for idx in range(len(chunks)):
                if self._stop_event.is_set():
                    break
                cur_fut = next_fut
                if idx + 1 < len(chunks):
                    next_fut = pool.submit(
                        self._synthesize_chunk, chunks[idx + 1], persona, mood, voice_override
                    )
                else:
                    next_fut = None

                result = cur_fut.result() if cur_fut is not None else None
                if self._stop_event.is_set():
                    break
                if result is not None:
                    self._play_pcm(*result)
                elif IS_WINDOWS:
                    self._speak_sapi(chunks[idx])

    def _synthesize_chunk(
        self,
        text: str,
        persona: str,
        mood: str,
        voice_override: str | None,
    ) -> tuple[np.ndarray, int] | None:
        order = self._backend_order()
        for backend in order:
            if self._stop_event.is_set():
                return None
            if backend == "edge_neural":
                res = self._synth_edge_neural(text, persona=persona, mood=mood)
                if res is not None:
                    return res
            elif backend == "kokoro":
                res = self._synth_kokoro(text, persona=persona, mood=mood, voice_override=voice_override)
                if res is not None:
                    return res
            elif backend == "local_api":
                res = self._synth_local_api(text)
                if res is not None:
                    return res
            elif backend == "sapi":
                return None
        return None

    def _backend_order(self) -> list[str]:
        eng = (self.engine or "auto").lower()
        if eng == "auto":
            return ["edge_neural", "kokoro", "sapi"]
        if eng == "edge_neural":
            return ["edge_neural", "kokoro", "sapi"]
        if eng == "kokoro":
            return ["kokoro", "sapi"]
        if eng == "local_api":
            return ["local_api", "kokoro", "sapi"]
        return ["sapi"]

    def _synth_edge_neural(self, text: str, persona: str, mood: str) -> tuple[np.ndarray, int] | None:
        try:
            import edge_tts

            voice = PERSONA_EDGE_VOICES.get(persona, "en-US-AvaMultilingualNeural")
            rate_str, pitch_str = self.prosody.edge_prosody_params(mood)

            async def _fetch() -> bytes:
                comm = edge_tts.Communicate(text, voice, rate=rate_str, pitch=pitch_str)
                buf = bytearray()
                async for msg in comm.stream():
                    if self._stop_event.is_set():
                        break
                    if msg.get("type") == "audio":
                        buf.extend(msg["data"])
                return bytes(buf)

            async def _run_with_timeout() -> bytes:
                return await asyncio.wait_for(_fetch(), timeout=2.5)

            mp3_bytes = asyncio.run(_run_with_timeout())
            if not mp3_bytes or self._stop_event.is_set():
                return None
            pcm, sr = decode_audio_bytes_to_float32(mp3_bytes, fmt="mp3", target_rate=24000)
            if pcm.size == 0:
                return None
            return pcm, sr
        except Exception as exc:
            logger.debug("Edge Neural TTS unavailable/timed out (%s), falling back", exc)
            return None

    def _synth_kokoro(
        self,
        text: str,
        persona: str,
        mood: str,
        voice_override: str | None,
    ) -> tuple[np.ndarray, int] | None:
        kokoro = self._get_kokoro()
        if kokoro is None:
            return None
        try:
            spoken = self.prosody.enrich_short_utterance(text) if self.expressive_prosody else text
            speed = self.prosody.kokoro_mood_speed(mood, self.rate) if self.expressive_prosody else max(0.75, min(1.35, 1.0 + (self.rate * 0.06)))
            voice_arg = self.resolve_kokoro_voice_vector(kokoro, persona=persona, voice_override=voice_override)
            samples, sample_rate = kokoro.create(spoken, voice=voice_arg, speed=speed, lang="en-us")
            if self._stop_event.is_set():
                return None
            audio = apply_warmth_filter(samples)
            return audio, int(sample_rate)
        except Exception as exc:
            logger.warning("Kokoro synthesis failed, falling back: %s", exc)
            return None

    def _synth_local_api(self, text: str) -> tuple[np.ndarray, int] | None:
        # Optional lazy pocket_tts local library if installed and no HTTP server needed
        if self.local_api_url.startswith("pocket://"):
            try:
                import pocket_tts  # type: ignore

                if self._pocket_model is None:
                    self._pocket_model = pocket_tts.TTSModel.load_model()
                audio = self._pocket_model.generate_audio(text, ref_wav=self.local_api_ref_wav or None)
                return np.asarray(audio, dtype=np.float32), 24000
            except Exception as exc:
                logger.debug("pocket_tts unavailable: %s", exc)
                return None

        try:
            payload = {
                "model": "tts-1",
                "input": text,
                "voice": self.local_api_voice or "alloy",
                "response_format": "wav",
            }
            if self.local_api_ref_wav:
                payload["ref_wav"] = self.local_api_ref_wav
            with httpx.Client(timeout=httpx.Timeout(connect=1.5, read=6.0, write=2.0, pool=2.0)) as client:
                resp = client.post(self.local_api_url, json=payload)
                resp.raise_for_status()
                pcm, sr = decode_audio_bytes_to_float32(resp.content, fmt="wav", target_rate=24000)
                return (pcm, sr) if pcm.size > 0 else None
        except Exception as exc:
            logger.debug("Local speech API failed (%s), falling back", exc)
            return None

    def _play_pcm(self, samples: np.ndarray, sample_rate: int) -> None:
        if self._stop_event.is_set() or samples.size == 0:
            return
        audio = np.asarray(samples, dtype=np.float32) * max(0.0, min(1.0, self.volume / 100.0))
        duration_sec = len(audio) / float(sample_rate)
        if self._on_mute_wake:
            self._on_mute_wake(duration_sec + 0.35)
        sd.play(audio, samplerate=sample_rate, blocking=False)
        deadline = threading.Event()
        elapsed = 0.0
        while not self._stop_event.is_set() and elapsed < duration_sec + 0.08:
            deadline.wait(0.04)
            elapsed += 0.04
        if self._stop_event.is_set():
            sd.stop()

    def _speak_sapi(self, text: str) -> None:
        if self._on_mute_wake:
            est_sec = max(1.0, len(text) / 14.0) + 0.35
            self._on_mute_wake(est_sec)
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            voice = win32com.client.Dispatch("SAPI.SpVoice")
            voice.Rate = max(-10, min(10, int(self.rate)))
            voice.Volume = max(0, min(100, int(self.volume)))
            voice.Speak(text, SVS_FLAGS_ASYNC | SVS_FPURGE_BEFORE_SPEAK)
            while not self._stop_event.is_set():
                if voice.WaitUntilDone(100):
                    break
            if self._stop_event.is_set():
                voice.Speak("", SVS_FLAGS_ASYNC | SVS_FPURGE_BEFORE_SPEAK)
        except Exception as exc:
            logger.debug("SAPI TTS failed: %s", exc)
        finally:
            pythoncom.CoUninitialize()

    def stop(self) -> None:
        self._stop_event.set()
        try:
            sd.stop()
        except Exception:
            pass
