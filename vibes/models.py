"""Shared Pydantic data models for Vibes."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class VibesMode(str, Enum):
    AUTO = "AUTO"
    DICTATE = "DICTATE"
    NAVIGATE = "NAVIGATE"

    def next_mode(self) -> VibesMode:
        order = [VibesMode.AUTO, VibesMode.DICTATE, VibesMode.NAVIGATE]
        idx = order.index(self)
        return order[(idx + 1) % len(order)]


class PillState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    EXECUTING = "EXECUTING"
    ERROR = "ERROR"


class ActionType(str, Enum):
    TYPE = "TYPE"
    CLICK = "CLICK"
    SCROLL = "SCROLL"
    OPEN_APP = "OPEN_APP"
    SWITCH_WINDOW = "SWITCH_WINDOW"
    WINDOW_OP = "WINDOW_OP"
    HOTKEY = "HOTKEY"
    SHOW_HINTS = "SHOW_HINTS"
    HIDE_HINTS = "HIDE_HINTS"
    CLICK_HINT = "CLICK_HINT"
    ASK_SCREEN = "ASK_SCREEN"
    OPEN_URL = "OPEN_URL"
    WEBHOOK = "WEBHOOK"
    SCRATCH_THAT = "SCRATCH_THAT"
    VOLUME_SET = "VOLUME_SET"
    VOLUME_ADJUST = "VOLUME_ADJUST"
    VOLUME_MUTE = "VOLUME_MUTE"
    APP_VOLUME = "APP_VOLUME"
    APP_MUTE = "APP_MUTE"
    BRIGHTNESS_SET = "BRIGHTNESS_SET"
    BRIGHTNESS_ADJUST = "BRIGHTNESS_ADJUST"
    SYSTEM_TELEMETRY = "SYSTEM_TELEMETRY"
    THEME_MODE = "THEME_MODE"
    SCREENSHOT = "SCREENSHOT"
    OPEN_FOLDER = "OPEN_FOLDER"
    LOCK_PC = "LOCK_PC"
    SLEEP_PC = "SLEEP_PC"
    TIMER_START = "TIMER_START"
    TIMER_CANCEL = "TIMER_CANCEL"
    TIMER_STATUS = "TIMER_STATUS"
    RUN_ROUTINE = "RUN_ROUTINE"
    HANDS_FREE_ON = "HANDS_FREE_ON"
    HANDS_FREE_OFF = "HANDS_FREE_OFF"
    WEB_AGENT = "WEB_AGENT"
    DESKTOP_AGENT = "DESKTOP_AGENT"
    PIN_WINDOW = "PIN_WINDOW"
    WINDOW_OPACITY = "WINDOW_OPACITY"
    CENTER_WINDOW = "CENTER_WINDOW"
    NOTE_SAVE = "NOTE_SAVE"
    NOTE_RECALL = "NOTE_RECALL"
    CLIPBOARD_SHOW = "CLIPBOARD_SHOW"
    CLIPBOARD_PASTE = "CLIPBOARD_PASTE"
    CALCULATE = "CALCULATE"
    TERMINAL_CMD = "TERMINAL_CMD"
    TTS_TOGGLE = "TTS_TOGGLE"
    TTS_STOP = "TTS_STOP"
    CLEAR_CHAT = "CLEAR_CHAT"
    FILE_FIND = "FILE_FIND"
    FILE_OPEN = "FILE_OPEN"
    MAP_BOOKMARK = "MAP_BOOKMARK"
    SWITCH_PERSONA = "SWITCH_PERSONA"
    SUIT_PROTOCOL = "SUIT_PROTOCOL"
    SCREEN_WATCH_TOGGLE = "SCREEN_WATCH_TOGGLE"
    SCREEN_REACT = "SCREEN_REACT"
    HUD_STYLE = "HUD_STYLE"
    HUD_THEME = "HUD_THEME"
    PLAY_MUSIC = "PLAY_MUSIC"
    NOW_PLAYING = "NOW_PLAYING"
    MEDIA_CONTROL = "MEDIA_CONTROL"
    RUN_SKILL = "RUN_SKILL"
    SYNTHESIZE_SKILL = "SYNTHESIZE_SKILL"
    RELOAD_SKILLS = "RELOAD_SKILLS"
    LIST_SKILLS = "LIST_SKILLS"
    SENTRY_TOGGLE = "SENTRY_TOGGLE"
    WORKSHOP_MODE_ON = "WORKSHOP_MODE_ON"
    WORKSHOP_MODE_OFF = "WORKSHOP_MODE_OFF"
    TACTICAL_BRIEFING = "TACTICAL_BRIEFING"
    WATCH_PROCESS = "WATCH_PROCESS"
    STOP_WATCH_PROCESS = "STOP_WATCH_PROCESS"
    RESEARCH_TOPIC = "RESEARCH_TOPIC"
    DEV_COPILOT = "DEV_COPILOT"
    SPLIT_WINDOWS = "SPLIT_WINDOWS"
    TILE_WINDOWS = "TILE_WINDOWS"
    SPOTLIGHT_DIMMER_ON = "SPOTLIGHT_DIMMER_ON"
    SPOTLIGHT_DIMMER_OFF = "SPOTLIGHT_DIMMER_OFF"
    HARDWARE_CMD = "HARDWARE_CMD"
    CORRECTION_LEARN = "CORRECTION_LEARN"
    COMPILE_REFLEX = "COMPILE_REFLEX"
    SHOW_EVOLUTION = "SHOW_EVOLUTION"
    SLEEP_CYCLE = "SLEEP_CYCLE"
    SYSTEM_AUDIO_TOGGLE = "SYSTEM_AUDIO_TOGGLE"
    SYSTEM_AUDIO_RECAP = "SYSTEM_AUDIO_RECAP"
    AUDIO_NOTES_START = "AUDIO_NOTES_START"
    AUDIO_NOTES_STOP = "AUDIO_NOTES_STOP"
    MCP_TOOL = "MCP_TOOL"
    MCP_RELOAD = "MCP_RELOAD"
    MCP_LIST_TOOLS = "MCP_LIST_TOOLS"
    RAG_INDEX = "RAG_INDEX"
    RAG_QUERY = "RAG_QUERY"
    REWIND_TOGGLE = "REWIND_TOGGLE"
    REWIND_QUERY = "REWIND_QUERY"
    REWIND_CLEAR = "REWIND_CLEAR"
    GESTURES_TOGGLE = "GESTURES_TOGGLE"
    AUTOMATION_LIST = "AUTOMATION_LIST"
    AUTOMATION_TOGGLE = "AUTOMATION_TOGGLE"
    OBS_ACTION = "OBS_ACTION"
    GAME_MODE_TOGGLE = "GAME_MODE_TOGGLE"
    OPEN_FEATURE_ATLAS = "OPEN_FEATURE_ATLAS"
    OCR_COPY_SCREEN = "OCR_COPY_SCREEN"
    SCOUTER_TOGGLE = "SCOUTER_TOGGLE"
    DETECTIVE_VISION = "DETECTIVE_VISION"
    ENHANCE_LOUPE = "ENHANCE_LOUPE"
    CLIPBOARD_PIPE = "CLIPBOARD_PIPE"
    FILE_TOOLKIT = "FILE_TOOLKIT"
    ASK_CAMERA = "ASK_CAMERA"
    DOWNLOADS_SORT = "DOWNLOADS_SORT"
    DOWNLOADS_UNDO = "DOWNLOADS_UNDO"
    HOLOCRON_DROP = "HOLOCRON_DROP"
    WORKSPACE_SAVE = "WORKSPACE_SAVE"
    WORKSPACE_LOAD = "WORKSPACE_LOAD"
    WORKSPACE_PRUNE = "WORKSPACE_PRUNE"
    MACRO_RECORD_START = "MACRO_RECORD_START"
    MACRO_RECORD_STOP = "MACRO_RECORD_STOP"
    TIMESTONE_GUARD = "TIMESTONE_GUARD"
    TIMESTONE_REWIND = "TIMESTONE_REWIND"
    PROCESS_OP = "PROCESS_OP"
    DEATH_NOTE_ADD = "DEATH_NOTE_ADD"
    DEATH_NOTE_SPARE = "DEATH_NOTE_SPARE"
    GHOST_PROTOCOL_TOGGLE = "GHOST_PROTOCOL_TOGGLE"
    PLAYBOOK_RUN = "PLAYBOOK_RUN"
    SWARM_LAUNCH = "SWARM_LAUNCH"
    TARS_DIAL_SET = "TARS_DIAL_SET"
    TARS_DIAL_STATUS = "TARS_DIAL_STATUS"
    CARTRIDGE_LOAD = "CARTRIDGE_LOAD"
    CARTRIDGE_LIST = "CARTRIDGE_LIST"
    COUNCIL_DEBATE = "COUNCIL_DEBATE"
    MIND_PALACE_OPEN = "MIND_PALACE_OPEN"
    MIND_PALACE_CONNECT = "MIND_PALACE_CONNECT"
    EPISODE_RECALL = "EPISODE_RECALL"
    DOMAIN_EXPAND = "DOMAIN_EXPAND"
    DOMAIN_COLLAPSE = "DOMAIN_COLLAPSE"
    PRECOG_ACCEPT = "PRECOG_ACCEPT"
    KICK_SNOOZE = "KICK_SNOOZE"
    PROACTIVE_SPEECH_SET = "PROACTIVE_SPEECH_SET"
    SNIP_TO_SOLVE = "SNIP_TO_SOLVE"
    LIVE_CAPTIONS_TOGGLE = "LIVE_CAPTIONS_TOGGLE"
    LIVE_CAPTIONS_SUMMARIZE = "LIVE_CAPTIONS_SUMMARIZE"
    APP_SOLO = "APP_SOLO"
    UNMUTE_ALL_APPS = "UNMUTE_ALL_APPS"
    SNAP_WINDOW = "SNAP_WINDOW"
    CLIPBOARD_SYNC_PHONE = "CLIPBOARD_SYNC_PHONE"
    DISK_CHECK = "DISK_CHECK"
    CLEAN_TEMP = "CLEAN_TEMP"
    GIT_BACKUP = "GIT_BACKUP"
    COMMAND_PALETTE_OPEN = "COMMAND_PALETTE_OPEN"
    FOCUS_SPRINT_START = "FOCUS_SPRINT_START"
    FOCUS_SPRINT_STOP = "FOCUS_SPRINT_STOP"
    MEETING_MODE_START = "MEETING_MODE_START"
    MEETING_MODE_END = "MEETING_MODE_END"
    PIN_REGION = "PIN_REGION"
    SONG_SEARCH = "SONG_SEARCH"


class ActionStep(BaseModel):
    type: ActionType
    args: dict[str, Any] = Field(default_factory=dict)


class RouterIntent(str, Enum):
    DICTATE = "DICTATE"
    ACTION = "ACTION"
    HYBRID = "HYBRID"
    REWRITE = "REWRITE"
    ASK_SCREEN = "ASK_SCREEN"
    SCREEN_REACT = "SCREEN_REACT"
    MCP_TOOL = "MCP_TOOL"


class AutomationRule(BaseModel):
    name: str
    enabled: bool = False
    trigger_type: str  # app_opened | battery_above | battery_below | time_daily | idle_minutes
    trigger_value: str = ""
    plugged_in: bool | None = None
    action_type: str = "speak_alert"
    action_value: str = ""


class VoiceSnippet(BaseModel):
    trigger_phrase: str
    content: str


class WebhookTrigger(BaseModel):
    trigger_phrase: str
    url: str
    method: str = "POST"
    headers: dict[str, str] = Field(default_factory=dict)
    payload_template: str = '{"transcript": "{transcript}", "app": "{app}", "timestamp": "{timestamp}"}'


class RoutineStep(BaseModel):
    action: str  # set_brightness | set_volume | mute_app | open_app | open_url | dark_mode | light_mode | start_timer | fire_webhook
    value: str = ""


class WorkspaceRoutine(BaseModel):
    name: str
    steps: list[RoutineStep] = Field(default_factory=list)


class WebStepAction(str, Enum):
    GOTO = "GOTO"
    CLICK = "CLICK"
    TYPE = "TYPE"
    PRESS = "PRESS"
    SCROLL = "SCROLL"
    BACK = "BACK"
    NEW_TAB = "NEW_TAB"
    SWITCH_TAB = "SWITCH_TAB"
    EXTRACT = "EXTRACT"
    DONE = "DONE"


class WebStepPlan(BaseModel):
    action: WebStepAction
    args: dict[str, Any] = Field(default_factory=dict)
    thought: str = ""


class DesktopStepPlan(BaseModel):
    action: str  # ActionType name or "DONE"
    args: dict[str, Any] = Field(default_factory=dict)
    thought: str = ""
    done: bool = False
    summary: str = ""


class ShellCommandPlan(BaseModel):
    command: str
    explanation: str = ""
    destructive: bool = False


class ScreenBanterRule(BaseModel):
    id: str
    keywords: list[str] = Field(default_factory=list)
    responses: list[str] = Field(default_factory=list)
    min_banter_level: int = 1
    enabled: bool = True


class RouterResult(BaseModel):
    intent: RouterIntent
    cleaned_text: str = ""
    actions: list[ActionStep] = Field(default_factory=list)
    source: str = "smart"  # "fast_path" | "smart" | "offline_fallback"


class UiNode(BaseModel):
    id: int
    name: str
    type: str
    bounds: list[int] = Field(default_factory=lambda: [0, 0, 0, 0])
    focused: bool = False


class WindowContext(BaseModel):
    hwnd: int = 0
    process_name: str = ""
    window_title: str = ""
    is_input_focused: bool = False
    nodes: list[UiNode] = Field(default_factory=list)
    capture_ms: float = 0.0


class LatencyBreakdown(BaseModel):
    stt_ms: float = 0.0
    router_ms: float = 0.0
    action_ms: float = 0.0
    total_ms: float = 0.0


class InvocationRecord(BaseModel):
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S")
    )
    mode: VibesMode = VibesMode.AUTO
    process_name: str = ""
    window_title: str = ""
    is_input_focused: bool = False
    uia_nodes: list[UiNode] = Field(default_factory=list)
    raw_transcript: str = ""
    cleaned_text: str = ""
    actions: list[ActionStep] = Field(default_factory=list)
    router_source: str = ""
    latency: LatencyBreakdown = Field(default_factory=LatencyBreakdown)
    error: str | None = None

