"""Tests for Vibes v8.4 Daily-Driver Suite: Command Palette, Focus Sprint, Meeting Mode, Clipboard Chip & Sticky Pin."""

from __future__ import annotations

import io
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

from PIL import Image
from PySide6.QtWidgets import QApplication
import numpy as np

from vibes.actions.focus_sprint import FocusSprintManager
from vibes.actions.meeting_mode import MeetingModeController
from vibes.audio.song_search import SongMatch, SongSearchEngine, encode_pcm_to_wav_bytes
from vibes.config import VibesConfig
from vibes.models import ActionType, VibesMode
from vibes.overlay.command_palette import CommandPaletteIndex, CommandPaletteWindow
from vibes.overlay.liquid_island import LiquidIslandController
from vibes.overlay.sticky_pin import StickyPinManager
from vibes.registry.catalog import FeatureCatalog
from vibes.router.fast_path import FastPathRouter
from vibes.windows_control.clipboard_inspector import classify_clipboard_text


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_command_palette_unified_search_and_window():
    _ensure_qapp()
    cat = FeatureCatalog()
    fake_apps = SimpleNamespace(list_apps=lambda: ["Visual Studio Code", "Spotify"])
    fake_ws = SimpleNamespace(list_names=lambda: ["coding_layout"])
    fake_notes = SimpleNamespace(
        search=lambda q, limit=4: [{"content": "Remember pytest fixture cleanup"}],
        list_recent=lambda limit=4: [{"content": "Remember pytest fixture cleanup"}],
    )
    fake_clip = SimpleNamespace(recent=lambda limit=5: [SimpleNamespace(text="https://github.com/vibes")])

    idx = CommandPaletteIndex()
    res_feat = idx.search("snip", feature_catalog=cat)
    assert any(r.kind == "feature" and "Snip-to-Solve" in r.title for r in res_feat)

    res_all = idx.search(
        "",
        feature_catalog=cat,
        app_launcher=fake_apps,
        workspaces=fake_ws,
        notes_vault=fake_notes,
        clipboard_history=fake_clip,
        limit=20,
    )
    kinds = {r.kind for r in res_all}
    assert {"feature", "app", "workspace", "note", "clipboard"}.issubset(kinds)

    win = CommandPaletteWindow(search_provider=lambda q: idx.search(q, feature_catalog=cat))
    win._refresh("focus")
    assert win._list.count() >= 1
    win.close()


def test_focus_sprint_lifecycle_kick_guard_and_notes():
    notes = MagicMock()
    kick = SimpleNamespace(enabled=False)
    ticks: list[str] = []
    done: list[str] = []

    sprint = FocusSprintManager(
        notes_vault=notes,
        kick_guard=kick,
        on_tick=ticks.append,
        on_complete=done.append,
    )
    msg = sprint.start(minutes=25, now_ts=1000.0)
    assert "25m" in msg
    assert sprint.is_active is True
    assert kick.enabled is True
    assert ticks[-1] == "25:00"

    mid = sprint.step(now_ts=1600.0)
    assert mid["active"] is True
    assert mid["formatted"] == "15:00"

    fin = sprint.step(now_ts=2500.0)
    assert fin["completed"] is True
    assert sprint.is_active is False
    assert kick.enabled is False
    notes.add_note.assert_called_once()
    assert len(done) == 1


def test_meeting_mode_start_and_end_saves_notes_and_restores():
    cfg = VibesConfig()
    cfg.speech.proactive_speech_mode = "voice"
    captions = MagicMock()
    captions.summarize_recent.return_value = "- Agreed on v8.4 release checklist."
    mixer = MagicMock()
    notes = MagicMock()

    mm = MeetingModeController(config=cfg, live_captions=captions, app_mixer=mixer, notes_vault=notes)
    mm.start()
    assert mm.is_active is True
    assert cfg.speech.proactive_speech_mode == "visual_only"
    captions.start.assert_called_once()
    mixer.duck_for_voice.assert_called_once()

    msg, body = mm.end()
    assert mm.is_active is False
    assert "Meeting Notes" in body
    assert "v8.4 release checklist" in body
    assert cfg.speech.proactive_speech_mode == "voice"
    captions.stop.assert_called_once()
    mixer.restore_duck.assert_called_once()
    notes.add_note.assert_called_once()
    assert "summary saved" in msg.lower()


