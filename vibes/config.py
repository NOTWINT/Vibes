"""Configuration management and logging setup for Vibes."""

from __future__ import annotations

import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from vibes.models import (
    AutomationRule,
    RoutineStep,
    ScreenBanterRule,
    VibesMode,
    VoiceSnippet,
    WebhookTrigger,
    WorkspaceRoutine,
)

logger = logging.getLogger("vibes")

DEFAULT_CUSTOM_BOOKMARKS: dict[str, str] = {
    "apple": "https://www.apple.com",
    "pornhub": "https://www.pornhub.org",
    "youtube": "https://www.youtube.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "wikipedia": "https://www.wikipedia.org",
    "reddit": "https://www.reddit.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "spotify": "https://open.spotify.com",
    "netflix": "https://www.netflix.com",
    "instagram": "https://www.instagram.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "google": "https://www.google.com",
    "discord": "https://discord.com/app",
    "huggingface": "https://huggingface.co",
    "stackoverflow": "https://stackoverflow.com",
}


def get_app_data_dir(override_dir: str = "") -> Path:
    raw = (override_dir or "").strip() or os.environ.get("VIBES_DATA_DIR", "").strip()
    if raw:
        target = Path(raw).expanduser()
    else:
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        target = base / "Vibes"
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_config_path() -> Path:
    return get_app_data_dir() / "config.json"


def setup_logging(level: int = logging.INFO) -> None:
    log_dir = get_app_data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "vibes.log"

    root = logging.getLogger("vibes")
    if root.handlers:
        return
    root.setLevel(level)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(fmt)
    root.addHandler(stream_handler)


class SttConfig(BaseModel):
    backend: Literal["local", "api"] = "local"
    local_backend: Literal["faster_whisper", "parakeet_onnx"] = "faster_whisper"
    local_model: str = "small"
    cpu_fallback_model: str = "small"
    language: str = "auto"
    cpu_threads: int = 6
    mic_conditioning: bool = True
    api_base_url: str = "https://api.groq.com/openai/v1"
    api_key: str = ""
    api_model: str = "whisper-large-v3-turbo"
    timeout_sec: float = 12.0
    hybrid_fallback: bool = True
    prompt_hint: str = (
        "English, Hindi, and Hinglish desktop commands. Apps: Edge, Chrome, Spotify, YouTube, Discord, VS Code. "
        "Hindi verbs: kholo, chalao, bajao, sunao, band karo, gaane. Music: Arijit Singh, Bekhayali, Kesariya, Kerosene."
    )


class LlmConfig(BaseModel):
    backend: Literal["gemini", "openai_compatible"] = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    openai_base_url: str = "http://localhost:11434/v1"
    openai_api_key: str = ""
    openai_model: str = "llama3.2"
    timeout_sec: float = 10.0
    abliterated_fallback_enabled: bool = False
    abliterated_fallback_url: str = "http://localhost:1234/v1"
    abliterated_fallback_model: str = "qwen2.5-coder-3b-instruct-abliterated"


class HandsFreeConfig(BaseModel):
    enabled: bool = False
    wake_word_model: str = "hey_jarvis"
    custom_model_path: str = ""
    threshold: float = 0.55
    silence_timeout_sec: float = 1.2
    min_utterance_sec: float = 0.4
    max_utterance_sec: float = 20.0
    post_wake_discard_ms: int = 250
    initial_speech_wait_sec: float = 4.5
    speech_confirm_ms: int = 180
    trailing_silence_sec: float = 1.6
    max_command_sec: float = 15.0
    follow_up_window_enabled: bool = True
    follow_up_window_sec: float = 6.0


class WebAgentConfig(BaseModel):
    cdp_url: str = "http://localhost:9222"
    max_steps: int = 12
    preferred_channel: str = "msedge"
    preferred_browser: Literal["edge", "default", "chrome"] = "edge"


class NotesConfig(BaseModel):
    markdown_folder: str = ""


