"""Comprehensive v8.3 ('Now Island, Snappy Voice & Daily-Driver Core') test suite."""

from __future__ import annotations

import io
import os
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

from vibes import APP_VERSION
from vibes.actions.git_backup import audit_git_backup, is_forbidden_backup_path
from vibes.bridge.companion_sync import CompanionSyncManager
from vibes.bridge.server import create_bridge_app
from vibes.config import VibesConfig, get_app_data_dir
from vibes.models import VibesMode
from vibes.overlay.liquid_island import LiquidIslandController, compute_island_geometry_target
from vibes.registry.catalog import FeatureCatalog
from vibes.router.fast_path import FastPathRouter
from vibes.system.drive_guard import DriveGuard
from vibes.system.vram_guard import VramMemoryGuard
from vibes.vision.snip_solver import SnipSolver
from vibes.voice.live_captions import LiveCaptionEngine
from vibes.voice.recorder import AudioHub, SAMPLE_RATE
from vibes.voice.stt_local import LocalWhisperEngine
from vibes.voice.wake_word import HandsFreeListener, WAKE_FRAME_SAMPLES
from vibes.windows_control.app_mixer import AppAudioMixer, resolve_app_process_candidates
from vibes.windows_control.window_magic import clamp_opacity_pct, compute_split_rects


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_liquid_now_island_4_tabs_geometry_and_satellite():
    _ensure_qapp()

    g_compact = compute_island_geometry_target("compact", has_secondary=False, now_bar=True)
    assert (g_compact.width, g_compact.height) == (160, 34)

    g_live = compute_island_geometry_target("live", has_secondary=True, now_bar=True)
    assert (g_live.width, g_live.height) == (280, 38)
    assert g_live.has_satellite is True
    assert g_live.total_width == 280 + 8 + 38

    g_exp = compute_island_geometry_target("expanded", now_bar=True)
    assert (g_exp.width, g_exp.height, g_exp.radius) == (420, 184, 28)

    island = LiquidIslandController()
    assert island.TAB_NAMES == ("Media", "Quick", "Shelf", "Pulse")
    assert len(island._deck_buttons) == 6
    island.set_active_tab(3)
    assert island._stack.currentIndex() == 3

    island.set_timeline(125.0, 250.0)
    assert island._lbl_time.text() == "2:05 / 4:10"
    assert island._media_progress.value() == 500

    spared = []
    island.update_telemetry(
        cpu_pct=34,
        ram_pct=52,
        vram_pct=41,
        disk_free_gb=84.2,
        bridge_linked=True,
        active_timers=[{"label": "Death Note: chrome.exe", "cancel_cb": lambda: spared.append("chrome")}],
    )
    assert "CPU 34%" in island._lbl_pulse_cpu.text()
    assert "RAM 52%" in island._lbl_pulse_ram.text()
    assert "VRAM 41%" in island._lbl_pulse_vram.text()
    assert "C: 84.2 GB" in island._lbl_pulse_disk.text()
    assert "Linked" in island._lbl_bridge_badge.text()
    assert "Death Note: chrome.exe" in island._lbl_pulse_timer.text()
    assert island._btn_spare_timer.isVisibleTo(island._stack)
    island._on_spare_clicked()
    assert spared == ["chrome"]

    # None VRAM displays VRAM N/A cleanly and Standalone badge when unlinked
    island.update_telemetry(
        cpu_pct=12,
        ram_pct=40,
        vram_pct=None,
        disk_free_gb=120.5,
        bridge_linked=False,
        active_timers=[],
    )
    assert island._lbl_pulse_vram.text() == "VRAM N/A"
    assert island._lbl_bridge_badge.text() == "Standalone"
    assert island._lbl_pulse_timer.text() == "No active countdown"

    island.set_active_app_mix("Spotify", 65, False)
    assert island._slider_app_vol.value() == 65
    island.set_live_captions_active(True)
    assert island._island_mode == "live"
    island.close()


