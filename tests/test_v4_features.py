"""Unit tests for Vibes v4.0: HandsFreeListener, AudioHub, WebAgent, DesktopAgent, HUDs, and Agent Routing."""

import asyncio
import sys
import threading
import time

import numpy as np
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from vibes.agent.desktop_agent import DesktopAgent
from vibes.agent.dom_distiller import is_destructive_element_text
from vibes.agent.web_agent import WebAgent
from vibes.config import VibesConfig
from vibes.models import (
    ActionType,
    DesktopStepPlan,
    VibesMode,
    WebStepAction,
    WebStepPlan,
    WindowContext,
)
from vibes.overlay.agent_hud import AgentMissionHud, CommandConfirmCard
from vibes.router.fast_path import FastPathRouter
from vibes.router.smart_router import SmartRouter
from vibes.voice.recorder import AudioHub
from vibes.voice.wake_word import HandsFreeListener, WAKE_FRAME_SAMPLES


def test_hands_free_wake_word_auto_endpoint_and_mute_guard():
    hub = AudioHub()
    woke = threading.Event()
    utt_ev = threading.Event()
    captured: list[np.ndarray] = []

    class FakeWakeModel:
        def __init__(self):
            self.calls = 0

        def predict(self, _pcm16):
            self.calls += 1
            # Trigger on 2nd frame
            return {"hey_jarvis": 0.85 if self.calls == 2 else 0.05}

        def reset(self):
            pass

    listener = HandsFreeListener(
        audio_hub=hub,
        threshold=0.55,
        silence_timeout_sec=0.18,
        min_utterance_sec=0.16,
        on_wake=woke.set,
        on_utterance=lambda audio, _fu: (captured.append(audio), utt_ev.set()),
    )
    listener._enabled = True
    listener._model = FakeWakeModel()

    # Acoustic self-trigger protection blocks prediction while muted
    listener.mute_for(0.5)
    speech_frame = np.ones(WAKE_FRAME_SAMPLES, dtype=np.float32) * 0.2
    listener._process_80ms_frame(speech_frame)
    assert listener._model.calls == 0

    # Clear mute -> frame 1 (pre-roll), frame 2 (wake trigger!)
    listener._paused_until = 0.0
    listener._process_80ms_frame(speech_frame)
    listener._process_80ms_frame(speech_frame)
    assert woke.wait(timeout=0.5)
    assert listener.is_capturing is True

    # Feed 2 more speech frames, then silence past silence_timeout_sec
    listener._process_80ms_frame(speech_frame)
    listener._process_80ms_frame(speech_frame)
    time.sleep(0.22)
    silent_frame = np.zeros(WAKE_FRAME_SAMPLES, dtype=np.float32)
    listener._process_80ms_frame(silent_frame)

    assert utt_ev.wait(timeout=0.5)
    assert len(captured) == 1
    assert captured[0].size > 0


def test_fast_path_v4_shortcuts_and_agent_triggers():
    r = FastPathRouter()

    # Hands-free voice controls
    assert r.route("hands free on", VibesMode.AUTO).actions[0].type == ActionType.HANDS_FREE_ON
    assert r.route("go to sleep", VibesMode.AUTO).actions[0].type == ActionType.HANDS_FREE_OFF

    # Instant website bookmarks & domains
    yt = r.route("open youtube", VibesMode.AUTO)
    assert yt.actions[0].type == ActionType.OPEN_URL
    assert yt.actions[0].args["url"] == "https://www.youtube.com"

    dom = r.route("open docs.python.org", VibesMode.AUTO)
    assert dom.actions[0].type == ActionType.OPEN_URL
    assert dom.actions[0].args["url"] == "https://docs.python.org"

    cb = r.route("open portal", VibesMode.AUTO, custom_bookmarks={"portal": "https://intranet.local"})
    assert cb.actions[0].args["url"] == "https://intranet.local"

    # Autonomous WebAgent triggers
    w1 = r.route("Open YouTube and play Interstellar theme", VibesMode.AUTO)
    assert w1.actions[0].type == ActionType.WEB_AGENT
    w2 = r.route("go to github and open trending", VibesMode.AUTO)
    assert w2.actions[0].type == ActionType.WEB_AGENT
    w3 = r.route("summarize this website", VibesMode.AUTO)
    assert w3.actions[0].type == ActionType.WEB_AGENT

    # Autonomous DesktopAgent triggers
    d1 = r.route("agent open notepad and write fizzbuzz", VibesMode.AUTO)
    assert d1.actions[0].type == ActionType.DESKTOP_AGENT
    assert "notepad" in d1.actions[0].args["goal"]


