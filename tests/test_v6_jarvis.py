"""Unit tests for Vibes v6.0 ('Self-Evolving J.A.R.V.I.S. Edition')."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import numpy as np

from vibes.actions.briefing import build_tactical_briefing
from vibes.actions.dev_copilot import extract_traceback_from_text
from vibes.actions.notes import NotesVault
from vibes.actions.process_watcher import ProcessWatcher
from vibes.audio.prosody import MOODS, ProsodyEngine
from vibes.audio.soundscape import generate_soundscape_waveform
from vibes.audio.tts import OfflineTtsEngine
from vibes.bridge.hardware import HardwareBridge
from vibes.bridge.server import create_bridge_app
from vibes.config import HardwareDeviceConfig
from vibes.learning.evolution import SelfLearningEngine
from vibes.models import ActionType, VibesMode
from vibes.router.fast_path import FastPathRouter
from vibes.skills.registry import SkillRegistry
from vibes.skills.repair import repair_failed_skill
from vibes.voice.audio_fx import condition_mic_audio, is_whisper_hallucination
from vibes.voice.recorder import AudioHub
from vibes.voice.wake_word import HandsFreeListener
from vibes.windows_control.window_magic import parse_split_command


def test_prosody_mood_humanizer_and_blend_parser():
    p = ProsodyEngine()
    assert p.classify_mood("Warning: battery critical!", persona="karen", event_type="low_battery") == "urgent"
    assert p.classify_mood("Sure... totally fine.", persona="karen", event_type="banter") == "sarcastic"
    assert p.classify_mood("Welcome back!", persona="jarvis") in MOODS

    human = p.humanize_text("- CPU is at **42%** on https://github.com/openai/whisper")
    assert "forty-two percent" in human
    assert "https://" not in human
    assert "**" not in human
    assert "github.com" in human

    blend = p.parse_voice_blend("af_heart:65,af_bella:35")
    assert len(blend) == 2
    assert blend[0][0] == "af_heart" and abs(blend[0][1] - 0.65) < 1e-6
    assert blend[1][0] == "af_bella" and abs(blend[1][1] - 0.35) < 1e-6


def test_tts_edge_neural_fallback_to_kokoro_and_blending(tmp_path: Path):
    tts = OfflineTtsEngine(enabled=True, engine="auto", kokoro_blend="af_heart:65,af_bella:35", models_dir=tmp_path)
    fake_kokoro = MagicMock()
    fake_kokoro.get_voice_style.side_effect = [
        np.ones(4, dtype=np.float32) * 10.0,
        np.ones(4, dtype=np.float32) * 20.0,
    ]
    fake_kokoro.create.return_value = (np.ones(2400, dtype=np.float32) * 0.1, 24000)

    with (
        patch.object(tts, "_synth_edge_neural", return_value=None),
        patch.object(tts, "_get_kokoro", return_value=fake_kokoro),
    ):
        res = tts._synthesize_chunk("Hello world.", persona="karen", mood="warm", voice_override=None)

    assert res is not None
    samples, sr = res
    assert sr == 24000
    assert samples.size == 2400
    passed_voice = fake_kokoro.create.call_args.kwargs["voice"]
    assert np.allclose(passed_voice, np.ones(4, dtype=np.float32) * 13.5)


def test_audio_fx_conditioning_and_hallucination_filter():
    sr = 16000
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    # Quiet speech with DC offset
    raw = 0.01 * np.sin(2 * np.pi * 300 * t) + 0.25
    cond = condition_mic_audio(raw, sample_rate=sr, target_rms=0.08, pad_ms=150.0)
    # 150ms pre + 150ms post = 4800 extra samples
    assert cond.size == raw.size + 4800
    # DC offset removed
    assert abs(float(np.mean(cond))) < 0.01
    # Auto-gain boosted quiet speech
    inner = cond[2400:-2400]
    assert float(np.sqrt(np.mean(inner * inner))) > 0.05

    # Whisper phantom hallucination on near-silence
    silence = np.zeros(16000, dtype=np.float32) + 1e-4
    assert is_whisper_hallucination("Thank you.", silence, sample_rate=sr) is True
    assert is_whisper_hallucination("thanks for watching", silence, sample_rate=sr) is True
    loud_speech = 0.1 * np.sin(2 * np.pi * 300 * t)
    assert is_whisper_hallucination("Thank you.", loud_speech, sample_rate=sr) is False


def test_self_learning_correction_reflex_prompt_and_sleep_cycle(tmp_path: Path):
    evo = SelfLearningEngine(db_path=tmp_path / "learning.db")
    fp = FastPathRouter()

    # 1. Correction auto-learning -> FastPathRouter override
    evo.record_turn("open git hub", "OPEN_APP", latency_ms=120.0, source="smart")
    corr = evo.extract_correction_phrase("no i meant open github")
    assert corr == "open github"
    info = evo.apply_correction(corr)
    assert info["alias_promoted"] is True

    res = fp.route("open git hub", mode=VibesMode.AUTO, learning_engine=evo)
    assert res is not None
    assert res.actions[0].type == ActionType.OPEN_URL
    assert "github.com" in res.actions[0].args["url"]

    # 2. 3x pattern Reflex Compilation trigger
    assert evo.record_turn("summarize my sprint", "ASK_SCREEN", latency_ms=900.0, source="smart") is None
    assert evo.record_turn("summarize my sprint", "ASK_SCREEN", latency_ms=850.0, source="smart") is None
    sug = evo.record_turn("summarize my sprint", "ASK_SCREEN", latency_ms=800.0, source="smart")
    assert sug is not None
    assert sug["hit_count"] == 3

    # 3. Adaptive STT prompt <= 190 chars
    prompt = evo.build_adaptive_stt_prompt(
        bookmarks={"youtube": "https://youtube.com", "github": "https://github.com"},
        workspace_names=[r"d:\Vibes", "my_super_long_project_name"],
    )
    assert 0 < len(prompt) <= 190

    # 4. NotesVault sleep-cycle deduplication
    vault = NotesVault(db_path=tmp_path / "memory.db")
    vault.save_note("Buy milk and eggs tomorrow", tags="todo")
    vault.save_note("Buy milk and eggs tomorrow", tags="todo")
    vault.save_note("Review quarterly architecture doc", tags="work")
    rep = evo.run_sleep_cycle(vault)
    assert rep["duplicates_removed"] == 1
    assert len(vault.search_notes(limit=10)) == 2


def test_skill_repair_ast_backup_and_confirm_gate(tmp_path: Path):
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    sk_file = skills_dir / "broken_skill.py"
    sk_file.write_text(
        'SKILL_META = {"name": "broken_skill", "description": "test", "triggers": ["broken"]}\n'
        'def run(query, ctx):\n'
        '    return 1 / 0\n',
        encoding="utf-8",
    )
    reg = SkillRegistry(skills_dir=skills_dir)
    reg.reload_skills()

    class _FakeRouter:
        async def repair_skill(self, _name, _src, _tb, _q):
            return (
                'SKILL_META = {"name": "broken_skill", "description": "fixed", "triggers": ["broken"]}\n'
                'def run(query, ctx):\n'
                '    return "fixed ok"\n'
            )

    confirmed_calls = []

    def _confirm(title, desc):
        confirmed_calls.append((title, desc))
        return True

    ok, msg = repair_failed_skill(
        sk_file,
        traceback_str="ZeroDivisionError: division by zero",
        query="broken",
        smart_router=_FakeRouter(),
        registry=reg,
        confirm_fn=_confirm,
    )
    assert ok is True
    assert confirmed_calls
    assert (skills_dir / "broken_skill.py.bak").exists()
    run_ok, run_out = reg.execute_with_retry("broken_skill", "broken", {})
    assert run_ok is True and run_out == "fixed ok"


def test_workshop_briefing_watcher_copilot_split_bridge_hardware_soundscape(tmp_path: Path):
    # Workshop Mode toggles in FastPath
    fp = FastPathRouter()
    on_res = fp.route("workshop mode", VibesMode.AUTO)
    off_res = fp.route("stand by", VibesMode.AUTO)
    assert on_res and on_res.actions[0].type == ActionType.WORKSHOP_MODE_ON
    assert off_res and off_res.actions[0].type == ActionType.WORKSHOP_MODE_OFF

    # Workshop Mode barge-in in HandsFreeListener
    hub = AudioHub()
    barge_called = []
    hf = HandsFreeListener(audio_hub=hub, on_barge_in=lambda: barge_called.append(True))
    hf._enabled = True
    hf.set_workshop_mode(True)
    hf.set_tts_speaking(True)
    loud = np.ones(1280, dtype=np.float32) * 0.2
    hf._process_80ms_frame(loud)
    assert hf.is_capturing is True

    # TacticalBriefing offline resilience
    brief = build_tactical_briefing(persona="jarvis", notes_vault=None, pinned_repos=[], fetch_weather=False)
    assert "sir" in brief["spoken_summary"].lower()
    assert "CPU" in brief["card_markdown"]

    # ProcessWatcher exit & CPU-drop detection
    pw = ProcessWatcher(idle_drop_sec=10.0)
    wb, low, reason = pw.evaluate_sample(True, 25.0, False, None, 100.0)
    assert wb is True and reason is None
    wb, low, reason = pw.evaluate_sample(True, 0.5, wb, low, 102.0)
    assert reason is None and low == 102.0
    wb, low, reason = pw.evaluate_sample(True, 0.5, wb, low, 113.0)
    assert reason == "idle"
    _, _, exit_reason = pw.evaluate_sample(False, 0.0, wb, low, 114.0)
    assert exit_reason == "exited"

    # DevCopilot clipboard traceback extraction
    tb = extract_traceback_from_text('Traceback (most recent call last):\n  File "a.py", line 1\nValueError: bad')
    assert "ValueError" in tb
    assert extract_traceback_from_text("just normal text") == ""

    # WindowChoreography split parsing
    assert parse_split_command("split vs code left and edge right") == ("vs code", "edge")
    assert parse_split_command("terminal left, chrome right") == ("terminal", "chrome")

    # LAN Bridge token auth (401 without token, 200 with token)
    dispatched = []
    app = create_bridge_app(
        auth_token="secret1234567890",
        on_command=lambda c: dispatched.append(c),
        get_status=lambda: {"persona": "jarvis", "cpu_pct": 12, "ram_pct": 40, "now_playing": ""},
    )
    client = TestClient(app)
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status?token=secret1234567890").status_code == 200
    cmd_resp = client.post("/api/command?token=secret1234567890", json={"command": "brief me"})
    assert cmd_resp.status_code == 200 and dispatched == ["brief me"]

    # HardwareBridge HTTP dispatch
    hw = HardwareBridge()
    dev = HardwareDeviceConfig(name="desk_led", kind="http", endpoint="http://192.168.1.50", commands={"on": "/on"})
    with patch("vibes.bridge.hardware.httpx.Client") as mock_client:
        mock_inst = mock_client.return_value.__enter__.return_value
        mock_inst.get.return_value.raise_for_status.return_value = None
        hw_ok, hw_msg = hw.dispatch([dev], "desk_led", "on")
        assert hw_ok is True
        mock_inst.get.assert_called_once_with("http://192.168.1.50/on")

    # Procedural Soundscape waveform generation
    wf = generate_soundscape_waveform("evolution_learned", persona="jarvis")
    assert wf.dtype == np.float32 and wf.size > 1000
