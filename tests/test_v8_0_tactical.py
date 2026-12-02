"""Comprehensive unit tests for Vibes v8.0 ('Feature Atlas & Tactical Core')."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from vibes.actions.clipboard_pipes import transform_clipboard_text
from vibes.actions.death_note import DeathNoteManager
from vibes.actions.file_guard import TimeStoneGuard
from vibes.actions.file_toolkit import sort_downloads, undo_downloads_sort
from vibes.bridge.file_drop import HolocronDropManager, sanitize_upload_filename
from vibes.bridge.server import create_bridge_app
from vibes.config import PlaybookConfig, VibesConfig
from vibes.models import ActionType, VibesMode
from vibes.persona.privacy_playbook import GhostProtocolManager, execute_playbook
from vibes.registry.catalog import FeatureCatalog, FeatureEntry
from vibes.router.fast_path import FastPathRouter
from vibes.skills.macro_recorder import compile_macro_to_skill, save_macro_with_gate
from vibes.skills.registry import SkillRegistry
from vibes.system.profiler import LatencyProfiler
from vibes.system.vram_guard import VramMemoryGuard
from vibes.vision.ocr_engine import NativeOcrEngine
from vibes.voice.system_audio import SystemAudioListener
from vibes.windows_control.process_ops import ProcessOpsManager, is_critical_process
from vibes.windows_control.workspaces import WorkspaceSnapshotManager


def test_feature_catalog_search_filter_and_extensibility():
    cat = FeatureCatalog()
    assert len(cat.all()) >= 35
    # Search by codename
    scouter = cat.search(query="Scouter")
    assert any(f.id == "native_ocr" for f in scouter)
    # Search by voice trigger
    dn = cat.search(query="death note")
    assert any(f.id == "death_note" for f in dn)
    # Active Only filter
    cfg = VibesConfig()
    cfg.system.vram_guard_enabled = True
    cfg.gestures.enabled = False
    active = cat.search(active_only=True, config=cfg)
    assert any(f.id == "vram_guard" for f in active)
    assert not any(f.id == "air_gestures" for f in active)

    # Extensibility for v8.1 modules
    cat.register_feature(
        FeatureEntry("v8_1_sample", "Sample v8.1", "AI & Knowledge", "v8.1", "Future module", ["future"])
    )
    assert cat.get("v8_1_sample") is not None


def test_native_ocr_engine_mocked_extraction():
    eng = NativeOcrEngine()
    fake_word = MagicMock()
    fake_word.text = "Hello"
    fake_word.bounding_rect.x = 10
    fake_word.bounding_rect.y = 20
    fake_word.bounding_rect.width = 40
    fake_word.bounding_rect.height = 15

    fake_line = MagicMock()
    fake_line.text = "Hello"
    fake_line.words = [fake_word]

    fake_res = MagicMock()
    fake_res.lines = [fake_line]
    fake_res.text = "Hello"

    async def _fake_rec(_sb):
        return fake_res

    fake_engine = MagicMock()
    fake_engine.recognize_async = _fake_rec

    with (
        patch.object(eng, "_get_engine", return_value=fake_engine),
        patch("winrt.windows.graphics.imaging.SoftwareBitmap.create_copy_from_buffer", return_value=MagicMock()),
        patch("winrt.windows.storage.streams.DataWriter", return_value=MagicMock()),
    ):
        res = eng.extract_from_pil(Image.new("RGB", (100, 50)))

    assert res["available"] is True
    assert res["text"] == "Hello"
    assert res["lines"][0]["x"] == 10 and res["lines"][0]["w"] == 40


def test_clipboard_pipelines():
    ok_j, out_j, _ = transform_clipboard_text('{"a":1,"b":[2,3]}', "format_json")
    assert ok_j and '  "a": 1' in out_j

    ok_s, out_s, _ = transform_clipboard_text("**Hello** `world` <b>!</b>", "strip_formatting")
    assert ok_s and out_s == "Hello world !"

    ok_l, out_l, _ = transform_clipboard_text("Visit https://github.com/a and https://example.com.", "extract_links")
    assert ok_l and out_l == "https://github.com/a\nhttps://example.com"

    ok_r, out_r, _ = transform_clipboard_text(
        "Authorization: Bearer abcdef123456\nkey=sk-1234567890abcdef1234\nemail=alice@example.com",
        "redact_secrets",
    )
    assert ok_r
    assert "abcdef123456" not in out_r
    assert "sk-1234567890abcdef1234" not in out_r
    assert "alice@example.com" not in out_r

    ok_m, out_m, _ = transform_clipboard_text("Name,Role\nTony,Engineer\nKaren,AI", "markdown_table")
    assert ok_m and "| Name | Role |" in out_m and "| --- | --- |" in out_m


def test_file_toolkit_downloads_sort_and_undo(tmp_path: Path):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "photo.png").write_bytes(b"png")
    (dl / "report.pdf").write_bytes(b"pdf")
    (dl / "script.py").write_bytes(b"print(1)")
    db = tmp_path / "file_ops.db"

    ok, _ = sort_downloads(downloads_dir=dl, db_path=db)
    assert ok is True
    assert (dl / "Images" / "photo.png").exists()
    assert (dl / "Documents" / "report.pdf").exists()
    assert (dl / "Code" / "script.py").exists()

    ok_u, _ = undo_downloads_sort(db_path=db)
    assert ok_u is True
    assert (dl / "photo.png").exists()
    assert (dl / "report.pdf").exists()
    assert (dl / "script.py").exists()


def test_file_drop_holocron_burn_after_reading_and_upload_sanitization(tmp_path: Path):
    assert sanitize_upload_filename("../../etc/passwd") == "passwd"
    assert sanitize_upload_filename("my photo (1).png") == "my_photo_1_.png"

    mgr = HolocronDropManager(upload_dir=tmp_path / "VibesDrop")
    drop = mgr.create_drop(text_content="secret payload", ttl_sec=60.0, max_downloads=1)

    uploaded_paths = []
    app = create_bridge_app(
        auth_token="tok123",
        drop_manager=mgr,
        on_file_uploaded=lambda p: uploaded_paths.append(p),
    )
    client = TestClient(app)

    # First download succeeds, second returns 404 (burn after reading)
    r1 = client.get(f"/api/drop/{drop.drop_id}")
    assert r1.status_code == 200 and r1.text == "secret payload"
    r2 = client.get(f"/api/drop/{drop.drop_id}")
    assert r2.status_code == 404

    # Expired drop returns None
    exp_drop = mgr.create_drop(text_content="old", ttl_sec=10.0, now_ts=1000.0)
    assert mgr.consume_drop(exp_drop.drop_id, now_ts=1020.0) is None

    # Upload requires token and sanitizes filename
    up_unauth = client.post("/api/upload", files={"file": ("../../evil.txt", b"hello")})
    assert up_unauth.status_code == 401
    up_ok = client.post("/api/upload?token=tok123", files={"file": ("../../evil.txt", b"hello")})
    assert up_ok.status_code == 200
    assert len(uploaded_paths) == 1 and uploaded_paths[0].name == "evil.txt"


def test_workspaces_macro_recorder_and_time_stone(tmp_path: Path):
    # Workspaces save & load
    ws_mgr = WorkspaceSnapshotManager(storage_path=tmp_path / "workspaces.json")
    ws_mgr.save_workspace(
        "coding",
        windows=[{"process_name": "code.exe", "title": "Vibes", "x": 0, "y": 0, "w": 960, "h": 1040, "maximized": False}],
    )
    loaded = ws_mgr.get_workspace("coding")
    assert loaded is not None and loaded[0]["process_name"] == "code.exe"

    # MacroRecorder skill codegen & gated save
    steps = [{"kind": "click", "x": 100, "y": 200, "button": "left", "delay": 0.1}, {"kind": "key", "key": "enter", "delay": 0.05}]
    fname, code = compile_macro_to_skill("Deploy App", steps, speed=1.5)
    assert fname == "macro_deploy_app.py"
    assert "SKILL_META" in code and "SPEED = 1.5" in code

    sk_dir = tmp_path / "skills"
    reg = SkillRegistry(skills_dir=sk_dir)
    ok_m, _ = save_macro_with_gate("Deploy App", steps, reg, confirm_fn=lambda _t, _d: True, skills_dir=sk_dir)
    assert ok_m is True and (sk_dir / "macro_deploy_app.py").exists()

    # Time Stone non-Git diff & restore
    proj = tmp_path / "notes_proj"
    proj.mkdir()
    target = proj / "draft.txt"
    target.write_text("version 1\n", encoding="utf-8")

    ts = TimeStoneGuard(db_path=tmp_path / "timestone.db", folders=[str(proj)])
    assert ts.scan_once() == 1
    target.write_text("version 2\n", encoding="utf-8")
    assert ts.scan_once() == 1

    vers = ts.list_versions("draft.txt")
    assert len(vers) == 2
    assert "version 1" in vers[0]["diff_summary"] or "Modified" in vers[0]["diff_summary"]
    v1_id = vers[-1]["id"]
    ok_r, _ = ts.restore_version(v1_id)
    assert ok_r is True
    assert target.read_text(encoding="utf-8") == "version 1\n"


def test_process_ops_death_note_and_privacy_playbook():
    # ProcessOps critical-process protection & suspend/resume tracking
    assert is_critical_process("explorer.exe") is True
    assert is_critical_process("lsass.exe") is True
    pops = ProcessOpsManager()
    ok_self, _ = pops.kill_pid(os.getpid())
    assert ok_self is False

    with patch("psutil.Process") as mock_proc_cls:
        mock_proc = mock_proc_cls.return_value
        mock_proc.name.return_value = "notepad.exe"
        ok_f, _ = pops.freeze_pid(99999)
        assert ok_f is True and 99999 in pops.suspended_pids
        ok_res, _ = pops.resume_pid(99999)
        assert ok_res is True and 99999 not in pops.suspended_pids

    # DeathNote countdown, 10s warning, spare cancel & execution
    warnings, executed = [], []
    dn = DeathNoteManager(on_warning=warnings.append, on_executed=executed.append)
    ok_add, _ = dn.add_entry("notepad", minutes=1.0, now_ts=1000.0)
    assert ok_add is True
    dn.step(now_ts=1052.0, kill_fn=lambda _a: 1)  # <= 10s left -> warning
    assert len(warnings) == 1
    assert dn.spare("notepad")[0] is True
    dn.step(now_ts=1065.0, kill_fn=lambda _a: 1)
    assert executed == []

    dn.add_entry("calc", minutes=1.0, now_ts=1000.0)
    res_exec = dn.step(now_ts=1065.0, kill_fn=lambda _a: 1)
    assert res_exec == ["calc"]

    # Ghost Protocol state save/restore & Plan Valencia
    fake_orch = MagicMock()
    fake_orch.screen_watcher.is_running = True
    fake_orch.rewind_manager.is_running = False
    fake_orch.system_audio.is_running = True
    fake_orch.persona_engine.banter_level = 2
    fake_orch.config.ui.theme = "homecoming_cyan"
    fake_orch.system_controls.mute_app.return_value = (True, "msedge.exe", 0)
    fake_orch.suit_protocols._muted_by_instant_kill = set()

    gp = GhostProtocolManager()
    gp.engage(fake_orch)
    assert gp.is_active is True
    fake_orch.screen_watcher.stop.assert_called_once()
    fake_orch.persona_engine.set_banter_level.assert_called_with(0)
    gp.disengage(fake_orch)
    assert gp.is_active is False
    fake_orch.screen_watcher.start.assert_called_once()
    fake_orch.persona_engine.set_banter_level.assert_called_with(2)

    ok_pb, msg_pb = execute_playbook(PlaybookConfig(name="valencia"), fake_orch)
    assert ok_pb is True and "Valencia" in msg_pb


def test_vram_guard_system_audio_rebind_profiler_and_fast_path():
    # VRAM Guard pressure thresholds & hysteresis
    entered, exited = [], []
    vg = VramMemoryGuard(
        enabled=True,
        vram_threshold_pct=82.0,
        ram_threshold_pct=88.0,
        heavy_apps=["resolve.exe"],
        on_pressure_enter=entered.append,
        on_pressure_exit=lambda: exited.append(True),
    )
    assert vg.evaluate_pressure(50.0, 50.0, "notepad.exe") is False
    assert vg.evaluate_pressure(85.0, 50.0, "notepad.exe") is True
    assert len(entered) == 1
    assert vg.evaluate_pressure(70.0, 50.0, "notepad.exe") is False
    assert len(exited) == 1

    # SystemAudio device-change detection
    changed1, sig1 = SystemAudioListener.detect_device_change(None, {"index": 1, "name": "Speakers"})
    assert changed1 is False and sig1 == (1, "Speakers")
    changed2, sig2 = SystemAudioListener.detect_device_change(sig1, {"index": 4, "name": "AirPods"})
    assert changed2 is True and sig2 == (4, "AirPods")

    # LatencyProfiler
    prof = LatencyProfiler(maxlen=50)
    prof.record(mic_fx_ms=2.1, stt_ms=45.0, router_ms=12.0, action_ms=8.0, total_ms=67.1, route_source="fast_path")
    assert len(prof.recent()) == 1 and prof.recent()[0].total_ms == 67.1

    # FastPath v8.0 triggers
    fp = FastPathRouter()
    assert fp.route("open feature atlas", VibesMode.AUTO).actions[0].type == ActionType.OPEN_FEATURE_ATLAS
    assert fp.route("copy text from screen", VibesMode.AUTO).actions[0].type == ActionType.OCR_COPY_SCREEN
    assert fp.route("format json", VibesMode.AUTO).actions[0].type == ActionType.CLIPBOARD_PIPE
    assert fp.route("clean my downloads", VibesMode.AUTO).actions[0].type == ActionType.DOWNLOADS_SORT
    assert fp.route("create a holocron", VibesMode.AUTO).actions[0].type == ActionType.HOLOCRON_DROP
    assert fp.route("freeze this app", VibesMode.AUTO).actions[0].type == ActionType.PROCESS_OP
    assert fp.route("ghost protocol", VibesMode.AUTO).actions[0].type == ActionType.GHOST_PROTOCOL_TOGGLE
    assert fp.route("plan valencia", VibesMode.AUTO).actions[0].type == ActionType.PLAYBOOK_RUN
