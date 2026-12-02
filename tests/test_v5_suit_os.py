"""Unit tests for Vibes v5.0 Suit OS: PersonaEngine, ScreenWatcher, SuitProtocols, SuitSense, Kokoro TTS, Themes."""

import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
from PySide6.QtWidgets import QApplication

from vibes.actions.timers import TimerManager
from vibes.audio.tts import OfflineTtsEngine
from vibes.config import DEFAULT_SCREEN_BANTER_RULES, VibesConfig
from vibes.models import ActionType, VibesMode
from vibes.overlay.suit_orb import SuitOrbWindow
from vibes.persona.engine import PersonaEngine
from vibes.persona.protocols import SuitProtocols
from vibes.persona.suit_sense import SuitSenseMonitor
from vibes.router.fast_path import FastPathRouter
from vibes.ui.themes import THEMES, build_command_deck_qss, get_theme
from vibes.vision.screen_watcher import ScreenWatcher, is_sensitive_window


def test_persona_engine_switching_banter_gating_and_dictate_silence():
    pe = PersonaEngine(active_persona="karen", banter_level=2)
    assert pe.react_to_event("open_url", "YouTube", mode=VibesMode.DICTATE) is None
    assert pe.react_to_event("open_url", "YouTube", mode=VibesMode.AUTO) is not None

    greeting = pe.switch_persona("edith")
    assert "E.D.I.T.H." in greeting
    assert pe.active_persona == "edith"

    pe.set_banter_level(0)
    assert pe.react_to_event("open_url", "YouTube", mode=VibesMode.AUTO) is None


def test_screen_watcher_banter_cooldown_privacy_and_vision_skip():
    watcher = ScreenWatcher(
        rules=DEFAULT_SCREEN_BANTER_RULES,
        banter_level=2,
        cooldown_sec=30.0,
    )

    # Layer 1 keyword match
    quip_mj = watcher.match_layer1_rule("Michael Jackson - Google Search", "msedge.exe", now_ts=100.0)
    assert quip_mj is not None

    # Cooldown prevents immediate re-trigger
    assert watcher.match_layer1_rule("Michael Jackson - Wikipedia", "msedge.exe", now_ts=110.0) is None
    # After cooldown expires, fires again
    assert watcher.match_layer1_rule("Thriller - YouTube", "msedge.exe", now_ts=135.0) is not None

    # Banter level 3 unlocks unfiltered pool
    watcher.banter_level = 3
    quip_ph = watcher.match_layer1_rule("Pornhub", "msedge.exe", now_ts=200.0)
    assert quip_ph in ("Yo, that ass fine asf!", "Bro... really right now? Want me to flip on InPrivate?")

    # Privacy Guard skips Bitwarden, Bank, and InPrivate
    assert is_sensitive_window("Bitwarden Vault", "msedge.exe") is True
    assert is_sensitive_window("HDFC NetBanking", "chrome.exe") is True
    assert is_sensitive_window("InPrivate - Bing", "msedge.exe", allow_inprivate=False) is True
    assert watcher.react_to_screen_once(1, "msedge.exe", "Bitwarden", screenshot_b64="QUJD") is None

    # Vision "SKIP" token returns None
    class FakeRouter:
        async def route(self, *_a, **_kw):
            return SimpleNamespace(cleaned_text="SKIP")

    watcher.smart_router = FakeRouter()
    assert watcher.react_to_screen_once(1, "code.exe", "main.py", screenshot_b64="QUJD") is None


def test_suit_protocols_execution():
    calls = []

    class FakeSys:
        def set_brightness(self, pct: int):
            calls.append(("brightness", pct))
            return True, pct, ""

        def set_volume(self, pct: int):
            calls.append(("volume", pct))
            return pct

        def set_app_mute(self, app: str, muted: bool):
            calls.append(("mute_app", app, muted))
            return True, app

        def get_system_stats(self):
            return "CPU 12% · RAM 8/16 GB (50%)"

        def get_battery_status(self):
            return "Battery 85% (Discharging)"

    tm = TimerManager()
    proto = SuitProtocols()
    ok, msg = proto.activate_training_wheels(FakeSys(), tm)
    assert ok is True and "Training Wheels" in msg
    assert proto.training_wheels_active is True
    assert ("brightness", 80) in calls and ("volume", 20) in calls
    tm.cancel_timer(silent=True)

    ok2, msg2 = proto.activate_instant_kill(FakeSys(), hwnd=0)
    assert ok2 is True and "Instant Kill" in msg2
    assert proto.instant_kill_active is True
    assert ("mute_app", "msedge", True) in calls

    md, spoken = proto.run_diagnostics(FakeSys(), "karen", "Ready", "Off")
    assert "Suit Diagnostics" in md and "CPU 12%" in spoken


