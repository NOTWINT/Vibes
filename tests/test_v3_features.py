"""Unit tests for Vibes v3.0: audio/brightness, OS controls, OSD meter, timers, and Workspace Routines."""

import sys
import threading

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from vibes.actions.routines import RoutineRunner
from vibes.actions.timers import TimerManager, format_mm_ss
from vibes.config import VibesConfig
from vibes.models import ActionType, RoutineStep, VibesMode, WorkspaceRoutine
from vibes.overlay.pill_window import ToastChip, VibesPillWindow
from vibes.router.fast_path import FastPathRouter, parse_spoken_number
from vibes.windows_control.system_controls import SystemControls


def test_spoken_number_parsing_0_to_100():
    assert parse_spoken_number("zero") == 0
    assert parse_spoken_number("fifteen") == 15
    assert parse_spoken_number("forty five") == 45
    assert parse_spoken_number("seventy-two percent") == 72
    assert parse_spoken_number("100") == 100
    assert parse_spoken_number("hundred") == 100
    assert parse_spoken_number("one hundred") == 100


def test_fast_path_v3_volume_brightness_os_folders_timers_routines():
    cfg = VibesConfig()
    r = FastPathRouter()

    # Volume
    assert r.route("set volume to forty five", VibesMode.AUTO).actions[0].args["percent"] == 45
    assert r.route("volume up by 15", VibesMode.AUTO).actions[0].args["delta"] == 15
    assert r.route("volume down", VibesMode.AUTO).actions[0].args["delta"] == -10
    assert r.route("mute", VibesMode.AUTO).actions[0].type == ActionType.VOLUME_MUTE
    assert r.route("unmute", VibesMode.AUTO).actions[0].args["muted"] is False
    assert r.route("mute chrome", VibesMode.AUTO).actions[0].type == ActionType.APP_MUTE
    app_vol = r.route("set spotify volume to 25 percent", VibesMode.AUTO)
    assert app_vol.actions[0].type == ActionType.APP_VOLUME
    assert app_vol.actions[0].args == {"app": "spotify", "percent": 25}

    # Brightness
    assert r.route("set brightness to 80", VibesMode.AUTO).actions[0].args["percent"] == 80
    assert r.route("brightness down by 20", VibesMode.AUTO).actions[0].args["delta"] == -20
    assert r.route("dim screen", VibesMode.AUTO).actions[0].args["percent"] == 20
    assert r.route("full brightness", VibesMode.AUTO).actions[0].args["percent"] == 100

    # OS Controls, Telemetry, Folders
    assert r.route("dark mode", VibesMode.AUTO).actions[0].args["mode"] == "dark"
    assert r.route("light mode", VibesMode.AUTO).actions[0].args["mode"] == "light"
    assert r.route("screenshot", VibesMode.AUTO).actions[0].type == ActionType.SCREENSHOT
    assert r.route("snip screen", VibesMode.AUTO).actions[0].args["keys"] == ["win", "shift", "s"]
    assert r.route("open downloads", VibesMode.AUTO).actions[0].type == ActionType.OPEN_FOLDER
    assert r.route("bluetooth settings", VibesMode.AUTO).actions[0].type == ActionType.OPEN_FOLDER
    assert r.route("battery status", VibesMode.AUTO).actions[0].args["kind"] == "battery"
    assert r.route("system stats", VibesMode.AUTO).actions[0].args["kind"] == "stats"
    assert r.route("lock pc", VibesMode.AUTO).actions[0].type == ActionType.LOCK_PC
    assert r.route("sleep pc", VibesMode.AUTO).actions[0].type == ActionType.SLEEP_PC

    # Timers & Pomodoro
    t1 = r.route("set timer for five minutes", VibesMode.AUTO)
    assert t1.actions[0].type == ActionType.TIMER_START and t1.actions[0].args["seconds"] == 300
    t2 = r.route("start pomodoro", VibesMode.AUTO)
    assert t2.actions[0].type == ActionType.TIMER_START and t2.actions[0].args["seconds"] == 1500
    assert r.route("cancel timer", VibesMode.AUTO).actions[0].type == ActionType.TIMER_CANCEL
    assert r.route("time left", VibesMode.AUTO).actions[0].type == ActionType.TIMER_STATUS

    # Workspace Routines
    rt = r.route("activate coding mode", VibesMode.AUTO, routines=cfg.routines)
    assert rt is not None and rt.actions[0].type == ActionType.RUN_ROUTINE
    assert rt.actions[0].args["name"] == "coding mode"


