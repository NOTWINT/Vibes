"""Unit tests for HotkeyManager _win32_event_filter suppression, auto-repeat dedup, and presets."""

from dataclasses import dataclass
import threading
import time

import pytest

from vibes.hotkeys.manager import (
    HotkeyManager,
    LLKHF_INJECTED,
    SuppressException,
    VK_CAPITAL,
    VK_ESCAPE,
    VK_LCONTROL,
    VK_LSHIFT,
    VK_LWIN,
    VK_OEM_3,
    VK_RMENU,
    VK_V,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
)


@dataclass
class FakeWin32Data:
    vkCode: int
    scanCode: int = 0
    flags: int = 0


class FakeListener:
    def __init__(self) -> None:
        self.suppressed = 0

    def suppress_event(self) -> None:
        self.suppressed += 1


def test_tilde_hold_to_talk_dedup_repeats_and_suppresses():
    """Verify WM_KEYDOWN auto-repeats fire PTT START once, WM_KEYUP fires PTT STOP once, and suppresses."""
    starts: list[str] = []
    stops: list[str] = []
    start_ev = threading.Event()
    stop_ev = threading.Event()

    mgr = HotkeyManager(
        ptt_key_name="tilde",
        on_ptt_start=lambda: (starts.append("start"), start_ev.set()),
        on_ptt_stop=lambda: (stops.append("stop"), stop_ev.set()),
    )
    fake_listener = FakeListener()
    mgr._listener = fake_listener

    # Press tilde + 3 OS key auto-repeats while held
    for _ in range(4):
        mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_OEM_3))
    assert start_ev.wait(timeout=0.5)
    time.sleep(0.03)
    assert len(starts) == 1
    assert fake_listener.suppressed == 4

    # Release tilde
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_OEM_3))
    assert stop_ev.wait(timeout=0.5)
    assert len(stops) == 1
    assert fake_listener.suppressed == 5


def test_tilde_with_shift_held_passes_through():
    """Holding Shift + Tilde (to type '~') must NOT trigger PTT or suppress."""
    starts: list[str] = []
    mgr = HotkeyManager(
        ptt_key_name="tilde",
        on_ptt_start=lambda: starts.append("start"),
    )
    fake_listener = FakeListener()
    mgr._listener = fake_listener

    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LSHIFT))
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_OEM_3))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_OEM_3))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LSHIFT))

    time.sleep(0.03)
    assert starts == []
    assert fake_listener.suppressed == 0


def test_injected_events_are_ignored():
    """SendInput / LLKHF_INJECTED events must never trigger PTT."""
    starts: list[str] = []
    mgr = HotkeyManager(
        ptt_key_name="tilde",
        on_ptt_start=lambda: starts.append("start"),
    )
    fake_listener = FakeListener()
    mgr._listener = fake_listener

    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_OEM_3, flags=LLKHF_INJECTED))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_OEM_3, flags=LLKHF_INJECTED))
    time.sleep(0.03)
    assert starts == []
    assert fake_listener.suppressed == 0


def test_altgr_sequence_in_win32_filter_hold_and_double_tap():
    """Simulate [DOWN 162, DOWN 165, UP 162, UP 165] directly in _win32_event_filter."""
    starts: list[str] = []
    stops: list[str] = []
    start_ev = threading.Event()
    stop_ev = threading.Event()

    mgr = HotkeyManager(
        ptt_key_name="alt_gr",
        double_tap_ms=400,
        on_ptt_start=lambda: (starts.append("start"), start_ev.set()),
        on_ptt_stop=lambda: (stops.append("stop"), stop_ev.set()),
    )
    fake_listener = FakeListener()
    mgr._listener = fake_listener

    # Tap 1 (Hold-to-Talk)
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LCONTROL, scanCode=0x21D))
    mgr._win32_event_filter(WM_SYSKEYDOWN, FakeWin32Data(vkCode=VK_RMENU, scanCode=0x38))
    assert start_ev.wait(timeout=0.5)
    assert len(starts) == 1

    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LCONTROL, scanCode=0x21D))
    mgr._win32_event_filter(WM_SYSKEYUP, FakeWin32Data(vkCode=VK_RMENU, scanCode=0x38))
    assert stop_ev.wait(timeout=0.5)
    assert len(stops) == 1

    # Tap 2 within double_tap_ms -> Hands-Free Lock
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LCONTROL, scanCode=0x21D))
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_RMENU, scanCode=0x38))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LCONTROL, scanCode=0x21D))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_RMENU, scanCode=0x38))
    time.sleep(0.03)
    assert mgr._hands_free_locked is True
    assert fake_listener.suppressed == 8


def test_caps_lock_and_ctrl_win_in_win32_filter():
    starts = threading.Event()
    stops = threading.Event()
    mgr = HotkeyManager(
        ptt_key_name="caps_lock",
        on_ptt_start=starts.set,
        on_ptt_stop=stops.set,
    )
    fake_listener = FakeListener()
    mgr._listener = fake_listener

    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_CAPITAL))
    assert starts.wait(timeout=0.5)
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_CAPITAL))
    assert stops.wait(timeout=0.5)
    assert fake_listener.suppressed == 2

    # Switch to ctrl_l+win
    starts.clear()
    stops.clear()
    mgr.set_ptt_key("ctrl_l+win")
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LCONTROL))
    assert not starts.is_set()
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LWIN))
    assert starts.wait(timeout=0.5)
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LWIN))
    assert stops.wait(timeout=0.5)
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LCONTROL))
    assert fake_listener.suppressed == 4


def test_ctrl_shift_v_and_esc_in_win32_filter():
    mode_ev = threading.Event()
    abort_ev = threading.Event()
    mgr = HotkeyManager(
        ptt_key_name="tilde",
        on_mode_cycle=mode_ev.set,
        on_abort=abort_ev.set,
    )
    mgr._listener = FakeListener()

    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LCONTROL))
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_LSHIFT))
    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_V))
    assert mode_ev.wait(timeout=0.5)

    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_V))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LSHIFT))
    mgr._win32_event_filter(WM_KEYUP, FakeWin32Data(vkCode=VK_LCONTROL))

    mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_ESCAPE))
    assert abort_ev.wait(timeout=0.5)


def test_suppress_exception_propagates_out_of_win32_filter():
    """Verify pynput's SystemHook.SuppressException is re-raised, never swallowed."""
    starts = threading.Event()
    mgr = HotkeyManager(ptt_key_name="tilde", on_ptt_start=starts.set)

    class RaisingListener:
        def suppress_event(self) -> None:
            raise SuppressException()

    mgr._listener = RaisingListener()
    with pytest.raises(SuppressException):
        mgr._win32_event_filter(WM_KEYDOWN, FakeWin32Data(vkCode=VK_OEM_3))
    assert starts.wait(timeout=0.5)
