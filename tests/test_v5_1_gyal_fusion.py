"""Unit tests for Vibes v5.1 GYAL Fusion: DirectMusic, MediaMonitor, SkillRegistry, Hybrid Vault, SuitSentry."""

import sys
from types import SimpleNamespace

from PySide6.QtCore import Qt

from vibes.actions.music_engine import DirectMusicEngine, parse_first_youtube_video
from vibes.actions.notes import NotesVault
from vibes.models import ActionType, VibesMode
from vibes.router.fast_path import FastPathRouter
from vibes.skills.registry import SkillRegistry
from vibes.skills.synthesizer import scan_skill_ast, synthesize_and_save_with_gate
from vibes.vision.sentry import SuitSentry
from vibes.windows_control.media_monitor import MediaSessionMonitor, classify_dance_style


def test_direct_music_tier1_tier2_and_fast_path(monkeypatch):
    # Tier 1 HTML parsing
    fake_html = (
        '<script>var ytInitialData = {"contents":{"videoRenderer":'
        '{"videoId":"4NRXx6U8ABQ","title":{"runs":[{"text":"The Weeknd - Blinding Lights"}]}}}};</script>'
    )
    assert parse_first_youtube_video(fake_html) == ("4NRXx6U8ABQ", "The Weeknd - Blinding Lights")

    monkeypatch.setattr(
        "httpx.get",
        lambda *_a, **_kw: SimpleNamespace(status_code=200, text=fake_html),
    )
    url, title = DirectMusicEngine.resolve_youtube_url("blinding lights")
    assert url == "https://www.youtube.com/watch?v=4NRXx6U8ABQ"
    assert title == "The Weeknd - Blinding Lights"

    # Tier 2 yt-dlp fallback when Tier 1 fails
    monkeypatch.setattr("httpx.get", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("offline")))

    class FakeYDL:
        def __init__(self, *_a, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            pass

        def extract_info(self, *_a, **_kw):
            return {"entries": [{"id": "dQw4w9WgXcQ", "title": "Never Gonna Give You Up"}]}

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=FakeYDL))
    url2, title2 = DirectMusicEngine.resolve_youtube_url("rick astley")
    assert url2 == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert title2 == "Never Gonna Give You Up"

    # FastPath priority: "play blinding lights" -> PLAY_MUSIC (NOT WebAgent)
    fp = FastPathRouter()
    res = fp.route("play blinding lights", VibesMode.AUTO)
    assert res is not None and res.actions[0].type == ActionType.PLAY_MUSIC
    assert res.actions[0].args["query"] == "blinding lights"


def test_media_monitor_dance_style_and_fast_path():
    assert classify_dance_style("Billie Jean", "Michael Jackson") == "synth"
    assert classify_dance_style("METAMORPHOSIS", "INTERWORLD Phonk") == "hype"
    assert classify_dance_style("Rainy Cafe", "Lo-Fi") == "chill"

    mon = MediaSessionMonitor()
    emitted = []
    mon.track_changed.connect(lambda t, a, s, app: emitted.append((t, a, s, app)), Qt.DirectConnection)
    changed = mon.process_session_info(
        {"title": "Blinding Lights", "artist": "The Weeknd", "status": "PLAYING", "source_app": "msedge.exe"}
    )
    assert changed is True
    assert emitted == [("Blinding Lights", "The Weeknd", "PLAYING", "msedge.exe")]
    assert mon.get_now_playing()["title"] == "Blinding Lights"

    fp = FastPathRouter()
    assert fp.route("what song is this", VibesMode.AUTO).actions[0].type == ActionType.NOW_PLAYING
    assert fp.route("next song", VibesMode.AUTO).actions[0].args["op"] == "next"


def test_skill_registry_reflexive_retry_and_synthesizer_gate(tmp_path):
    skill_file = tmp_path / "pomodoro_ping.py"
    skill_file.write_text(
        'SKILL_META = {"name": "ping_skill", "description": "Test", "triggers": [r"^ping test$"]}\n'
        "def run(query, context):\n"
        "    if not context.get('_retry'):\n"
        "        raise RuntimeError('transient glitch')\n"
        "    return 'pong recovered'\n",
        encoding="utf-8",
    )

    reg = SkillRegistry(skills_dir=tmp_path)
    assert reg.reload_skills() == 1

    fp = FastPathRouter()
    res = fp.route("ping test", VibesMode.AUTO, skill_registry=reg)
    assert res is not None and res.actions[0].type == ActionType.RUN_SKILL

    # Reflexive retry recovers on 2nd attempt
    ok, msg = reg.execute_with_retry("ping_skill", "ping test", {})
    assert ok is True and msg == "pong recovered"

    # AST risk scan + strict confirmation gate
    valid, risk, warns = scan_skill_ast("import subprocess\ndef run(q, c): return 'x'")
    assert valid is True and risk == "DANGEROUS" and any("subprocess" in w for w in warns)

    class FakeRouter:
        async def synthesize_skill(self, _desc):
            return (
                'SKILL_META = {"name": "hello_skill", "description": "Hi", "triggers": [r"^say hi$"]}\n'
                "def run(q, c): return 'hi!'\n"
            )

    # Cancelled -> file must NOT be saved
    ok_c, _ = synthesize_and_save_with_gate(
        "say hi", FakeRouter(), reg, confirm_fn=lambda _t, _d: False, skills_dir=tmp_path
    )
    assert ok_c is False
    assert not (tmp_path / "say_hi.py").exists()

    # Confirmed -> saved & hot-reloaded
    ok_s, _ = synthesize_and_save_with_gate(
        "say hi", FakeRouter(), reg, confirm_fn=lambda _t, _d: True, skills_dir=tmp_path
    )
    assert ok_s is True
    assert (tmp_path / "say_hi.py").exists()
    assert reg.match("say hi") is not None


def test_notes_vault_hybrid_semantic_search(tmp_path):
    vault = NotesVault(db_path=tmp_path / "mem.db")
    vault.save_note("My favorite coffee shop is Blue Bottle downtown", tags="preference")
    vault.save_note("Quarterly tax filing deadline is April 15", tags="finance")

    # Typo / partial semantic query ("botle" / "coffe") that exact FTS5 misses
    hits = vault.hybrid_search("coffe botle")
    assert len(hits) >= 1
    assert "Blue Bottle" in hits[0]["content"]


def test_suit_sentry_welcome_back_and_shoulder_surf():
    welcomes = []
    surfs = []
    sentry = SuitSentry(
        enabled=True,
        absence_threshold_sec=300.0,
        cooldown_sec=30.0,
        shoulder_surf_action="minimize_active",
        on_welcome_back=welcomes.append,
        on_shoulder_surf=lambda w, act: surfs.append((w, act)),
    )

    # Absent at t=0, returns at t=310 -> Welcome Back
    assert sentry.process_detection_count(0, now_ts=0.0) is None
    msg = sentry.process_detection_count(1, now_ts=310.0)
    assert msg is not None and "Welcome back" in msg
    assert len(welcomes) == 1

    # 2 people detected while WhatsApp is open -> Shoulder-Surf Guard
    surf = sentry.process_detection_count(2, active_title="WhatsApp", active_proc="whatsapp.exe", now_ts=400.0)
    assert surf == "Company detected"
    assert surfs == [("Company detected", "minimize_active")]

