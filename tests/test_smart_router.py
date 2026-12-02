"""Unit tests for SmartRouter schema parsing, cleanup, and offline fallback."""

import asyncio
import json

from vibes.config import VibesConfig
from vibes.models import ActionType, RouterIntent, VibesMode, WindowContext
from vibes.router.smart_router import SmartRouter, extract_json_object
from vibes.router.text_cleanup import apply_custom_vocabulary, deterministic_cleanup


def test_extract_json_object_strips_markdown_fences():
    raw = '```json\n{"intent": "DICTATE", "cleaned_text": "Hello world.", "actions": []}\n```'
    parsed = extract_json_object(raw)
    assert parsed["intent"] == "DICTATE"
    assert parsed["cleaned_text"] == "Hello world."


def test_deterministic_cleanup_fillers_and_self_correction():
    raw = "um basically send it at 4 actually make that 5"
    cleaned = deterministic_cleanup(raw, tone="professional")
    assert "um" not in cleaned.lower()
    assert "basically" not in cleaned.lower()
    assert "send it at 5." in cleaned.lower()


def test_custom_vocabulary_replacement():
    text = "please open vibe assistant and check fast api"
    out = apply_custom_vocabulary(text, {"vibe assistant": "Vibes", "fast api": "FastAPI"})
    assert out == "please open Vibes and check FastAPI"


def test_smart_router_offline_fallback():
    cfg = VibesConfig()
    cfg.llm.backend = "gemini"
    cfg.llm.gemini_api_key = ""  # Force offline fallback
    router = SmartRouter(cfg)
    ctx = WindowContext(hwnd=1, process_name="notepad.exe", is_input_focused=True)

    res = asyncio.run(router.route("um hello world", VibesMode.AUTO, ctx))
    assert res.source == "offline_fallback"
    assert res.intent == RouterIntent.DICTATE
    assert res.cleaned_text == "Hello world."
    assert res.actions[0].type == ActionType.TYPE
    assert res.actions[0].args["text"] == "Hello world."


def test_smart_router_parses_mocked_llm_response(monkeypatch):
    cfg = VibesConfig()
    cfg.llm.backend = "openai_compatible"
    cfg.custom_vocabulary = {"claude": "Vibes"}
    router = SmartRouter(cfg)
    ctx = WindowContext(hwnd=1, process_name="discord.exe", is_input_focused=True)

    async def fake_openai(*_args, **_kwargs):
        return json.dumps(
            {
                "intent": "HYBRID",
                "cleaned_text": "hey claude is ready",
                "actions": [
                    {"type": "TYPE", "args": {"text": "hey claude is ready", "submit": True}},
                ],
            }
        )

    monkeypatch.setattr(router, "_call_openai_compatible", fake_openai)
    res = asyncio.run(router.route("hey claude is ready", VibesMode.AUTO, ctx))
    assert res.source == "smart"
    assert res.intent == RouterIntent.HYBRID
    assert res.cleaned_text == "hey Vibes is ready"
    assert res.actions[0].type == ActionType.TYPE

