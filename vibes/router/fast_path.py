"""Sub-30ms deterministic local FastPathRouter for desktop commands, Power Packs, Hints, Audio/Brightness, Timers, and Routines."""

from __future__ import annotations

from difflib import SequenceMatcher
import re

from vibes.config import DEFAULT_CUSTOM_BOOKMARKS
from vibes.models import (
    ActionStep,
    ActionType,
    RouterIntent,
    RouterResult,
    UiNode,
    VibesMode,
    VoiceSnippet,
    WebhookTrigger,
    WindowContext,
    WorkspaceRoutine,
)
from vibes.router.app_packs import AppPackRegistry
from vibes.router.site_resolver import SiteResolver
from vibes.windows_control.app_launcher import SYSTEM_APPS
from vibes.windows_control.system_controls import QUICK_TARGETS
from vibes.windows_control.window_magic import parse_split_command

WEBSITE_BOOKMARKS: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp": "https://web.whatsapp.com",
    "reddit": "https://www.reddit.com",
    "spotify": "https://open.spotify.com",
}

_SCREEN_REACT_RE = re.compile(
    r"^(?:(?:hey|karen|edith|jarvis|vibes|can you|please)\s+)*"
    r"(?:"
    r"react to (?:this page|the page|this screen|my screen|this image|this video|this|that)"
    r"|comment on (?:this page|the page|this screen|my screen|this|that)"
    r"|roast (?:this page|the page|this screen|my screen|this|that)"
    r"|(?:what do you think|your thoughts|your take)(?:\s+(?:of|on|about))?(?:\s+(?:this page|the page|this screen|my screen|this|that))?"
    r"|(?:look at|check out|judge)\s+(?:this page|the page|this screen|my screen|this|that)"
    r")$",
    re.IGNORECASE,
)

_VISUAL_CHOICE_RE = re.compile(
    r"^(?:(?:hey|karen|edith|jarvis|vibes|can you|please)\s+)*"
    r"(?:"
    r"(?:which|what|who)\s+.*?(?:\bthumbnails?\b|\bthese\b|\bthose\b|\bon\s+(?:this|the|my)\s+(?:page|screen)\b|\bin\s+(?:this|these|all\s+of\s+these)\b|\bright\s+here\b|\bon\s+here\b|\blooks?\s+best\b).*"
    r"|which\s+.*?(?:do you think|should i|would you|looks best|is best).*"
    r"|(?:what|how)\s+about\s+this(?:\s+(?:one|video|page|thumbnail).*)?"
    r"|(?:pick|picking|choose|choosing|select|recommend|rate|compare|rank)\s+(?:one|a\s+video|something|the\s+best|these|them|this)\b.*"
    r"|(?:pick one|choose one|recommend one)(?:\s+(?:from|on))?(?:\s+(?:this|the))?(?:\s+(?:page|screen))?"
    r"|(?:what should i watch|what looks good)(?:\s+(?:on this page|here))?"
    r"|(?:name\s+background\s+tabs|what\s+tabs.*|what'?s\s+on\s+(?:my|the)\s+screen)"
    r")$",
    re.IGNORECASE,
)

_EXACT_HOTKEYS: dict[str, list[str]] = {
    "new tab": ["ctrl", "t"],
    "open new tab": ["ctrl", "t"],
    "close tab": ["ctrl", "w"],
    "go back": ["alt", "left"],
    "back": ["alt", "left"],
    "refresh": ["ctrl", "r"],
    "reload": ["ctrl", "r"],
    "undo that": ["ctrl", "z"],
    "undo": ["ctrl", "z"],
    "select all": ["ctrl", "a"],
    "copy that": ["ctrl", "c"],
    "copy": ["ctrl", "c"],
    "paste": ["ctrl", "v"],
    "paste that": ["ctrl", "v"],
    "pause music": ["media_play_pause"],
    "play music": ["media_play_pause"],
    "pause": ["media_play_pause"],
    "play": ["media_play_pause"],
    "next track": ["media_next_track"],
    "skip track": ["media_next_track"],
    "previous track": ["media_prev_track"],
    "snip screen": ["win", "shift", "s"],
    "screenshot tool": ["win", "shift", "s"],
    "clipboard history": ["win", "v"],
    "quick settings": ["win", "a"],
    "emoji picker": ["win", "period"],
}

_WINDOW_OPS: dict[str, str] = {
    "show desktop": "SHOW_DESKTOP",
    "minimize window": "MINIMIZE",
    "minimize": "MINIMIZE",
    "maximize window": "MAXIMIZE",
    "maximize": "MAXIMIZE",
    "close window": "CLOSE",
    "snap left": "SNAP_LEFT",
    "snap window left": "SNAP_LEFT",
    "snap right": "SNAP_RIGHT",
    "snap window right": "SNAP_RIGHT",
    "task view": "TASK_VIEW",
}

_NUMBER_WORDS: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100,
}


def parse_spoken_number(token: str) -> int | None:
    """Parse digits ('45') or spoken English number words ('forty five', '100', 'hundred') into int."""
    s = token.strip().lower().replace("-", " ")
    s = re.sub(r"(?:percent|%)+$", "", s).strip()
    if s in ("hundred", "a hundred", "one hundred"):
        return 100
    if s.isdigit():
        return int(s)
    if s in _NUMBER_WORDS:
        return _NUMBER_WORDS[s]
    parts = s.split()
    if len(parts) == 2 and parts[0] in _NUMBER_WORDS and parts[1] in _NUMBER_WORDS:
        tens = _NUMBER_WORDS[parts[0]]
        ones = _NUMBER_WORDS[parts[1]]
        if 20 <= tens <= 90 and 1 <= ones <= 9:
            return tens + ones
    return None