def test_clipboard_inspector_and_island_action_chip():
    _ensure_qapp()

    s_url = classify_clipboard_text("https://example.com/docs")
    assert s_url is not None and s_url.kind == "url" and s_url.label == "Open in Edge"

    s_json = classify_clipboard_text('{"a": 1, "b": [2, 3]}')
    assert s_json is not None and s_json.kind == "json" and s_json.action_cmd == "format json"

    s_tb = classify_clipboard_text('Traceback (most recent call last):\n  File "x.py", line 1\nValueError: bad')
    assert s_tb is not None and s_tb.kind == "traceback" and s_tb.label == "Debug Traceback"

    s_math = classify_clipboard_text("45 * 18 + 10")
    assert s_math is not None and s_math.kind == "math"

    assert classify_clipboard_text("just a normal sentence") is None

    island = LiquidIslandController()
    emitted: list[str] = []
    island.clipboard_chip_action_requested.connect(emitted.append)
    island.show_clipboard_action_chip("Format JSON", "Valid JSON in clipboard", "format json", duration_ms=2000)
    assert island._island_mode == "clip_chip"
    assert island._btn_clip_act.text() == "Format JSON"
    island._on_clip_chip_clicked()
    assert emitted == ["format json"]
    island.close()


def test_sticky_pin_window_opacity_and_manager():
    _ensure_qapp()
    img = Image.new("RGB", (80, 50), color=(30, 120, 220))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    mgr = StickyPinManager()
    pin = mgr.create_pin(buf.getvalue())
    assert len(mgr._pins) == 1
    assert abs(pin.adjust_opacity(-0.9) - 0.35) < 1e-6
    assert abs(pin.adjust_opacity(0.9) - 1.0) < 1e-6
    mgr.close_all()
    assert mgr._pins == []


def test_fast_path_v8_4_and_feature_catalog():
    router = FastPathRouter()
    expected = {
        "command palette": ActionType.COMMAND_PALETTE_OPEN,
        "focus sprint 15 minutes": ActionType.FOCUS_SPRINT_START,
        "stop focus sprint": ActionType.FOCUS_SPRINT_STOP,
        "meeting mode": ActionType.MEETING_MODE_START,
        "end meeting": ActionType.MEETING_MODE_END,
        "pin this region": ActionType.PIN_REGION,
    }
    for phrase, act_type in expected.items():
        res = router.route(phrase, VibesMode.AUTO)
        assert res is not None and res.actions[0].type == act_type

    cat = FeatureCatalog()
    for fid in ("command_palette", "focus_sprint", "meeting_mode", "clipboard_action_chip", "sticky_region_pin", "song_search"):
        assert cat.get(fid) is not None


