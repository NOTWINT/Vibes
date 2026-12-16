"""Executes structured desktop actions (TYPE, CLICK, SCROLL, OPEN_APP, SWITCH_WINDOW, WINDOW_OP, HOTKEY)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from difflib import SequenceMatcher
import logging
from pathlib import Path
import sys
import threading
import time

from vibes.models import ActionStep, ActionType, UiNode, WindowContext
from vibes.windows_control.app_launcher import AppLauncher
from vibes.windows_control.browser_launcher import open_url_in_browser
from vibes.windows_control.text_injector import TextInjector
from vibes.windows_control.win32_input import mouse_click_at, mouse_scroll, send_hotkey

logger = logging.getLogger("vibes.action_executor")

IS_WINDOWS = sys.platform == "win32"
MAX_PLAN_STEPS = 5

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010


class ActionExecutor:
    """Executes single actions or bounded multi-step action plans."""

    def __init__(
        self,
        text_injector: TextInjector | None = None,
        app_launcher: AppLauncher | None = None,
        preferred_browser: str = "edge",
    ) -> None:
        self.text_injector = text_injector or TextInjector()
        self.app_launcher = app_launcher or AppLauncher()
        self.preferred_browser = preferred_browser

    def execute_plan(
        self,
        actions: list[ActionStep],
        context: WindowContext | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        if not actions:
            return True, "No actions"

        steps = actions[:MAX_PLAN_STEPS]
        summaries: list[str] = []

        for idx, step in enumerate(steps):
            if cancel_event is not None and cancel_event.is_set():
                return False, "Aborted"

            ok, msg = self.execute_step(step, context=context)
            summaries.append(msg)
            if not ok:
                return False, msg

            # Brief settle delay between multi-step actions (e.g. OPEN_APP -> HOTKEY -> TYPE)
            if idx < len(steps) - 1:
                delay = 0.45 if step.type in (ActionType.OPEN_APP, ActionType.SWITCH_WINDOW) else 0.08
                if cancel_event is not None:
                    if cancel_event.wait(delay):
                        return False, "Aborted"
                else:
                    time.sleep(delay)

        return True, " -> ".join(summaries)

    def execute_step(
        self,
        step: ActionStep,
        context: WindowContext | None = None,
    ) -> tuple[bool, str]:
        t = step.type
        args = step.args or {}

        if t == ActionType.TYPE:
            text = str(args.get("text", ""))
            submit = bool(args.get("submit", False))
            ok = self.text_injector.inject(text, submit=submit)
            return ok, f"Typed {len(text)} chars" if ok else "Type failed"

        if t == ActionType.CLICK:
            return self._do_click(args, context)

        if t == ActionType.SCROLL:
            direction = str(args.get("direction", "down"))
            amount = int(args.get("amount", 3))
            ok = mouse_scroll(direction=direction, amount=amount)
            return ok, f"Scrolled {direction}"

        if t == ActionType.OPEN_APP:
            name = str(args.get("name", ""))
            return self.app_launcher.launch(name)

        if t == ActionType.SWITCH_WINDOW:
            query = str(args.get("query", ""))
            return self._switch_window(query)

        if t == ActionType.WINDOW_OP:
            op = str(args.get("op") or args.get("operation") or args.get("action") or "").strip().upper()
            return self._window_op(op, context)

        if t == ActionType.HOTKEY:
            keys = args.get("keys", [])
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+") if k.strip()]
            ok = send_hotkey(list(keys))
            return ok, f"Hotkey {'+'.join(keys)}" if ok else "Hotkey failed"

        if t == ActionType.OPEN_URL:
            url = str(args.get("url", "")).strip()
            inprivate = bool(args.get("inprivate", False))
            if url:
                ok = open_url_in_browser(
                    url,
                    preferred_browser=self.preferred_browser,
                    inprivate=inprivate,
                )
                return ok, f"Opened {url[:48]}" if ok else f"Failed to open {url[:40]}"
            return False, "Invalid URL"

        if t == ActionType.SCRATCH_THAT:
            ok = send_hotkey(["ctrl", "z"])
            return ok, "Undid last dictation" if ok else "Undo failed"

        return False, f"Unsupported action: {t}"

    def _do_click(
        self,
        args: dict,
        context: WindowContext | None,
    ) -> tuple[bool, str]:
        nodes = context.nodes if context else []
        target_node: UiNode | None = None

        node_id = args.get("node_id")
        if node_id is not None:
            for n in nodes:
                if n.id == int(node_id):
                    target_node = n
                    break

        label = str(args.get("label", "")).strip()
        if target_node is None and label and nodes:
            target_node = self._fuzzy_find_node(label, nodes)

        if target_node is None:
            return False, f"Target not found: {label or node_id}"

        # Prefer UIA InvokePattern if available, fallback to mouse click at bounds center
        if IS_WINDOWS and target_node.name:
            if self._try_uia_invoke(target_node, context.hwnd if context else 0):
                return True, f"Clicked '{target_node.name}'"

        left, top, right, bottom = target_node.bounds
        if right > left and bottom > top:
            cx = (left + right) // 2
            cy = (top + bottom) // 2
            ok = mouse_click_at(cx, cy)
            return ok, f"Clicked '{target_node.name or target_node.id}'"

        return False, f"No valid bounds for '{target_node.name}'"

    @staticmethod
    def _fuzzy_find_node(label: str, nodes: list[UiNode]) -> UiNode | None:
        q = label.lower().strip()
        best: UiNode | None = None
        best_score = 0.0
        for n in nodes:
            name = n.name.lower().strip()
            if not name:
                continue
            if name == q:
                return n
            score = SequenceMatcher(None, q, name).ratio()
            if q in name:
                score = max(score, 0.85)
            if score > best_score:
                best_score = score
                best = n
        return best if best_score >= 0.55 else None

    @staticmethod
    def _try_uia_invoke(node: UiNode, hwnd: int) -> bool:
        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                root = auto.ControlFromHandle(hwnd) if hwnd else auto.GetRootControl()
                if root is None:
                    return False
                ctrl = root.Control(Name=node.name, searchDepth=8)
                if ctrl.Exists(0.1, 0.02):
                    try:
                        inv = ctrl.GetInvokePattern()
                        if inv is not None:
                            inv.Invoke()
                            return True
                    except Exception:
                        pass
        except Exception:
            pass
        return False

    @staticmethod
    def _switch_window(query: str) -> tuple[bool, str]:
        if not IS_WINDOWS or not query.strip():
            return False, "No window query"

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        q = query.strip().lower()
        windows: list[tuple[int, str, str]] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True

            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            if pid.value:
                h_proc = kernel32.OpenProcess(0x1000, False, pid.value)
                if h_proc:
                    try:
                        sz = wintypes.DWORD(512)
                        ebuf = ctypes.create_unicode_buffer(512)
                        if kernel32.QueryFullProcessImageNameW(h_proc, 0, ebuf, ctypes.byref(sz)):
                            proc_name = Path(ebuf.value).stem.lower()
                    finally:
                        kernel32.CloseHandle(h_proc)
            windows.append((int(hwnd), title, proc_name))
            return True

        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

        best_match: tuple[int, str, str] | None = None
        best_score = 0.0
        for hwnd, title, proc in windows:
            t_low = title.lower()
            s1 = SequenceMatcher(None, q, t_low).ratio()
            s2 = SequenceMatcher(None, q, proc).ratio() if proc else 0.0
            if q in t_low or (proc and q in proc):
                s1 = max(s1, 0.88)
            score = max(s1, s2)
            if score > best_score:
                best_score = score
                best_match = (hwnd, title, proc)

        if not best_match or best_score < 0.45:
            return False, f"Window not found: {query}"

        hwnd, title, _ = best_match
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True, f"Switched to {title[:40]}"

    @staticmethod
    def _window_op(op: str, context: WindowContext | None) -> tuple[bool, str]:
        if not IS_WINDOWS:
            return False, "Windows only"
        user32 = ctypes.windll.user32
        hwnd = context.hwnd if (context and context.hwnd) else int(user32.GetForegroundWindow() or 0)

        if op == "MINIMIZE" and hwnd:
            user32.ShowWindow(hwnd, SW_MINIMIZE)
            return True, "Minimized window"
        if op == "MAXIMIZE" and hwnd:
            user32.ShowWindow(hwnd, SW_MAXIMIZE)
            return True, "Maximized window"
        if op == "RESTORE" and hwnd:
            user32.ShowWindow(hwnd, SW_RESTORE)
            return True, "Restored window"
        if op == "CLOSE" and hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            return True, "Closed window"
        if op == "SNAP_LEFT":
            return send_hotkey(["win", "left"]), "Snapped left"
        if op == "SNAP_RIGHT":
            return send_hotkey(["win", "right"]), "Snapped right"
        if op == "SHOW_DESKTOP":
            return send_hotkey(["win", "d"]), "Showed desktop"
        if op == "TASK_VIEW":
            return send_hotkey(["win", "tab"]), "Opened Task View"
        return False, f"Unknown window op: {op}"