class TtsConfig(BaseModel):
    enabled: bool = True
    engine: Literal["auto", "edge_neural", "kokoro", "local_api", "sapi"] = "auto"
    kokoro_voice: str = "af_bella"
    kokoro_blend: str = ""
    expressive_prosody: bool = True
    local_api_url: str = "http://localhost:8000/v1/audio/speech"
    local_api_voice: str = ""
    local_api_ref_wav: str = ""
    rate: int = 1
    volume: int = 85
    max_chars: int = 280


class TarsDialsConfig(BaseModel):
    humor: int = 75
    honesty: int = 85
    verbosity: int = 40
    proactivity: int = 60


class PersonaConfig(BaseModel):
    active_persona: Literal["karen", "edith", "jarvis", "homie", "minimal"] = "jarvis"
    banter_level: int = 2  # 0=Silent, 1=Subtle, 2=Witty, 3=Unfiltered/Roast
    dials: TarsDialsConfig = Field(default_factory=TarsDialsConfig)


class SkillCartridge(BaseModel):
    name: str
    rag_folders: list[str] = Field(default_factory=list)
    stt_vocab_terms: list[str] = Field(default_factory=list)
    persona_system_hint: str = ""
    preferred_theme: str = ""
    enabled_mcp_servers: list[str] = Field(default_factory=list)


class FocusKickConfig(BaseModel):
    enabled: bool = False
    kick_minutes: int = 15
    watched_titles: list[str] = Field(default_factory=lambda: ["Shorts", "Reels", "TikTok"])


class ScreenWatchConfig(BaseModel):
    enabled: bool = False
    auto_commentary_enabled: bool = False
    cooldown_sec: float = 30.0
    vision_enabled: bool = False
    vision_cooldown_sec: float = 45.0
    local_vlm_url: str = ""
    local_vlm_model: str = ""
    allow_inprivate_watch: bool = False
    rules: list[ScreenBanterRule] = Field(default_factory=list)


class SpeechConfig(BaseModel):
    proactive_speech_mode: Literal["off", "visual_only", "voice"] = "visual_only"


class SuitSenseConfig(BaseModel):
    startup_greeting: bool = True
    boot_briefing: bool = False
    pinned_repos: list[str] = Field(default_factory=lambda: [r"d:\Vibes"])
    low_battery_alert: bool = True
    high_ram_alert: bool = True
    hydration_nudge: bool = False
    hydration_minutes: int = 90


class UiConfig(BaseModel):
    hud_style: Literal["dynamic_island", "suit_orb", "classic_pill"] = "dynamic_island"
    theme: Literal["homecoming_cyan", "iron_spider", "edith_tactical", "stealth_obsidian"] = "homecoming_cyan"
    telemetry_strip_enabled: bool = True
    radial_menu_enabled: bool = True
    radial_hotkey: str = "alt+space"
    spotlight_opacity: float = 0.55
    island_hover_expand: bool = True
    island_file_shelf: bool = True
    show_living_orb: bool = True
    living_companion_enabled: bool = True


class MusicDanceConfig(BaseModel):
    now_playing_ticker: bool = True
    dance_mode_enabled: bool = True
    song_banter_enabled: bool = True


class SuitSentryConfig(BaseModel):
    enabled: bool = False
    welcome_back_enabled: bool = True
    shoulder_surf_enabled: bool = True
    shoulder_surf_action: Literal["notify_only", "minimize_active", "next_desktop"] = "notify_only"
    sentry_fps: float = 1.5
    sentry_imgsz: int = 320


class FileFinderConfig(BaseModel):
    extra_folders: list[str] = Field(default_factory=list)


class DesktopAgentConfig(BaseModel):
    max_steps: int = 8


class AudioCueConfig(BaseModel):
    enabled: bool = True
    volume: float = 0.25
    soundscapes_enabled: bool = True


class HardwareDeviceConfig(BaseModel):
    name: str
    kind: Literal["http", "serial"] = "http"
    endpoint: str = ""
    commands: dict[str, str] = Field(default_factory=dict)


class BridgeConfig(BaseModel):
    enabled: bool = False
    port: int = 8765
    auth_token: str = Field(default_factory=lambda: secrets.token_hex(8))
    devices: list[HardwareDeviceConfig] = Field(default_factory=list)


