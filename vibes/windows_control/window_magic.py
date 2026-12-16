"""Zero-dependency Win32 Window Pin-on-Top, Ghost Opacity, and 50/50 Split-Snap Magic."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys

logger = logging.getLogger("vibes.windows_control.window_magic")

_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_LAYERED = 0x00080000
_LWA_ALPHA = 0x00000002
_SPI_GETWORKAREA = 0x0030
_SW_RESTORE = 9

_PINNED_HWNDS: set[int] = set()
_LAYERED_HWNDS: set[int] = set()


def clamp_opacity_pct(pct: int) -> int:
    return max(35, min(100, int(pct)))


def compute_split_rects(
    work_area: tuple[int, int, int, int],
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Return exact 50/50 (left_rect, right_rect) as (x, y, w, h) inside work_area."""
    left, top, right, bottom = work_area
    total_w = max(200, right - left)
    total_h = max(200, bottom - top)
    half_w = total_w // 2
    return (left, top, half_w, total_h), (left + half_w, top, total_w - half_w, total_h)


def compute_center_rect(
    work_area: tuple[int, int, int, int],
    width: int = 1120,
    height: int = 720,
) -> tuple[int, int, int, int]:
    left, top, right, bottom = work_area
    wa_w = max(320, right - left)
    wa_h = max(240, bottom - top)
    w = min(width, int(wa_w * 0.85))
    h = min(height, int(wa_h * 0.85))
    x = left + (wa_w - w) // 2
    y = top + (wa_h - h) // 2
    return x, y, w, h


def get_work_area() -> tuple[int, int, int, int]:
    if sys.platform != "win32":
        return (0, 0, 1920, 1040)
    rect = wintypes.RECT()
    ok = ctypes.windll.user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(rect), 0)
    if ok:
        return (rect.left, rect.top, rect.right, rect.bottom)
    return (0, 0, 1920, 1040)


def _foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def set_window_topmost(hwnd: int | None = None, topmost: bool | None = None) -> bool:
    """Pin/unpin/toggle HWND_TOPMOST on target or foreground window; returns new pinned state."""
    if sys.platform != "win32":
        return False
    target = int(hwnd or _foreground_hwnd())
    if not target:
        return False
    user32 = ctypes.windll.user32
    ex_style = user32.GetWindowLongW(target, _GWL_EXSTYLE)
    currently_pinned = bool(ex_style & _WS_EX_TOPMOST) or (target in _PINNED_HWNDS)
    want_pin = (not currently_pinned) if topmost is None else bool(topmost)
    insert_after = _HWND_TOPMOST if want_pin else _HWND_NOTOPMOST
    user32.SetWindowPos(target, insert_after, 0, 0, 0, 0, _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE)
    if want_pin:
        _PINNED_HWNDS.add(target)
    else:
        _PINNED_HWNDS.discard(target)
    return want_pin


def pin_window(hwnd: int | None = None, pin: bool | None = None) -> tuple[bool, str]:
    pinned = set_window_topmost(hwnd=hwnd, topmost=pin)
    if sys.platform != "win32":
        return False, "Window pinning is only supported on Windows."
    return True, ("Pinned window on top." if pinned else "Unpinned window.")


def set_window_opacity(hwnd: int | None, percent: int) -> int:
    """Set Ghost Opacity (clamped 35%-100%) on target or foreground window; returns clamped pct."""
    clamped = clamp_opacity_pct(percent)
    if sys.platform != "win32":
        return clamped
    target = int(hwnd or _foreground_hwnd())
    if not target:
        return clamped
    user32 = ctypes.windll.user32
    ex_style = user32.GetWindowLongW(target, _GWL_EXSTYLE)
    if not (ex_style & _WS_EX_LAYERED):
        user32.SetWindowLongW(target, _GWL_EXSTYLE, ex_style | _WS_EX_LAYERED)
    alpha = int(round((clamped / 100.0) * 255))
    user32.SetLayeredWindowAttributes(target, 0, alpha, _LWA_ALPHA)
    if clamped < 100:
        _LAYERED_HWNDS.add(target)
    else:
        _LAYERED_HWNDS.discard(target)
    return clamped


