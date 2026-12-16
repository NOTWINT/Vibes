"""Low-level Win32 SendInput wrappers for keyboard, Unicode typing, and mouse."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
import time

IS_WINDOWS = sys.platform == "win32"

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

WHEEL_DELTA = 120

VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "page_up": 0x21,
    "pageup": 0x21,
    "page_down": 0x22,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "print_screen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "rwin": 0x5C,
    "lshift": 0xA0,
    "rshift": 0xA1,
    "lctrl": 0xA2,
    "rctrl": 0xA3,
    "lalt": 0xA4,
    "ralt": 0xA5,
    "volume_mute": 0xAD,
    "mute": 0xAD,
    "volume_down": 0xAE,
    "volume_up": 0xAF,
    "media_next_track": 0xB0,
    "next_track": 0xB0,
    "media_prev_track": 0xB1,
    "prev_track": 0xB1,
    "media_stop": 0xB2,
    "media_play_pause": 0xB3,
    "play_pause": 0xB3,
    "plus": 0xBB,
    "minus": 0xBD,
    "comma": 0xBC,
    "period": 0xBE,
    "slash": 0xBF,
    "oem_3": 0xC0,
    "backtick": 0xC0,
}

for _i in range(1, 13):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x5B, 0x5C, 0xA3, 0xA5,
    0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3,
}

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_input",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_input", _INPUT_UNION),
    ]


def _send_inputs(inputs: list[INPUT]) -> int:
    if not IS_WINDOWS or not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _vk_input(vk: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0) if IS_WINDOWS else 0
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def release_modifiers() -> None:
    """Explicitly release VK_RMENU, VK_LMENU, VK_LCONTROL, VK_RCONTROL and other held modifiers."""
    if not IS_WINDOWS:
        return
    user32 = ctypes.windll.user32
    # Always ensure Right/Left Alt and Right/Left Ctrl are released, plus Shift/Win if held.
    always_release = [0xA5, 0xA4, 0xA2, 0xA3]
    conditional_vks = [0xA0, 0xA1, 0x10, 0x11, 0x12, 0x5B, 0x5C]
    to_release: list[INPUT] = []
    for vk in always_release:
        if (user32.GetAsyncKeyState(vk) & 0x8000) or (user32.GetKeyState(vk) & 0x8000):
            to_release.append(_vk_input(vk, key_up=True))
        else:
            # Send explicit key-up for Alt/Ctrl to clear any synthetic AltGr state
            to_release.append(_vk_input(vk, key_up=True))
    for vk in conditional_vks:
        if (user32.GetAsyncKeyState(vk) & 0x8000) or (user32.GetKeyState(vk) & 0x8000):
            to_release.append(_vk_input(vk, key_up=True))
    if to_release:
        _send_inputs(to_release)
        time.sleep(0.005)


KEY_ALIASES: dict[str, str] = {
    "volumeup": "volume_up",
    "volumedown": "volume_down",
    "volumemute": "volume_mute",
    "mediaplaypause": "media_play_pause",
    "medianext": "media_next_track",
    "mediaprev": "media_prev_track",
    "mediaprevious": "media_prev_track",
}


def normalize_key_name(key: str) -> str:
    norm = (key or "").strip().lower().replace("-", "_").replace(" ", "_")
    return KEY_ALIASES.get(norm, norm)


def send_hotkey(keys: list[str]) -> bool:
    """Press and release a key combination cleanly via Win32 SendInput."""
    if not IS_WINDOWS or not keys:
        return False
    vks: list[int] = []
    for k in keys:
        norm = normalize_key_name(k)
        vk = VK_MAP.get(norm)
        if vk is None and len(norm) == 1:
            vk = ord(norm.upper())
        if vk is None:
            raise ValueError(f"Unknown key name: {k!r}")
        vks.append(vk)

    release_modifiers()
    sequence = [_vk_input(vk, key_up=False) for vk in vks]
    sequence.extend(_vk_input(vk, key_up=True) for vk in reversed(vks))
    sent = _send_inputs(sequence)
    return sent == len(sequence)


def send_unicode_text(text: str, chunk_size: int = 32) -> bool:
    """Type arbitrary Unicode text directly via SendInput KEYEVENTF_UNICODE."""
    if not IS_WINDOWS or not text:
        return False
    release_modifiers()
    encoded = text.encode("utf-16-le")
    code_units = [
        int.from_bytes(encoded[i : i + 2], "little")
        for i in range(0, len(encoded), 2)
    ]
    total_sent = 0
    total_expected = 0
    for i in range(0, len(code_units), chunk_size):
        batch = code_units[i : i + chunk_size]
        inputs: list[INPUT] = []
        for unit in batch:
            if unit == 0x000A:  # '\n' -> Enter
                inputs.append(_vk_input(0x0D, key_up=False))
                inputs.append(_vk_input(0x0D, key_up=True))
                continue
            inputs.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0),
                )
            )
            inputs.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(
                        wVk=0,
                        wScan=unit,
                        dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        time=0,
                        dwExtraInfo=0,
                    ),
                )
            )
        total_expected += len(inputs)
        total_sent += _send_inputs(inputs)
        time.sleep(0.004)
    return total_sent == total_expected


def mouse_click_at(x: int, y: int) -> bool:
    """Move cursor to absolute screen (x, y) and perform a left click."""
    if not IS_WINDOWS:
        return False
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

    abs_x = int(((x - vx) * 65535) / vw)
    abs_y = int(((y - vy) * 65535) / vh)

    inputs = [
        INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            ),
        ),
        INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTDOWN, time=0, dwExtraInfo=0),
        ),
        INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=MOUSEEVENTF_LEFTUP, time=0, dwExtraInfo=0),
        ),
    ]
    return _send_inputs(inputs) == len(inputs)


def mouse_scroll(direction: str = "down", amount: int = 3) -> bool:
    """Scroll mouse wheel vertically or horizontally."""
    if not IS_WINDOWS:
        return False
    d = direction.strip().lower()
    steps = max(1, min(20, int(amount)))
    if d in ("up", "down"):
        delta = WHEEL_DELTA * steps * (1 if d == "up" else -1)
        flags = MOUSEEVENTF_WHEEL
    elif d in ("left", "right"):
        delta = WHEEL_DELTA * steps * (1 if d == "right" else -1)
        flags = MOUSEEVENTF_HWHEEL
    else:
        delta = -WHEEL_DELTA * steps
        flags = MOUSEEVENTF_WHEEL

    inp = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(
            dx=0,
            dy=0,
            mouseData=ctypes.c_uint32(delta).value,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        ),
    )
    return _send_inputs([inp]) == 1

