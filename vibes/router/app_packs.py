"""Data-driven App-Aware Power Packs for VS Code, PyCharm, DaVinci Resolve, and Browsers."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from vibes.models import ActionStep, ActionType, RouterIntent, RouterResult

# Map process_name -> {normalized phrase -> list of ActionStep dicts}
_PACK_COMMANDS: dict[str, dict[str, list[dict]]] = {
    "code.exe": {
        "format document": [{"type": ActionType.HOTKEY, "args": {"keys": ["shift", "alt", "f"]}}],
        "toggle terminal": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "oem_3"]}}],
        "comment line": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "slash"]}}],
        "find in files": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "f"]}}],
        "rename symbol": [{"type": ActionType.HOTKEY, "args": {"keys": ["f2"]}}],
        "command palette": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "p"]}}],
        "go to definition": [{"type": ActionType.HOTKEY, "args": {"keys": ["f12"]}}],
        "save all": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "s"]}}],
    },
    "pycharm": {
        "format document": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "alt", "l"]}}],
        "reformat code": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "alt", "l"]}}],
        "comment line": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "slash"]}}],
        "find in files": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "f"]}}],
        "rename symbol": [{"type": ActionType.HOTKEY, "args": {"keys": ["shift", "f6"]}}],
        "run code": [{"type": ActionType.HOTKEY, "args": {"keys": ["shift", "f10"]}}],
        "search everywhere": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "a"]}}],
    },
    "resolve.exe": {
        "blade": [{"type": ActionType.HOTKEY, "args": {"keys": ["b"]}}],
        "razor": [{"type": ActionType.HOTKEY, "args": {"keys": ["b"]}}],
        "cut tool": [{"type": ActionType.HOTKEY, "args": {"keys": ["b"]}}],
        "select tool": [{"type": ActionType.HOTKEY, "args": {"keys": ["a"]}}],
        "pointer": [{"type": ActionType.HOTKEY, "args": {"keys": ["a"]}}],
        "split clip": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "b"]}}],
        "blade cut": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "b"]}}],
        "ripple delete": [{"type": ActionType.HOTKEY, "args": {"keys": ["shift", "backspace"]}}],
        "add marker": [{"type": ActionType.HOTKEY, "args": {"keys": ["m"]}}],
        "zoom in": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "plus"]}}],
        "zoom out": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "minus"]}}],
        "zoom to fit": [{"type": ActionType.HOTKEY, "args": {"keys": ["shift", "z"]}}],
        "play": [{"type": ActionType.HOTKEY, "args": {"keys": ["space"]}}],
        "pause": [{"type": ActionType.HOTKEY, "args": {"keys": ["space"]}}],
    },
    "browser": {
        "next tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "tab"]}}],
        "previous tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "tab"]}}],
        "last tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "9"]}}],
        "new tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "t"]}}],
        "close tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "w"]}}],
        "reopen tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "t"]}}],
        "reopen closed tab": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "t"]}}],
        "private window": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "n"]}}],
        "duplicate tab": [
            {"type": ActionType.HOTKEY, "args": {"keys": ["alt", "d"]}},
            {"type": ActionType.HOTKEY, "args": {"keys": ["alt", "enter"]}},
        ],
        "go back": [{"type": ActionType.HOTKEY, "args": {"keys": ["alt", "left"]}}],
        "go forward": [{"type": ActionType.HOTKEY, "args": {"keys": ["alt", "right"]}}],
        "refresh": [{"type": ActionType.HOTKEY, "args": {"keys": ["f5"]}}],
        "address bar": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "l"]}}],
        "focus address bar": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "l"]}}],
        "downloads": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "j"]}}],
        "history": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "h"]}}],
        "top of page": [{"type": ActionType.HOTKEY, "args": {"keys": ["home"]}}],
        "bottom of page": [{"type": ActionType.HOTKEY, "args": {"keys": ["end"]}}],
        "page down": [{"type": ActionType.HOTKEY, "args": {"keys": ["page_down"]}}],
        "page up": [{"type": ActionType.HOTKEY, "args": {"keys": ["page_up"]}}],
        "zoom in": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "plus"]}}],
        "zoom out": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "minus"]}}],
        "reset zoom": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "0"]}}],
        "inspect element": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "i"]}}],
        "hard refresh": [{"type": ActionType.HOTKEY, "args": {"keys": ["ctrl", "shift", "r"]}}],
    },
}

_PROCESS_ALIASES: dict[str, str] = {
    "code.exe": "code.exe",
    "pycharm64.exe": "pycharm",
    "pycharm.exe": "pycharm",
    "resolve.exe": "resolve.exe",
    "chrome.exe": "browser",
    "msedge.exe": "browser",
    "brave.exe": "browser",
    "firefox.exe": "browser",
}


class AppPackRegistry:
    """Matches app-specific voice commands in <5ms based on active process_name."""

    @staticmethod
    def match(norm_phrase: str, process_name: str) -> RouterResult | None:
        proc = (process_name or "").strip().lower()
        pack_key = _PROCESS_ALIASES.get(proc)
        if not pack_key:
            return None

        # Browser dynamic search & tab 1..8 commands
        if pack_key == "browser":
            tab_m = re.match(r"^tab\s+([1-8])$", norm_phrase)
            if tab_m:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", tab_m.group(1)]})],
                    source="fast_path",
                )
            yt_match = re.match(r"^search youtube for\s+(.+)$", norm_phrase)
            if yt_match:
                q = quote_plus(yt_match.group(1).strip())
                url = f"https://www.youtube.com/results?search_query={q}"
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_URL, args={"url": url})],
                    source="fast_path",
                )
            gg_match = re.match(r"^google\s+(.+)$", norm_phrase)
            if gg_match:
                q = quote_plus(gg_match.group(1).strip())
                url = f"https://www.google.com/search?q={q}"
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_URL, args={"url": url})],
                    source="fast_path",
                )

        commands = _PACK_COMMANDS.get(pack_key, {})
        raw_steps = commands.get(norm_phrase)
        if not raw_steps:
            return None

        steps = [ActionStep(type=s["type"], args=dict(s["args"])) for s in raw_steps]
        return RouterResult(intent=RouterIntent.ACTION, actions=steps, source="fast_path")


POWER_PACK_CHEATSHEET = """VS Code (code.exe):
  • "format document", "toggle terminal", "comment line", "find in files", "rename symbol", "command palette", "go to definition", "save all"
