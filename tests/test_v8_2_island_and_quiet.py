"""Comprehensive unit tests for Vibes v8.2 ('Liquid Island & Quiet-First Fix')."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock

from PIL import Image
from PySide6.QtWidgets import QApplication

from vibes.config import VibesConfig
from vibes.models import ActionType, VibesMode
from vibes.orchestrator import VibesOrchestrator
from vibes.overlay.file_shelf import FileShelfModel
from vibes.overlay.liquid_island import (
    LiquidIslandController,
    compute_island_geometry_target,
)
from vibes.registry.catalog import FeatureCatalog
from vibes.router.fast_path import FastPathRouter
from vibes.vision.screen_watcher import ScreenWatcher
from vibes.windows_control.media_monitor import extract_dominant_accent_hex


def _ensure_qapp():
    return QApplication.instance() or QApplication([])


def test_silent_by_default_and_proactive_speech_gate():
    cfg = VibesConfig()
    assert cfg.speech.proactive_speech_mode == "visual_only"
    assert cfg.screen_watch.auto_commentary_enabled is False

    # ScreenWatcher does NOT fire unsolicited commentary on tab/window change by default
    sw = ScreenWatcher(auto_commentary_enabled=cfg.screen_watch.auto_commentary_enabled)
    assert sw.process_window_event(101, "msedge.exe", "YouTube - Music") is None

    # Central Proactive Speech Gate inside VibesOrchestrator
    _ensure_qapp()
    orch = VibesOrchestrator(cfg)
    orch.tts = MagicMock()
    banners = []
    orch.island_banner_requested.connect(lambda t, s, a, i, d: banners.append((t, s)))

    # 1. proactive_banter in visual_only -> NO TTS, emits Island banner
    assert orch._speak_if_allowed("You opened YouTube", source="proactive_banter", title="Karen") is False
    orch.tts.speak.assert_not_called()
    assert len(banners) == 1 and banners[0][1] == "You opened YouTube"

    # 2. proactive_banter in off -> dropped completely (no TTS, no banner)
    orch.config.speech.proactive_speech_mode = "off"
    assert orch._speak_if_allowed("Another tab", source="proactive_banter") is False
    orch.tts.speak.assert_not_called()
    assert len(banners) == 1

    # 3. explicit user_command ALWAYS speaks even when proactive_speech_mode is visual_only / off
    assert orch._speak_if_allowed("Watch Cyberpunk Tutorial.", source="user_command") is True
    orch.tts.speak.assert_called_once()

    # 4. proactive_banter in voice -> speaks normally
    orch.config.speech.proactive_speech_mode = "voice"
    assert orch._speak_if_allowed("Hey, nice track!", source="proactive_banter") is True
    assert orch.tts.speak.call_count == 2
    orch.shutdown()


def test_fast_path_proactive_speech_commands():
    fp = FastPathRouter()
    r_quiet = fp.route("quiet mode on", VibesMode.AUTO)
    r_stop_talk = fp.route("stop random talking", VibesMode.AUTO)
    r_silent = fp.route("silent mode", VibesMode.AUTO)
    r_voice = fp.route("proactive voice on", VibesMode.AUTO)

    assert r_quiet and r_quiet.actions[0].type == ActionType.PROACTIVE_SPEECH_SET
    assert r_quiet.actions[0].args["mode"] == "visual_only"
    assert r_stop_talk and r_stop_talk.actions[0].args["mode"] == "visual_only"
    assert r_silent and r_silent.actions[0].args["mode"] == "off"
    assert r_voice and r_voice.actions[0].args["mode"] == "voice"


def test_media_monitor_album_art_dominant_accent_and_fallback():
    # Vibrant cyan/blue cover -> resized 128x128 PNG + valid hex accent
    img = Image.new("RGB", (200, 200), color=(20, 180, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes, hex_col = extract_dominant_accent_hex(buf.getvalue())
    assert len(png_bytes) > 100
    assert hex_col.startswith("#") and len(hex_col) == 7
    out_im = Image.open(io.BytesIO(png_bytes))
    assert out_im.size == (128, 128)

    # Graceful fallback when thumbnail bytes are empty/invalid
    empty_png, fb_hex = extract_dominant_accent_hex(b"", fallback="#38BDF8")
    assert empty_png == b"" and fb_hex == "#38BDF8"


def test_liquid_island_geometry_states_and_file_shelf(tmp_path: Path):
    _ensure_qapp()

    g_compact = compute_island_geometry_target("compact", has_secondary=False)
    assert (g_compact.width, g_compact.height) == (156, 34)

    g_live = compute_island_geometry_target("live", has_secondary=False)
    assert 250 <= g_live.width <= 290 and g_live.height == 38

    g_split = compute_island_geometry_target("live", has_secondary=True)
    assert g_split.has_satellite is True
    assert g_split.total_width == g_split.width + 8 + 38

    g_exp = compute_island_geometry_target("expanded")
    assert (g_exp.width, g_exp.height, g_exp.radius) == (420, 172, 32)

    g_banner = compute_island_geometry_target("banner")
    assert 330 <= g_banner.width <= 370 and g_banner.height == 54

    g_drop = compute_island_geometry_target("drop_shelf")
    assert (g_drop.width, g_drop.height) == (430, 136)

    # FileShelfModel pin (max 6) & clear
    shelf = FileShelfModel(max_items=6)
    files = []
    for i in range(7):
        f = tmp_path / f"doc_{i}.txt"
        f.write_text(f"hello {i}", encoding="utf-8")
        files.append(f)
    shelf.pin_files(files)
    assert len(shelf.items()) == 6
    assert shelf.items()[0].name == "doc_1.txt"
    shelf.clear()
    assert shelf.items() == []

    # Offscreen-safe LiquidIslandController instantiation & banner/media/timeline updates
    island = LiquidIslandController()
    island.set_timeline(75.4, 210.0)
    assert island._lbl_time.text() == "1:15 / 3:30"
    island.set_timeline(0, 0)
    assert island._lbl_time.text() == "0:00 / 0:00"
    island.set_timeline(-5.0, float("nan"))
    assert island._lbl_time.text() == "0:00 / 0:00"
    island.set_timeline(3665.0, 7200.0)
    assert island._lbl_time.text() == "1:01:05 / 2:00:00"

    island.set_now_playing("Blinding Lights", True, artist="The Weeknd")
    assert island._island_mode == "live"
    island.show_island_banner("Karen", "Quiet mode active", duration_ms=1500)
    assert island._island_mode == "banner"
    island.close()

    # FeatureCatalog contains v8.2 entries
    cat = FeatureCatalog()
    for fid in ("liquid_island", "file_drop_shelf", "quiet_speech_gate"):
        assert cat.get(fid) is not None


def test_orchestrator_ignores_blind_smart_router_ask_screen_answer_and_uses_vlm():
    from vibes.models import ActionStep, RouterIntent, RouterResult, WindowContext

    _ensure_qapp()
    cfg = VibesConfig()
    orch = VibesOrchestrator(cfg)
    orch.tts = MagicMock()
    orch._answer_ask_screen = MagicMock(return_value="Watch 'Rust Tutorial' in sector A1.")
    cards = []
    orch.answer_card_requested.connect(cards.append)

    ctx = WindowContext(hwnd=123, process_name="msedge.exe", window_title="YouTube", is_input_focused=False)
    blind_action = [ActionStep(type=ActionType.ASK_SCREEN, args={"answer": "I can't see your screen"})]

    # When had_screenshot=False, Orchestrator MUST ignore the blind SmartRouter text and call _answer_ask_screen
    ok, _ = orch._execute_v2_actions(blind_action, ctx, "which one should i watch", had_screenshot=False)
    assert ok is True
    orch._answer_ask_screen.assert_called_once_with("which one should i watch", ctx)
    assert cards == ["Watch 'Rust Tutorial' in sector A1."]
    orch.shutdown()


def test_fast_path_widened_visual_questions_and_manual_react_no_skip():
    from vibes.models import RouterIntent

    fp = FastPathRouter()
    for phrase in (
        "which video do you think i should watch",
        "how about this one?",
        "what about this video?",
        "Picking one video on the page",
        "what's on my screen",
    ):
        for mode in (VibesMode.AUTO, VibesMode.NAVIGATE):
            res = fp.route(phrase, mode)
            assert res is not None, f"Expected FastPath match for {phrase!r}"
            assert res.intent == RouterIntent.ASK_SCREEN
            assert res.actions[0].type == ActionType.ASK_SCREEN

    # ScreenWatcher.react_now() prompt NEVER instructs SKIP
    prompts = []
    sw = ScreenWatcher()

    async def _fake_vlm(prompt, _b64):
        prompts.append(prompt)
        return "Nice setup!"

    sw._call_vision_llm = _fake_vlm
    out = sw.react_now(1, "msedge.exe", "YouTube", screenshot_b64="FAKE")
    assert out == "Nice setup!"
    assert prompts and "SKIP" not in prompts[0]

