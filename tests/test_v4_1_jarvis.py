"""Unit tests for Vibes v4.1 JARVIS Suite: wake-word fix, STT prompt, AST calc, Vault, Clipboard, Files, Terminal."""

import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from vibes.actions.calculator import convert_units, safe_eval_math
from vibes.actions.clipboard_history import ClipboardHistoryManager
from vibes.actions.command_runner import CommandRunner
from vibes.actions.file_finder import LocalFileFinder
from vibes.actions.notes import NotesVault
from vibes.models import ActionType, VibesMode, WindowContext
from vibes.router.fast_path import FastPathRouter
from vibes.voice.stt_local import LocalWhisperEngine
from vibes.voice.wake_word import HandsFreeListener
from vibes.voice.recorder import AudioHub


def test_wake_word_uses_model_names_kwarg(monkeypatch):
    captured = {}

    class FakeOWWUtils:
        @staticmethod
        def download_models(**kwargs):
            captured.update(kwargs)

    class FakeModel:
        def __init__(self, **_kw):
            pass

    monkeypatch.setitem(
        __import__("sys").modules,
        "openwakeword",
        SimpleNamespace(utils=FakeOWWUtils),
    )
    monkeypatch.setitem(
        __import__("sys").modules,
        "openwakeword.model",
        SimpleNamespace(Model=FakeModel),
    )

    hub = AudioHub()
    hf = HandsFreeListener(audio_hub=hub, model_name="hey_jarvis")
    hf._ensure_model_async()
    # Wait briefly for loader thread
    import time

    for _ in range(30):
        if "model_names" in captured:
            break
        time.sleep(0.02)
    assert captured.get("model_names") == ["hey_jarvis"]


def test_local_whisper_uses_vad_filter_and_initial_prompt():
    engine = LocalWhisperEngine(model_name="base.en")
    engine._device = "cuda"
    recorded_kwargs = {}

    class FakeModel:
        def transcribe(self, _audio, **kwargs):
            recorded_kwargs.update(kwargs)
            return [SimpleNamespace(text="hello")], None

    engine._model = FakeModel()
    out = engine.transcribe(np.ones(4000, dtype=np.float32) * 0.1)
    assert out == "hello"
    assert recorded_kwargs["vad_filter"] is True
    assert recorded_kwargs["condition_on_previous_text"] is False
    assert recorded_kwargs["beam_size"] == 5
    assert "Hey Jarvis" in recorded_kwargs["initial_prompt"]
    assert len(recorded_kwargs["initial_prompt"]) < 200


def test_ast_calculator_unit_converter_and_injection_rejection():
    val, fmt = safe_eval_math("15 percent of 4500")
    assert val == 675.0 and fmt == "675"

    _, fmt2 = safe_eval_math("square root of 144 + 2 to the power 3")
    assert fmt2 == "20"

    _, conv = convert_units(5, "km", "miles")
    assert conv.startswith("3.106")

    _, temp = convert_units(100, "celsius", "fahrenheit")
    assert temp == "212"

    # Reject arbitrary code injection
    with pytest.raises(ValueError):
        safe_eval_math("__import__('os').system('echo pwned')")


def test_notes_vault_fts5_and_daily_markdown_sync(tmp_path):
    db_path = tmp_path / "memory.db"
    md_dir = tmp_path / "daily"
    md_dir.mkdir()

    vault = NotesVault(db_path=db_path, markdown_folder=str(md_dir))
    nid = vault.save_note("Remember to benchmark faster-whisper on RTX 2050", app_name="code.exe")
    assert nid > 0

    hits = vault.search_notes("faster-whisper")
    assert len(hits) == 1
    assert "RTX 2050" in hits[0]["content"]

    md_files = list(md_dir.glob("*.md"))
    assert len(md_files) == 1
    assert "benchmark faster-whisper" in md_files[0].read_text(encoding="utf-8")


def test_clipboard_history_pause_resume_isolation():
    clip_state = {"val": "first clip"}
    mgr = ClipboardHistoryManager(clipboard_get=lambda: clip_state["val"])
    mgr.poll_once()
    assert mgr.get_clips() == ["first clip"]

    # While paused (e.g. TextInjector sentinel), polling must ignore changes
    with mgr.paused():
        clip_state["val"] = "__VIBES_SEL_SENTINEL__"
        mgr.poll_once()
        clip_state["val"] = "first clip"

    assert mgr.get_clips() == ["first clip"]

    clip_state["val"] = "second clip"
    mgr.poll_once()
    assert mgr.get_clips() == ["second clip", "first clip"]
    assert mgr.get_clip(2) == "first clip"