class AudioDuckConfig(BaseModel):
    auto_duck_enabled: bool = True
    duck_level: float = 0.22


class SystemAudioConfig(BaseModel):
    enabled: bool = False
    banter_enabled: bool = True


class KnowledgeConfig(BaseModel):
    folders: list[str] = Field(default_factory=list)


class RewindConfig(BaseModel):
    enabled: bool = False
    retention_hours: int = 24
    max_disk_mb: int = 150


class GesturesConfig(BaseModel):
    enabled: bool = False


class ObsConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 4455
    password: str = ""


class GameModeConfig(BaseModel):
    auto_enabled: bool = True
    game_processes: list[str] = Field(
        default_factory=lambda: [
            "eldenring.exe",
            "cs2.exe",
            "valorant-win64-shipping.exe",
            "cyberpunk2077.exe",
            "gta5.exe",
            "minecraft.exe",
            "dota2.exe",
            "overwatch.exe",
            "apex_dx12.exe",
        ]
    )


class PlaybookConfig(BaseModel):
    name: str
    target_theme: str = "stealth_obsidian"
    mute_browsers: bool = True
    minimize_processes: list[str] = Field(
        default_factory=lambda: ["msedge.exe", "chrome.exe", "discord.exe", "spotify.exe"]
    )
    next_virtual_desktop: bool = True


class SystemReliabilityConfig(BaseModel):
    vram_guard_enabled: bool = True
    vram_threshold_pct: float = 82.0
    ram_threshold_pct: float = 88.0
    heavy_apps: list[str] = Field(default_factory=lambda: ["resolve.exe", "lm studio.exe"])
    auto_rebind_audio: bool = True
    data_dir: str = ""
    low_disk_gb: float = 8.0


class TimeStoneConfig(BaseModel):
    folders: list[str] = Field(default_factory=list)


class HotkeyConfig(BaseModel):
    push_to_talk: str = "tilde"
    mode_cycle: str = "ctrl+shift+v"
    abort_key: str = "esc"
    snip_solve: str = "ctrl+shift+s"
    command_palette: str = "ctrl+space"
    double_tap_ms: int = 320


class OverlayConfig(BaseModel):
    enabled: bool = True
    pill_x: int | None = None
    pill_y: int | None = None
    holo_bridge_enabled: bool = True
    holo_bridge_port: int = 8080


class InjectionConfig(BaseModel):
    prefer_unicode_fallback: bool = False
    clipboard_settle_ms: int = 15
    clipboard_restore_ms: int = 120


DEFAULT_SCREEN_BANTER_RULES: list[ScreenBanterRule] = [
    ScreenBanterRule(
        id="michael_jackson",
        keywords=["michael jackson", "thriller", "billie jean"],
        responses=[
            "Did you like him?",
            "BEAT IT!",
            "Hee-hee! Smooth Criminal energy right now.",
        ],
        min_banter_level=1,
    ),
    ScreenBanterRule(
        id="nsfw_sites",
        keywords=["pornhub", "xvideos", "xnxx"],
        responses=[
            "Why are we here?",
            "Bro... really right now? Want me to flip on InPrivate?",
            "Caught in 4K. Don't worry, my lips are sealed.",
        ],
        min_banter_level=1,
    ),
    ScreenBanterRule(
        id="nsfw_sites_unfiltered",
        keywords=["pornhub", "xvideos", "xnxx"],
        responses=[
            "Yo, that ass fine asf!",
            "Bro... really right now? Want me to flip on InPrivate?",
        ],
        min_banter_level=3,
    ),
    ScreenBanterRule(
        id="coding_errors",
        keywords=["stackoverflow", "traceback", "syntaxerror", "exception"],
        responses=[
            "Another bug? We'll just call it an undocumented feature.",
            "Need me to scan that error for you?",
        ],
        min_banter_level=1,
    ),
    ScreenBanterRule(
        id="social_scroll",
        keywords=["instagram", "reels", "shorts"],
        responses=[
            "Five minutes of scrolling... sure, I'll check back in an hour.",
            "Should I activate Training Wheels Protocol yet?",
        ],
        min_banter_level=1,
    ),
]


