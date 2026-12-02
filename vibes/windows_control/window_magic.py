"""Window superpowers: Always-on-Top pinning, opacity, centering, and virtual desktop helpers."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import re
import sys
import time

import psutil

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
LWA_ALPHA = 0x02

MONITOR_DEFAULTTONEAREST = 0x00000002


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def set_window_topmost(hwnd: int, topmost: bool | None = None) -> bool:
    """Pin/unpin/toggle Always-on-Top for hwnd. Returns new topmost state."""
    if not IS_WINDOWS or not hwnd:
        return bool(topmost)
    user32 = ctypes.windll.user32
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    currently_top = bool(ex_style & WS_EX_TOPMOST)
    target = (not currently_top) if topmost is None else bool(topmost)
    insert_after = HWND_TOPMOST if target else HWND_NOTOPMOST
    user32.SetWindowPos(
        hwnd,
        insert_after,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )
    return target


def set_window_opacity(hwnd: int, percent: int) -> int:
    """Set window opacity (clamped 25..100%) using WS_EX_LAYERED + SetLayeredWindowAttributes."""
    pct = max(25, min(100, int(percent)))
    if not IS_WINDOWS or not hwnd:
        return pct
    user32 = ctypes.windll.user32
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if not (ex_style & WS_EX_LAYERED):
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_LAYERED)
    alpha = int(round((pct / 100.0) * 255))
    user32.SetLayeredWindowAttributes(hwnd, 0, alpha, LWA_ALPHA)
    return pct


def center_window(hwnd: int) -> bool:
    """Resize active window to 75% of monitor work area and center it."""
    if not IS_WINDOWS or not hwnd:
        return False
    user32 = ctypes.windll.user32
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    work = mi.rcWork
    ww = work.right - work.left
    wh = work.bottom - work.top
    new_w = int(ww * 0.75)
    new_h = int(wh * 0.75)
    new_x = work.left + (ww - new_w) // 2
    new_y = work.top + (wh - new_h) // 2
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE if maximized
    return bool(user32.SetWindowPos(hwnd, 0, new_x, new_y, new_w, new_h, SWP_NOACTIVATE))


_SPLIT_RE = re.compile(
    r"^(?:split\s+)?(?P<left>.+?)\s+left(?:\s+and|\s*,|\s+)\s*(?P<right>.+?)\s+right$",
    re.IGNORECASE,
)


def parse_split_command(text: str) -> tuple[str, str] | None:
    """Parse 'split <app1> left and <app2> right' or '<app1> left, <app2> right'."""
    m = _SPLIT_RE.match((text or "").strip())
    if not m:
        return None
    left = m.group("left").strip(" ,.")
    right = m.group("right").strip(" ,.")
    if left and right:
        return left, right
    return None


def _enum_visible_windows() -> list[tuple[int, str, str]]:
    """Return list of (hwnd, title, process_name) for visible top-level windows."""
    if not IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    results: list[tuple[int, str, str]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in {"Program Manager", "Settings"}:
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pname = ""
        try:
            pname = psutil.Process(pid.value).name().lower()
        except Exception:
            pass
        results.append((int(hwnd), title, pname))
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return results


def find_window_by_app_name(app_name: str) -> int | None:
    q = (app_name or "").strip().lower()
    if not q:
        return None
    aliases = {
        "vs code": "code",
        "vscode": "code",
        "edge": "msedge",
        "microsoft edge": "msedge",
        "terminal": "windowsterminal",
    }
    norm_q = aliases.get(q, q)
    for hwnd, title, pname in _enum_visible_windows():
        if norm_q in pname or q in title.lower():
            return hwnd
    return None


def snap_window_half(hwnd: int, side: str) -> bool:
    """Snap hwnd to the left 50% or right 50% of its monitor work area."""
    if not IS_WINDOWS or not hwnd:
        return False
    user32 = ctypes.windll.user32
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    work = mi.rcWork
    ww = work.right - work.left
    wh = work.bottom - work.top
    half_w = ww // 2
    x = work.left if side == "left" else (work.left + half_w)
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    return bool(user32.SetWindowPos(hwnd, 0, x, work.top, half_w, wh, SWP_NOACTIVATE))


def split_windows(app_left: str, app_right: str, app_launcher=None) -> tuple[bool, str]:
    """Find (or launch) two apps and snap them left 50% / right 50%."""
    hwnd_l = find_window_by_app_name(app_left)
    if not hwnd_l and app_launcher is not None:
        app_launcher.launch(app_left)
        time.sleep(0.9)
        hwnd_l = find_window_by_app_name(app_left)

    hwnd_r = find_window_by_app_name(app_right)
    if not hwnd_r and app_launcher is not None:
        app_launcher.launch(app_right)
        time.sleep(0.9)
        hwnd_r = find_window_by_app_name(app_right)

    if not hwnd_l or not hwnd_r:
        missing = app_left if not hwnd_l else app_right
        return False, f"Couldn't find window for {missing}."

    snap_window_half(hwnd_l, "left")
    snap_window_half(hwnd_r, "right")
    return True, f"Split {app_left} left and {app_right} right."


def tile_top_windows() -> tuple[bool, str]:
    """Arrange top 2 active non-minimized desktop windows side-by-side."""
    wins = [w for w in _enum_visible_windows() if "vibes" not in w[1].lower()]
    if len(wins) < 2:
        return False, "Need at least two open windows to tile."
    snap_window_half(wins[0][0], "left")
    snap_window_half(wins[1][0], "right")
    return True, f"Tiled {wins[0][1][:24]} and {wins[1][1][:24]} side-by-side."

