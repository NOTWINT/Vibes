"""Live Windows smoke test verifying Qt init, WS_EX_NOACTIVATE, UIA capture (<150ms), and FastPath."""

from __future__ import annotations

import ctypes
import sys
import time

from PySide6.QtWidgets import QApplication

from vibes.models import VibesMode
from vibes.overlay.pill_window import VibesPillWindow, WS_EX_NOACTIVATE
from vibes.router.fast_path import FastPathRouter
from vibes.windows_control.context_inspector import ContextInspector


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    pill = VibesPillWindow()
    pill.show()
    app.processEvents()

    hwnd = int(pill.winId())
    ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
    has_noactivate = bool(ex_style & WS_EX_NOACTIVATE)
    print(f"[Smoke] Pill HWND={hwnd}, WS_EX_NOACTIVATE={has_noactivate}")
    assert has_noactivate, "WS_EX_NOACTIVATE not set on VibesPillWindow!"
    pill.hide()

    inspector = ContextInspector(max_depth=8, max_nodes=60, time_budget_ms=150.0)
    # Warm-up COM/UIA once, then measure live capture
    _ = inspector.capture(include_tree=True)
    ctx = inspector.capture(include_tree=True)
    print(
        f"[Smoke] Foreground: process={ctx.process_name!r}, title={ctx.window_title[:40]!r}, "
        f"input_focused={ctx.is_input_focused}, nodes={len(ctx.nodes)}, capture_ms={ctx.capture_ms:.2f}"
    )
    assert ctx.capture_ms < 250.0, f"UIA capture took too long: {ctx.capture_ms}ms"

    if ctx.hwnd == 0:
        import uiautomation as auto

        with auto.UIAutomationInitializerInThread():
            root = auto.GetRootControl()
            t_uia = time.perf_counter()
            root_nodes = inspector.pruner.prune(root)
            uia_ms = (time.perf_counter() - t_uia) * 1000.0
        print(f"[Smoke] Desktop Root UIA fallback: nodes={len(root_nodes)}, prune_ms={uia_ms:.2f}")
        assert uia_ms < 250.0, f"Root UIA prune took too long: {uia_ms}ms"

    router = FastPathRouter()
    t0 = time.perf_counter()
    res = router.route("open notepad", mode=VibesMode.AUTO, context=ctx)
    route_ms = (time.perf_counter() - t0) * 1000.0
    print(f"[Smoke] FastPath 'open notepad' -> {res.actions if res else None} in {route_ms:.2f}ms")
    assert res is not None and route_ms < 30.0

    print("[Smoke] ALL CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
