"""Unit tests for FastPathRouter."""

from vibes.models import ActionType, UiNode, VibesMode, WindowContext
from vibes.router.fast_path import FastPathRouter


def test_fast_path_bypassed_in_dictate_mode():
    router = FastPathRouter()
    res = router.route("open chrome", mode=VibesMode.DICTATE)
    assert res is None


def test_fast_path_open_app():
    router = FastPathRouter()
    res = router.route("Open Notepad.", mode=VibesMode.AUTO)
    assert res is not None
    assert res.source == "fast_path"
    assert res.actions[0].type == ActionType.OPEN_APP
    assert res.actions[0].args["name"] == "notepad"


def test_fast_path_switch_window():
    router = FastPathRouter()
    res = router.route("switch to visual studio code", mode=VibesMode.NAVIGATE)
    assert res is not None
    assert res.actions[0].type == ActionType.SWITCH_WINDOW
    assert res.actions[0].args["query"] == "visual studio code"


def test_fast_path_window_ops_and_hotkeys():
    router = FastPathRouter()
    assert router.route("show desktop", VibesMode.AUTO).actions[0].args["op"] == "SHOW_DESKTOP"
    assert router.route("snap left", VibesMode.AUTO).actions[0].args["op"] == "SNAP_LEFT"
    assert router.route("new tab", VibesMode.AUTO).actions[0].args["keys"] == ["ctrl", "t"]
    assert router.route("next track", VibesMode.AUTO).actions[0].args["keys"] == ["media_next_track"]
    scroll = router.route("scroll down", VibesMode.AUTO)
    assert scroll.actions[0].type == ActionType.SCROLL
    assert scroll.actions[0].args["direction"] == "down"


def test_fast_path_click_fuzzy_uia_node():
    router = FastPathRouter()
    ctx = WindowContext(
        hwnd=123,
        process_name="chrome.exe",
        nodes=[
            UiNode(id=0, name="Address and search bar", type="Edit", bounds=[10, 10, 400, 40]),
            UiNode(id=1, name="New Tab", type="Button", bounds=[410, 10, 440, 40]),
            UiNode(id=2, name="Send Message", type="Button", bounds=[500, 600, 580, 640]),
        ],
    )
    res = router.route("click send", mode=VibesMode.AUTO, context=ctx)
    assert res is not None
    assert res.actions[0].type == ActionType.CLICK
    assert res.actions[0].args["node_id"] == 2
    assert res.actions[0].args["label"] == "Send Message"