def test_song_search_engine_wav_itunes_lyrics_and_fast_path():
    from unittest.mock import patch

    # 1. WAV encoding
    samples = np.sin(np.linspace(0, 20, 16000, dtype=np.float32)) * 0.5
    wav_bytes = encode_pcm_to_wav_bytes(samples, sample_rate=16000)
    assert wav_bytes[:4] == b"RIFF" and len(wav_bytes) > 32000

    # 2. iTunes Search API parsing (mocked)
    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "results": [
                    {
                        "trackName": "Blinding Lights",
                        "artistName": "The Weeknd",
                        "collectionName": "After Hours",
                        "trackViewUrl": "https://music.apple.com/track/1",
                    }
                ]
            }

    class _FakeClient:
        def __init__(self, timeout=8.0):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None):
            return _FakeResp()

    eng = SongSearchEngine()
    with patch("httpx.Client", _FakeClient):
        matches = eng.search_itunes("blinding lights")
    assert len(matches) == 1
    assert matches[0].title == "Blinding Lights"
    assert "After Hours" in matches[0].to_markdown()

    # 3. identify_from_audio falls back to Whisper lyrics -> iTunes, or SMTC if silent
    fake_stt = MagicMock()
    fake_stt.transcribe.return_value = "ooh I'm blinded by the lights"
    with patch("httpx.Client", _FakeClient):
        m_audio, heard = eng.identify_from_audio(samples, 16000, stt_engine=fake_stt)
    assert m_audio and m_audio[0].title == "Blinding Lights"
    assert "blinded" in heard

    fake_stt.transcribe.return_value = ""
    fake_media = MagicMock()
    fake_media.get_now_playing.return_value = {"title": "Starboy", "artist": "The Weeknd"}
    m_smtc, _ = eng.identify_from_audio(samples, 16000, stt_engine=fake_stt, media_monitor=fake_media)
    assert m_smtc and m_smtc[0].source == "smtc" and m_smtc[0].title == "Starboy"

    # 4. FastPath routes
    router = FastPathRouter()
    r1 = router.route("shazam this", VibesMode.AUTO)
    assert r1 is not None and r1.actions[0].type == ActionType.SONG_SEARCH and r1.actions[0].args["query"] == ""
    r2 = router.route("search song never gonna give you up", VibesMode.AUTO)
    assert r2 is not None and r2.actions[0].type == ActionType.SONG_SEARCH and "never gonna give you up" in r2.actions[0].args["query"]


def test_p0_p1_production_readiness_guards(tmp_path, monkeypatch):
    import sys
    from unittest.mock import patch
    import vibes.config as cfg_mod
    from vibes import APP_VERSION
    from vibes.orchestrator import VibesOrchestrator
    from vibes.voice.recorder import AudioDeviceError, AudioHub
    from vibes.voice.wake_word import HandsFreeListener

    # 1. Centralized APP_VERSION & empty default pinned_repos & camera_index
    assert APP_VERSION == "8.4.0"
    cfg = VibesConfig()
    assert cfg.suit_sense.pinned_repos == []
    assert cfg.camera_index == 0

    # 2. Frozen set_windows_startup writes executable directly without -m vibes.main
    recorded = {}

    class _FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_winreg = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        KEY_SET_VALUE=2,
        REG_SZ=1,
        OpenKey=lambda *_a: _FakeKey(),
        SetValueEx=lambda _k, name, _r, _t, val: recorded.update({name: val}),
        DeleteValue=lambda *_a: None,
    )
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert cfg_mod.is_frozen() is True
    assert cfg_mod.get_bundle_dir() == tmp_path
    with patch.dict("sys.modules", {"winreg": fake_winreg}):
        assert cfg_mod.set_windows_startup(True) is True
    assert recorded["VibesVoiceAssistant"] == f'"{sys.executable}"'
    assert "-m vibes.main" not in recorded["VibesVoiceAssistant"]

    # 3. AudioHub.subscribe catches PortAudio/OS errors cleanly & HandsFreeListener.start() does not crash
    hub = AudioHub()
    with patch("sounddevice.InputStream", side_effect=OSError("No microphone")):
        try:
            hub.subscribe("test", lambda _x: None)
            assert False, "Expected AudioDeviceError"
        except AudioDeviceError as exc:
            assert "Microphone unavailable" in str(exc)
        assert "test" not in hub._subscribers

        statuses = []
        hf = HandsFreeListener(audio_hub=hub, on_status=statuses.append)
        hf.start()
        assert hf.is_enabled is False
        assert statuses and "Mic unavailable" in statuses[0]

    # 4. VibesOrchestrator.startup() starts vram_guard
    _ensure_qapp()
    orch = VibesOrchestrator(VibesConfig())
    orch.hotkeys = MagicMock()
    orch.clipboard_history = MagicMock()
    orch.media_monitor = MagicMock()
    orch.drive_guard = MagicMock()
    orch.vram_guard = MagicMock()
    orch._executor = MagicMock()
    orch.startup()
    orch.vram_guard.start.assert_called_once()
    orch.shutdown()