PyCharm (pycharm64.exe / pycharm.exe):
  • "format document" / "reformat code", "comment line", "find in files", "rename symbol", "run code", "search everywhere"
DaVinci Resolve (resolve.exe):
  • "blade" / "razor" / "cut tool", "select tool" / "pointer", "split clip" / "blade cut", "ripple delete", "add marker", "zoom in/out/to fit", "play" / "pause"
Browsers (Chrome / Edge / Brave / Firefox):
  • "reopen tab", "duplicate tab", "focus address bar", "inspect element", "hard refresh", "search youtube for <query>", "google <query>"
Vimium Click Hints (Any App):
  • "show numbers" / "show hints" / "click mode", "click <number>" or "<number>", "hide numbers" / "Esc"
Volume & Brightness (v3.0):
  • "set volume to <0-100>", "volume up/down [by <N>]", "mute", "unmute", "max volume", "mute/unmute <app>", "set <app> volume to <N>"
  • "set brightness to <0-100>", "brightness up/down [by <N>]", "dim screen", "full brightness"
OS Controls, Folders & Telemetry (v3.0):
  • "battery", "system stats", "dark mode", "light mode", "screenshot", "snip screen", "clipboard history", "quick settings", "emoji picker"
  • "open downloads/desktop/documents/pictures/videos/recycle bin", "bluetooth/wifi/display/sound/battery settings", "lock pc", "sleep pc"
Timers & Workspace Routines (v3.0):
  • "set timer for <N> seconds/minutes/hours", "start pomodoro", "time left", "cancel timer"
  • "coding mode", "study mode", "chill mode"
Edge-First Navigator, Window Magic, Vault, Clipboard, Calc, Terminal, TTS & Files (v4.1):
  • Edge & Sites: "open youtube", "open apple's website", "open pornhub in private", "map <name> to <domain>", "next/previous tab", "tab 1..8", "private window", "downloads", "history"
  • Window Magic: "pin window", "unpin window", "set opacity to 75", "center window", "next/previous/new/close desktop"
  • Vault & Clipboard: "note that <text>", "recall <query>", "show my notes", "show clipboard", "paste previous", "paste clip <N>"
  • Calculator & Terminal: "calculate 15 percent of 4500", "convert 5 km to miles", "terminal disk space"
  • Voice Replies & Files: "speak on", "quiet mode", "stop talking", "new conversation", "open latest download/screenshot", "find file <query>", "open file <query>"
Suit OS Personas, Protocols, Screen Watch & HUDs (v5.0):
  • Personas: "switch to karen", "switch to edith", "switch to jarvis", "roast mode", "minimal mode"
  • Protocols: "training wheels protocol", "deactivate training wheels", "instant kill mode", "stand down", "run diagnostics"
  • Screen Watch & HUD: "watch my screen", "stop watching", "karen react to this", "dynamic island mode", "hologram orb mode", "classic pill" | Radial Menu: Alt+Space
"""

