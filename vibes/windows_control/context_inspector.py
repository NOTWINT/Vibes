"""Windows foreground context inspection and bounded UI Automation tree pruning."""

from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import logging
from pathlib import Path
import sys
import time
from typing import Any

from vibes.models import UiNode, WindowContext

logger = logging.getLogger("vibes.context_inspector")

IS_WINDOWS = sys.platform == "win32"


def get_foreground_process_name() -> str:
    """Return lowercase executable name (e.g. 'msedge.exe') of the active foreground window."""
    if not IS_WINDOWS:
        return ""
    try:
        import psutil

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value:
            return psutil.Process(pid.value).name().lower()
    except Exception:
        pass
    return ""

ACTIONABLE_CONTROL_TYPES: dict[str, str] = {
    "ButtonControl": "Button",
    "EditControl": "Edit",
    "HyperlinkControl": "Hyperlink",
    "TabItemControl": "TabItem",
    "MenuItemControl": "MenuItem",
    "ListItemControl": "ListItem",
    "CheckBoxControl": "CheckBox",
    "ComboBoxControl": "ComboBox",
}

EDITABLE_CONTROL_TYPES = {"EditControl", "DocumentControl"}

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GUI_CARETBLINKING = 0x00000001


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class UiTreePruner:
    """Walks a UIA tree with strict depth, node count, and time budget caps."""

    def __init__(
        self,
        max_depth: int = 8,
        max_nodes: int = 60,
        time_budget_ms: float = 150.0,
    ) -> None:
        self.max_depth = max_depth
        self.max_nodes = max_nodes
        self.time_budget_ms = time_budget_ms

    def prune(self, root_control: Any) -> list[UiNode]:
        if root_control is None:
            return []

        start = time.perf_counter()
        deadline = start + (self.time_budget_ms / 1000.0)
        nodes: list[UiNode] = []

        # BFS keeps breadth-first priority so top-level toolbars/tabs are captured
        # even if a deep subtree hits the time or node cap.
        queue: deque[tuple[Any, int]] = deque([(root_control, 0)])

        while queue and len(nodes) < self.max_nodes:
            if time.perf_counter() >= deadline:
                break

            ctrl, depth = queue.popleft()
            ctrl_type = getattr(ctrl, "ControlTypeName", "") or ""
            short_type = ACTIONABLE_CONTROL_TYPES.get(ctrl_type)

            if short_type is not None and depth > 0:
                name = (getattr(ctrl, "Name", "") or "").strip()
                focused = bool(getattr(ctrl, "HasKeyboardFocus", False))
                bounds = self._extract_bounds(ctrl)
                is_offscreen = bool(getattr(ctrl, "IsOffscreen", False))

                if not is_offscreen and (name or short_type == "Edit" or focused):
                    nodes.append(
                        UiNode(
                            id=len(nodes),
                            name=name[:120],
                            type=short_type,
                            bounds=bounds,
                            focused=focused,
                        )
                    )
                    if len(nodes) >= self.max_nodes:
                        break

            if depth < self.max_depth:
                try:
                    children = ctrl.GetChildren() or []
                except Exception:
                    children = []
                for child in children:
                    if time.perf_counter() >= deadline:
                        break
                    queue.append((child, depth + 1))

        return nodes

    @staticmethod
    def _extract_bounds(ctrl: Any) -> list[int]:
        try:
            rect = ctrl.BoundingRectangle
            if rect is None:
                return [0, 0, 0, 0]
            return [int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)]
        except Exception:
            return [0, 0, 0, 0]


class ContextInspector:
    """Captures active window metadata, input focus state, and pruned UIA nodes."""

    def __init__(
        self,
        max_depth: int = 8,
        max_nodes: int = 60,
        time_budget_ms: float = 150.0,
    ) -> None:
        self.pruner = UiTreePruner(
            max_depth=max_depth,
            max_nodes=max_nodes,
            time_budget_ms=time_budget_ms,
        )

    @staticmethod
    def get_foreground_metadata() -> tuple[int, str, str]:
        """Return (hwnd, process_name, window_title) for the active foreground window."""
        if not IS_WINDOWS:
            return 0, "", ""

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            return 0, "", ""

        length = user32.GetWindowTextLengthW(hwnd)
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        window_title = title_buf.value

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process_name = ""
        if pid.value:
            h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if h_proc:
                try:
                    size = wintypes.DWORD(512)
                    exe_buf = ctypes.create_unicode_buffer(512)
                    if kernel32.QueryFullProcessImageNameW(h_proc, 0, exe_buf, ctypes.byref(size)):
                        process_name = Path(exe_buf.value).name
                finally:
                    kernel32.CloseHandle(h_proc)

        return hwnd, process_name, window_title

    @staticmethod
    def detect_input_focus(hwnd: int) -> bool:
        """Detect whether an editable text field currently holds keyboard focus."""
        if not IS_WINDOWS or not hwnd:
            return False

        user32 = ctypes.windll.user32
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        if tid:
            info = GUITHREADINFO()
            info.cbSize = ctypes.sizeof(GUITHREADINFO)
            if user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
                if info.hwndCaret or (info.flags & GUI_CARETBLINKING):
                    return True

        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                focused = auto.GetFocusedControl()
                if focused is None:
                    return False
                ctrl_type = getattr(focused, "ControlTypeName", "") or ""
                if ctrl_type in EDITABLE_CONTROL_TYPES:
                    return True
                try:
                    val_pat = focused.GetValuePattern()
                    if val_pat is not None and not getattr(val_pat, "IsReadOnly", False):
                        return True
                except Exception:
                    pass
                try:
                    if focused.GetTextPattern() is not None:
                        return True
                except Exception:
                    pass
        except Exception as exc:
            logger.debug("UIA focus check fallback: %s", exc)

        return False

    def prune_ui_tree(self, hwnd: int) -> list[UiNode]:
        """Walk the active window's UIA tree within strict depth/node/time guardrails."""
        if not IS_WINDOWS or not hwnd:
            return []
        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                root = auto.ControlFromHandle(hwnd)
                return self.pruner.prune(root)
        except Exception as exc:
            logger.debug("prune_ui_tree failed for hwnd=%s: %s", hwnd, exc)
            return []

    def capture(self, include_tree: bool = True) -> WindowContext:
        """Capture full foreground context with total timing."""
        t0 = time.perf_counter()
        hwnd, process_name, window_title = self.get_foreground_metadata()
        is_focused = self.detect_input_focus(hwnd) if hwnd else False
        nodes = self.prune_ui_tree(hwnd) if (include_tree and hwnd) else []
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return WindowContext(
            hwnd=hwnd,
            process_name=process_name,
            window_title=window_title,
            is_input_focused=is_focused,
            nodes=nodes,
            capture_ms=round(elapsed_ms, 2),
        )