def test_offline_runtime_bugfixes_v8_4(tmp_path):
    from unittest.mock import patch
    import httpx
    from vibes.orchestrator import VibesOrchestrator
    from vibes.router.smart_router import SmartRouter
    from vibes.voice.stt_api import ApiWhisperEngine
    from vibes.windows_control.action_executor import ActionExecutor
    from vibes.windows_control.win32_input import normalize_key_name

    # 1. STT API offline fallback -> LocalWhisperEngine
    _ensure_qapp()
    cfg = VibesConfig()
    cfg.stt.backend = "api"
    orch = VibesOrchestrator(cfg)
    assert isinstance(orch.stt_engine, ApiWhisperEngine)
    orch.stt_engine.transcribe = MagicMock(side_effect=httpx.ConnectError("offline"))
    fake_local = MagicMock()
    fake_local.transcribe.return_value = "open edge"
    orch._fallback_local_stt = fake_local
    out = orch._transcribe_with_offline_fallback(np.zeros(1600, dtype=np.float32))
    assert out == "open edge"
    fake_local.transcribe.assert_called_once()
    orch.shutdown()

    # 2. win32_input key alias normalization
    assert normalize_key_name("volumeup") == "volume_up"
    assert normalize_key_name("volumedown") == "volume_down"
    assert normalize_key_name("volumemute") == "volume_mute"
    assert normalize_key_name("mediaplaypause") == "media_play_pause"

    # 3. FastPath broadened volume & targeted window commands
    fp = FastPathRouter()
    v1 = fp.route("turn my volume to 50%", VibesMode.AUTO)
    assert v1 is not None and v1.actions[0].type == ActionType.VOLUME_SET and v1.actions[0].args["percent"] == 50
    v2 = fp.route("adjust my volume to 50%", VibesMode.AUTO)
    assert v2 is not None and v2.actions[0].type == ActionType.VOLUME_SET and v2.actions[0].args["percent"] == 50
    v3 = fp.route("increase the volume", VibesMode.AUTO)
    assert v3 is not None and v3.actions[0].type == ActionType.VOLUME_ADJUST and v3.actions[0].args["delta"] > 0
    w1 = fp.route("maximize my edge window", VibesMode.AUTO)
    assert w1 is not None and len(w1.actions) == 2
    assert w1.actions[0].type == ActionType.SWITCH_WINDOW and w1.actions[0].args["query"] == "edge"
    assert w1.actions[1].type == ActionType.WINDOW_OP and w1.actions[1].args["op"] == "MAXIMIZE"

    # 4. SmartRouter.offline_fallback does not misroute non-screen commands to ASK_SCREEN
    sr = SmartRouter(VibesConfig())
    fb1 = sr.offline_fallback("turn my volume sideways", VibesMode.AUTO, is_input_focused=False)
    assert fb1.intent != ActionType.ASK_SCREEN and fb1.actions == []
    fb2 = sr.offline_fallback("what is on my screen?", VibesMode.AUTO, is_input_focused=False)
    assert fb2.actions and fb2.actions[0].type == ActionType.ASK_SCREEN

    # 5. UTF-8 BOM config.json loads cleanly
    bom_cfg = tmp_path / "config_bom.json"
    bom_cfg.write_bytes(b"\xef\xbb\xbf" + VibesConfig(camera_index=2).model_dump_json(indent=2).encode("utf-8"))
    loaded = VibesConfig.load(bom_cfg)
    assert loaded.camera_index == 2

