"""Comprehensive unit tests for Vibes v8.1 ('Cinema OS & Anime Intelligence')."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from vibes.actions.notes import NotesVault
from vibes.agents.swarm import HousePartySwarm
from vibes.config import VibesConfig
from vibes.learning.episodic import EpisodicMemory
from vibes.learning.precog import PrecogEngine
from vibes.models import ActionType, VibesMode
from vibes.persona.cartridges import CartridgeManager
from vibes.persona.council import MultiverseCouncil
from vibes.persona.domain import DomainExpansionManager
from vibes.persona.engine import PersonaEngine
from vibes.persona.tars_dials import clamp_dial, format_dial_directives, parse_dial_command
from vibes.persona.the_kick import TheKickGuard
from vibes.registry.catalog import FeatureCatalog
from vibes.router.fast_path import FastPathRouter
from vibes.ui.mind_palace import build_mind_palace_graph, connect_the_dots
from vibes.voice.mood_sensor import MoodSensor


def test_house_party_swarm_parallel_execution():
    swarm = HousePartySwarm()
    progress = []

    class _FakeKb:
        def hybrid_search(self, _q, top_k=3):
            return [{"citation": "design.md:L1", "chunk_text": "Use async workers for speed."}]

    class _FakeRouter:
        async def summarize_text(self, _inst, _ctx):
            return "1. Build worker pool. 2. Fuse results."

    with patch("vibes.agents.swarm.fetch_research_sources", return_value=[{"title": "Web", "snippet": "Parallelism"}]):
        res = swarm.run(
            "build async pipeline",
            knowledge_base=_FakeKb(),
            smart_router=_FakeRouter(),
            pinned_repos=[],
            on_progress=lambda s, p, m: progress.append((s, p, m)),
        )

    assert "Build worker pool" in res["forge"]
    assert "design.md:L1" in res["scout"]
    assert "CPU" in res["ops"]
    suits_seen = {s for s, _, _ in progress}
    assert suits_seen == {"SCOUT", "FORGE", "OPS"}


def test_tars_dials_parsing_clamping_and_directives():
    assert clamp_dial(-10) == 0
    assert clamp_dial(150) == 100
    assert parse_dial_command("set humor to 90 percent") == ("humor", 90)
    assert parse_dial_command("honesty 120 percent") == ("honesty", 100)
    assert parse_dial_command("verbosity 25%") == ("verbosity", 25)

    cfg = VibesConfig()
    cfg.persona.dials.humor = 0
    cfg.persona.dials.verbosity = 20
    directive = format_dial_directives(cfg.persona.dials)
    assert "humor=0%" in directive and "very concise" in directive

    pe = PersonaEngine(active_persona="karen", banter_level=2, humor_dial=0)
    assert pe.react_to_event("open_url", "github", mode=VibesMode.AUTO) is None


def test_matrix_cartridges_hot_swap():
    cfg = VibesConfig()
    cm = CartridgeManager()
    ok, cart, _ = cm.load("dev", cfg.cartridges)
    assert ok is True and cart is not None
    assert "pytest" in cm.get_vocab_terms()
    assert "Python" in cm.get_prompt_hint()

    msg = cm.unload()
    assert "Unloaded" in msg and cm.active is None


def test_multiverse_council_sequence_and_verdict():
    council = MultiverseCouncil()

    class _FakeRouter:
        async def generate_council_debate(self, _q):
            return {
                "jarvis_take": "Consider maintainability first.",
                "edith_take": "Ship fast with guardrails.",
                "karen_take": "Keep it simple and fun.",
                "final_verdict": "Ship a clean MVP today.",
            }

    debate = council.generate("Should we refactor?", smart_router=_FakeRouter())
    seq = council.build_voice_sequence(debate)
    assert [p for p, _, _ in seq] == ["jarvis", "edith", "karen", "karen"]
    assert "Ship a clean MVP today" in seq[-1][2]


def test_mind_palace_graph_construction_and_connect_the_dots(tmp_path: Path):
    vault = NotesVault(db_path=tmp_path / "memory.db")
    vault.save_note("FastAPI server bridge endpoint token auth", app_name="code.exe")
    vault.save_note("Token auth security and FastAPI CORS headers", app_name="msedge.exe")
    vault.save_note("Grocery list apples and bananas", app_name="notepad.exe")

    nodes, edges = build_mind_palace_graph(notes_vault=vault, sim_threshold=0.15)
    assert len(nodes) == 3
    assert len(edges) >= 1
    path = connect_the_dots("FastAPI server", "CORS headers", nodes, edges)
    assert len(path) >= 2


def test_mood_sensor_and_episodic_memory(tmp_path: Path):
    ms = MoodSensor()
    # Quiet late-night clip -> tired
    quiet = np.ones(16000, dtype=np.float32) * 0.01
    assert ms.analyze_audio(quiet, hour=23) == "tired"
    assert ms.analyze_audio(quiet, hour=1) == "tired"
    assert ms.should_soften_banter() is True

    # Energetic clip
    t = np.linspace(0, 1.0, 16000, endpoint=False, dtype=np.float32)
    loud = 0.2 * np.sin(2 * np.pi * 220 * t)
    assert ms.analyze_audio(loud, hour=14) == "energetic"

    # Episodic memory multi-day open threads
    ep = EpisodicMemory(db_path=tmp_path / "learning.db")
    ep.record_episode("shader bug", summary="Fixing HLSL bloom pass", date_str="2026-12-01")
    ep.record_episode("today task", summary="Writing tests", date_str="2026-12-02")
    yesterday = ep.recall_open_threads(exclude_today=True, today_str="2026-12-02")
    assert len(yesterday) == 1 and yesterday[0]["topic"] == "shader bug"
    ep.resolve_episode("shader bug")
    assert ep.recall_open_threads(exclude_today=True, today_str="2026-12-02") == []


def test_domain_expansion_precog_the_kick_and_catalog(tmp_path: Path):
    # Domain Expansion wallpaper save & guaranteed restore
    wp_calls = []
    dm = DomainExpansionManager()
    dm.expand(
        "infinite void",
        ambient_audio=False,
        wallpaper_path=r"C:\void.jpg",
        get_wp_fn=lambda: r"C:\original.jpg",
        set_wp_fn=lambda p: (wp_calls.append(p), True)[1],
    )
    assert dm.is_active is True and dm.saved_wallpaper == r"C:\original.jpg"
    dm.collapse(set_wp_fn=lambda p: (wp_calls.append(p), True)[1])
    assert dm.is_active is False
    assert wp_calls == [r"C:\void.jpg", r"C:\original.jpg"]

    # Precog Engine Markov >= 0.70 with >= 4 observations
    pr = PrecogEngine(db_path=tmp_path / "learning.db", cooldown_sec=60.0)
    for _ in range(4):
        pr.record_transition("code.exe", "open github")
    pr.record_transition("code.exe", "open youtube")
    pred = pr.predict_next("code.exe", min_prob=0.70, min_obs=4, now_ts=100.0)
    assert pred is not None and pred["action"] == "open github" and pred["probability"] == 0.8

    # The Kick anti-doomscroll guard & snooze
    kick = TheKickGuard(enabled=True, kick_minutes=15, watched_titles=["Shorts", "Reels"])
    assert kick.evaluate("YouTube Shorts - Funny", now_ts=0.0) is None
    assert kick.evaluate("YouTube Shorts - Funny", now_ts=905.0) == "kick"
    kick.snooze(5.0, now_ts=905.0)
    assert kick.evaluate("YouTube Shorts - Funny", now_ts=1000.0) is None

    # FeatureCatalog contains all v8.1 modules
    cat = FeatureCatalog()
    for fid in (
        "house_party_swarm",
        "tars_dials",
        "matrix_cartridges",
        "multiverse_council",
        "mind_palace",
        "mood_sensor",
        "episodic_memory",
        "domain_expansion",
        "precog_engine",
        "the_kick",
    ):
        assert cat.get(fid) is not None

    # FastPath v8.1 triggers
    fp = FastPathRouter()
    assert fp.route("house party protocol build rag", VibesMode.AUTO).actions[0].type == ActionType.SWARM_LAUNCH
    assert fp.route("set humor to 80 percent", VibesMode.AUTO).actions[0].type == ActionType.TARS_DIAL_SET
    assert fp.route("i know kung fu dev", VibesMode.AUTO).actions[0].type == ActionType.CARTRIDGE_LOAD
    assert fp.route("summon the council tabs vs spaces", VibesMode.AUTO).actions[0].type == ActionType.COUNCIL_DEBATE
    assert fp.route("open my mind palace", VibesMode.AUTO).actions[0].type == ActionType.MIND_PALACE_OPEN
    assert fp.route("domain expansion infinite void", VibesMode.AUTO).actions[0].type == ActionType.DOMAIN_EXPAND
    assert fp.route("collapse domain", VibesMode.AUTO).actions[0].type == ActionType.DOMAIN_COLLAPSE
    assert fp.route("do it", VibesMode.AUTO).actions[0].type == ActionType.PRECOG_ACCEPT
    assert fp.route("snooze kick", VibesMode.AUTO).actions[0].type == ActionType.KICK_SNOOZE


def test_ask_screen_visual_choice_fast_path_and_local_vlm_ocr_grounding():
    from vibes.models import RouterIntent
    from vibes.vision.screen_watcher import ScreenWatcher

    fp = FastPathRouter()
    for phrase in (
        "Which one should I watch?",
        "pick one on this page",
        "what should i watch here",
        "Hey Karen which video looks best to open",
        "Which ones are the best in all of these thumbnails?",
        "compare these thumbnails on screen",
        "rate these videos on this page",
    ):
        for mode in (VibesMode.AUTO, VibesMode.NAVIGATE):
            res = fp.route(phrase, mode)
            assert res is not None, f"Expected FastPath match for {phrase!r}"
            assert res.intent == RouterIntent.ASK_SCREEN
            assert res.actions[0].type == ActionType.ASK_SCREEN

    # Sector grid A1-C3 annotation produces valid RGB copy without mutating original
    from PIL import Image

    orig = Image.new("RGB", (600, 300), color=(20, 20, 20))
    annotated = ScreenWatcher.annotate_sector_grid(orig)
    assert annotated.size == (600, 300) and annotated.mode == "RGB"
    assert annotated.tobytes() != orig.tobytes()

    sw = ScreenWatcher(
        local_vlm_url="http://127.0.0.1:1234/v1",
        local_vlm_model="qwen3-vl-2b-instruct",
    )
    posted_calls = []

    class _FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "Watch 'Cyberpunk Tutorial' in sector A1 (top-left)."}}]}

    class _FakeAsyncClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, url, json=None):
            posted_calls.append((url, json))
            return _FakeResp()

    with patch("vibes.vision.screen_watcher.httpx.AsyncClient", _FakeAsyncClient):
        ans = sw.answer_visual_question(
            question="Which ones are the best in all of these thumbnails?",
            b64="FAKEB64DATA",
            window_title="YouTube",
            process_name="msedge.exe",
            ocr_text="Cyberpunk Tutorial\nLo-Fi Beats\nDaily News",
        )

    assert ans == "Watch 'Cyberpunk Tutorial' in sector A1 (top-left)."
    assert len(posted_calls) == 1
    url, body = posted_calls[0]
    assert url == "http://127.0.0.1:1234/v1/chat/completions"
    assert body["temperature"] == 0.5
    assert body["top_p"] == 0.8
    assert body["presence_penalty"] == 1.2
    assert body["max_tokens"] == 120
    sys_msg, usr_msg = body["messages"][0], body["messages"][1]
    assert sys_msg["role"] == "system" and "zero banter" in sys_msg["content"].lower()
    content_parts = usr_msg["content"]
    assert content_parts[0]["type"] == "text"
    assert "Cyberpunk Tutorial" in content_parts[0]["text"]
    assert "A1-C3" in content_parts[0]["text"]
    assert content_parts[1]["type"] == "image_url"
    assert content_parts[1]["image_url"]["url"] == "data:image/jpeg;base64,FAKEB64DATA"

