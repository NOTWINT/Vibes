"""Unit tests for Vibes v2.0 features: Power Packs, Hints, Magic Rewrite, Hinglish, Vision, Snippets, Webhooks, Cues, Undo."""

import asyncio
import json
import sys

from PySide6.QtWidgets import QApplication
import numpy as np

from vibes.actions.webhooks import fire_webhook
from vibes.audio.cues import synthesize_chirp
from vibes.config import VibesConfig
from vibes.models import (
    ActionType,
    RouterIntent,
    UiNode,
    VibesMode,
    VoiceSnippet,
    WebhookTrigger,
    WindowContext,
)
from vibes.orchestrator import VibesOrchestrator
from vibes.overlay.hint_overlay import HintOverlayWindow
from vibes.router.app_packs import AppPackRegistry
from vibes.router.fast_path import FastPathRouter, parse_spoken_number
from vibes.router.smart_router import SmartRouter
from vibes.windows_control.screen_capture import ScreenCapture
from vibes.windows_control.text_injector import TextInjector


def test_app_pack_registry_matches_all_apps():
    # VS Code
    vs = AppPackRegistry.match("format document", "code.exe")
    assert vs is not None and vs.actions[0].args["keys"] == ["shift", "alt", "f"]
    vs_term = AppPackRegistry.match("toggle terminal", "code.exe")
    assert vs_term is not None and vs_term.actions[0].args["keys"] == ["ctrl", "oem_3"]

    # PyCharm
    pc = AppPackRegistry.match("reformat code", "pycharm64.exe")
    assert pc is not None and pc.actions[0].args["keys"] == ["ctrl", "alt", "l"]

    # DaVinci Resolve
    dr = AppPackRegistry.match("blade cut", "resolve.exe")
    assert dr is not None and dr.actions[0].args["keys"] == ["ctrl", "b"]
    dr2 = AppPackRegistry.match("ripple delete", "resolve.exe")
    assert dr2 is not None and dr2.actions[0].args["keys"] == ["shift", "backspace"]

    # Browsers
    br = AppPackRegistry.match("reopen tab", "chrome.exe")
    assert br is not None and br.actions[0].args["keys"] == ["ctrl", "shift", "t"]
    yt = AppPackRegistry.match("search youtube for lo-fi beats", "msedge.exe")
    assert yt is not None and yt.actions[0].type == ActionType.OPEN_URL
    assert "youtube.com/results?search_query=lo-fi+beats" in yt.actions[0].args["url"]
    gg = AppPackRegistry.match("google pydantic v2", "brave.exe")
    assert gg is not None and "google.com/search?q=pydantic+v2" in gg.actions[0].args["url"]


def test_spoken_number_parsing_and_hint_overlay():
    assert parse_spoken_number("14") == 14
    assert parse_spoken_number("fourteen") == 14
    assert parse_spoken_number("seven") == 7
    assert parse_spoken_number("twenty four") == 24
    assert parse_spoken_number("notanumber") is None

    router = FastPathRouter()
    show_res = router.route("show numbers", VibesMode.AUTO)
    assert show_res is not None and show_res.actions[0].type == ActionType.SHOW_HINTS

    click_res = router.route("click fourteen", VibesMode.AUTO, hints_active=True)
    assert click_res is not None and click_res.actions[0].type == ActionType.CLICK_HINT
    assert click_res.actions[0].args["number"] == 14

    tap_res = router.route("7", VibesMode.AUTO, hints_active=True)
    assert tap_res is not None and tap_res.actions[0].args["number"] == 7

    _app = QApplication.instance() or QApplication(sys.argv)
    overlay = HintOverlayWindow()
    nodes = [
        UiNode(id=0, name="File", type="Button", bounds=[10, 10, 50, 30]),
        UiNode(id=1, name="Edit", type="Button", bounds=[60, 10, 100, 30]),
    ]
    count = overlay.show_hints(nodes, hwnd=0)
    assert count == 2
    assert overlay.resolve_hint(2).name == "Edit"
    overlay.dismiss()
    assert overlay.active is False


def test_capture_selected_text_and_rewrite_intent(monkeypatch):
    clip = {"val": "user original clip"}

    def get_c():
        return clip["val"]

    def set_c(v):
        clip["val"] = v

    def fake_hotkey(keys):
        if keys == ["ctrl", "c"]:
            clip["val"] = "hello world draft"
        return True

    injector = TextInjector(
        clipboard_get=get_c,
        clipboard_set=set_c,
        hotkey_fn=fake_hotkey,
        sleep_fn=lambda _s: None,
    )
    selected = injector.capture_selected_text()
    assert selected == "hello world draft"
    assert clip["val"] == "user original clip"

    cfg = VibesConfig()
    cfg.llm.backend = "openai_compatible"
    router = SmartRouter(cfg)
    ctx = WindowContext(hwnd=1, process_name="notepad.exe", is_input_focused=True)

    async def fake_oai(*_args, **kwargs):
        assert kwargs.get("selected_text") == "hello world draft"
        return json.dumps({"intent": "REWRITE", "cleaned_text": "Hello, world!", "actions": []})

    monkeypatch.setattr(router, "_call_openai_compatible", fake_oai)
    res = asyncio.run(
        router.route("make this formal", VibesMode.AUTO, ctx, selected_text="hello world draft")
    )
    assert res.intent == RouterIntent.REWRITE
    assert res.cleaned_text == "Hello, world!"
    assert res.actions[0].type == ActionType.TYPE