def set_ghost_opacity(pct: int, hwnd: int | None = None) -> tuple[bool, str]:
    clamped = set_window_opacity(hwnd, pct)
    if sys.platform != "win32":
        return False, "Window opacity is only supported on Windows."
    return True, f"Window opacity set to {clamped}%."


def restore_all_opacity() -> int:
    """Restore any Ghost Opacity windows back to 100% on shutdown."""
    if sys.platform != "win32" or not _LAYERED_HWNDS:
        return 0
    user32 = ctypes.windll.user32
    restored = 0
    for target in list(_LAYERED_HWNDS):
        try:
            user32.SetLayeredWindowAttributes(target, 0, 255, _LWA_ALPHA)
            restored += 1
        except Exception:
            pass
    _LAYERED_HWNDS.clear()
    return restored


def center_window(hwnd: int | None = None) -> bool:
    if sys.platform != "win32":
        return False
    target = int(hwnd or _foreground_hwnd())
    if not target:
        return False
    x, y, w, h = compute_center_rect(get_work_area())
    user32 = ctypes.windll.user32
    user32.ShowWindow(target, _SW_RESTORE)
    return bool(user32.MoveWindow(target, x, y, w, h, True))


def snap_window(side: str, hwnd: int | None = None) -> tuple[bool, str]:
    """Snap target/foreground window to 'left', 'right', or 'center' respecting taskbar."""
    if sys.platform != "win32":
        return False, "Window snapping is only supported on Windows."
    target = int(hwnd or _foreground_hwnd())
    if not target:
        return False, "No active window to snap."
    wa = get_work_area()
    left_r, right_r = compute_split_rects(wa)
    key = (side or "").strip().lower()
    if key == "left":
        x, y, w, h = left_r
    elif key == "right":
        x, y, w, h = right_r
    else:
        x, y, w, h = compute_center_rect(wa)
    user32 = ctypes.windll.user32
    user32.ShowWindow(target, _SW_RESTORE)
    ok = bool(user32.MoveWindow(target, x, y, w, h, True))
    return ok, f"Snapped window to {key or 'center'}."


def split_windows(left_query: str, right_query: str) -> tuple[bool, str]:
    """Find windows matching left_query and right_query and snap them 50/50 left and right."""
    try:
        from vibes.windows_control.window_ops import find_matching_windows
    except Exception:
        return False, "Window lookup unavailable."
    m1 = find_matching_windows(left_query)
    m2 = find_matching_windows(right_query)
    if not m1 or not m2:
        return False, f"Could not find both '{left_query}' and '{right_query}' windows."
    ok1, _ = snap_window("left", hwnd=m1[0].hwnd)
    ok2, _ = snap_window("right", hwnd=m2[0].hwnd)
    return (ok1 and ok2), f"Split screen: {left_query} left, {right_query} right."


split_screen_apps = split_windows


def tile_top_windows() -> int:
    """Tile the top 2 visible windows side-by-side."""
    try:
        from vibes.windows_control.window_ops import list_visible_windows
    except Exception:
        return 0
    wins = [w for w in list_visible_windows() if w.title]
    if len(wins) < 2:
        return 0
    snap_window("left", hwnd=wins[0].hwnd)
    snap_window("right", hwnd=wins[1].hwnd)
    return 2


def parse_split_command(text: str) -> tuple[str, str] | None:
    """Parse 'split screen A and B', 'split A left and B right', or 'A left, B right'."""
    import re

    norm = (text or "").strip().lower()
    for pat in (
        r"^split\s+(.+?)\s+left\s*(?:,|and)\s*(.+?)\s+right$",
        r"^(.+?)\s+left\s*(?:,|and)\s*(.+?)\s+right$",
        r"^split\s+(?:screen\s+)?(.+?)\s+(?:and|with)\s+(.+)$",
    ):
        m = re.match(pat, norm)
        if m:
            a, b = m.group(1).strip(), m.group(2).strip()
            if a and b:
                return (a, b)
    return None
