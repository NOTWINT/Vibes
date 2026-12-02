"""Unit tests for Orchestrator error recovery (never stuck on Thinking) and STT CUDA->CPU fallback."""

from types import SimpleNamespace

import numpy as np

from vibes.config import VibesConfig
from vibes.models import PillState, WindowContext
from vibes.orchestrator import VibesOrchestrator
from vibes.voice.stt_local import LocalWhisperEngine


def test_orchestrator_returns_to_idle_on_stt_error_and_accepts_next_ptt(monkeypatch):
    cfg = VibesConfig()
    cfg.llm.gemini_api_key = ""
    orch = VibesOrchestrator(cfg)

    states: list[str] = []
    toasts: list[str] = []
    orch.state_changed.connect(states.append)
    orch.toast_ready.connect(lambda msg, _ms: toasts.append(msg))

    monkeypatch.setattr(
        orch.inspector,
        "capture",
        lambda include_tree=True: WindowContext(hwnd=1, process_name="notepad.exe", is_input_focused=True),
    )
    monkeypatch.setattr(orch.action_executor, "execute_plan", lambda *_a, **_kw: (True, "Typed 5 chars"))

    call_count = {"n": 0}

    def flaky_transcribe(_audio, sample_rate=16000):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
        return "hello"

    monkeypatch.setattr(orch.stt_engine, "transcribe", flaky_transcribe)
    monkeypatch.setattr(orch.stt_engine, "status", lambda: "Ready (CPU int8)")

    audio = np.ones(3200, dtype=np.float32) * 0.1

    # 1st invocation fails in STT -> must emit IDLE and toast error, and release lock
    orch._run_pipeline(audio)
    assert states[-1] == PillState.IDLE.value
    assert any("Error:" in t for t in toasts)
    assert orch._pipeline_lock.locked() is False

    # 2nd invocation must succeed cleanly
    states.clear()
    orch._run_pipeline(audio)
    assert PillState.EXECUTING.value in states
    assert states[-1] == PillState.IDLE.value
    assert call_count["n"] == 2


def test_local_whisper_cuda_runtime_error_falls_back_to_cpu(monkeypatch):
    engine = LocalWhisperEngine(model_name="base.en")
    engine._device = "cuda"
    engine._compute_type = "float16"

    class FakeCudaModel:
        def transcribe(self, *_a, **_kw):
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

    class FakeCpuModel:
        def transcribe(self, *_a, **_kw):
            return [SimpleNamespace(text="hello from cpu")], None

    engine._model = FakeCudaModel()

    def fake_load_model(force_cpu: bool = False):
        assert force_cpu is True
        engine._device = "cpu"
        engine._compute_type = "int8"
        engine._model = FakeCpuModel()

    monkeypatch.setattr(engine, "_load_model", fake_load_model)

    audio = np.ones(4000, dtype=np.float32) * 0.1
    text = engine.transcribe(audio, sample_rate=16000)
    assert text == "hello from cpu"
    assert engine._device == "cpu"
    assert engine._compute_type == "int8"