def test_destructive_element_detection():
    assert is_destructive_element_text("Place Order") is True
    assert is_destructive_element_text("Buy Now") is True
    assert is_destructive_element_text("Delete Account") is True
    assert is_destructive_element_text("Send Email") is True
    assert is_destructive_element_text("Search YouTube") is False
    assert is_destructive_element_text("Play Video") is False


def test_web_agent_loop_and_destructive_gate(monkeypatch):
    agent = WebAgent()
    try:
        class FakeLocator:
            @property
            def first(self):
                return self

            async def scroll_into_view_if_needed(self, **_kw):
                pass

            async def click(self, **_kw):
                pass

            async def fill(self, *_a, **_kw):
                pass

            async def press(self, *_a, **_kw):
                pass

        class FakePage:
            url = "https://shop.example.com"

            async def evaluate(self, _js):
                return {
                    "url": self.url,
                    "title": "Shop",
                    "elements": [{"id": 7, "tag": "button", "role": "button", "text": "Place Order", "href": ""}],
                    "page_excerpt": "Cart total $50",
                }

            def locator(self, _sel):
                return FakeLocator()

        async def fake_get_page():
            return FakePage()

        monkeypatch.setattr(agent, "_get_active_page", fake_get_page)

        # Destructive CLICK must pause for confirm_fn and abort if False
        async def plan_destructive(_g, _dom, _hist):
            return WebStepPlan(action=WebStepAction.CLICK, args={"element_id": 7}, thought="Click Place Order")

        ok, msg = agent.run_mission_sync(
            goal="checkout",
            planner_fn=plan_destructive,
            confirm_fn=lambda _t, _d: False,
        )
        assert ok is False and "Cancelled" in msg

        # Normal DONE mission succeeds
        async def plan_done(_g, _dom, _hist):
            return WebStepPlan(action=WebStepAction.DONE, args={"summary": "Playing Interstellar"}, thought="Done")

        ok2, msg2 = agent.run_mission_sync(goal="play music", planner_fn=plan_done)
        assert ok2 is True and msg2 == "Playing Interstellar"
    finally:
        agent.shutdown()


def test_desktop_agent_and_huds(monkeypatch):
    class FakeInspector:
        def capture(self, include_tree=True):
            return WindowContext(hwnd=1, process_name="notepad.exe", window_title="Untitled")

    class FakeExec:
        def execute_plan(self, *_a, **_kw):
            return True, "Typed"

    agent = DesktopAgent(FakeInspector(), FakeExec(), max_steps=4)
    step_idx = {"n": 0}

    async def fake_plan(_g, _ctx, _hist):
        step_idx["n"] += 1
        if step_idx["n"] == 1:
            return DesktopStepPlan(action="TYPE", args={"text": "print(1)"}, thought="Write code")
        return DesktopStepPlan(action="DONE", done=True, summary="Finished script")

    ok, msg = agent.run_mission("write script", fake_plan)
    assert ok is True and msg == "Finished script"

    _app = QApplication.instance() or QApplication(sys.argv)
    hud = AgentMissionHud()
    hud.update_mission("WebAgent", 2, 12, "Typing query...", QPoint(500, 500))
    assert hud.isVisible() is True
    hud.close()

    card = CommandConfirmCard()
    card.prompt("Confirm", "Run command?", QPoint(500, 500))
    assert card.isVisible() is True
    card.close()


def test_smart_router_v4_planners(monkeypatch):
    cfg = VibesConfig()
    router = SmartRouter(cfg)

    async def fake_web_json(_sys, _usr):
        return {"action": "GOTO", "args": {"url": "https://github.com"}, "thought": "Open GitHub"}

    monkeypatch.setattr(router, "_call_llm_json", fake_web_json)
    wp = asyncio.run(router.plan_web_step("open github", {"url": "", "elements": []}, []))
    assert wp.action == WebStepAction.GOTO and wp.args["url"] == "https://github.com"

    async def fake_shell_json(_sys, _usr):
        return {"command": "Remove-Item -Recurse ./tmp", "explanation": "Deletes tmp", "destructive": True}

    monkeypatch.setattr(router, "_call_llm_json", fake_shell_json)
    sp = asyncio.run(router.generate_shell_command("delete tmp folder"))
    assert sp.destructive is True and "Remove-Item" in sp.command

