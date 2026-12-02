"""Central FeatureCatalog registering all Vibes capabilities across v1.0–v8.0."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

FEATURE_CATEGORIES: tuple[str, ...] = (
    "Core & Voice",
    "Vision & OCR",
    "Productivity & Files",
    "Workspaces & Macros",
    "System & Guard",
    "AI & Knowledge",
    "Bridge & Automation",
    "Cinema & Personas",
)


@dataclass
class FeatureEntry:
    id: str
    name: str
    category: str
    version: str
    summary: str
    voice_triggers: list[str] = field(default_factory=list)
    codename: str = ""
    hotkey: str = ""
    config_toggle_path: str | None = None
    launch_action: str | None = None
    status_fn: Callable[[Any], str] | None = None


def _get_nested_attr(obj: Any, dotted: str) -> Any:
    cur = obj
    for part in dotted.split("."):
        if cur is None:
            return None
        cur = getattr(cur, part, None)
    return cur


def set_nested_attr(obj: Any, dotted: str, value: Any) -> bool:
    parts = dotted.split(".")
    cur = obj
    for part in parts[:-1]:
        cur = getattr(cur, part, None)
        if cur is None:
            return False
    if hasattr(cur, parts[-1]):
        setattr(cur, parts[-1], value)
        return True
    return False


class FeatureCatalog:
    """Extensible registry of every Vibes feature for search, status, and launching."""

    def __init__(self, register_defaults: bool = True) -> None:
        self._entries: dict[str, FeatureEntry] = {}
        if register_defaults:
            self._register_builtin_features()

    def register_feature(self, entry: FeatureEntry) -> None:
        self._entries[entry.id] = entry

    def get(self, feature_id: str) -> FeatureEntry | None:
        return self._entries.get(feature_id)

    def all(self) -> list[FeatureEntry]:
        return list(self._entries.values())

    def categories(self) -> tuple[str, ...]:
        return FEATURE_CATEGORIES

    def resolve_status(self, entry: FeatureEntry, config: Any = None) -> str:
        if entry.status_fn is not None:
            try:
                return str(entry.status_fn(config))
            except Exception:
                pass
        if entry.config_toggle_path and config is not None:
            val = _get_nested_attr(config, entry.config_toggle_path)
            return "ACTIVE" if bool(val) else "OFF"
        return "READY"

    def search(
        self,
        query: str = "",
        category: str = "",
        active_only: bool = False,
        config: Any = None,
    ) -> list[FeatureEntry]:
        q = (query or "").strip().lower()
        cat = (category or "").strip()
        out: list[FeatureEntry] = []
        for e in self._entries.values():
            if cat and cat != "All" and e.category != cat:
                continue
            if active_only and self.resolve_status(e, config) != "ACTIVE":
                continue
            if q:
                hay = " ".join(
                    [e.name, e.codename, e.summary, e.category, e.version, " ".join(e.voice_triggers)]
                ).lower()
                if q not in hay:
                    continue
            out.append(e)
        return out

    def _register_builtin_features(self) -> None:
        builtins = [
            # Core & Voice
            FeatureEntry("ptt_dictation", "Push-to-Talk & Smart Dictation", "Core & Voice", "v1.0",
                         "Low-latency local faster-whisper / Parakeet STT with filler stripping & tone adaptation.",
                         ["scratch that", "undo vibes"], hotkey="Tilde (~)"),
            FeatureEntry("hands_free", "Hands-Free Wake Word", "Core & Voice", "v4.0",
                         "Always-on openwakeword listener with auto-endpointing & follow-up window.",
                         ["hands free on", "hands free off"], config_toggle_path="hands_free.enabled"),
            FeatureEntry("workshop_mode", "Full-Duplex Workshop Mode", "Core & Voice", "v6.0",
                         "Continuous hands-free conversation without wake words plus TTS voice barge-in.",
                         ["workshop mode", "stay on the line", "stand by"], launch_action="workshop mode"),
            FeatureEntry("expressive_tts", "Expressive 4-Backend TTS", "Core & Voice", "v6.0",
                         "Prosody-aware Edge Neural, blended Kokoro-82M, Local Speech API & SAPI fallback.",
                         ["speak on", "quiet mode", "stop talking"], config_toggle_path="tts.enabled"),
            FeatureEntry("system_audio_ears", "System Audio Ears (WASAPI)", "Core & Voice", "v7.0",
                         "120s loopback ring buffer for live video/meeting recap & timestamped notes.",
                         ["ears on", "what did they just say", "take notes on this video"],
                         config_toggle_path="system_audio.enabled", launch_action="what did they just say"),
            FeatureEntry("parakeet_stt", "Parakeet TDT 0.6B ONNX", "Core & Voice", "v6.0",
                         "Optional zero-hallucination ONNX STT backend with studio mic conditioning.",
                         [], config_toggle_path="stt.mic_conditioning"),

            # Vision & OCR
            FeatureEntry("native_ocr", "Native WinRT OCR", "Vision & OCR", "v8.0",
                         "Offline 0-VRAM Windows OCR extracting screen text & bounding boxes in ~80ms.",
                         ["copy text from screen", "copy code from screen"],
                         codename="Scouter Eyes", launch_action="copy text from screen"),
            FeatureEntry("scouter_overlay", "Scouter Interactive Overlay", "Vision & OCR", "v8.0",
                         "Click any detected OCR text box on screen to Copy, Translate, or Explain.",
                         ["scouter on", "scouter off"], codename="Scouter Eyes", launch_action="scouter on"),
            FeatureEntry("detective_vision", "Detective Vision HUD", "Vision & OCR", "v8.0",
                         "Tactical wireframe overlay showing UIA bounds, cursor RGB/HEX & app sockets.",
                         ["detective mode", "detective vision"], codename="Detective Vision", launch_action="detective mode"),
            FeatureEntry("enhance_loupe", "Enhance! Cursor Loupe", "Vision & OCR", "v8.0",
                         "Zoomed magnifier crop around cursor with instant OCR & optional VLM inspection.",
                         ["enhance", "enhance this"], codename="Enhance!", launch_action="enhance"),
            FeatureEntry("vimium_hints", "Vimium Click Hints", "Vision & OCR", "v2.0",
                         "Numbered UIA overlay badges for hands-free clicking on any desktop app.",
                         ["show hints", "click 3", "hide hints"], launch_action="show hints"),
            FeatureEntry("ask_screen", "Ask Screen Vision", "Vision & OCR", "v2.0",
                         "Captures active window/screen and answers questions in a Markdown HUD card.",
                         ["what is on my screen", "react to this screen"], launch_action="react to this screen"),
            FeatureEntry("screen_rewind", "Privacy-Safe Screen Rewind", "Vision & OCR", "v7.0",
                         "8s dHash-deduplicated visual timeline skipping Bitwarden/InPrivate/banking.",
                         ["rewind on", "what was i looking at 5 minutes ago", "clear rewind history"],
                         config_toggle_path="rewind.enabled"),
            FeatureEntry("air_gestures", "Tony Stark Air-Gestures", "Vision & OCR", "v7.0",
                         "Opt-in webcam hand tracking for palm barge-in, pinch volume & air swipes.",
                         ["gesture mode on", "gesture mode off"], config_toggle_path="gestures.enabled"),

            # Productivity & Files
            FeatureEntry("clipboard_pipes", "Smart Clipboard Pipelines", "Productivity & Files", "v8.0",
                         "Instant local JSON prettify, plain-text strip, URL extraction, secret redaction & MD tables.",
                         ["format json", "redact secrets", "extract links", "clipboard to markdown table"],
                         launch_action="format json"),
            FeatureEntry("file_toolkit", "File Swiss-Army Knife", "Productivity & Files", "v8.0",
                         "Local PDF compress/merge, WebP conversion, and PyAV audio extraction.",
                         ["compress pdf", "convert image to webp", "extract audio from video"]),
            FeatureEntry("downloads_cleaner", "Reversible Downloads Cleaner", "Productivity & Files", "v8.0",
                         "Sorts ~/Downloads by type with SQLite-backed full undo.",
                         ["clean my downloads", "undo downloads sort"], launch_action="clean my downloads"),
            FeatureEntry("clipboard_vault", "Clipboard Time Machine", "Productivity & Files", "v4.1",
                         "Rolling clipboard history picker isolated from Vibes' own injections.",
                         ["show clipboard", "paste 2"], launch_action="show clipboard"),
            FeatureEntry("notes_vault", "Hybrid Semantic Notes Vault", "Productivity & Files", "v5.1",
                         "FTS5 + NumPy n-gram semantic memory with optional Obsidian daily Markdown sync.",
                         ["note that", "recall notes"], launch_action="recall notes"),
            FeatureEntry("magic_rewrite", "Magic Text Rewrite", "Productivity & Files", "v2.0",
                         "Transforms selected text in-place (formal, concise, bullets, type hints).",
                         ["rewrite this professionally", "make this concise"]),
            FeatureEntry("snippets_calc", "Voice Snippets & AST Calculator", "Productivity & Files", "v4.1",
                         "Expand custom snippets, evaluate math safely, and convert units.",
                         ["calculate 45 * 18", "convert 10 km to miles"]),

            # Workspaces & Macros
            FeatureEntry("sacred_timeline", "Workspace Snapshots", "Workspaces & Macros", "v8.0",
                         "Save/restore exact multi-window layouts & prune distraction apps.",
                         ["save workspace coding", "load workspace coding", "prune branch"],
                         codename="Sacred Timeline", launch_action="save workspace baseline"),
            FeatureEntry("sharingan_macros", "Record-Once Macro Builder", "Workspaces & Macros", "v8.0",
                         "Record mouse/key sequences and compile them into zero-LLM local Python skills.",
                         ["record macro", "activate sharingan", "stop recording, save as demo"],
                         codename="Sharingan"),
            FeatureEntry("time_stone", "Non-Git File Version Guard", "Workspaces & Macros", "v8.0",
                         "Saves compressed diffs for non-Git folders so any file edit can be rewound.",
                         ["guard this folder with time stone", "open time stone", "rewind file"],
                         codename="Time Stone"),
            FeatureEntry("window_choreography", "Window Choreography & Spotlight", "Workspaces & Macros", "v6.0",
                         "Split two apps 50/50, tile windows, pin on top, or dim background.",
                         ["vs code left, edge right", "dim the background", "lights up"],
                         launch_action="tile windows"),
            FeatureEntry("routines", "Workspace Routines (Vibe Modes)", "Workspaces & Macros", "v3.0",
                         "One-command multi-step routines adjusting brightness, volume, apps & timers.",
                         ["coding mode", "study mode", "chill mode"]),

            # System & Guard
            FeatureEntry("process_ops", "Quick Process Ops", "System & Guard", "v8.0",
                         "Suspend/resume, overclock priority, ping sockets, or safely kill foreground apps.",
                         ["freeze this app", "unfreeze this app", "ping this app", "kill this app"],
                         codename="Netrunner Quickhacks", launch_action="ping this app"),
            FeatureEntry("death_note", "Death Note Timed Killer", "System & Guard", "v8.0",
                         "Schedule a countdown to close an app with a 10s warning chime & spare command.",
                         ["write chrome in the death note, 10 minutes", "cancel death note"],
                         codename="Death Note"),
            FeatureEntry("ghost_protocol", "Privacy Lock & Playbooks", "System & Guard", "v8.0",
                         "Instant <100ms privacy lockdown or named stealth contingency (Plan Valencia).",
                         ["ghost protocol", "disengage ghost protocol", "plan valencia"],
                         codename="Ghost Protocol / Plan Valencia"),
            FeatureEntry("vram_guard", "VRAM & Memory Guard", "System & Guard", "v8.0",
                         "Shifts Whisper to CPU int8 & throttles vision when VRAM >82% or RAM >88%.",
                         [], config_toggle_path="system.vram_guard_enabled"),
            FeatureEntry("latency_profiler", "Live Pipeline Latency Profiler", "System & Guard", "v8.0",
                         "Tracks per-stage ms (mic_fx, stt, router, action, tts, total) for last 50 turns.",
                         []),
            FeatureEntry("suit_sentry", "Suit Sentry & Process Watcher", "System & Guard", "v5.1",
                         "Webcam presence / shoulder-surf guard and background build-completion alerts.",
                         ["sentry on", "watch this process", "stop watching process"],
                         config_toggle_path="sentry.enabled"),

            # AI & Knowledge
            FeatureEntry("local_rag", "Local Knowledge & Codebase RAG", "AI & Knowledge", "v7.0",
                         "Incremental FTS5 + cosine search over local PDFs, notes & codebases.",
                         ["reindex knowledge", "ask my code about"], launch_action="reindex knowledge"),
            FeatureEntry("self_learning", "Self-Evolution & Skill Repair", "AI & Knowledge", "v6.0",
                         "Auto-learns corrections, compiles 3x patterns to skills, repairs broken skills & runs Sleep Cycle.",
                         ["no i meant", "compile my last task", "run sleep cycle"],
                         launch_action="show evolution suggestions"),
            FeatureEntry("dev_copilot", "Live Dev & Error Co-Pilot", "AI & Knowledge", "v6.0",
                         "Reads terminal/IDE screenshot + clipboard traceback and copies patch snippet.",
                         ["what broke", "debug this", "explain this traceback"], launch_action="what broke"),
            FeatureEntry("researcher", "Autonomous Research Debrief", "AI & Knowledge", "v6.0",
                         "Fetches web/Wikipedia summaries and speaks an executive brief.",
                         ["research quantum computing"]),
            FeatureEntry("web_desktop_agents", "WebAgent & DesktopAgent", "AI & Knowledge", "v4.0",
                         "Edge-first Playwright DOM navigator and UIA desktop multi-step planner.",
                         ["brief me", "status report"]),

            # Bridge & Automation
            FeatureEntry("mcp_hub", "Universal MCP Client Hub", "Bridge & Automation", "v7.0",
                         "Connects stdio & HTTP MCP servers with strict confirmation gating on write tools.",
                         ["reload mcp", "list mcp tools"], launch_action="list mcp tools"),
            FeatureEntry("lan_bridge", "LAN Phone Remote & Two-Way File Drop", "Bridge & Automation", "v8.0",
                         "Mobile web remote, phone-to-PC uploads & burn-after-reading Holocron QR drops.",
                         ["send this file to my phone", "create a holocron"],
                         codename="Holocron", config_toggle_path="bridge.enabled", launch_action="create a holocron"),
            FeatureEntry("automations", "Event-Driven Automation Engine", "Bridge & Automation", "v7.0",
                         "IF-THIS-THEN-THAT rules for app launches, battery levels, daily times & idle state.",
                         ["list automations", "enable automation"], launch_action="list automations"),
            FeatureEntry("obs_v5", "OBS Studio WebSocket v5", "Bridge & Automation", "v7.0",
                         "Record, pause, save replay buffer & switch scenes via native OBS v5 auth.",
                         ["start recording", "clip that", "obs status"], launch_action="obs status"),
            FeatureEntry("hardware_bridge", "ESP32 / Arduino Hardware Hooks", "Bridge & Automation", "v6.0",
                         "Dispatch voice commands to Wi-Fi HTTP or USB serial microcontrollers.",
                         ["hardware desk_led on", "esp toggle"]),

            # Cinema & Personas
            FeatureEntry("personas", "Suit Personas (Karen / EDITH / JARVIS / Homie)", "Cinema & Personas", "v5.0",
                         "Switch AI personality, banter level, and matching HUD theme & soundscapes.",
                         ["switch to jarvis", "switch to edith", "switch to karen"]),
            FeatureEntry("suit_protocols", "Suit Protocols (Instant Kill / House Party)", "Cinema & Personas", "v5.0",
                         "Cinema macros including browser muting & clean auto-unmute on Stand Down.",
                         ["instant kill mode", "stand down", "normal mode"]),
            FeatureEntry("music_dance", "Direct Music & Orb Dance Mode", "Cinema & Personas", "v5.1",
                         "Instant YouTube Music/Spotify launch with Windows media ticker & reactive orb.",
                         ["play music", "what's playing"], config_toggle_path="music.dance_mode_enabled"),
            FeatureEntry("auto_game_mode", "Auto Game Mode", "Cinema & Personas", "v7.0",
                         "Pauses heavy background loops during fullscreen games and restores on exit.",
                         ["game mode on", "game mode off"], config_toggle_path="game_mode.auto_enabled"),
            # v8.1 Cinema OS & Anime Intelligence
            FeatureEntry("house_party_swarm", "Parallel Multi-Agent Swarm", "AI & Knowledge", "v8.1",
                         "Spins up Mark-Scout, Mark-Forge & Mark-Ops concurrently and fuses a brief.",
                         ["house party protocol", "launch swarm"], codename="House Party Protocol"),
            FeatureEntry("tars_dials", "Live TARS Personality Dials", "Cinema & Personas", "v8.1",
                         "Persistent 0-100% Humor, Honesty, Verbosity & Proactivity dials.",
                         ["set humor to 90 percent", "dial status"], codename="TARS Dials",
                         launch_action="dial status"),
            FeatureEntry("matrix_cartridges", "Instant Skill Cartridges", "Cinema & Personas", "v8.1",
                         "Hot-swap STT vocab, RAG folders, HUD theme & expert framing in <100ms.",
                         ["load dev cartridge", "i know kung fu dev", "list cartridges"],
                         codename="The Matrix", launch_action="list cartridges"),
            FeatureEntry("multiverse_council", "Multi-Voice Council Debate", "Cinema & Personas", "v8.1",
                         "3-way debate spoken sequentially by JARVIS, EDITH & Karen with final verdict.",
                         ["summon the council", "council debate"], codename="Multiverse Council"),
            FeatureEntry("mind_palace", "Mind Palace 2D Neural Graph", "AI & Knowledge", "v8.1",
                         "Interactive constellation graph connecting Notes, RAG files & learned aliases.",
                         ["open my mind palace", "connect the dots between"], codename="Mind Palace",
                         launch_action="open mind palace"),
            FeatureEntry("mood_sensor", "Acoustic Mood Sensing", "Core & Voice", "v8.1",
                         "Pure-NumPy vocal energy/silence analysis softening sarcasm when tired.",
                         []),
            FeatureEntry("episodic_memory", "Episodic Story Arc", "AI & Knowledge", "v8.1",
                         "Tracks ongoing multi-day work threads and recalls open tasks across sessions.",
                         ["what were we working on"], launch_action="what were we working on"),
            FeatureEntry("domain_expansion", "Domain Expansion Focus", "Workspaces & Macros", "v8.1",
                         "Shockwave overlay, sub-bass drop, ambient drone & safe wallpaper restore.",
                         ["domain expansion infinite void", "domain expansion malevolent shrine", "collapse domain"],
                         codename="Domain Expansion"),
            FeatureEntry("precog_engine", "Precog Next-Action Anticipator", "AI & Knowledge", "v8.1",
                         "SQLite Markov transition predictor suggesting high-probability next actions.",
                         ["do it", "accept precog"], codename="Precog"),
            FeatureEntry("the_kick", "Anti-Doomscroll Guard", "System & Guard", "v8.1",
                         "Detects prolonged Shorts/Reels/TikTok streaks and triggers a wake-up Kick.",
                         ["snooze kick"], codename="The Kick", config_toggle_path="focus.enabled"),
            # v8.2 Liquid Island & Quiet-First Fix
            FeatureEntry("liquid_island", "Liquid Dynamic Island", "Cinema & Personas", "v8.2",
                         "Apple-grade spring-morphing top-center HUD with SMTC album art, split satellite & quick drawer.",
                         [], config_toggle_path="ui.island_hover_expand"),
            FeatureEntry("file_drop_shelf", "AirDrop File Drop Shelf", "Productivity & Files", "v8.2",
                         "Drag files onto the Dynamic Island for Holocron QR, AI Summarize, or Pin-to-Shelf drag-out.",
                         [], config_toggle_path="ui.island_file_shelf"),
            FeatureEntry("quiet_speech_gate", "Quiet-First Proactive Speech Gate", "Core & Voice", "v8.2",
                         "Routes passive background banter to silent Island banners unless proactive voice is opted in.",
                         ["quiet mode on", "silent mode", "proactive voice on"]),
            # v8.3 Now Island, Snappy Voice & Daily-Driver Core
            FeatureEntry("liquid_now_island", "Apple x Samsung Liquid Now Island", "Cinema & Personas", "v8.3",
                         "4-tab Now Bar drawer (Media & Mix, Quick Deck, File Shelf, Live Pulse) with spring morphing & WS_EX_NOACTIVATE.",
                         [], codename="Liquid Now Island", config_toggle_path="ui.island_hover_expand"),
            FeatureEntry("snip_to_solve", "Region Snip-to-Solve (E.D.I.T.H. Lens)", "Vision & OCR", "v8.3",
                         "Drag-to-snip screen region with 0-VRAM WinRT OCR + local VLM step-by-step solver.",
                         ["snip to solve", "snip this", "explain this region", "solve this on screen"],
                         codename="E.D.I.T.H. Lens", hotkey="Ctrl+Shift+S", launch_action="snip to solve"),
            FeatureEntry("live_captions", "Live System-Audio Captions & Summarizer", "Core & Voice", "v8.3",
                         "0-VRAM CPU int8 live subtitles from WASAPI loopback with 15m rolling transcript & summarization.",
                         ["live captions on", "turn on subtitles", "live captions off", "summarize the last 2 minutes"],
                         codename="Babel Fish", launch_action="live captions on"),
            FeatureEntry("app_audio_mixer", "Per-App Audio Mixer & Voice Auto-Ducking", "System & Guard", "v8.3",
                         "Per-app CoreAudio volume/mute/solo controls plus automatic voice ducking on listen/speak.",
                         ["mute spotify", "set discord volume to 50 percent", "solo this app", "unmute all apps"],
                         config_toggle_path="audio.auto_duck_enabled", launch_action="unmute all apps"),
            FeatureEntry("window_pin_ghost", "Win32 Window Pin, Ghost Opacity & Split-Snap", "Workspaces & Macros", "v8.3",
                         "Pin any window on top, set 35-100% ghost transparency, or snap 50/50 left/right/center.",
                         ["pin this window", "unpin this window", "ghost opacity 70", "snap left", "snap right", "center window"],
                         launch_action="pin this window"),
            FeatureEntry("android_bridge_v2", "Android Companion Bridge v2 Sync API", "Bridge & Automation", "v8.3",
                         "Authenticated LAN status, command dispatch, 256 KB two-way clipboard & timestamped notes sync.",
                         ["sync clipboard to phone"], config_toggle_path="bridge.enabled"),
            FeatureEntry("drive_guard_backup", "Drive Guard & Safe GitHub Backup", "System & Guard", "v8.3",
                         "Relocatable VIBES_DATA_DIR, low C: disk alerts, temp cleaner & secret-audited GitHub push.",
                         ["check disk space", "clean temp files", "backup vibes to github"],
                         launch_action="check disk space"),
            # v8.4 Daily-Driver Suite
            FeatureEntry("command_palette", "Universal Command Palette", "Workspaces & Macros", "v8.4",
                         "Spotlight-style fuzzy search across Features, Apps, Notes, Workspaces & Clipboard.",
                         ["command palette", "open spotlight", "quick search"],
                         hotkey="Ctrl+Space", launch_action="command palette"),
            FeatureEntry("focus_sprint", "Pomodoro & Focus Block Guard", "Workspaces & Macros", "v8.4",
                         "Island-native 25/5 focus sprint countdown with Kick distraction guard & Notes logging.",
                         ["focus sprint", "start pomodoro", "stop focus sprint"],
                         launch_action="focus sprint"),
            FeatureEntry("meeting_mode", "Instant Meeting / Call Mode", "Core & Voice", "v8.4",
                         "Enables Live Captions, quiets proactive speech, ducks background media & saves summary notes.",
                         ["meeting mode", "end meeting"], launch_action="meeting mode"),
            FeatureEntry("clipboard_action_chip", "Live Clipboard Action Chip", "Productivity & Files", "v8.4",
                         "Auto-detects copied URLs, JSON, tracebacks & math for 1-tap Liquid Island actions.",
                         []),
            FeatureEntry("sticky_region_pin", "Floating Screen-Pin Sticky", "Vision & OCR", "v8.4",
                         "Crop any screen region into an always-on-top, wheel-opacity floating reference card.",
                         ["pin this region", "pin screenshot", "sticky snip"],
                         launch_action="pin this region"),
            FeatureEntry("song_search", "Shazam & Lyrics Song Search", "Core & Voice", "v8.4",
                         "Identifies songs from live system/mic audio, hummed lyrics, or text via Shazam/iTunes/SMTC.",
                         ["shazam this", "identify this song", "search song", "hum to search"],
                         codename="Song Search", launch_action="shazam this"),
        ]
        for entry in builtins:
            self.register_feature(entry)