def test_sleep_countdown_cancellation():
    sc = SystemControls()
    toasts: list[str] = []
    suspended = threading.Event()
    cancelled_toast = threading.Event()

    def on_toast(msg: str, _ms: float) -> None:
        toasts.append(msg)
        if "cancelled" in msg.lower():
            cancelled_toast.set()

    sc.request_sleep(on_toast, delay_sec=3.0, suspend_fn=suspended.set)
    assert any("Sleeping in 3s" in t for t in toasts)
    assert sc.cancel_sleep() is True
    assert cancelled_toast.wait(timeout=1.0)
    assert not suspended.is_set()


def test_timer_manager_formatting_tick_and_completion():
    assert format_mm_ss(0) == "00:00"
    assert format_mm_ss(65) == "01:05"
    assert format_mm_ss(1500) == "25:00"

    from PySide6.QtCore import Qt

    tm = TimerManager()
    ticks: list[str] = []
    done_ev = threading.Event()
    tm.tick.connect(ticks.append, Qt.DirectConnection)
    tm.finished.connect(lambda _lbl: done_ev.set(), Qt.DirectConnection)

    res = tm.start_timer(1, label="Quick")
    assert res == "00:01"
    assert tm.is_running() is True
    assert done_ev.wait(timeout=2.5)
    assert tm.is_running() is False
    assert ticks[-1] == ""


def test_routine_runner_executes_steps_in_order():
    events: list[tuple[str, object]] = []

    class FakeSys:
        def set_brightness(self, pct: int):
            events.append(("brightness", pct))
            return True, pct, ""

        def set_volume(self, pct: int):
            events.append(("volume", pct))
            return pct

        def set_app_mute(self, app: str, muted: bool):
            events.append(("mute_app", (app, muted)))
            return True, app

        def set_theme_mode(self, mode: str):
            events.append(("theme", mode))
            return True, mode

    class FakeLauncher:
        def launch(self, name: str):
            events.append(("open_app", name))
            return True, name

    class FakeExec:
        app_launcher = FakeLauncher()

        def execute_step(self, step):
            events.append(("step", step.args))
            return True, "ok"

    class FakeTimer:
        def start_timer(self, secs: int, label: str = "Timer"):
            events.append(("timer", (secs, label)))
            return format_mm_ss(secs)

    routine = WorkspaceRoutine(
        name="study mode",
        steps=[
            RoutineStep(action="set_brightness", value="80"),
            RoutineStep(action="set_volume", value="20"),
            RoutineStep(action="mute_app", value="chrome"),
            RoutineStep(action="open_app", value="notepad"),
            RoutineStep(action="start_timer", value="1500"),
        ],
    )
    ok, msg = RoutineRunner.run(routine, FakeSys(), FakeExec(), FakeTimer())
    assert ok is True and "Study Mode" in msg
    assert events == [
        ("brightness", 80),
        ("volume", 20),
        ("mute_app", ("chrome", True)),
        ("open_app", "notepad"),
        ("timer", (1500, "Study Mode")),
    ]


def test_osd_meter_and_pill_timer_badge():
    _app = QApplication.instance() or QApplication(sys.argv)
    chip = ToastChip()
    chip.show_meter("Volume", 65, QPoint(500, 500))
    assert chip._meter_mode is True
    assert chip._meter_percent == 65
    chip.hide()

    pill = VibesPillWindow()
    pill.set_timer_text("04:58")
    assert pill.width() > pill.IDLE_WIDTH
    pill.set_timer_text("")
    assert pill.width() == pill.IDLE_WIDTH
    pill.close()
