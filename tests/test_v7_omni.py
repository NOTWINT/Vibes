"""Comprehensive unit tests for Vibes v7.0 ('Omni-Sensory & MCP Edition')."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image

from vibes.actions.automations import AutomationEngine
from vibes.actions.obs_controller import compute_obs_v5_auth
from vibes.knowledge.rag_index import LocalKnowledgeBase
from vibes.mcp.hub import McpClientHub, classify_tool_safety
from vibes.models import ActionType, AutomationRule, VibesMode
from vibes.persona.game_mode import GameModeController, is_fullscreen_game
from vibes.router.fast_path import FastPathRouter
from vibes.vision.gestures import AirGestureController, classify_hand_gesture
from vibes.vision.rewind import ScreenRewindManager, is_privacy_blocked
from vibes.voice.system_audio import SystemAudioListener, downmix_and_resample


def test_system_audio_resample_ring_buffer_tts_mute_and_fast_path():
    # Stereo 48kHz -> mono 16kHz
    stereo_48k = np.ones((48000, 2), dtype=np.float32) * 0.25
    mono_16k = downmix_and_resample(stereo_48k.reshape(-1), src_rate=48000, channels=2, target_rate=16000)
    assert mono_16k.shape == (16000,)
    assert abs(float(np.mean(mono_16k)) - 0.25) < 0.01

    speaking = [False]
    ears = SystemAudioListener(is_tts_speaking_fn=lambda: speaking[0])

    # TTS mute gate blocks ingestion
    speaking[0] = True
    assert ears.ingest_chunk(np.ones(16000, dtype=np.float32)) is False
    assert ears.buffer_seconds() == 0

    # Ring buffer caps at 120s
    speaking[0] = False
    for i in range(130):
        assert ears.ingest_chunk(np.full(16000, float(i), dtype=np.float32)) is True
    assert ears.buffer_seconds() == 120
    recent = ears.get_recent_audio(seconds=15)
    assert recent.size == 15 * 16000
    assert abs(float(recent[-1]) - 129.0) < 1e-4

    # FastPath routing
    fp = FastPathRouter()
    r1 = fp.route("what did they just say", VibesMode.AUTO)
    r2 = fp.route("take notes on this video", VibesMode.AUTO)
    r3 = fp.route("explain the last 2 minutes", VibesMode.AUTO)
    assert r1 and r1.actions[0].type == ActionType.SYSTEM_AUDIO_RECAP and r1.actions[0].args["seconds"] == 60
    assert r2 and r2.actions[0].type == ActionType.AUDIO_NOTES_START
    assert r3 and r3.actions[0].type == ActionType.SYSTEM_AUDIO_RECAP and r3.actions[0].args["seconds"] == 120


def test_mcp_hub_config_safety_gate_and_isolation(tmp_path: Path):
    cfg_path = tmp_path / "mcp_servers.json"
    hub = McpClientHub(config_path=cfg_path)
    hub.ensure_config_template()
    assert cfg_path.exists()
    assert json.loads(cfg_path.read_text(encoding="utf-8"))["servers"] == {}

    # Read-only vs Write classification
    assert classify_tool_safety("get_weather") == "READ_ONLY"
    assert classify_tool_safety("list_issues") == "READ_ONLY"
    assert classify_tool_safety("search_docs") == "READ_ONLY"
    assert classify_tool_safety("create_issue") == "WRITE"
    assert classify_tool_safety("delete_file") == "WRITE"

    # Write tool requires confirmation gate
    ok_no_gate, msg_no_gate = hub.call_tool("srv", "create_issue", {"title": "x"}, confirm_fn=None)
    assert ok_no_gate is False and "confirmation" in msg_no_gate.lower()

    confirm_calls = []
    ok_declined, msg_declined = hub.call_tool(
        "srv",
        "delete_file",
        {"path": "a.txt"},
        confirm_fn=lambda t, d: (confirm_calls.append((t, d)), False)[1],
    )
    assert ok_declined is False and len(confirm_calls) == 1 and "Cancelled" in msg_declined

    # Dead server isolation: reload_servers never crashes Vibes
    cfg_path.write_text(
        json.dumps({"servers": {"dead_srv": {"transport": "http", "url": "http://127.0.0.1:59999/mcp", "enabled": True}}}),
        encoding="utf-8",
    )
    hub_iso = McpClientHub(config_path=cfg_path, connect_timeout=0.8)
    states = hub_iso.reload_servers()
    assert "dead_srv" in states
    assert states["dead_srv"].status == "error"
    hub_iso.shutdown()


def test_local_knowledge_base_rag_and_pdf(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "arch.md").write_text(
        "# Suit Architecture\nThe Mark 47 arc reactor outputs 3.2 gigawatts using palladium-free core.\n",
        encoding="utf-8",
    )
    (docs / "helper.py").write_text(
        "def calibrate_thrusters(power_level: int) -> str:\n    return f'Thrusters at {power_level}%'\n",
        encoding="utf-8",
    )
    # Create a tiny valid PDF or mock pypdf.PdfReader for deterministic page extraction
    pdf_file = docs / "manual.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 dummy")

    kb = LocalKnowledgeBase(db_path=tmp_path / "knowledge.db")
    fake_page = MagicMock()
    fake_page.extract_text.return_value = "Emergency protocol omega resets telemetry buffers."
    fake_reader = MagicMock()
    fake_reader.pages = [fake_page]

    with patch("pypdf.PdfReader", return_value=fake_reader):
        res1 = kb.index_path(docs, folder_alias="docs")
        assert res1["indexed_files"] == 3
        assert res1["chunks_added"] >= 3

        # Incremental mtime skip on second run
        res2 = kb.index_path(docs, folder_alias="docs")
        assert res2["indexed_files"] == 0
        assert res2["skipped_files"] == 3

    hits = kb.hybrid_search("arc reactor gigawatts", top_k=3)
    assert hits and "arch.md" in hits[0]["citation"]

    pdf_hits = kb.hybrid_search("protocol omega telemetry", top_k=3)
    assert pdf_hits and any("manual.pdf:p.1" == h["citation"] for h in pdf_hits)


def test_screen_rewind_dhash_privacy_query_and_prune(tmp_path: Path):
    rw = ScreenRewindManager(
        db_path=tmp_path / "rewind.db",
        frames_dir=tmp_path / "frames",
        retention_hours=24,
        max_disk_mb=50,
    )

    # Privacy guard blocks Bitwarden / InPrivate / Bank
    img1 = Image.new("RGB", (320, 200), color=(20, 40, 80))
    assert is_privacy_blocked("Bitwarden Vault", "msedge.exe") is True
    assert rw.maybe_record_frame(img1, "msedge.exe", "Bitwarden Web Vault", now_ts=1000.0) is False
    assert rw.maybe_record_frame(img1, "msedge.exe", "InPrivate - Microsoft Edge", now_ts=1001.0) is False
    assert rw.maybe_record_frame(img1, "chrome.exe", "HDFC NetBanking", now_ts=1002.0) is False

    # First normal frame saved; identical frame with same title skipped by dHash
    arr_a = np.zeros((160, 240, 3), dtype=np.uint8)
    arr_a[:, :120] = 250
    img_a = Image.fromarray(arr_a)
    assert rw.maybe_record_frame(img_a, "code.exe", "orchestrator.py - VS Code", now_ts=1000.0) is True
    assert rw.maybe_record_frame(img_a, "code.exe", "orchestrator.py - VS Code", now_ts=1008.0) is False

    # Visually different frame saved
    arr_b = np.zeros((160, 240, 3), dtype=np.uint8)
    arr_b[:80, :] = 250
    img_b = Image.fromarray(arr_b)
    assert rw.maybe_record_frame(img_b, "msedge.exe", "FastAPI Docs", now_ts=1016.0) is True

    # Query & prune
    hits = rw.query_timeline(query="FastAPI")
    assert len(hits) == 1 and hits[0]["process_name"] == "msedge.exe"
    pruned = rw.prune(now_ts=1000.0 + (26 * 3600.0))
    assert pruned == 2
    assert rw.clear_history() == 0


def test_air_gestures_landmarks_and_debounce():
    def _base_landmarks() -> list[tuple[float, float]]:
        pts = [(0.5, 0.8)] * 21
        # Wrist=0, Thumb=4, Index=6/8, Middle=10/12, Ring=14/16, Pinky=18/20
        pts[0] = (0.5, 0.85)
        pts[4] = (0.25, 0.65)
        pts[6], pts[8] = (0.4, 0.55), (0.4, 0.70)   # curled
        pts[10], pts[12] = (0.5, 0.55), (0.5, 0.70) # curled
        pts[14], pts[16] = (0.6, 0.55), (0.6, 0.70) # curled
        pts[18], pts[20] = (0.7, 0.55), (0.7, 0.70) # curled
        return pts

    # Open palm
    palm = _base_landmarks()
    for pip, tip in ((6, 8), (10, 12), (14, 16), (18, 20)):
        palm[pip] = (0.5, 0.60)
        palm[tip] = (0.5, 0.35)
    assert classify_hand_gesture(palm)["gesture"] == "open_palm"

    # Peace sign
    peace = _base_landmarks()
    peace[6], peace[8] = (0.45, 0.60), (0.45, 0.35)
    peace[10], peace[12] = (0.55, 0.60), (0.55, 0.35)
    assert classify_hand_gesture(peace)["gesture"] == "peace"

    # Pinch
    pinch = _base_landmarks()
    pinch[4] = (0.42, 0.42)
    pinch[8] = (0.43, 0.43)
    assert classify_hand_gesture(pinch)["gesture"] == "pinch"

    # Hold & debounce enforcement
    events = []
    ctrl = AirGestureController(
        on_palm_hold=lambda: events.append("palm"),
        on_swipe=lambda d: events.append(f"swipe_{d}"),
        on_peace_hold=lambda: events.append("peace"),
    )
    assert ctrl.process_landmarks(palm, now_ts=1.0) is None
    assert ctrl.process_landmarks(palm, now_ts=1.7) == "open_palm_hold"
    # Cooldown blocks immediate re-trigger within 1.0s
    assert ctrl.process_landmarks(palm, now_ts=1.9) is None

    # Horizontal swipe right after cooldown
    s1 = _base_landmarks()
    s1[0] = (0.30, 0.85)
    s2 = _base_landmarks()
    s2[0] = (0.55, 0.85)
    ctrl.process_landmarks(s1, now_ts=3.0)
    assert ctrl.process_landmarks(s2, now_ts=3.2) == "swipe_right"
    assert events == ["palm", "swipe_right"]


def test_automations_obs_v5_and_game_mode():
    # Automations: app_opened, battery_above, time_daily
    fired = []
    eng = AutomationEngine(get_rules_fn=lambda: [], on_trigger=lambda r: fired.append(r.name))
    rules = [
        AutomationRule(name="Resolve Theme", enabled=True, trigger_type="app_opened", trigger_value="Resolve.exe", action_type="switch_theme", action_value="iron_spider"),
        AutomationRule(name="Unplug", enabled=True, trigger_type="battery_above", trigger_value="95", plugged_in=True, action_type="speak_alert", action_value="Unplug"),
        AutomationRule(name="Standup", enabled=True, trigger_type="time_daily", trigger_value="09:30", action_type="speak_alert", action_value="Standup"),
    ]
    res1 = eng.evaluate_once(rules, "Resolve.exe", 96.0, True, "09:30", 0.0, "2026-12-02")
    assert [r.name for r in res1] == ["Resolve Theme", "Unplug", "Standup"]
    # Same tick / condition stays active -> none re-fire
    res2 = eng.evaluate_once(rules, "Resolve.exe", 97.0, True, "09:30", 0.0, "2026-12-02")
    assert res2 == []

    # OBS v5 SHA256 auth hash
    auth = compute_obs_v5_auth("secret_pw", "salt123", "chal456")
    exp_sec = base64.b64encode(hashlib.sha256(b"secret_pwsalt123").digest()).decode("ascii")
    exp_auth = base64.b64encode(hashlib.sha256((exp_sec + "chal456").encode("ascii")).digest()).decode("ascii")
    assert auth == exp_auth

    fp = FastPathRouter()
    r_rec = fp.route("start recording", VibesMode.AUTO)
    r_clip = fp.route("clip that", VibesMode.AUTO)
    assert r_rec and r_rec.actions[0].type == ActionType.OBS_ACTION and r_rec.actions[0].args["action"] == "start_record"
    assert r_clip and r_clip.actions[0].type == ActionType.OBS_ACTION and r_clip.actions[0].args["action"] == "save_replay"

    # Game Mode: browsers excluded, fullscreen game pauses & restores watchers
    assert is_fullscreen_game("msedge.exe", (0, 0, 1920, 1080), (1920, 1080), ["eldenring.exe"]) is False
    assert is_fullscreen_game("eldenring.exe", (0, 0, 1920, 1080), (1920, 1080), ["eldenring.exe"]) is True

    calls = []
    gm = GameModeController(
        auto_enabled=True,
        game_processes=["eldenring.exe"],
        on_pause_heavy=lambda: calls.append("pause"),
        on_restore_heavy=lambda: calls.append("restore"),
    )
    assert gm.evaluate_state("eldenring.exe", (0, 0, 1920, 1080), (1920, 1080)) is True
    assert gm.evaluate_state("explorer.exe", (0, 0, 1920, 1080), (1920, 1080)) is False
    assert calls == ["pause", "restore"]