def test_suit_sense_low_battery_and_high_ram_once_per_condition():
    sense = SuitSenseMonitor(startup_greeting=False, low_battery_alert=True, high_ram_alert=True)

    # Low battery (<20% unplugged) fires once
    a1 = sense.check_once(battery_percent=15.0, power_plugged=False, ram_percent=50.0)
    assert len(a1) == 1 and "15%" in a1[0]
    a2 = sense.check_once(battery_percent=14.0, power_plugged=False, ram_percent=50.0)
    assert a2 == []

    # High RAM (>90%) requires 2 consecutive checks, then fires once
    r1 = sense.check_once(battery_percent=80.0, power_plugged=True, ram_percent=92.0)
    assert r1 == []
    r2 = sense.check_once(battery_percent=80.0, power_plugged=True, ram_percent=93.0)
    assert len(r2) == 1 and "93%" in r2[0]
    r3 = sense.check_once(battery_percent=80.0, power_plugged=True, ram_percent=94.0)
    assert r3 == []


def test_tts_kokoro_synthesis_and_sapi_fallback(monkeypatch, tmp_path):
    played = []

    class FakeKokoro:
        def create(self, text, voice="af_bella", speed=1.0, lang="en-us"):
            played.append(("kokoro", text, voice))
            return np.zeros(2400, dtype=np.float32), 24000

    monkeypatch.setattr("sounddevice.play", lambda *_a, **_kw: played.append(("sd_play",)))
    monkeypatch.setattr("sounddevice.stop", lambda: None)

    tts = OfflineTtsEngine(enabled=True, engine="kokoro", models_dir=tmp_path)
    tts._kokoro = FakeKokoro()
    tts.speak("Hello Karen")
    time.sleep(0.15)
    assert any(p[0] == "kokoro" and p[1] == "Hello Karen" for p in played)

    # Missing model files -> graceful fallback to SAPI
    sapi_called = threading.Event()
    tts2 = OfflineTtsEngine(enabled=True, engine="kokoro", models_dir=tmp_path / "missing")
    monkeypatch.setattr(tts2, "_speak_sapi", lambda _t: sapi_called.set())
    tts2.speak("Fallback test")
    assert sapi_called.wait(timeout=1.0)


def test_themes_orb_and_fast_path_v5_commands():
    assert len(THEMES) == 4
    for name in ("homecoming_cyan", "iron_spider", "edith_tactical", "stealth_obsidian"):
        pal = get_theme(name)
        assert pal.name == name
        assert len(build_command_deck_qss(pal)) > 100

    _app = QApplication.instance() or QApplication(sys.argv)
    orb = SuitOrbWindow()
    orb.set_theme("iron_spider")
    orb.set_instant_kill(True)
    orb.close()

    fp = FastPathRouter()
    assert fp.route("switch to karen", VibesMode.AUTO).actions[0].args["persona"] == "karen"
    assert fp.route("roast mode", VibesMode.AUTO).actions[0].args["persona"] == "homie"
    assert fp.route("instant kill mode", VibesMode.AUTO).actions[0].args["protocol"] == "instant_kill"
    assert fp.route("training wheels protocol", VibesMode.AUTO).actions[0].args["protocol"] == "training_wheels"
    assert fp.route("run diagnostics", VibesMode.AUTO).actions[0].args["protocol"] == "run_diagnostics"
    assert fp.route("watch my screen", VibesMode.AUTO).actions[0].args["enabled"] is True
    assert fp.route("stop watching", VibesMode.AUTO).actions[0].args["enabled"] is False
    assert fp.route("karen react to this", VibesMode.AUTO).actions[0].type == ActionType.SCREEN_REACT
    assert fp.route("hologram orb mode", VibesMode.AUTO).actions[0].args["style"] == "suit_orb"
    assert fp.route("dynamic island mode", VibesMode.AUTO).actions[0].args["style"] == "dynamic_island"