def test_hinglish_prompts_and_vision_payload(monkeypatch):
    cfg = VibesConfig()
    cfg.language_mode = "hinglish_roman"
    router = SmartRouter(cfg)
    prompt = router._build_system_prompt("casual")
    assert "Romanized Hinglish" in prompt

    cfg.language_mode = "hinglish_to_english"
    prompt_en = router._build_system_prompt("professional")
    assert "Translate and polish" in prompt_en

    # Test Vision payload formatting for Gemini
    captured_bodies = []

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "intent": "ASK_SCREEN",
                                            "cleaned_text": "It is a **TypeError** on line 4.",
                                            "actions": [],
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }

    class FakeClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            pass

        async def post(self, _url, json=None, **_kw):
            captured_bodies.append(json)
            return FakeResp()

    cfg.llm.backend = "gemini"
    cfg.llm.gemini_api_key = "test-key"
    monkeypatch.setattr("httpx.AsyncClient", FakeClient)

    ctx = WindowContext(hwnd=1, process_name="code.exe")
    res = asyncio.run(
        router.route("explain this error", VibesMode.AUTO, ctx, screenshot_b64="QUJD")
    )
    assert res.intent == RouterIntent.ASK_SCREEN
    assert "TypeError" in res.cleaned_text
    parts = captured_bodies[0]["contents"][0]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert parts[1]["inline_data"]["data"] == "QUJD"


def test_screen_capture_returns_valid_jpeg_base64(monkeypatch):
    class FakeShot:
        size = (1920, 1080)
        bgra = b"\x20\x40\x80\xff" * (1920 * 1080)

    class FakeMSS:
        monitors = [{"left": 0, "top": 0, "width": 1920, "height": 1080}]

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

        def grab(self, _region):
            return FakeShot()

    monkeypatch.setattr("mss.MSS", FakeMSS)
    b64, w, h = ScreenCapture.capture_active_window(hwnd=0, max_width=640, quality=60)
    assert len(b64) > 100
    assert w == 640
    assert h == 360


def test_snippets_webhooks_audio_cues_and_scratch_that(monkeypatch):
    router = FastPathRouter()
    snips = [VoiceSnippet(trigger_phrase="email sig", content="Best,\nAli")]
    hooks = [WebhookTrigger(trigger_phrase="lights off", url="http://localhost:5678/webhook/lights")]

    s_res = router.route("insert email sig", VibesMode.AUTO, snippets=snips)
    assert s_res is not None and s_res.actions[0].type == ActionType.TYPE
    assert s_res.actions[0].args["text"] == "Best,\nAli"

    w_res = router.route("run lights off", VibesMode.AUTO, webhooks=hooks)
    assert w_res is not None and w_res.actions[0].type == ActionType.WEBHOOK

    u_res = router.route("scratch that", VibesMode.AUTO)
    assert u_res is not None and u_res.actions[0].type == ActionType.SCRATCH_THAT

    # Audio cue synthesis
    buf = synthesize_chirp(520.0, 780.0, duration_ms=40.0, volume=0.3)
    assert isinstance(buf, np.ndarray)
    assert buf.dtype == np.float32
    assert buf.size > 100

    # Mocked webhook execution
    class FakeWhResp:
        status_code = 200

    class FakeWhClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            pass

        async def request(self, method, url, **_kw):
            assert method == "POST"
            assert url == "http://localhost:5678/webhook/lights"
            return FakeWhResp()

    monkeypatch.setattr("httpx.AsyncClient", FakeWhClient)
    ok, msg = asyncio.run(fire_webhook(hooks[0], transcript="lights off", app="desktop"))
    assert ok is True and "200" in msg

    # Scratch-that undo tracking in Orchestrator
    cfg = VibesConfig()
    orch = VibesOrchestrator(cfg)
    ctx = WindowContext(hwnd=42, process_name="notepad.exe")
    monkeypatch.setattr(orch.action_executor, "execute_plan", lambda *_a, **_kw: (True, "ok"))

    from vibes.models import ActionStep

    orch._execute_v2_actions(
        [ActionStep(type=ActionType.TYPE, args={"text": "hello", "submit": False})],
        ctx,
        "hello",
    )
    assert orch._last_injection_hwnd == 42

    ok_u, _ = orch._execute_v2_actions([ActionStep(type=ActionType.SCRATCH_THAT)], ctx, "scratch that")
    assert ok_u is True
    assert orch._last_injection_hwnd == 0
