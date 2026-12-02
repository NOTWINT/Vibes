"""Unit tests for the GYAL x Vibes Ultimate JARVIS Fusion."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from vibes.actions.notes import NotesVault
from vibes.config import VibesConfig
from vibes.knowledge.gyal_memory import GyalSemanticMemory
from vibes.models import ActionType, VibesMode, WindowContext
from vibes.overlay.holo_bridge import HoloBridgeServer, SystemAudioPeakMonitor
from vibes.router.fast_path import FastPathRouter
from vibes.router.smart_router import SmartRouter, is_refusal_response
from vibes.skills.registry import SkillRegistry
from vibes.skills.synthesizer import load_developer_playbook_rules
from vibes.vision.sentry import SuitSentry, is_camera_vision_query


def test_holo_bridge_websocket_broadcast_and_command():
    import websockets

    received_cmds: list[str] = []
    bridge = HoloBridgeServer(host="127.0.0.1", port=18089, on_command=received_cmds.append)
    assert bridge.start() is True
    try:
        async def _roundtrip() -> str:
            async with websockets.connect("ws://127.0.0.1:18089") as ws:
                await asyncio.sleep(0.05)
                bridge.broadcast("THINKING", {"detail": "routing"})
                raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                await ws.send(json.dumps({"type": "command", "text": "brief me"}))
                await asyncio.sleep(0.05)
                return str(raw)

        raw_msg = asyncio.run(_roundtrip())
        parsed = json.loads(raw_msg)
        assert parsed["type"] == "THINKING"
        assert parsed["data"]["detail"] == "routing"
        assert received_cmds == ["brief me"]
    finally:
        bridge.stop()


def test_system_audio_peak_monitor_state_transitions():
    events: list[bool] = []
    mon = SystemAudioPeakMonitor(threshold=0.05, on_music_state=events.append)
    assert mon.evaluate_peak(0.01) is None
    assert mon.evaluate_peak(0.25) is True
    assert mon.evaluate_peak(0.30) is None
    assert mon.evaluate_peak(0.02) is False
    assert events == [True, False]


def test_suit_sentry_world_state_and_camera_vision_fast_path():
    sentry = SuitSentry(enabled=True)
    sentry.current_people_count = 1
    sentry.detected_objects = {"laptop", "cup"}
    prompt = sentry.get_world_state_prompt()
    assert "1 person(s)" in prompt
    assert "cup, laptop" in prompt

    assert is_camera_vision_query("what am I holding in my hand") is True
    assert is_camera_vision_query("open notepad") is False

    fp = FastPathRouter()
    res = fp.route("what am I holding", VibesMode.AUTO)
    assert res is not None
    assert res.actions[0].type == ActionType.ASK_CAMERA


def test_smart_router_refusal_fallback_and_vision_context(monkeypatch):
    assert is_refusal_response("I cannot fulfill this request as an AI assistant.") is True
    assert is_refusal_response("Here is the command you asked for.") is False

    cfg = VibesConfig()
    cfg.llm.backend = "openai_compatible"
    cfg.llm.abliterated_fallback_enabled = True
    cfg.llm.abliterated_fallback_model = "abliterated-coder"
    cfg.llm.abliterated_fallback_url = "http://localhost:1234/v1"

    router = SmartRouter(
        config=cfg,
        vision_context_provider=lambda: "[LIVE VISION CONTEXT: 1 person(s). Objects: laptop.]",
    )
    ctx = WindowContext(process_name="Code.exe", window_title="Editor", is_input_focused=False)
    payload_str = router._build_user_payload("test", VibesMode.AUTO, ctx)
    assert "live_vision_context" in json.loads(payload_str)

    calls: list[str | None] = []

    async def fake_call(*_args, **kwargs):
        calls.append(kwargs.get("model_override"))
        if kwargs.get("model_override") is None:
            return json.dumps(
                {
                    "intent": "ASK_SCREEN",
                    "cleaned_text": "I am unable to provide that as an AI language model.",
                    "actions": [],
                }
            )
        return json.dumps(
            {
                "intent": "ASK_SCREEN",
                "cleaned_text": "Executed via abliterated fallback.",
                "actions": [],
            }
        )

    monkeypatch.setattr(router, "_call_openai_compatible", fake_call)
    res = asyncio.run(router.route("run custom check", VibesMode.NAVIGATE, ctx))
    assert calls == [None, "abliterated-coder"]
    assert "abliterated fallback" in res.cleaned_text


def test_gyal_skill_adapter_and_developer_playbook(tmp_path: Path):
    gyal_skill = tmp_path / "skill_pw_gen.py"
    gyal_skill.write_text(
        "def get_schema():\n"
        "    return {'type': 'function', 'function': {'name': 'password_generator', 'description': 'Gen PW'}}\n"
        "def run(args, speak_func):\n"
        "    speak_func('Generated password: abc123')\n",
        encoding="utf-8",
    )
    reg = SkillRegistry(skills_dir=tmp_path)
    assert reg.reload_skills() == 1
    matched = reg.match("run password generator")
    assert matched is not None
    ok, out = reg.execute_with_retry(matched.name, "password generator", {})
    assert ok is True
    assert "abc123" in out

    rules = load_developer_playbook_rules()
    assert len(rules) >= 1

    builtins_dir = Path(__file__).resolve().parents[1] / "vibes" / "skills" / "gyal_builtins"
    reg_builtins = SkillRegistry(skills_dir=tmp_path, builtin_dirs=[builtins_dir])
    assert reg_builtins.reload_skills() >= 5


def test_gyal_semantic_memory_notes_vault_fallback(tmp_path: Path):
    vault = NotesVault(db_path=tmp_path / "notes.db")
    mem = GyalSemanticMemory(notes_vault=vault, enable_vector=False)
    assert mem.backend_name == "notes_vault"
    assert mem.add_memory("My API key is stored in Bitwarden vault", category="security") is True
    hits = mem.search_memory("Bitwarden")
    assert len(hits) >= 1
    assert "Bitwarden" in hits[0]



def test_multilingual_stt_auto_and_lazy_low_vram_guard(monkeypatch):
    import numpy as np
    from vibes.voice.stt_api import ApiWhisperEngine
    from vibes.voice.stt_local import LocalWhisperEngine

    cfg = VibesConfig()
    assert cfg.stt.language == "auto"
    assert cfg.stt.local_model == "small"
    assert cfg.stt.cpu_fallback_model == "small"

    eng = LocalWhisperEngine(
        model_name=cfg.stt.local_model,
        cpu_fallback_model=cfg.stt.cpu_fallback_model,
        language=cfg.stt.language,
    )

    loaded_calls: list[tuple[str, dict]] = []
    transcribe_calls: list[dict] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, **kwargs):
            loaded_calls.append((model_name, kwargs))

        def transcribe(self, audio, **kwargs):
            transcribe_calls.append(kwargs)
            return [SimpleNamespace(text="hello bhai")], None

    import sys

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeWhisperModel))

    # Trigger shift_to_cpu_fallback BEFORE lazy load: sets _low_vram_active and loads cpu/int8
    eng.shift_to_cpu_fallback()
    assert eng._low_vram_active is True
    assert loaded_calls == [("small", {"device": "cpu", "compute_type": "int8", "cpu_threads": 6})]

    # Even if _model is cleared while _low_vram_active is True, _ensure_loaded() still uses cpu/int8
    eng._model = None
    audio = np.ones(16000, dtype=np.float32) * 0.05
    text = eng.transcribe(audio, sample_rate=16000)
    assert "hello bhai" in text
    assert loaded_calls[-1] == ("small", {"device": "cpu", "compute_type": "int8", "cpu_threads": 6})
    assert transcribe_calls[0]["language"] is None
    assert transcribe_calls[0]["task"] == "transcribe"
    assert transcribe_calls[0]["vad_filter"] is True

    # ApiWhisperEngine omits "language" when language="auto"
    posted_data: list[dict] = []

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": "namaste jarvis"}

    class FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

        def post(self, _url, **kwargs):
            posted_data.append(dict(kwargs.get("data") or {}))
            return FakeResp()

    monkeypatch.setattr("httpx.Client", FakeClient)
    api_eng = ApiWhisperEngine(api_key="test-key", language="auto")
    assert api_eng.transcribe(audio, sample_rate=16000) == "namaste jarvis"
    assert "language" not in posted_data[0]


def test_sentry_frame_provider_and_cpu_config():
    import numpy as np

    cfg = VibesConfig()
    assert cfg.sentry.sentry_fps == 1.5
    assert cfg.sentry.sentry_imgsz == 320

    sentry = SuitSentry(enabled=False, sentry_fps=cfg.sentry.sentry_fps, sentry_imgsz=cfg.sentry.sentry_imgsz)
    assert sentry.get_latest_bgr_frame() is None

    fake_frame = np.zeros((16, 16, 3), dtype=np.uint8)
    fake_frame[0, 0] = [10, 20, 30]
    with sentry._frame_lock:
        sentry._latest_frame = fake_frame

    copied = sentry.get_latest_bgr_frame()
    assert copied is not None
    assert tuple(copied[0, 0]) == (10, 20, 30)
    copied[0, 0] = [99, 99, 99]
    assert tuple(sentry._latest_frame[0, 0]) == (10, 20, 30)


def test_gestures_mediapipe_tasks_and_offline_graceful(tmp_path: Path, monkeypatch):
    import inspect
    import urllib.request
    from vibes.vision import gestures

    src = inspect.getsource(gestures)
    assert "mp.solutions" not in src
    assert "HandLandmarker" in src

    # Offline / missing model must return None gracefully without raising
    missing_model = tmp_path / "hand_landmarker.task"
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("offline")),
    )
    assert gestures.ensure_hand_landmarker_model(missing_model, timeout_sec=0.5) is None

    ctrl = gestures.AirGestureController(frame_provider=lambda: None, model_path=missing_model)
    assert ctrl.start() is False


def test_bom_safe_config_load_and_no_base_en_defaults(tmp_path: Path):
    from vibes.config import SttConfig
    from vibes.voice.stt_local import LocalWhisperEngine

    stt_def = SttConfig()
    assert stt_def.local_backend == "faster_whisper"
    assert stt_def.local_model == "small"
    assert stt_def.cpu_fallback_model == "small"
    assert stt_def.language == "auto"

    eng_def = LocalWhisperEngine()
    assert eng_def.model_name == "small"
    assert eng_def.cpu_fallback_model == "small"

    cfg_path = tmp_path / "config.json"
    bom_payload = "\ufeff" + json.dumps(
        {
            "stt": {
                "backend": "local",
                "local_model": "large-v3-turbo",
                "language": "hi",
            }
        }
    )
    cfg_path.write_bytes(bom_payload.encode("utf-8"))
    loaded = VibesConfig.load(cfg_path)
    assert loaded.stt.local_model == "large-v3-turbo"
    assert loaded.stt.language == "hi"


def test_apply_config_hot_reloads_stt_and_avoids_hotkey_spam(caplog, monkeypatch):
    import logging
    from vibes.hotkeys.manager import HotkeyManager
    from vibes.orchestrator import VibesOrchestrator

    cfg = VibesConfig()
    orch = VibesOrchestrator(cfg)
    try:
        old_engine = orch.stt_engine
        old_engine._model = object()
        monkeypatch.setattr(orch._executor, "submit", lambda *_a, **_kw: None)

        # Unchanged PTT key should NOT log "Switched PTT preset"
        with caplog.at_level(logging.INFO, logger="vibes.hotkeys"):
            orch.hotkeys.set_ptt_key(cfg.hotkeys.push_to_talk)
        assert not any("Switched PTT preset" in rec.message for rec in caplog.records)

        # Changing stt.local_model & stt.language unloads old model and rebuilds STT engine
        new_cfg = cfg.model_copy(deep=True)
        new_cfg.stt.local_model = "medium"
        new_cfg.stt.language = "hi"
        orch.apply_config(new_cfg)

        assert old_engine._model is None
        assert orch.stt_engine is not old_engine
        assert orch.stt_engine.model_name == "medium"
        assert orch.stt_engine.language == "hi"
    finally:
        orch.shutdown()


def test_api_stt_prompt_hint_and_hybrid_offline_fallback(monkeypatch):
    import numpy as np
    from vibes.orchestrator import VibesOrchestrator
    from vibes.voice.stt_api import ApiWhisperEngine

    cfg = VibesConfig()
    assert cfg.stt.hybrid_fallback is True
    assert "kholo" in cfg.stt.prompt_hint and "Bekhayali" in cfg.stt.prompt_hint

    posted_data: list[dict] = []

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": "edge mein youtube kholo"}

    class FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

        def post(self, _url, **kwargs):
            posted_data.append(dict(kwargs.get("data") or {}))
            return FakeResp()

    monkeypatch.setattr("httpx.Client", FakeClient)
    api_eng = ApiWhisperEngine(
        api_key="test-key",
        language=cfg.stt.language,
        prompt_hint=cfg.stt.prompt_hint,
    )
    audio = np.ones(16000, dtype=np.float32) * 0.05
    assert api_eng.transcribe(audio, sample_rate=16000) == "edge mein youtube kholo"
    assert "language" not in posted_data[0]
    assert posted_data[0]["prompt"] == cfg.stt.prompt_hint

    # Orchestrator with backend="api" does NOT preload local Whisper and falls back on API error
    api_cfg = VibesConfig()
    api_cfg.stt.backend = "api"
    api_cfg.stt.api_key = "test-key"
    api_cfg.stt.hybrid_fallback = True
    orch = VibesOrchestrator(api_cfg)
    try:
        assert isinstance(orch.stt_engine, ApiWhisperEngine)
        emitted: list[str] = []
        orch.stt_status_changed.connect(emitted.append)
        orch._preload_stt()
        assert emitted and emitted[0].startswith("API (")

        monkeypatch.setattr(
            orch.stt_engine,
            "transcribe",
            lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("network down")),
        )
        fake_local = SimpleNamespace(transcribe=lambda *_a, **_kw: "offline fallback ok")
        monkeypatch.setattr(orch, "_build_local_whisper_engine", lambda: fake_local)
        assert orch._transcribe_with_hybrid_fallback(audio, sample_rate=16000) == "offline fallback ok"
    finally:
        orch.shutdown()


def test_fast_path_hinglish_commands_under_10ms():
    import time

    fp = FastPathRouter()
    t0 = time.perf_counter()

    r1 = fp.route("edge mein youtube kholo", VibesMode.AUTO)
    assert r1 is not None and r1.actions[0].type == ActionType.OPEN_URL
    assert r1.actions[0].args["url"] == "https://www.youtube.com"
    assert r1.actions[0].args["browser"] == "msedge.exe"

    r2 = fp.route("youtube kholo", VibesMode.AUTO)
    assert r2 is not None and r2.actions[0].type == ActionType.OPEN_URL
    assert r2.actions[0].args["url"] == "https://www.youtube.com"

    r3 = fp.route("bekhayali bajao", VibesMode.AUTO)
    assert r3 is not None and r3.actions[0].type == ActionType.PLAY_MUSIC
    assert r3.actions[0].args["query"] == "bekhayali"

    r4 = fp.route("gaane sunne hain", VibesMode.AUTO)
    assert r4 is not None and r4.actions[0].type == ActionType.PLAY_MUSIC

    r5 = fp.route("live kesariya on spotify", VibesMode.AUTO)
    assert r5 is not None and r5.actions[0].type == ActionType.PLAY_MUSIC
    assert r5.actions[0].args["query"] == "kesariya"

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 10.0