def test_two_phase_wake_vad_pause_chime_spike_and_silence_timeout():
    hub = AudioHub()
    silence_frame = np.zeros(WAKE_FRAME_SAMPLES, dtype=np.float32)
    speech_frame = np.full(WAKE_FRAME_SAMPLES, 0.08, dtype=np.float32)

    # 1) 1.5s pause before speech -> MUST succeed and emit utterance after trailing silence
    utterances: list[np.ndarray] = []
    no_speech_calls: list[bool] = []
    listener = HandsFreeListener(
        audio_hub=hub,
        post_wake_discard_ms=250,
        initial_speech_wait_sec=4.5,
        speech_confirm_ms=180,
        trailing_silence_sec=1.6,
        max_command_sec=15.0,
        on_utterance=lambda audio, _fu: utterances.append(audio),
        on_no_speech=lambda: no_speech_calls.append(True),
    )
    listener._enabled = True

    t = 100.0
    # Feed idle ambient frames
    for _ in range(5):
        listener._process_80ms_frame(silence_frame, now_ts=t)
        t += 0.08

    listener.trigger_wake_capture(now_ts=t)
    # 0..0.32s discard + 1.5s user pause before speaking
    for _ in range(23):
        t += 0.08
        listener._process_80ms_frame(silence_frame, now_ts=t)
    assert listener.is_capturing is True
    assert listener._speech_detected is False

    # User speaks for 0.8s (10 frames * 80ms)
    for _ in range(10):
        t += 0.08
        listener._process_80ms_frame(speech_frame, now_ts=t)
    assert listener._speech_detected is True

    # Trailing silence 1.76s (22 frames * 80ms >= 1.6s) -> finalize
    for _ in range(22):
        t += 0.08
        listener._process_80ms_frame(silence_frame, now_ts=t)
    time.sleep(0.05)
    assert len(utterances) == 1
    assert len(no_speech_calls) == 0

    # 2) 100ms chime spike (1 frame = 80ms) -> rejected; 4.6s pure silence -> clean cancel
    utterances.clear()
    no_speech_calls.clear()
    t = 200.0
    listener.trigger_wake_capture(now_ts=t)
    t += 0.32
    listener._process_80ms_frame(speech_frame, now_ts=t)  # single 80ms spike
    assert listener._speech_detected is False
    # Continue silence past 4.5s initial_speech_wait_sec
    for _ in range(60):
        t += 0.08
        listener._process_80ms_frame(silence_frame, now_ts=t)
    time.sleep(0.05)
    assert len(utterances) == 0
    assert len(no_speech_calls) == 1
    assert listener.is_capturing is False


def test_vram_guard_cpu_fallback_uses_base_en_int8():
    loaded_calls: list[tuple[str, dict]] = []

    class _FakeWhisper:
        def __init__(self, model_name, **kwargs):
            loaded_calls.append((model_name, kwargs))

    eng = LocalWhisperEngine(
        model_name="small.en",
        cpu_fallback_model="base.en",
        cpu_threads=6,
    )

    guard = VramMemoryGuard(
        enabled=True,
        vram_threshold_pct=82.0,
        on_pressure_enter=lambda _r: eng.shift_to_cpu_fallback(),
    )
    with patch("faster_whisper.WhisperModel", _FakeWhisper):
        assert guard.evaluate_pressure(vram_pct=90.0, ram_pct=50.0) is True
    assert loaded_calls
    model_used, kw = loaded_calls[-1]
    assert model_used == "base.en"
    assert kw["device"] == "cpu"
    assert kw["compute_type"] == "int8"
    assert kw["cpu_threads"] == 6