class VibesConfig(BaseModel):
    mode: VibesMode = VibesMode.AUTO
    stt: SttConfig = Field(default_factory=SttConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    hotkeys: HotkeyConfig = Field(default_factory=HotkeyConfig)
    overlay: OverlayConfig = Field(default_factory=OverlayConfig)
    injection: InjectionConfig = Field(default_factory=InjectionConfig)
    audio_cues: AudioCueConfig = Field(default_factory=AudioCueConfig)
    hands_free: HandsFreeConfig = Field(default_factory=HandsFreeConfig)
    web_agent: WebAgentConfig = Field(default_factory=WebAgentConfig)
    desktop_agent: DesktopAgentConfig = Field(default_factory=DesktopAgentConfig)
    notes: NotesConfig = Field(default_factory=NotesConfig)
    tts: TtsConfig = Field(default_factory=TtsConfig)
    speech: SpeechConfig = Field(default_factory=SpeechConfig)
    persona: PersonaConfig = Field(default_factory=PersonaConfig)
    screen_watch: ScreenWatchConfig = Field(
        default_factory=lambda: ScreenWatchConfig(
            rules=[r.model_copy(deep=True) for r in DEFAULT_SCREEN_BANTER_RULES]
        )
    )
    suit_sense: SuitSenseConfig = Field(default_factory=SuitSenseConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    music: MusicDanceConfig = Field(default_factory=MusicDanceConfig)
    sentry: SuitSentryConfig = Field(default_factory=SuitSentryConfig)
    file_finder: FileFinderConfig = Field(default_factory=FileFinderConfig)
    bridge: BridgeConfig = Field(default_factory=BridgeConfig)
    system_audio: SystemAudioConfig = Field(default_factory=SystemAudioConfig)
    audio: AudioDuckConfig = Field(default_factory=AudioDuckConfig)
    knowledge: KnowledgeConfig = Field(default_factory=KnowledgeConfig)
    rewind: RewindConfig = Field(default_factory=RewindConfig)
    gestures: GesturesConfig = Field(default_factory=GesturesConfig)
    obs: ObsConfig = Field(default_factory=ObsConfig)
    game_mode: GameModeConfig = Field(default_factory=GameModeConfig)
    system: SystemReliabilityConfig = Field(default_factory=SystemReliabilityConfig)
    time_stone: TimeStoneConfig = Field(default_factory=TimeStoneConfig)
    focus: FocusKickConfig = Field(default_factory=FocusKickConfig)
    active_cartridge: str = "default"
    cartridges: list[SkillCartridge] = Field(
        default_factory=lambda: [
            SkillCartridge(
                name="default",
                persona_system_hint="Balanced general assistant.",
                preferred_theme="homecoming_cyan",
            ),
            SkillCartridge(
                name="dev",
                stt_vocab_terms=["pytest", "FastAPI", "TypeScript", "Docker", "asyncio", "git"],
                persona_system_hint="Senior systems & Python engineer. Keep answers technical and concise.",
                preferred_theme="edith_tactical",
            ),
            SkillCartridge(
                name="study",
                stt_vocab_terms=["theorem", "flashcard", "lecture", "quiz", "citation"],
                persona_system_hint="Patient Socratic tutor. Explain concepts clearly with analogies.",
                preferred_theme="homecoming_cyan",
            ),
            SkillCartridge(
                name="editing",
                stt_vocab_terms=["DaVinci Resolve", "timeline", "color grade", "keyframe", "render"],
                persona_system_hint="Video production & post-processing specialist.",
                preferred_theme="iron_spider",
            ),
        ]
    )
    playbooks: list[PlaybookConfig] = Field(
        default_factory=lambda: [
            PlaybookConfig(name="valencia"),
            PlaybookConfig(name="tokyo", target_theme="homecoming_cyan", next_virtual_desktop=False),
            PlaybookConfig(name="berlin", target_theme="edith_tactical", mute_browsers=True),
        ]
    )
    automations: list[AutomationRule] = Field(
        default_factory=lambda: [
            AutomationRule(
                name="Battery 95% Unplug Reminder",
                enabled=False,
                trigger_type="battery_above",
                trigger_value="95",
                plugged_in=True,
                action_type="speak_alert",
                action_value="Battery is at 95 percent — you can unplug the charger now.",
            ),
            AutomationRule(
                name="DaVinci Resolve Iron Spider",
                enabled=False,
                trigger_type="app_opened",
                trigger_value="Resolve.exe",
                action_type="switch_theme",
                action_value="iron_spider",
            ),
        ]
    )
    language_mode: Literal["english", "hinglish_roman", "hinglish_to_english"] = "english"
    custom_vocabulary: dict[str, str] = Field(default_factory=dict)
    custom_bookmarks: dict[str, str] = Field(
        default_factory=lambda: dict(DEFAULT_CUSTOM_BOOKMARKS)
    )
    snippets: list[VoiceSnippet] = Field(default_factory=list)
    webhooks: list[WebhookTrigger] = Field(default_factory=list)
    routines: list[WorkspaceRoutine] = Field(
        default_factory=lambda: [
            WorkspaceRoutine(
                name="coding mode",
                steps=[
                    RoutineStep(action="set_brightness", value="75"),
                    RoutineStep(action="set_volume", value="35"),
                    RoutineStep(action="open_app", value="vscode"),
                    RoutineStep(action="open_app", value="terminal"),
                ],
            ),
            WorkspaceRoutine(
                name="study mode",
                steps=[
                    RoutineStep(action="set_brightness", value="80"),
                    RoutineStep(action="set_volume", value="20"),
                    RoutineStep(action="mute_app", value="chrome"),
                    RoutineStep(action="start_timer", value="1500"),
                ],
            ),
            WorkspaceRoutine(
                name="chill mode",
                steps=[
                    RoutineStep(action="set_brightness", value="45"),
                    RoutineStep(action="set_volume", value="60"),
                    RoutineStep(action="open_url", value="https://www.youtube.com"),
                ],
            ),
        ]
    )
    app_tones: dict[str, Literal["casual", "professional", "technical"]] = Field(
        default_factory=lambda: {
            "discord.exe": "casual",
            "whatsapp.exe": "casual",
            "telegram.exe": "casual",
            "slack.exe": "casual",
            "outlook.exe": "professional",
            "olk.exe": "professional",
            "winword.exe": "professional",
            "code.exe": "technical",
            "pycharm64.exe": "technical",
            "windowsterminal.exe": "technical",
            "wt.exe": "technical",
            "cmd.exe": "technical",
            "powershell.exe": "technical",
        }
    )
    run_on_startup: bool = False

    def save(self, path: Path | None = None) -> None:
        target = path or get_config_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path | None = None) -> VibesConfig:
        target = path or get_config_path()
        if target.exists():
            try:
                raw = target.read_text(encoding="utf-8-sig")
                cfg = cls.model_validate_json(raw)
                # Merge any missing default bookmarks without overwriting user-edited keys
                for k, v in DEFAULT_CUSTOM_BOOKMARKS.items():
                    cfg.custom_bookmarks.setdefault(k, v)
                if not cfg.screen_watch.rules:
                    cfg.screen_watch.rules = [
                        r.model_copy(deep=True) for r in DEFAULT_SCREEN_BANTER_RULES
                    ]
                return cfg
            except Exception as exc:
                logger.warning("Failed to parse config at %s: %s; using defaults.", target, exc)
        cfg = cls()
        cfg.save(target)
        return cfg


def set_windows_startup(enabled: bool) -> bool:
    """Enable or disable running Vibes on Windows startup via HKCU Run key."""
    if sys.platform != "win32":
        return False
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                project_root = Path(__file__).resolve().parent.parent
                pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
                if not pythonw.exists():
                    pythonw = Path(sys.executable)
                cmd = f'"{pythonw}" -m vibes.main'
                winreg.SetValueEx(key, "VibesVoiceAssistant", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, "VibesVoiceAssistant")
                except FileNotFoundError:
                    pass
        return True
    except Exception as exc:
        logger.error("Failed to update Windows startup registry: %s", exc)
        return False