def test_local_file_finder_skips_ignored_dirs_and_finds_latest(tmp_path):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "old.pdf").write_text("old", encoding="utf-8")
    import time

    time.sleep(0.02)
    (dl / "report_final.pdf").write_text("new", encoding="utf-8")

    ignored = dl / "node_modules"
    ignored.mkdir()
    (ignored / "secret_report.js").write_text("skip", encoding="utf-8")

    finder = LocalFileFinder(roots=[dl])
    count = finder.build_index()
    assert count == 2
    assert finder.get_latest_download().name == "report_final.pdf"
    matches = finder.search("report")
    assert len(matches) == 1 and matches[0].name == "report_final.pdf"


def test_command_runner_strict_confirmation_gate():
    ran = {"count": 0}

    def fake_run(*_a, **_kw):
        ran["count"] += 1
        return subprocess.CompletedProcess(args=[], returncode=0, stdout="OK", stderr="")

    # Cancelled -> must NEVER execute
    ok, msg = CommandRunner.run_with_gate(
        "local ip",
        confirm_fn=lambda _t, _d: False,
        subprocess_run=fake_run,
    )
    assert ok is False and "cancelled" in msg.lower()
    assert ran["count"] == 0

    # Confirmed -> executes
    ok2, md = CommandRunner.run_with_gate(
        "local ip",
        confirm_fn=lambda _t, _d: True,
        subprocess_run=fake_run,
    )
    assert ok2 is True and "Exit 0" in md
    assert ran["count"] == 1


def test_fast_path_v4_1_all_new_commands():
    fp = FastPathRouter()
    ctx_edge = WindowContext(hwnd=1, process_name="msedge.exe")

    # In-Edge local shortcuts
    assert fp.route("next tab", VibesMode.AUTO, context=ctx_edge).actions[0].args["keys"] == ["ctrl", "tab"]
    assert fp.route("tab 3", VibesMode.AUTO, context=ctx_edge).actions[0].args["keys"] == ["ctrl", "3"]
    assert fp.route("private window", VibesMode.AUTO, context=ctx_edge).actions[0].args["keys"] == ["ctrl", "shift", "n"]

    # Window Magic & Virtual Desktops
    assert fp.route("pin window", VibesMode.AUTO).actions[0].type == ActionType.PIN_WINDOW
    assert fp.route("set opacity to 75", VibesMode.AUTO).actions[0].args["percent"] == 75
    assert fp.route("center window", VibesMode.AUTO).actions[0].type == ActionType.CENTER_WINDOW
    assert fp.route("next desktop", VibesMode.AUTO).actions[0].args["keys"] == ["ctrl", "win", "right"]

    # Vault, Clipboard, Calc, Terminal, TTS, Files, Bookmark Map
    assert fp.route("note that buy milk", VibesMode.AUTO).actions[0].type == ActionType.NOTE_SAVE
    assert fp.route("recall milk", VibesMode.AUTO).actions[0].type == ActionType.NOTE_RECALL
    assert fp.route("show clipboard", VibesMode.AUTO).actions[0].type == ActionType.CLIPBOARD_SHOW
    assert fp.route("paste previous", VibesMode.AUTO).actions[0].args["index"] == 2
    assert fp.route("calculate 15 percent of 4500", VibesMode.AUTO).actions[0].type == ActionType.CALCULATE
    assert fp.route("convert 5 km to miles", VibesMode.AUTO).actions[0].type == ActionType.CALCULATE
    assert fp.route("terminal disk space", VibesMode.AUTO).actions[0].type == ActionType.TERMINAL_CMD
    assert fp.route("speak on", VibesMode.AUTO).actions[0].args["enabled"] is True
    assert fp.route("open latest download", VibesMode.AUTO).actions[0].type == ActionType.FILE_OPEN
    assert fp.route("find file invoice", VibesMode.AUTO).actions[0].type == ActionType.FILE_FIND
    assert fp.route("map docs to docs.python.org", VibesMode.AUTO).actions[0].type == ActionType.MAP_BOOKMARK