def test_snip_solver_ocr_and_local_vlm_payload():
    img = Image.new("RGB", (120, 60), color=(15, 25, 40))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    fake_ocr = MagicMock()
    fake_ocr.extract_from_pil.return_value = {"text": "x^2 + 2x + 1 = 0"}

    captured_json = {}

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "Factor as (x + 1)^2 = 0, so x = -1."}}]}

    class _FakeClient:
        def __init__(self, timeout=12.0):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json):
            captured_json["url"] = url
            captured_json["json"] = json
            return _FakeResp()

    solver = SnipSolver(ocr_engine=fake_ocr)
    with patch("httpx.Client", _FakeClient):
        res = solver.solve_image(png_bytes, local_vlm_url="http://127.0.0.1:1234", local_vlm_model="qwen2.5-vl")
    assert res.source == "local_vlm"
    assert "(x + 1)^2 = 0" in res.answer
    assert res.ocr_text == "x^2 + 2x + 1 = 0"
    assert captured_json["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert "x^2 + 2x + 1 = 0" in captured_json["json"]["messages"][0]["content"][0]["text"]


def test_live_caption_engine_rolling_window_and_summary():
    eng = LiveCaptionEngine(retention_sec=900.0)
    now = 10000.0
    eng.add_segment("Old lecture intro", timestamp=now - 1000.0)  # > 15m ago -> pruned
    eng.add_segment("Neural networks learn weights via backprop.", timestamp=now - 60.0)
    eng.add_segment("Gradient descent minimizes loss.", timestamp=now - 10.0)

    recent = eng.recent_lines(2)
    assert len(recent) == 2
    assert "Old lecture intro" not in eng.get_transcript(minutes=15.0, now_ts=now)

    summary = eng.summarize_recent(minutes=2.0, now_ts=now)
    assert "backprop" in summary and "Gradient descent" in summary


def test_app_audio_mixer_alias_and_auto_duck_restore():
    assert "msedge.exe" in resolve_app_process_candidates("edge")
    assert "chrome.exe" in resolve_app_process_candidates("browser")

    class _FakeVol:
        def __init__(self, vol: float, muted: int = 0):
            self.vol = vol
            self.muted = muted

        def GetMasterVolume(self):
            return self.vol

        def SetMasterVolume(self, v, _ctx):
            self.vol = float(v)

        def GetMute(self):
            return self.muted

        def SetMute(self, m, _ctx):
            self.muted = int(m)

    s_spotify = SimpleNamespace(process_name="spotify.exe", pid=1111, SimpleAudioVolume=_FakeVol(0.80))
    s_edge = SimpleNamespace(process_name="msedge.exe", pid=2222, SimpleAudioVolume=_FakeVol(0.50))

    mixer = AppAudioMixer(session_provider=lambda: [s_spotify, s_edge])
    ok, _ = mixer.set_app_volume("edge", 70)
    assert ok is True
    assert abs(s_edge.SimpleAudioVolume.vol - 0.70) < 1e-6

    ducked = mixer.duck_for_voice(0.22)
    assert ducked == 2
    assert abs(s_spotify.SimpleAudioVolume.vol - 0.22) < 1e-6
    assert abs(s_edge.SimpleAudioVolume.vol - 0.22) < 1e-6

    restored = mixer.restore_duck()
    assert restored == 2
    assert abs(s_spotify.SimpleAudioVolume.vol - 0.80) < 1e-6
    assert abs(s_edge.SimpleAudioVolume.vol - 0.70) < 1e-6


def test_window_magic_opacity_clamp_and_split_rects():
    assert clamp_opacity_pct(10) == 35
    assert clamp_opacity_pct(72) == 72
    assert clamp_opacity_pct(150) == 100

    left, right = compute_split_rects((0, 0, 1920, 1040))
    assert left == (0, 0, 960, 1040)
    assert right == (960, 0, 960, 1040)


def test_bridge_v2_sync_api_routes_and_auth():
    sync = CompanionSyncManager()
    dispatched: list[tuple[str, bool]] = []
    app = create_bridge_app(
        auth_token="secret83",
        on_command_v2=lambda text, spk: (dispatched.append((text, spk)), {"intent": "ACTION", "reply": f"Ran {text}"})[1],
        get_status=lambda: {"persona": "edith", "c_drive_free_gb": 55.5},
        sync_manager=sync,
    )
    client = TestClient(app)

    # Unauthorized blocked
    assert client.get("/api/status").status_code == 401

    hdr = {"Authorization": "Bearer secret83"}
    r_stat = client.get("/api/status", headers=hdr)
    assert r_stat.status_code == 200
    body = r_stat.json()
    assert body["version"] == APP_VERSION
    assert body["persona"] == "edith"
    assert body["companion_connected"] is True

    r_cmd = client.post("/api/command", headers=hdr, json={"text": "pin this window", "speak_on_pc": False})
    assert r_cmd.status_code == 200
    assert r_cmd.json()["reply"] == "Ran pin this window"
    assert dispatched == [("pin this window", False)]

    # Clipboard 256 KB cap check
    too_big = "x" * (262145)
    assert client.post("/api/clipboard", headers=hdr, json={"text": too_big}).status_code == 413

    # Notes sync timestamp merge without clobbering newer edits
    r_n1 = client.post(
        "/api/notes/sync",
        headers=hdr,
        json={"notes": [{"id": "n1", "title": "Plan", "content": "Newer note", "updated_at": 200.0}]},
    )
    assert r_n1.json()["accepted"] == 1
    r_n2 = client.post(
        "/api/notes/sync",
        headers=hdr,
        json={"notes": [{"id": "n1", "title": "Plan", "content": "Stale note", "updated_at": 100.0}]},
    )
    assert r_n2.json()["skipped_older"] == 1
    r_get_notes = client.get("/api/notes/sync", headers=hdr)
    assert r_get_notes.json()["notes"][0]["content"] == "Newer note"


def test_drive_guard_relocatable_data_dir_and_git_backup_blocker(tmp_path: Path, monkeypatch):
    custom_dir = tmp_path / "CustomVibesData"
    monkeypatch.setenv("VIBES_DATA_DIR", str(custom_dir))
    assert get_app_data_dir() == custom_dir
    assert custom_dir.exists()

    alerts: list[float] = []
    dg = DriveGuard(low_disk_gb=8.0, cooldown_sec=1800.0, on_low_disk=alerts.append)
    assert dg.evaluate_free_gb(12.0, now_ts=100.0) is False
    assert dg.evaluate_free_gb(6.5, now_ts=200.0) is True
    assert dg.evaluate_free_gb(6.0, now_ts=300.0) is False  # 30m cooldown active
    assert alerts == [6.5]

    assert is_forbidden_backup_path(".env") is not None
    assert is_forbidden_backup_path("config.json") is not None
    assert is_forbidden_backup_path("data/notes.db") is not None
    assert is_forbidden_backup_path(".venv/Scripts/python.exe") is not None
    assert is_forbidden_backup_path("weights.bin", file_size_bytes=30 * 1024 * 1024) is not None
    assert is_forbidden_backup_path("vibes/main.py", file_size_bytes=12000) is None

    # Repo missing .gitignore -> blocked
    empty_repo = tmp_path / "repo"
    empty_repo.mkdir()
    audit = audit_git_backup(empty_repo)
    assert audit.ok is False


def test_fast_path_v8_3_routes_and_feature_catalog():
    router = FastPathRouter()
    for phrase in (
        "snip to solve",
        "live captions on",
        "live captions off",
        "summarize the last 3 minutes",
        "solo this app",
        "unmute all apps",
        "snap left",
        "ghost opacity 70",
        "sync clipboard to phone",
        "check disk space",
        "clean temp files",
        "backup vibes to github",
    ):
        res = router.route(phrase, VibesMode.AUTO)
        assert res is not None and res.actions, f"FastPath missed v8.3 phrase: {phrase}"

    cat = FeatureCatalog()
    for fid in (
        "liquid_now_island",
        "snip_to_solve",
        "live_captions",
        "app_audio_mixer",
        "window_pin_ghost",
        "android_bridge_v2",
        "drive_guard_backup",
    ):
        assert cat.get(fid) is not None