class FastPathRouter:
    """Matches deterministic desktop commands in <30ms without an LLM call."""

    @staticmethod
    def _normalize(text: str) -> str:
        cleaned = text.strip().lower()
        cleaned = re.sub(r"[.!?,;:]+$", "", cleaned).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        return cleaned

    def route(
        self,
        transcript: str,
        mode: VibesMode,
        context: WindowContext | None = None,
        hints_active: bool = False,
        clipboard_active: bool = False,
        snippets: list[VoiceSnippet] | None = None,
        webhooks: list[WebhookTrigger] | None = None,
        routines: list[WorkspaceRoutine] | None = None,
        custom_bookmarks: dict[str, str] | None = None,
        site_resolver: SiteResolver | None = None,
        app_launcher=None,
        skill_registry=None,
        learning_engine=None,
    ) -> RouterResult | None:
        if mode == VibesMode.DICTATE:
            return None

        norm = self._normalize(transcript)
        if not norm:
            return None

        # 0. Self-Learning Correction & Learned Alias Override
        if learning_engine is not None:
            corr = learning_engine.extract_correction_phrase(norm)
            if corr:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.CORRECTION_LEARN, args={"corrected_text": corr})],
                    source="fast_path",
                )
            aliased = learning_engine.lookup_alias(norm)
            if aliased and self._normalize(aliased) != norm:
                norm = self._normalize(aliased)

        # 0a00. Webcam / Physical World Vision Questions -> ASK_CAMERA
        from vibes.vision.sentry import is_camera_vision_query  # noqa: PLC0415

        if is_camera_vision_query(norm):
            return RouterResult(
                intent=RouterIntent.ASK_SCREEN,
                actions=[ActionStep(type=ActionType.ASK_CAMERA, args={"question": transcript.strip()})],
                source="fast_path",
            )

        # 0a0. Direct On-Screen Visual Selection / Comparison Questions -> ASK_SCREEN (before SCREEN_REACT)
        if _VISUAL_CHOICE_RE.match(norm):
            return RouterResult(
                intent=RouterIntent.ASK_SCREEN,
                actions=[ActionStep(type=ActionType.ASK_SCREEN, args={"question": transcript.strip()})],
                source="fast_path",
            )

        # 0a0b. High-Priority Natural Screen Reaction (before AppLauncher / SiteResolver / WebAgent)
        if _SCREEN_REACT_RE.match(norm):
            return RouterResult(
                intent=RouterIntent.SCREEN_REACT,
                actions=[ActionStep(type=ActionType.SCREEN_REACT)],
                source="fast_path",
            )

        # 0a. Scratch That / Undo Vibes
        if norm in ("scratch that", "undo vibes", "delete last dictation"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCRATCH_THAT)],
                source="fast_path",
            )

        # 0a2. Hands-Free Wake Word, TTS & Chat Memory Controls
        if norm in ("hands free on", "wake word on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HANDS_FREE_ON)],
                source="fast_path",
            )
        if norm in ("hands free off", "go to sleep", "stop listening"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HANDS_FREE_OFF)],
                source="fast_path",
            )
        if norm in ("speak on", "voice replies on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TTS_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm in ("quiet mode", "voice replies off"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TTS_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm == "stop talking":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TTS_STOP)],
                source="fast_path",
            )

        # 0a3. v6.0 Workshop Mode, Briefing, Process Watcher, Research, Dev Co-Pilot, Choreography, Spotlight, Hardware, Evolution
        if norm in ("workshop mode", "stay on the line", "stay with me"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WORKSHOP_MODE_ON)],
                source="fast_path",
            )
        if norm in ("stand by", "leave workshop mode", "workshop mode off"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WORKSHOP_MODE_OFF)],
                source="fast_path",
            )
        if norm in ("brief me", "morning briefing", "status report"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TACTICAL_BRIEFING)],
                source="fast_path",
            )
        if norm in ("watch this process", "let me know when this finishes"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WATCH_PROCESS, args={"target": ""})],
                source="fast_path",
            )
        if norm == "stop watching process":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.STOP_WATCH_PROCESS)],
                source="fast_path",
            )
        m_watch = re.match(r"^watch\s+(.+?)(?:\s+process)?$", norm)
        if m_watch and m_watch.group(1) not in ("screen", "my screen", "this"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WATCH_PROCESS, args={"target": m_watch.group(1).strip()})],
                source="fast_path",
            )
        m_res = re.match(r"^research\s+(.+?)(?:\s+and\s+brief\s+me)?$", norm)
        if m_res:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.RESEARCH_TOPIC, args={"topic": m_res.group(1).strip()})],
                source="fast_path",
            )
        if norm in ("what broke", "debug this", "fix this error", "explain this traceback"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DEV_COPILOT)],
                source="fast_path",
            )
        split_pair = parse_split_command(norm)
        if split_pair is not None:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SPLIT_WINDOWS, args={"left": split_pair[0], "right": split_pair[1]})],
                source="fast_path",
            )
        if norm in ("tile windows", "side by side"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TILE_WINDOWS)],
                source="fast_path",
            )
        if norm in ("dim the background", "spotlight mode", "focus dimmer"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SPOTLIGHT_DIMMER_ON)],
                source="fast_path",
            )
        if norm in ("lights up", "dimmer off", "spotlight off"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SPOTLIGHT_DIMMER_OFF)],
                source="fast_path",
            )
        m_hw = re.match(r"^hardware\s+(\S+)\s+(.+)$", norm)
        if m_hw:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HARDWARE_CMD, args={"device": m_hw.group(1), "action": m_hw.group(2)})],
                source="fast_path",
            )
        m_send_hw = re.match(r"^send\s+(.+?)\s+to\s+(\S+)$", norm)
        if m_send_hw:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HARDWARE_CMD, args={"device": m_send_hw.group(2), "action": m_send_hw.group(1)})],
                source="fast_path",
            )
        m_esp = re.match(r"^esp\s+(.+)$", norm)
        if m_esp:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HARDWARE_CMD, args={"device": "esp", "action": m_esp.group(1)})],
                source="fast_path",
            )
        if norm == "compile my last task":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.COMPILE_REFLEX)],
                source="fast_path",
            )
        if norm == "show evolution suggestions":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SHOW_EVOLUTION)],
                source="fast_path",
            )
        if norm in ("run sleep cycle", "optimize memory"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SLEEP_CYCLE)],
                source="fast_path",
            )

        # 0a4. v7.0 Omni-Sensory & MCP Edition
        if norm in ("listen to system audio", "ears on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_AUDIO_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm in ("ears off", "stop system audio"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_AUDIO_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm in ("what did they just say", "what did he just say", "what did she just say", "recap the last minute"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_AUDIO_RECAP, args={"seconds": 60})],
                source="fast_path",
            )
        m_recap = re.match(r"^(?:explain|recap)\s+the\s+last\s+(\d+)\s+minutes?$", norm)
        if m_recap:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_AUDIO_RECAP, args={"seconds": int(m_recap.group(1)) * 60})],
                source="fast_path",
            )
        if norm in ("take notes on this video", "start audio notes"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.AUDIO_NOTES_START)],
                source="fast_path",
            )
        if norm == "stop audio notes":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.AUDIO_NOTES_STOP)],
                source="fast_path",
            )
        if norm == "reload mcp":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MCP_RELOAD)],
                source="fast_path",
            )
        if norm == "list mcp tools":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MCP_LIST_TOOLS)],
                source="fast_path",
            )
        if norm == "reindex knowledge":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.RAG_INDEX, args={"path": ""})],
                source="fast_path",
            )
        m_idx = re.match(r"^index\s+folder\s+(.+)$", norm)
        if m_idx:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.RAG_INDEX, args={"path": m_idx.group(1).strip()})],
                source="fast_path",
            )
        m_rag = re.match(r"^ask\s+(?:my\s+)?(notes|files|code|[a-z0-9_-]+)\s+about\s+(.+)$", norm)
        if m_rag and m_rag.group(1) not in ("screen", "the"):
            alias = m_rag.group(1)
            folder_f = "" if alias in ("notes", "files", "code") else alias
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.RAG_QUERY, args={"query": m_rag.group(2).strip(), "folder": folder_f})],
                source="fast_path",
            )
        if norm == "rewind on":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm == "rewind off":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm == "clear rewind history":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_CLEAR)],
                source="fast_path",
            )
        m_rw_min = re.match(r"^what\s+was\s+i\s+looking\s+at\s+(\d+)\s+minutes?\s+ago$", norm)
        if m_rw_min:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_QUERY, args={"minutes_ago": int(m_rw_min.group(1)), "query": ""})],
                source="fast_path",
            )
        m_rw_early = re.match(r"^what\s+was\s+that\s+(.+?)\s+earlier$", norm)
        if m_rw_early:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_QUERY, args={"query": m_rw_early.group(1).strip()})],
                source="fast_path",
            )
        m_rw = re.match(r"^rewind\s+(.+)$", norm)
        if m_rw:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.REWIND_QUERY, args={"query": m_rw.group(1).strip()})],
                source="fast_path",
            )
        if norm in ("gesture mode on", "air gestures on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GESTURES_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm in ("gesture mode off", "air gestures off"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GESTURES_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm == "list automations":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.AUTOMATION_LIST)],
                source="fast_path",
            )
        m_aut_en = re.match(r"^enable\s+automation\s+(.+)$", norm)
        if m_aut_en:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.AUTOMATION_TOGGLE, args={"name": m_aut_en.group(1).strip(), "enabled": True})],
                source="fast_path",
            )
        m_aut_dis = re.match(r"^disable\s+automation\s+(.+)$", norm)
        if m_aut_dis:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.AUTOMATION_TOGGLE, args={"name": m_aut_dis.group(1).strip(), "enabled": False})],
                source="fast_path",
            )
        if norm == "start recording":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "start_record"})],
                source="fast_path",
            )
        if norm == "stop recording":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "stop_record"})],
                source="fast_path",
            )
        if norm == "pause recording":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "pause_record"})],
                source="fast_path",
            )
        if norm in ("save replay", "clip that"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "save_replay"})],
                source="fast_path",
            )
        m_obs_sc = re.match(r"^switch\s+obs\s+scene\s+to\s+(.+)$", norm)
        if m_obs_sc:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "switch_scene", "scene": m_obs_sc.group(1).strip()})],
                source="fast_path",
            )
        if norm == "obs status":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OBS_ACTION, args={"action": "status"})],
                source="fast_path",
            )
        if norm == "game mode on":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GAME_MODE_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm == "game mode off":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GAME_MODE_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )

        # 0a5. v8.0 Feature Atlas & Tactical Core
        if norm in ("open feature atlas", "show all features", "feature atlas"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OPEN_FEATURE_ATLAS)],
                source="fast_path",
            )
        if norm in ("copy text from screen", "copy code from screen"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OCR_COPY_SCREEN)],
                source="fast_path",
            )
        if norm == "scouter on":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCOUTER_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm == "scouter off":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCOUTER_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm in ("detective mode", "detective vision"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DETECTIVE_VISION)],
                source="fast_path",
            )
        if norm in ("enhance", "enhance this"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.ENHANCE_LOUPE)],
                source="fast_path",
            )
        _clip_pipes = {
            "format json": "format_json",
            "prettify json": "format_json",
            "strip formatting": "strip_formatting",
            "plain text clipboard": "strip_formatting",
            "extract links": "extract_links",
            "redact secrets": "redact_secrets",
            "clipboard to markdown table": "markdown_table",
        }
        if norm in _clip_pipes:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLIPBOARD_PIPE, args={"op": _clip_pipes[norm]})],
                source="fast_path",
            )
        if norm in ("clean my downloads", "sort downloads"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DOWNLOADS_SORT)],
                source="fast_path",
            )
        if norm == "undo downloads sort":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DOWNLOADS_UNDO)],
                source="fast_path",
            )
        for ft_prefix, ft_op in (
            ("compress pdf ", "compress_pdf"),
            ("convert image to webp ", "to_webp"),
            ("extract audio from video ", "extract_audio"),
        ):
            if norm.startswith(ft_prefix):
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.FILE_TOOLKIT, args={"op": ft_op, "path": norm[len(ft_prefix):].strip()})],
                    source="fast_path",
                )
        if norm in ("send this file to my phone", "create a holocron", "create holocron"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOLOCRON_DROP)],
                source="fast_path",
            )
        m_ws_save = re.match(r"^save\s+(?:workspace|timeline)\s+(.+)$", norm)
        if m_ws_save:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WORKSPACE_SAVE, args={"name": m_ws_save.group(1).strip()})],
                source="fast_path",
            )
        m_ws_load = re.match(r"^(?:load\s+workspace|open\s+time\s+door\s+to)\s+(.+)$", norm)
        if m_ws_load:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WORKSPACE_LOAD, args={"name": m_ws_load.group(1).strip()})],
                source="fast_path",
            )
        if norm == "prune branch":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WORKSPACE_PRUNE)],
                source="fast_path",
            )
        if norm in ("record macro", "activate sharingan"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MACRO_RECORD_START)],
                source="fast_path",
            )
        m_mac_stop = re.match(r"^(?:stop\s+recording|copy\s+complete)[\s,]+save\s+as\s+(.+)$", norm)
        if m_mac_stop:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MACRO_RECORD_STOP, args={"name": m_mac_stop.group(1).strip()})],
                source="fast_path",
            )
        if norm == "guard this folder with time stone":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMESTONE_GUARD, args={"folder": ""})],
                source="fast_path",
            )
        m_ts_g = re.match(r"^guard\s+folder\s+(.+)$", norm)
        if m_ts_g:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMESTONE_GUARD, args={"folder": m_ts_g.group(1).strip()})],
                source="fast_path",
            )
        if norm == "open time stone":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMESTONE_REWIND, args={"filename": ""})],
                source="fast_path",
            )
        m_ts_rw = re.match(r"^(?:rewind\s+file|restore\s+previous\s+version\s+of)\s+(.+)$", norm)
        if m_ts_rw:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMESTONE_REWIND, args={"filename": m_ts_rw.group(1).strip()})],
                source="fast_path",
            )
        _proc_ops = {
            "freeze this app": "freeze",
            "quickhack freeze": "freeze",
            "unfreeze this app": "resume",
            "resume app": "resume",
            "overclock this app": "overclock",
            "kill this app": "kill",
            "flatline this app": "kill",
            "ping this app": "ping",
        }
        if norm in _proc_ops:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PROCESS_OP, args={"op": _proc_ops[norm]})],
                source="fast_path",
            )
        m_dn = re.match(r"^(?:write\s+(.+?)\s+in\s+the\s+death\s+note|close\s+(.+?)\s+in)[\s,]+(\d+)\s+minutes?$", norm)
        if m_dn:
            app_n = (m_dn.group(1) or m_dn.group(2) or "").strip()
            mins = int(m_dn.group(3))
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DEATH_NOTE_ADD, args={"app": app_n, "minutes": mins})],
                source="fast_path",
            )
        if norm == "cancel death note":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DEATH_NOTE_SPARE, args={"app": ""})],
                source="fast_path",
            )
        m_dn_sp = re.match(r"^spare\s+(.+)$", norm)
        if m_dn_sp:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DEATH_NOTE_SPARE, args={"app": m_dn_sp.group(1).strip()})],
                source="fast_path",
            )
        if norm in ("privacy mode", "ghost protocol"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GHOST_PROTOCOL_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm == "disengage ghost protocol":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GHOST_PROTOCOL_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        m_pb = re.match(r"^plan\s+(valencia|tokyo|berlin)$", norm)
        if m_pb:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PLAYBOOK_RUN, args={"name": m_pb.group(1).lower()})],
                source="fast_path",
            )

        # 0a6. v8.1 Cinema OS & Anime Intelligence
        from vibes.persona.tars_dials import parse_dial_command

        m_sw = re.match(r"^(?:house\s+party\s+protocol|launch\s+swarm)\s+(.+)$", norm)
        if m_sw:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SWARM_LAUNCH, args={"mission": m_sw.group(1).strip()})],
                source="fast_path",
            )
        dial_parsed = parse_dial_command(norm)
        if dial_parsed is not None:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TARS_DIAL_SET, args={"dial": dial_parsed[0], "value": dial_parsed[1]})],
                source="fast_path",
            )
        if norm == "dial status":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TARS_DIAL_STATUS)],
                source="fast_path",
            )
        if norm == "unload cartridge":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CARTRIDGE_LOAD, args={"name": ""})],
                source="fast_path",
            )
        if norm == "list cartridges":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CARTRIDGE_LIST)],
                source="fast_path",
            )
        m_cart = re.match(r"^(?:load\s+(.+?)\s+cartridge|i\s+know\s+kung\s+fu\s+(.+))$", norm)
        if m_cart:
            cname = (m_cart.group(1) or m_cart.group(2) or "").strip()
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CARTRIDGE_LOAD, args={"name": cname})],
                source="fast_path",
            )
        m_coun = re.match(r"^(?:summon\s+the\s+council|council\s+debate)\s+(.+)$", norm)
        if m_coun:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.COUNCIL_DEBATE, args={"question": m_coun.group(1).strip()})],
                source="fast_path",
            )
        if norm in ("open my mind palace", "open mind palace"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MIND_PALACE_OPEN)],
                source="fast_path",
            )
        m_dots = re.match(r"^connect\s+the\s+dots\s+between\s+(.+?)\s+and\s+(.+)$", norm)
        if m_dots:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MIND_PALACE_CONNECT, args={"a": m_dots.group(1).strip(), "b": m_dots.group(2).strip()})],
                source="fast_path",
            )
        if norm == "what were we working on":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.EPISODE_RECALL)],
                source="fast_path",
            )
        m_dom = re.match(r"^domain\s+expansion\s+(.+)$", norm)
        if m_dom:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DOMAIN_EXPAND, args={"name": m_dom.group(1).strip()})],
                source="fast_path",
            )
        if norm == "collapse domain":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DOMAIN_COLLAPSE)],
                source="fast_path",
            )
        if norm in ("do it", "accept precog"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PRECOG_ACCEPT)],
                source="fast_path",
            )
        if norm == "snooze kick":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.KICK_SNOOZE)],
                source="fast_path",
            )

        # 0a7. v8.2 Proactive Speech Gate
        if norm in ("quiet mode on", "stop random talking"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PROACTIVE_SPEECH_SET, args={"mode": "visual_only"})],
                source="fast_path",
            )
        if norm == "silent mode":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PROACTIVE_SPEECH_SET, args={"mode": "off"})],
                source="fast_path",
            )
        if norm == "proactive voice on":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PROACTIVE_SPEECH_SET, args={"mode": "voice"})],
                source="fast_path",
            )
        if norm in ("new conversation", "clear chat"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLEAR_CHAT)],
                source="fast_path",
            )

        # 0a8. v8.3 Now Island, Snip-to-Solve, Live Captions, Window Magic, Bridge v2, Drive Guard & Git Backup
        if norm in ("snip to solve", "snip this", "explain this region", "solve this on screen", "edith lens"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SNIP_TO_SOLVE)],
                source="fast_path",
            )
        if norm in ("live captions on", "turn on subtitles", "captions on", "subtitles on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.LIVE_CAPTIONS_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm in ("live captions off", "turn off subtitles", "captions off", "subtitles off"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.LIVE_CAPTIONS_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        cap_sum_m = re.match(r"^summarize\s+(?:the\s+)?last\s+(\d+)\s+minutes?$", norm)
        if cap_sum_m or norm in ("save lecture notes", "summarize captions"):
            mins = float(cap_sum_m.group(1)) if cap_sum_m else 2.0
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.LIVE_CAPTIONS_SUMMARIZE, args={"minutes": mins, "save_notes": "lecture" in norm})],
                source="fast_path",
            )
        if norm == "unmute all apps":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.UNMUTE_ALL_APPS)],
                source="fast_path",
            )
        if norm == "solo this app":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.APP_SOLO, args={"app": ""})],
                source="fast_path",
            )
        solo_m = re.match(r"^solo\s+(.+)$", norm)
        if solo_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.APP_SOLO, args={"app": solo_m.group(1).strip()})],
                source="fast_path",
            )
        ghost_m = re.match(r"^(?:ghost\s+opacity|set\s+transparency)\s+(.+)$", norm)
        if ghost_m:
            pct = parse_spoken_number(ghost_m.group(1))
            if pct is not None:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.WINDOW_OPACITY, args={"percent": pct})],
                    source="fast_path",
                )
        if norm == "solid window":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WINDOW_OPACITY, args={"percent": 100})],
                source="fast_path",
            )
        if norm == "sync clipboard to phone":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLIPBOARD_SYNC_PHONE)],
                source="fast_path",
            )
        if norm in ("check disk space", "disk space"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DISK_CHECK)],
                source="fast_path",
            )
        if norm in ("clean temp files", "clean temp"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLEAN_TEMP)],
                source="fast_path",
            )
        if norm in ("backup vibes to github", "push vibes backup"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.GIT_BACKUP)],
                source="fast_path",
            )
        # 0a9. v8.4 Daily Suite: Command Palette, Focus Sprint, Meeting Mode, Sticky Region Pin
        if norm in ("command palette", "open spotlight", "quick search"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.COMMAND_PALETTE_OPEN)],
                source="fast_path",
            )
        sprint_m = re.match(r"^focus\s+sprint(?:\s+(\d+)\s*(?:min|mins|minutes?)?)?$", norm)
        if sprint_m:
            mins = int(sprint_m.group(1)) if sprint_m.group(1) else 25
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FOCUS_SPRINT_START, args={"minutes": mins})],
                source="fast_path",
            )
        if norm in ("stop focus sprint", "end focus sprint", "cancel pomodoro", "stop pomodoro"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FOCUS_SPRINT_STOP)],
                source="fast_path",
            )
        if norm in ("meeting mode", "start meeting mode", "call mode"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MEETING_MODE_START)],
                source="fast_path",
            )
        if norm in ("end meeting", "stop meeting mode", "meeting over"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MEETING_MODE_END)],
                source="fast_path",
            )
        if norm in ("pin this region", "pin screenshot", "sticky snip"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PIN_REGION)],
                source="fast_path",
            )
        if norm in (
            "shazam this",
            "shazam",
            "identify this song",
            "find this song",
            "hum to search",
            "listen for song",
            "recognize this song",
        ):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SONG_SEARCH, args={"query": ""})],
                source="fast_path",
            )
        song_m = re.match(
            r"^(?:search\s+song|find\s+(?:the\s+)?song(?:\s+that\s+goes)?|what\s+song\s+(?:goes|has\s+lyrics))\s+(.+)$",
            norm,
        )
        if song_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SONG_SEARCH, args={"query": song_m.group(1).strip()})],
                source="fast_path",
            )

        # 0a2a. v5.0 Personas, Suit Protocols, Screen Watcher & HUD Styles
        persona_map = {
            "switch to karen": "karen",
            "karen mode": "karen",
            "switch to edith": "edith",
            "edith mode": "edith",
            "switch to jarvis": "jarvis",
            "jarvis mode": "jarvis",
            "roast mode": "homie",
            "unfiltered mode": "homie",
            "minimal mode": "minimal",
        }
        if norm in persona_map:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SWITCH_PERSONA, args={"persona": persona_map[norm]})],
                source="fast_path",
            )

        protocol_map = {
            "training wheels protocol": "training_wheels",
            "deactivate training wheels": "deactivate_training_wheels",
            "instant kill mode": "instant_kill",
            "stand down": "stand_down",
            "normal mode": "stand_down",
            "run diagnostics": "run_diagnostics",
        }
        if norm in protocol_map:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SUIT_PROTOCOL, args={"protocol": protocol_map[norm]})],
                source="fast_path",
            )

        if norm in ("watch my screen", "karen watch"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCREEN_WATCH_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm in ("stop watching", "privacy mode"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCREEN_WATCH_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        if norm in ("karen react to this", "what do you think", "roast my screen"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCREEN_REACT)],
                source="fast_path",
            )

        hud_map = {
            "dynamic island mode": "dynamic_island",
            "hologram orb mode": "suit_orb",
            "suit orb mode": "suit_orb",
            "classic pill": "classic_pill",
        }
        if norm in hud_map:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HUD_STYLE, args={"style": hud_map[norm]})],
                source="fast_path",
            )

        # 0a2b. Window Superpowers & Virtual Desktops
        if norm in ("pin window", "keep on top"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PIN_WINDOW, args={"topmost": True})],
                source="fast_path",
            )
        if norm == "unpin window":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PIN_WINDOW, args={"topmost": False})],
                source="fast_path",
            )
        if norm == "toggle pin":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PIN_WINDOW, args={"topmost": None})],
                source="fast_path",
            )
        if norm == "center window":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CENTER_WINDOW)],
                source="fast_path",
            )
        if norm == "make window transparent":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WINDOW_OPACITY, args={"percent": 75})],
                source="fast_path",
            )
        if norm in ("reset opacity", "solid window"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WINDOW_OPACITY, args={"percent": 100})],
                source="fast_path",
            )
        opac_m = re.match(r"^(?:set\s+)?(?:window\s+)?opacity\s+(?:to\s+)?(.+)$", norm)
        if opac_m:
            pct = parse_spoken_number(opac_m.group(1))
            if pct is not None:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.WINDOW_OPACITY, args={"percent": pct})],
                    source="fast_path",
                )
        if norm == "next desktop":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "right"]})],
                source="fast_path",
            )
        if norm == "previous desktop":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "left"]})],
                source="fast_path",
            )
        if norm == "new desktop":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "d"]})],
                source="fast_path",
            )
        if norm == "close desktop":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "f4"]})],
                source="fast_path",
            )

        # 0a2c. Clipboard Time Machine
        if norm in ("show clipboard", "clipboard vault"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLIPBOARD_SHOW)],
                source="fast_path",
            )
        if norm in ("paste previous", "paste second last"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CLIPBOARD_PASTE, args={"index": 2})],
                source="fast_path",
            )
        clip_m = re.match(r"^paste clip\s+(.+)$", norm)
        if clip_m:
            idx = parse_spoken_number(clip_m.group(1))
            if idx is not None and idx >= 1:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.CLIPBOARD_PASTE, args={"index": idx})],
                    source="fast_path",
                )
        if clipboard_active:
            c_num = parse_spoken_number(norm)
            if c_num is not None and 1 <= c_num <= 9:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.CLIPBOARD_PASTE, args={"index": c_num})],
                    source="fast_path",
                )

        # 0a2d. Vibes Vault Notes
        note_m = re.match(r"^(?:note that|remember that|remember|save note)\s+(.+)$", norm)
        if note_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.NOTE_SAVE, args={"content": note_m.group(1).strip()})],
                source="fast_path",
            )
        if norm == "show my notes":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.NOTE_RECALL, args={"query": ""})],
                source="fast_path",
            )
        rec_m = re.match(r"^(?:recall|search notes for|what did i note about)\s+(.+)$", norm)
        if rec_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.NOTE_RECALL, args={"query": rec_m.group(1).strip()})],
                source="fast_path",
            )

        # 0a2e. Voice Calculator & Unit Converter
        calc_type_m = re.match(r"^calculate and type\s+(.+)$", norm)
        if calc_type_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.CALCULATE, args={"expr": calc_type_m.group(1).strip(), "type_result": True})],
                source="fast_path",
            )
        calc_m = re.match(r"^(?:calculate|what is)\s+(.+)$", norm)
        if calc_m:
            expr = calc_m.group(1).strip()
            if re.search(r"[\d+\-*/%^]|percent of|square root|plus|minus|times|divided by|power", expr):
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.CALCULATE, args={"expr": expr, "type_result": False})],
                    source="fast_path",
                )
        conv_m = re.match(r"^convert\s+([0-9.]+)\s+([a-zA-Z]+)\s+to\s+([a-zA-Z]+)$", norm)
        if conv_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[
                    ActionStep(
                        type=ActionType.CALCULATE,
                        args={
                            "convert": {
                                "value": float(conv_m.group(1)),
                                "src": conv_m.group(2),
                                "dst": conv_m.group(3),
                            }
                        },
                    )
                ],
                source="fast_path",
            )

        # 0a2f. Safe Voice Terminal
        term_m = re.match(r"^(?:terminal|run command|powershell)\s+(.+)$", norm)
        if term_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TERMINAL_CMD, args={"request": term_m.group(1).strip()})],
                source="fast_path",
            )

        # 0a2g. Local File Finder
        if norm == "open latest download":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FILE_OPEN, args={"special": "latest_download"})],
                source="fast_path",
            )
        if norm == "open latest screenshot":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FILE_OPEN, args={"special": "latest_screenshot"})],
                source="fast_path",
            )
        ff_m = re.match(r"^(?:find file|search files for)\s+(.+)$", norm)
        if ff_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FILE_FIND, args={"query": ff_m.group(1).strip()})],
                source="fast_path",
            )
        fo_m = re.match(r"^open file\s+(.+)$", norm)
        if fo_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.FILE_OPEN, args={"query": fo_m.group(1).strip()})],
                source="fast_path",
            )

        # 0a2h. Voice Bookmark Mapping
        map_m = re.match(r"^(?:map|always open)\s+(.+?)\s+(?:to|at)\s+(.+)$", norm)
        if map_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[
                    ActionStep(
                        type=ActionType.MAP_BOOKMARK,
                        args={"name": map_m.group(1).strip(), "domain": map_m.group(2).strip()},
                    )
                ],
                source="fast_path",
            )

        # 0a2a2. v5.1 Direct Music, Media Metadata, Skills, Sentry & Preferences
        if norm in ("what song is this", "what's playing", "whats playing", "now playing"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.NOW_PLAYING)],
                source="fast_path",
            )
        if norm in ("pause music", "resume music"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MEDIA_CONTROL, args={"op": "play_pause"})],
                source="fast_path",
            )
        if norm in ("next song", "skip song"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MEDIA_CONTROL, args={"op": "next"})],
                source="fast_path",
            )
        if norm == "previous song":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.MEDIA_CONTROL, args={"op": "previous"})],
                source="fast_path",
            )

        play_m = re.match(r"^(?:play\s+song|put\s+on|play)\s+(.+)$", norm)
        if play_m and norm != "play music":
            q = re.sub(r"\s+(?:on|from)\s+(?:youtube|spotify)$", "", play_m.group(1).strip(), flags=re.IGNORECASE).strip()
            if q:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.PLAY_MUSIC, args={"query": q})],
                    source="fast_path",
                )

        # Typo-tolerant "live <song> on/from youtube|spotify" -> PLAY_MUSIC
        live_play_m = re.match(r"^live\s+(.+?)\s+(?:on|from)\s+(youtube|spotify)$", norm)
        if live_play_m:
            q = live_play_m.group(1).strip()
            if q:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.PLAY_MUSIC, args={"query": q})],
                    source="fast_path",
                )

        # Hindi / Hinglish music & play intents
        if norm in ("gaane bajao", "gaane sunao", "gaane sunne hain", "gaana bajao", "music chalao", "songs bajao"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.PLAY_MUSIC, args={"query": "trending hindi songs"})],
                source="fast_path",
            )
        hindi_play_m = re.match(r"^(.+?)\s+(?:bajao|sunao)$", norm)
        if hindi_play_m:
            q = hindi_play_m.group(1).strip()
            if q:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.PLAY_MUSIC, args={"query": q})],
                    source="fast_path",
                )

        if norm == "reload skills":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.RELOAD_SKILLS)],
                source="fast_path",
            )
        if norm == "list skills":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.LIST_SKILLS)],
                source="fast_path",
            )
        synth_m = re.match(r"^(?:create a skill to|build a skill that)\s+(.+)$", norm)
        if synth_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYNTHESIZE_SKILL, args={"description": synth_m.group(1).strip()})],
                source="fast_path",
            )
        if norm in ("sentry mode on", "protector mode on"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SENTRY_TOGGLE, args={"enabled": True})],
                source="fast_path",
            )
        if norm == "sentry mode off":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SENTRY_TOGGLE, args={"enabled": False})],
                source="fast_path",
            )
        pref_m = re.match(r"^(?:remember my|save preference)\s+(.+)$", norm)
        if pref_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.NOTE_SAVE, args={"content": pref_m.group(1).strip(), "tags": "preference"})],
                source="fast_path",
            )

        # 0a2a3. Custom Modular Skills (from %APPDATA%\Vibes\skills\*.py)
        if skill_registry is not None:
            matched_skill = skill_registry.match(transcript)
            if matched_skill is not None:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.RUN_SKILL, args={"name": matched_skill.name, "query": transcript.strip()})],
                    source="fast_path",
                )

        # 0a3. Autonomous WebAgent & DesktopAgent triggers
        if (
            norm in ("summarize this website", "read this page")
            or re.match(r"^(?:on\s+\S+\s+.+|(?:open|go to)\s+\S+\s+and\s+.+|web agent\s+.+|play\s+.+\s+on\s+youtube|search\s+(?!youtube\s+for\b)\S+\s+for\s+.+)$", norm)
        ):
            goal = re.sub(r"^web agent\s+", "", transcript.strip(), flags=re.IGNORECASE).strip()
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WEB_AGENT, args={"goal": goal})],
                source="fast_path",
            )

        desk_m = re.match(r"^(?:agent|do)\s+(.+)$", norm)
        if desk_m:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.DESKTOP_AGENT, args={"goal": desk_m.group(1).strip()})],
                source="fast_path",
            )

        # 0b. Vimium Hint Overlay commands
        if norm in ("show numbers", "show hints", "click mode"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SHOW_HINTS)],
                source="fast_path",
            )
        if norm in ("hide numbers", "hide hints", "close hints"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HIDE_HINTS)],
                source="fast_path",
            )
        if hints_active:
            hint_m = re.match(r"^(?:(?:click|tap|press)\s+)?(.+)$", norm)
            if hint_m:
                num = parse_spoken_number(hint_m.group(1))
                if num is not None and 1 <= num <= 60:
                    return RouterResult(
                        intent=RouterIntent.ACTION,
                        actions=[ActionStep(type=ActionType.CLICK_HINT, args={"number": num})],
                        source="fast_path",
                    )

        # 0c. Workspace Routines ("Vibe Modes")
        if routines:
            for r in routines:
                rname = self._normalize(r.name)
                if rname and norm in (rname, f"activate {rname}", f"start {rname}", f"run {rname}"):
                    return RouterResult(
                        intent=RouterIntent.ACTION,
                        actions=[ActionStep(type=ActionType.RUN_ROUTINE, args={"name": r.name})],
                        source="fast_path",
                    )

        # 0d. Voice Timers & Pomodoro
        if norm in ("start pomodoro", "pomodoro", "start a pomodoro"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMER_START, args={"seconds": 1500, "label": "Pomodoro"})],
                source="fast_path",
            )
        if norm in ("cancel timer", "stop timer"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMER_CANCEL)],
                source="fast_path",
            )
        if norm in ("time left", "how much time left", "timer status"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMER_STATUS)],
                source="fast_path",
            )
        if norm in ("set timer for half an hour", "timer for half an hour"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.TIMER_START, args={"seconds": 1800, "label": "Timer"})],
                source="fast_path",
            )
        timer_m = re.match(
            r"^(?:set\s+(?:a\s+)?)?timer\s+(?:for\s+)?(.+?)\s+(second|seconds|sec|secs|minute|minutes|min|mins|hour|hours|hr|hrs)$",
            norm,
        )
        if timer_m:
            qty = parse_spoken_number(timer_m.group(1))
            unit = timer_m.group(2)
            if qty is not None and qty > 0:
                mult = 3600 if unit.startswith(("hour", "hr")) else (60 if unit.startswith("min") else 1)
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[
                        ActionStep(
                            type=ActionType.TIMER_START,
                            args={"seconds": qty * mult, "label": "Timer"},
                        )
                    ],
                    source="fast_path",
                )

        # 0e. Precision Master & Per-App Volume
        if norm in ("max volume", "full volume"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.VOLUME_SET, args={"percent": 100})],
                source="fast_path",
            )
        if norm in ("mute", "mute volume"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.VOLUME_MUTE, args={"muted": True})],
                source="fast_path",
            )
        if norm in ("unmute", "unmute volume"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.VOLUME_MUTE, args={"muted": False})],
                source="fast_path",
            )
        vol_set_m = re.match(r"^(?:set\s+)?volume\s+(?:to\s+)?(.+)$", norm)
        if vol_set_m:
            pct = parse_spoken_number(vol_set_m.group(1))
            if pct is not None and 0 <= pct <= 100:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.VOLUME_SET, args={"percent": pct})],
                    source="fast_path",
                )
        vol_adj_m = re.match(r"^(?:turn\s+)?volume\s+(up|down)(?:\s+by\s+(.+))?$", norm)
        if vol_adj_m:
            sign = 1 if vol_adj_m.group(1) == "up" else -1
            step = parse_spoken_number(vol_adj_m.group(2)) if vol_adj_m.group(2) else 10
            delta = sign * (step if step is not None else 10)
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.VOLUME_ADJUST, args={"delta": delta})],
                source="fast_path",
            )
        app_vol_m = re.match(r"^set\s+(.+?)\s+(?:volume\s+)?to\s+(.+)$", norm)
        if app_vol_m:
            app_q = app_vol_m.group(1).strip()
            pct = parse_spoken_number(app_vol_m.group(2))
            if pct is not None and 0 <= pct <= 100 and app_q not in ("volume", "brightness"):
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.APP_VOLUME, args={"app": app_q, "percent": pct})],
                    source="fast_path",
                )
        app_down_m = re.match(r"^turn down\s+(.+)$", norm)
        if app_down_m:
            app_q = app_down_m.group(1).strip()
            if app_q != "volume":
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.APP_VOLUME, args={"app": app_q, "delta": -15})],
                    source="fast_path",
                )
        app_up_m = re.match(r"^turn up\s+(.+)$", norm)
        if app_up_m:
            app_q = app_up_m.group(1).strip()
            if app_q != "volume":
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.APP_VOLUME, args={"app": app_q, "delta": 15})],
                    source="fast_path",
                )
        app_mute_m = re.match(r"^(mute|unmute)\s+(.+)$", norm)
        if app_mute_m:
            muted = app_mute_m.group(1) == "mute"
            app_q = app_mute_m.group(2).strip()
            if app_q not in ("volume", "sound"):
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.APP_MUTE, args={"app": app_q, "muted": muted})],
                    source="fast_path",
                )

        # 0f. Screen Brightness
        if norm == "dim screen":
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.BRIGHTNESS_SET, args={"percent": 20})],
                source="fast_path",
            )
        if norm in ("full brightness", "max brightness"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.BRIGHTNESS_SET, args={"percent": 100})],
                source="fast_path",
            )
        bri_set_m = re.match(r"^(?:set\s+)?brightness\s+(?:to\s+)?(.+)$", norm)
        if bri_set_m:
            pct = parse_spoken_number(bri_set_m.group(1))
            if pct is not None and 0 <= pct <= 100:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[
                        ActionStep(
                            type=ActionType.BRIGHTNESS_SET,
                            args={"percent": pct, "allow_zero": pct == 0},
                        )
                    ],
                    source="fast_path",
                )
        bri_adj_m = re.match(r"^brightness\s+(up|down)(?:\s+by\s+(.+))?$", norm)
        if bri_adj_m:
            sign = 1 if bri_adj_m.group(1) == "up" else -1
            step = parse_spoken_number(bri_adj_m.group(2)) if bri_adj_m.group(2) else 15
            delta = sign * (step if step is not None else 15)
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.BRIGHTNESS_ADJUST, args={"delta": delta})],
                source="fast_path",
            )

        # 0g. OS Quick Controls, Telemetry, Screenshots, Folders, Power
        if norm in ("battery", "battery status", "how much battery"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_TELEMETRY, args={"kind": "battery"})],
                source="fast_path",
            )
        if norm in ("system stats", "pc stats", "cpu usage"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SYSTEM_TELEMETRY, args={"kind": "stats"})],
                source="fast_path",
            )
        if norm in ("dark mode", "light mode"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.THEME_MODE, args={"mode": norm.split()[0]})],
                source="fast_path",
            )
        if norm in ("screenshot", "take screenshot"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SCREENSHOT)],
                source="fast_path",
            )
        if norm in ("lock screen", "lock pc"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.LOCK_PC)],
                source="fast_path",
            )
        if norm in ("sleep pc", "put computer to sleep"):
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SLEEP_PC)],
                source="fast_path",
            )
        if norm in QUICK_TARGETS:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OPEN_FOLDER, args={"target": norm})],
                source="fast_path",
            )

        # 0h. Voice Snippets
        if snippets:
            for snip in snippets:
                trig = self._normalize(snip.trigger_phrase)
                if trig and (norm == trig or norm == f"insert {trig}"):
                    return RouterResult(
                        intent=RouterIntent.DICTATE,
                        cleaned_text=snip.content,
                        actions=[
                            ActionStep(
                                type=ActionType.TYPE,
                                args={"text": snip.content, "submit": False},
                            )
                        ],
                        source="fast_path",
                    )

        # 0i. Local Webhooks
        if webhooks:
            for wh in webhooks:
                trig = self._normalize(wh.trigger_phrase)
                if trig and (norm == trig or norm == f"run {trig}"):
                    return RouterResult(
                        intent=RouterIntent.ACTION,
                        actions=[
                            ActionStep(
                                type=ActionType.WEBHOOK,
                                args={"trigger_phrase": wh.trigger_phrase},
                            )
                        ],
                        source="fast_path",
                    )

        # 0j. App-Aware Power Packs
        if context and context.process_name:
            pack_res = AppPackRegistry.match(norm, context.process_name)
            if pack_res is not None:
                return pack_res

        # 1. Exact hotkey commands
        if norm in _EXACT_HOTKEYS:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.HOTKEY, args={"keys": _EXACT_HOTKEYS[norm]})],
                source="fast_path",
            )

        # 2. Exact window operations
        if norm in _WINDOW_OPS:
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.WINDOW_OP, args={"op": _WINDOW_OPS[norm]})],
                source="fast_path",
            )

        # 3. Scroll commands
        scroll_match = re.match(r"^scroll\s+(up|down|left|right)(?:\s+(\d+))?$", norm)
        if scroll_match:
            direction = scroll_match.group(1)
            amount = int(scroll_match.group(2) or 4)
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[
                    ActionStep(
                        type=ActionType.SCROLL,
                        args={"direction": direction, "amount": amount},
                    )
                ],
                source="fast_path",
            )

        # 3b. Hinglish App + Site open ("edge mein youtube kholo", "chrome me github chalao")
        app_site_m = re.match(
            r"^(?P<app>.+?)\s+(?:mein|me|mai|par|मैं)\s+(?P<site>.+?)\s+(?:kholo|khol|chalao|open\s+karo|खोलो|ूंदो)\b.*$",
            transcript.strip(),
            flags=re.IGNORECASE,
        )
        if app_site_m:
            raw_app = app_site_m.group("app").strip().lower()
            raw_site = app_site_m.group("site").strip()
            browser_map = {
                "edge": "msedge.exe",
                "microsoft edge": "msedge.exe",
                "microsoft edge browser": "msedge.exe",
                "chrome": "chrome.exe",
                "google chrome": "chrome.exe",
                "brave": "brave.exe",
                "firefox": "firefox.exe",
            }
            browser_hint = browser_map.get(raw_app, raw_app)
            merged_bm = {**DEFAULT_CUSTOM_BOOKMARKS, **(custom_bookmarks or {})}
            resolver = site_resolver or SiteResolver(bookmarks=merged_bm)
            fast_url, inprivate = resolver.resolve_fast(raw_site)
            if not fast_url:
                fast_url, inprivate = resolver.resolve_full(raw_site)
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[
                    ActionStep(
                        type=ActionType.OPEN_URL,
                        args={"url": fast_url, "inprivate": inprivate, "browser": browser_hint},
                    )
                ],
                source="fast_path",
            )

        # 4. Open / launch app, quick folder, or website bookmark/domain via SiteResolver
        open_match = re.match(r"^(?:open|go to|launch|visit|load|take me to|start)\s+(.+)$", norm)
        if not open_match:
            open_match = re.match(r"^(.+?)\s+(?:kholo|khol|chalao|open\s+karo)$", norm)
        if open_match:
            app_name = open_match.group(1).strip()
            if app_name in QUICK_TARGETS:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_FOLDER, args={"target": app_name})],
                    source="fast_path",
                )
            # Check exact installed app names FIRST (e.g. "open telegram" -> desktop Telegram if installed)
            is_exact_app = (
                app_launcher.has_exact(app_name)
                if app_launcher is not None
                else (app_name in SYSTEM_APPS)
            )
            if is_exact_app:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_APP, args={"name": app_name})],
                    source="fast_path",
                )

            merged_bm = {**DEFAULT_CUSTOM_BOOKMARKS, **(custom_bookmarks or {})}
            resolver = site_resolver or SiteResolver(bookmarks=merged_bm)
            site_query = re.sub(
                r"\s+(?:kholo|khol|chalao|open\s+karo)$", "", transcript.strip(), flags=re.IGNORECASE
            )
            fast_url, inprivate = resolver.resolve_fast(site_query)
            if fast_url:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_URL, args={"url": fast_url, "inprivate": inprivate})],
                    source="fast_path",
                )
            # If user explicitly says "website" / "site" / "in private" / "dot com", resolve full URL
            if re.search(r"\b(?:website|site|homepage|in private|incognito|dot\s+(?:com|org|in|io|ai))\b", norm):
                full_url, inprivate = resolver.resolve_full(site_query)
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[ActionStep(type=ActionType.OPEN_URL, args={"url": full_url, "inprivate": inprivate})],
                    source="fast_path",
                )
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.OPEN_APP, args={"name": app_name})],
                source="fast_path",
            )

        # 4b. Bare Site Trigger (e.g. "Pornhub", "YouTube", "Apple's website") when not typing in an input
        if context is None or not context.is_input_focused or mode == VibesMode.NAVIGATE:
            merged_bm = {**DEFAULT_CUSTOM_BOOKMARKS, **(custom_bookmarks or {})}
            resolver = site_resolver or SiteResolver(bookmarks=merged_bm)
            if resolver.is_bare_site(transcript):
                fast_url, inprivate = resolver.resolve_fast(transcript)
                if fast_url:
                    return RouterResult(
                        intent=RouterIntent.ACTION,
                        actions=[ActionStep(type=ActionType.OPEN_URL, args={"url": fast_url, "inprivate": inprivate})],
                        source="fast_path",
                    )

        # 5. Switch window
        switch_match = re.match(r"^(?:switch to|focus|go to)\s+(.+)$", norm)
        if switch_match:
            query = switch_match.group(1).strip()
            return RouterResult(
                intent=RouterIntent.ACTION,
                actions=[ActionStep(type=ActionType.SWITCH_WINDOW, args={"query": query})],
                source="fast_path",
            )

        # 6. Click / press UIA node by label
        click_match = re.match(r"^(?:click|press|tap)\s+(.+)$", norm)
        if click_match and context and context.nodes:
            label = click_match.group(1).strip()
            matched = self._match_uia_node(label, context.nodes)
            if matched is not None:
                return RouterResult(
                    intent=RouterIntent.ACTION,
                    actions=[
                        ActionStep(
                            type=ActionType.CLICK,
                            args={"node_id": matched.id, "label": matched.name},
                        )
                    ],
                    source="fast_path",
                )

        return None

    @staticmethod
    def _match_uia_node(label: str, nodes: list[UiNode]) -> UiNode | None:
        q = label.lower().strip()
        best: UiNode | None = None
        best_score = 0.0
        for node in nodes:
            name = node.name.lower().strip()
            if not name:
                continue
            if name == q:
                return node
            score = SequenceMatcher(None, q, name).ratio()
            if q in name:
                score = max(score, 0.85)
            if score > best_score:
                best_score = score
                best = node
        return best if best_score >= 0.55 else None
