"""Unit tests for Vibes v8.4 Obsidian Polish & Zero-Bloat Optimization."""

from __future__ import annotations

from pathlib import Path
import time

import numpy as np

from vibes.config import VibesConfig
from vibes.orchestrator import VibesOrchestrator
from vibes.vision.camera_hub import CameraHub, is_foreground_fullscreen
from vibes.voice.stt_api import ApiWhisperEngine


def test_api_whisper_reuses_persistent_http_session_and_in_memory_wav(monkeypatch, tmp_path: Path):
    created_clients = 0
    closed_clients = 0
    posted: list[dict] = []

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": "ok"}

    class FakeClient:
        def __init__(self, **_kw):
            nonlocal created_clients
            created_clients += 1
            self.is_closed = False

        def post(self, _url, **kwargs):
            posted.append(kwargs)
            return FakeResp()

        def close(self):
            nonlocal closed_clients
            self.is_closed = True
            closed_clients += 1

    monkeypatch.setattr("httpx.Client", FakeClient)
    monkeypatch.chdir(tmp_path)

    eng = ApiWhisperEngine(api_key="test-key")
    audio = np.ones(16000, dtype=np.float32) * 0.05
    assert eng.transcribe(audio, 16000) == "ok"
    assert eng.transcribe(audio, 16000) == "ok"
    assert created_clients == 1
    assert len(posted) == 2
    assert list(tmp_path.glob("*.wav")) == []

    eng.close()
    assert closed_clients == 1


def test_camera_hub_shared_capture_fullscreen_pause_and_release():
    opened_count = 0
    released_count = 0
    fullscreen_state = [False]

    class FakeCap:
        def isOpened(self):
            return True

        def read(self):
            return True, np.zeros((8, 8, 3), dtype=np.uint8)

        def release(self):
            nonlocal released_count
            released_count += 1

    def fake_factory(_idx: int):
        nonlocal opened_count
        opened_count += 1
        return FakeCap()

    hub = CameraHub(
        fps=30.0,
        capture_factory=fake_factory,
        fullscreen_fn=lambda: fullscreen_state[0],
    )
    assert hub.subscribe("suit_sentry") is True
    assert hub.subscribe("air_gestures") is True
    assert hub.consumer_count == 2

    deadline = time.monotonic() + 2.0
    while hub.get_latest_frame() is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert hub.get_latest_frame() is not None
    assert opened_count == 1

    # Fullscreen pauses capture and releases webcam
    fullscreen_state[0] = True
    deadline = time.monotonic() + 2.0
    while not hub.is_paused_fullscreen and time.monotonic() < deadline:
        time.sleep(0.02)
    assert hub.is_paused_fullscreen is True
    assert released_count >= 1

    hub.unsubscribe("suit_sentry")
    assert hub.consumer_count == 1
    hub.unsubscribe("air_gestures")
    assert hub.consumer_count == 0
    assert is_foreground_fullscreen() in (True, False)


def test_orchestrator_idempotent_shutdown(monkeypatch):
    cfg = VibesConfig()
    orch = VibesOrchestrator(cfg)

    mixer_calls = 0
    opacity_calls = 0

    def fake_restore_all():
        nonlocal mixer_calls
        mixer_calls += 1
        return 0

    def fake_restore_opacity():
        nonlocal opacity_calls
        opacity_calls += 1

    monkeypatch.setattr(orch.app_mixer, "restore_all", fake_restore_all)
    monkeypatch.setattr("vibes.orchestrator.restore_all_opacity", fake_restore_opacity)

    orch.shutdown()
    orch.shutdown()
    assert mixer_calls == 1
    assert opacity_calls == 1


def test_gitignore_excludes_models_envs_and_configs():
    gi = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    for pattern in ("*.pt", "*.onnx", "*.task", ".venv/", "config.json"):
        assert pattern in gi

