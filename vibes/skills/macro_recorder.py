"""Record-Once Macro Builder ('Sharingan Copy-Jutsu') compiling to deterministic SkillRegistry skills."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable

from vibes.skills.registry import SkillRegistry, get_skills_dir
from vibes.skills.synthesizer import scan_skill_ast, slugify_skill_name

logger = logging.getLogger("vibes.skills.macro_recorder")


class MacroRecorder:
    """Captures mouse clicks & key presses via pynput and compiles them to a local Python skill."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._recording = False
        self._steps: list[dict[str, Any]] = []
        self._last_ts = 0.0
        self._mouse_listener = None
        self._key_listener = None

    @property
    def is_recording(self) -> bool:
        return self._recording

    def start_recording(self) -> bool:
        with self._lock:
            if self._recording:
                return True
            self._steps = []
            self._last_ts = time.monotonic()
            self._recording = True

        try:
            from pynput import keyboard, mouse

            def _record_delay() -> float:
                now = time.monotonic()
                dt = round(min(5.0, max(0.02, now - self._last_ts)), 3)
                self._last_ts = now
                return dt

            def _on_click(x, y, button, pressed):
                if not pressed or not self._recording:
                    return
                with self._lock:
                    self._steps.append(
                        {
                            "kind": "click",
                            "x": int(x),
                            "y": int(y),
                            "button": getattr(button, "name", "left"),
                            "delay": _record_delay(),
                        }
                    )

            def _on_press(key):
                if not self._recording:
                    return
                kname = getattr(key, "char", None) or getattr(key, "name", str(key))
                with self._lock:
                    self._steps.append(
                        {
                            "kind": "key",
                            "key": str(kname),
                            "delay": _record_delay(),
                        }
                    )

            self._mouse_listener = mouse.Listener(on_click=_on_click)
            self._key_listener = keyboard.Listener(on_press=_on_press)
            self._mouse_listener.start()
            self._key_listener.start()
            return True
        except Exception as exc:
            logger.warning("MacroRecorder failed to start pynput listeners: %s", exc)
            self._recording = False
            return False

    def stop_recording(self) -> list[dict[str, Any]]:
        with self._lock:
            self._recording = False
            steps = list(self._steps)
        for lst in (self._mouse_listener, self._key_listener):
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
        self._mouse_listener = None
        self._key_listener = None
        return steps


def compile_macro_to_skill(
    name: str,
    steps: list[dict[str, Any]],
    speed: float = 1.0,
) -> tuple[str, str]:
    """Compile recorded macro steps into a deterministic Python skill module (zero LLM calls)."""
    slug = slugify_skill_name(name)
    safe_speed = max(0.5, min(2.0, float(speed)))
    steps_json = json.dumps(steps, indent=2)
    trigger_phrase = " ".join((name or slug).strip().lower().split())

    code = f'''"""Auto-compiled Vibes Macro Skill ({slug})."""

import time

SKILL_META = {{
    "name": "macro_{slug}",
    "description": "Recorded macro: {trigger_phrase}",
    "triggers": [r"^(?:run\\s+macro\\s+|play\\s+)?{trigger_phrase}$"],
}}

STEPS = {steps_json}
SPEED = {safe_speed}


def run(query: str, context: dict) -> str:
    from pynput.keyboard import Controller as KeyCtrl, Key
    from pynput.mouse import Button, Controller as MouseCtrl

    mouse = MouseCtrl()
    kbd = KeyCtrl()
    for step in STEPS:
        time.sleep(float(step.get("delay", 0.05)) / SPEED)
        kind = step.get("kind")
        if kind == "click":
            mouse.position = (int(step["x"]), int(step["y"]))
            btn = Button.right if step.get("button") == "right" else Button.left
            mouse.click(btn, 1)
        elif kind == "key":
            k_str = str(step.get("key", ""))
            key_obj = getattr(Key, k_str, k_str)
            try:
                kbd.tap(key_obj)
            except Exception:
                pass
    return "Replayed macro '{trigger_phrase}' ({len(steps)} steps)"
'''
    return f"macro_{slug}.py", code


def save_macro_with_gate(
    name: str,
    steps: list[dict[str, Any]],
    registry: SkillRegistry,
    confirm_fn: Callable[[str, str], bool],
    skills_dir: Path | None = None,
    speed: float = 1.0,
) -> tuple[bool, str]:
    if not steps:
        return False, "No macro steps were recorded."
    fname, code = compile_macro_to_skill(name, steps, speed=speed)
    valid, risk, warnings = scan_skill_ast(code)
    if not valid:
        return False, f"Compiled macro has invalid syntax: {'; '.join(warnings)}"
    desc = f"File: {fname} [{risk}]\nSteps: {len(steps)}\n\n{code[:320]}"
    if not confirm_fn(f"Save Macro Skill [{risk}]", desc):
        return False, "Macro save cancelled"
    target_dir = skills_dir or get_skills_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / fname).write_text(code, encoding="utf-8")
    cnt = registry.reload_skills()
    return True, f"Saved macro '{fname}' ({cnt} skills active)"

