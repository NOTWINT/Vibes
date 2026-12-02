"""Regression tests for Vibes v5.1.1 reliability hotfix."""

import asyncio
import json

import numpy as np

from vibes.config import VibesConfig
from vibes.models import ActionType, RouterIntent, VibesMode, WindowContext
from vibes.persona.protocols import SuitProtocols
from vibes.router.fast_path import FastPathRouter
from vibes.router.smart_router import SmartRouter
from vibes.vision.screen_watcher import normalize_vlm_endpoint
from vibes.voice.recorder import AudioHub, AudioRecorder


def test_fast_path_natural_screen_react_routing():
    fp = FastPathRouter()
    ctx_focused = WindowContext(hwnd=1, process_name="msedge.exe", is_input_focused=True)

    phrases = [
        "Hey Karen react to this page",
        "please comment on my screen",
        "roast this",
        "what do you think of this page",
        "jarvis judge that",
        "look at this screen",
    ]
    for p in phrases:
        res = fp.route(p, VibesMode.AUTO, context=ctx_focused)
        assert res is not None, f"Failed to match: {p}"
        assert res.actions[0].type == ActionType.SCREEN_REACT

    # DICTATE mode stays strictly dictation-only
    assert fp.route("Hey Karen react to this page", VibesMode.DICTATE, context=ctx_focused) is None


def test_smart_router_copilot_ban_and_auto_no_input_bias(monkeypatch):
    cfg = VibesConfig()
    cfg.llm.backend = "openai_compatible"
    router = SmartRouter(cfg)

    prompt = router._build_system_prompt("witty")
    assert "Edge Copilot" in prompt
    assert "SCREEN_REACT" in prompt

    # When is_input_focused=False in AUTO mode, DICTATE is biased into ASK_SCREEN instead of empty-space typing
    ctx_nofocus = WindowContext(hwnd=1, process_name="msedge.exe", is_input_focused=False)

    async def fake_oai(*_a, **_kw):
        return json.dumps({"intent": "DICTATE", "cleaned_text": "Hello there.", "actions": []})

    monkeypatch.setattr(router, "_call_openai_compatible", fake_oai)
    res = asyncio.run(router.route("hello there", VibesMode.AUTO, ctx_nofocus))
    assert res.intent == RouterIntent.ASK_SCREEN
    assert res.actions[0].type == ActionType.ASK_SCREEN


def test_normalize_vlm_endpoint():
    assert normalize_vlm_endpoint("http://localhost:1234/v1") == "http://localhost:1234/v1/chat/completions"
    assert normalize_vlm_endpoint("http://localhost:1234/v1/") == "http://localhost:1234/v1/chat/completions"
    assert (
        normalize_vlm_endpoint("http://localhost:1234/v1/chat/completions")
        == "http://localhost:1234/v1/chat/completions"
    )
    assert normalize_vlm_endpoint("http://localhost:1234") == "http://localhost:1234/v1/chat/completions"


def test_audio_recorder_flushes_stale_chunks_on_start(monkeypatch):
    hub = AudioHub()
    monkeypatch.setattr(hub, "subscribe", lambda *_a, **_kw: None)
    monkeypatch.setattr(hub, "unsubscribe", lambda *_a, **_kw: None)

    rec = AudioRecorder(audio_hub=hub)
    rec._chunks = [np.ones(512, dtype=np.float32)]
    rec.last_raw_duration_sec = 1.5

    rec.start()
    assert rec._chunks == []
    assert rec.last_raw_duration_sec == 0.0
    rec.abort()


def test_instant_kill_tracks_and_unmutes_browsers_on_stand_down():
    calls = []

    class FakeSys:
        def set_app_mute(self, app: str, muted: bool):
            calls.append((app.lower(), muted))
            return app.lower() in ("chrome", "msedge"), app

    proto = SuitProtocols()
    proto.activate_instant_kill(FakeSys(), hwnd=0)
    assert proto._muted_by_instant_kill == ["chrome", "msedge"]

    proto.stand_down(FakeSys())
    assert proto._muted_by_instant_kill == []
    assert ("chrome", False) in calls
    assert ("msedge", False) in calls

