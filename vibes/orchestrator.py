"""Central pipeline orchestrator coordinating hotkeys, audio, UIA, STT, routing, overlays, and execution."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
from pathlib import Path
import threading
import time

from PySide6.QtCore import QObject, Signal

from vibes.actions.automations import AutomationEngine
from vibes.actions.briefing import build_tactical_briefing
from vibes.actions.calculator import convert_units, safe_eval_math
from vibes.actions.clipboard_history import ClipboardHistoryManager
from vibes.actions.clipboard_pipes import run_clipboard_pipeline
from vibes.actions.command_runner import CommandRunner
from vibes.actions.death_note import DeathNoteManager
from vibes.actions.dev_copilot import diagnose_dev_error
from vibes.actions.file_finder import LocalFileFinder
from vibes.actions.file_guard import TimeStoneGuard
from vibes.actions.file_toolkit import (
    compress_pdf,
    convert_image_to_webp,
    extract_audio_from_video,
    sort_downloads,
    undo_downloads_sort,
)
from vibes.actions.music_engine import DirectMusicEngine
from vibes.actions.notes import NotesVault
from vibes.actions.obs_controller import ObsController
from vibes.actions.process_watcher import ProcessWatcher
from vibes.actions.researcher import research_and_brief
from vibes.actions.routines import RoutineRunner
from vibes.actions.timers import TimerManager
from vibes.actions.webhooks import fire_webhook
from vibes.agent.desktop_agent import DesktopAgent
from vibes.agent.web_agent import WebAgent
from vibes.actions.focus_sprint import FocusSprintManager
from vibes.actions.git_backup import execute_git_backup
from vibes.actions.meeting_mode import MeetingModeController
from vibes.agents.swarm import HousePartySwarm
from vibes.audio.cues import AudioCuePlayer
from vibes.audio.song_search import SongSearchEngine
from vibes.audio.soundscape import SoundscapeEngine
from vibes.audio.tts import OfflineTtsEngine, PERSONA_DEFAULT_VOICES
from vibes.bridge.companion_sync import CompanionSyncManager
from vibes.bridge.file_drop import HolocronDropManager
from vibes.bridge.hardware import HardwareBridge
from vibes.bridge.server import LanBridgeServer
from vibes.config import VibesConfig
from vibes.hotkeys.manager import HotkeyManager
from vibes.knowledge.gyal_memory import GyalSemanticMemory
from vibes.knowledge.rag_index import LocalKnowledgeBase
from vibes.learning.episodic import EpisodicMemory
from vibes.learning.evolution import SelfLearningEngine
from vibes.learning.precog import PrecogEngine
from vibes.mcp.hub import McpClientHub
from vibes.overlay.holo_bridge import HoloBridgeServer, SystemAudioPeakMonitor
from vibes.models import (
    ActionStep,
    ActionType,
    AutomationRule,
    InvocationRecord,
    LatencyBreakdown,
    PillState,
    RouterIntent,
    UiNode,
    VibesMode,
    WindowContext,
)
from vibes.persona.cartridges import CartridgeManager
from vibes.persona.council import MultiverseCouncil
from vibes.persona.domain import DomainExpansionManager
from vibes.persona.engine import PersonaEngine
from vibes.persona.game_mode import GameModeController
from vibes.persona.living_companion import LivingCompanionEngine
from vibes.persona.privacy_playbook import GhostProtocolManager, execute_playbook
from vibes.persona.protocols import SuitProtocols
from vibes.persona.suit_sense import SuitSenseMonitor
from vibes.persona.tars_dials import clamp_dial, dial_status_markdown
from vibes.persona.the_kick import TheKickGuard
from vibes.registry.catalog import FeatureCatalog
from vibes.router.smart_router import SmartRouter, is_ask_screen_trigger, is_rewrite_trigger
from vibes.skills.macro_recorder import MacroRecorder, save_macro_with_gate
from vibes.skills.registry import SkillRegistry
from vibes.skills.repair import repair_failed_skill
from vibes.skills.synthesizer import synthesize_and_save_with_gate
from vibes.system.drive_guard import DriveGuard
from vibes.system.profiler import LatencyProfiler
from vibes.system.vram_guard import VramMemoryGuard
from vibes.vision.camera_hub import CameraHub
from vibes.vision.gestures import AirGestureController
from vibes.vision.ocr_engine import NativeOcrEngine
from vibes.vision.rewind import ScreenRewindManager
from vibes.vision.screen_watcher import ScreenWatcher
from vibes.vision.sentry import SuitSentry
from vibes.vision.snip_solver import SnipSolver
from vibes.voice.live_captions import LiveCaptionEngine
from vibes.voice.mood_sensor import MoodSensor
from vibes.voice.recorder import AudioHub, AudioRecorder
from vibes.voice.stt_api import ApiWhisperEngine
from vibes.voice.stt_base import SpeechEngine
from vibes.voice.stt_local import LocalWhisperEngine
from vibes.voice.stt_parakeet import ParakeetSttEngine
from vibes.voice.system_audio import SystemAudioListener
from vibes.voice.wake_word import HandsFreeListener
from vibes.windows_control.action_executor import ActionExecutor
from vibes.windows_control.app_launcher import AppLauncher
from vibes.windows_control.app_mixer import AppAudioMixer
from vibes.windows_control.clipboard_inspector import classify_clipboard_text
from vibes.windows_control.context_inspector import ContextInspector
from vibes.windows_control.media_monitor import MediaSessionMonitor, classify_dance_style
from vibes.windows_control.process_ops import ProcessOpsManager, get_target_pid
from vibes.windows_control.screen_capture import ScreenCapture
from vibes.windows_control.system_controls import SystemControls
from vibes.windows_control.text_injector import TextInjector
from vibes.windows_control.window_magic import (
    center_window,
    restore_all_opacity,
    set_window_opacity,
    set_window_topmost,
    snap_window,
    split_windows,
    tile_top_windows,
)
from vibes.windows_control.workspaces import WorkspaceSnapshotManager

logger = logging.getLogger("vibes.orchestrator")


class VibesOrchestrator(QObject):
    """Thread-safe coordinator emitting Qt signals to the UI layer."""

    state_changed = Signal(str)  # PillState.value
    mode_changed = Signal(str)   # VibesMode.value
    rms_updated = Signal(float)
    toast_ready = Signal(str, float)  # message, total_ms
    invocation_recorded = Signal(object)  # InvocationRecord
    stt_status_changed = Signal(str)

    hints_show_requested = Signal(list, int)  # list[UiNode], hwnd
    hints_hide_requested = Signal()
    answer_card_requested = Signal(str)       # markdown_text
    answer_card_hide_requested = Signal()
    meter_ready = Signal(str, int, str)       # label, percent, accent
    timer_tick = Signal(str)                  # "MM:SS" or ""
    mission_updated = Signal(str, int, int, str)  # title, step, max_steps, desc
    mission_finished = Signal()
    confirm_requested = Signal(str, str)      # title, description
    hands_free_status_changed = Signal(str)
    clipboard_show_requested = Signal(list)   # list[str]
    clipboard_hide_requested = Signal()
    speech_bubble_requested = Signal(str)
    reticle_flash_requested = Signal(list, str)  # bounds, label
    scanner_sweep_requested = Signal(list)       # bounds
    hud_style_changed = Signal(str)
    theme_changed = Signal(str)
    instant_kill_changed = Signal(bool)
    persona_changed = Signal(str)
    tts_speaking_changed = Signal(bool)
    mood_changed = Signal(str)
    radial_menu_requested = Signal()
    now_playing_changed = Signal(str, bool)   # title, is_playing
    dance_mode_changed = Signal(bool, str)    # active, style
    workshop_mode_changed = Signal(bool)
    spotlight_toggled = Signal(bool)
    evolution_updated = Signal()
    feature_atlas_requested = Signal()
    scouter_requested = Signal(list)                 # list[dict] OCR lines
    detective_requested = Signal(list, str, list)    # uia_nodes, cursor_hex, connections
    enhance_requested = Signal(object, str, object)  # PIL crop, ocr_text, QPoint
    detective_hide_requested = Signal()
    holocron_qr_requested = Signal(object, str, int) # PIL img, url, ttl_sec
    swarm_started = Signal()
    swarm_progress = Signal(str, int, str)           # suit, pct, status
    swarm_finished = Signal()
    council_debate_requested = Signal(str, object)   # question, debate dict
    mind_palace_requested = Signal()
    domain_shockwave_requested = Signal(str)         # hex color
    island_banner_requested = Signal(str, str, str, str, int)  # title, subtitle, accent, icon, duration_ms
    snip_requested = Signal()
    live_captions_toggled = Signal(bool)
    live_captions_updated = Signal(list)
    answer_card_with_ocr_requested = Signal(str, str)  # markdown, ocr_text
    command_palette_requested = Signal()
    pin_region_requested = Signal()
    clipboard_action_chip_requested = Signal(str, str, str)  # label, preview, action_cmd

    def __init__(self, config: VibesConfig) -> None:
        super().__init__()
        self.config = config
        self._cancel_event = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self._pipeline_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="VibesWorker")
        self._captured_context: WindowContext | None = None

        self._hints_active = False
        self._hint_nodes: dict[int, UiNode] = {}
        self._clipboard_active = False
        self._ask_card_open = False
        self._last_injection_hwnd: int = 0
        self._last_injection_text: str = ""
        self._last_injection_ts: float = 0.0

        self.inspector = ContextInspector()
        self.app_launcher = AppLauncher()
        self.system_controls = SystemControls()
        self.timer_manager = TimerManager()
        self.timer_manager.tick.connect(self.timer_tick.emit)
        self.timer_manager.finished.connect(self._on_timer_finished)
        self.clipboard_history = ClipboardHistoryManager()
        self.notes_vault = NotesVault(markdown_folder=config.notes.markdown_folder)
        self.file_finder = LocalFileFinder(extra_folders=config.file_finder.extra_folders)
        self.text_injector = TextInjector(
            clipboard_settle_ms=config.injection.clipboard_settle_ms,
            clipboard_restore_ms=config.injection.clipboard_restore_ms,
            prefer_unicode_fallback=config.injection.prefer_unicode_fallback,
            clipboard_history=self.clipboard_history,
        )
        self.action_executor = ActionExecutor(
            text_injector=self.text_injector,
            app_launcher=self.app_launcher,
            preferred_browser=config.web_agent.preferred_browser,
        )
        self.skill_registry = SkillRegistry(
            builtin_dirs=[Path(__file__).resolve().parent / "skills" / "gyal_builtins"]
        )
        self.learning_engine = SelfLearningEngine()
        self.episodic_memory = EpisodicMemory()
        self.precog_engine = PrecogEngine()
        self.cartridge_manager = CartridgeManager()
        self.mcp_hub = McpClientHub()
        self.knowledge_base = LocalKnowledgeBase()
        self.gyal_memory = GyalSemanticMemory(notes_vault=self.notes_vault)
        self.camera_hub = CameraHub(fps=12.0)
        self.sentry = SuitSentry(
            enabled=config.sentry.enabled,
            welcome_back_enabled=config.sentry.welcome_back_enabled,
            shoulder_surf_enabled=config.sentry.shoulder_surf_enabled,
            shoulder_surf_action=config.sentry.shoulder_surf_action,
            on_welcome_back=self._emit_suit_reaction,
            on_shoulder_surf=self._on_shoulder_surf,
            on_error=lambda msg: self.toast_ready.emit(msg, 0.0),
            sentry_fps=config.sentry.sentry_fps,
            sentry_imgsz=config.sentry.sentry_imgsz,
            camera_hub=self.camera_hub,
        )
        self.smart_router = SmartRouter(
            config=config,
            app_launcher=self.app_launcher,
            skill_registry=self.skill_registry,
            learning_engine=self.learning_engine,
            mcp_hub=self.mcp_hub,
            cartridge_manager=self.cartridge_manager,
            vision_context_provider=self.sentry.get_world_state_prompt,
        )
        self.holo_bridge = HoloBridgeServer(
            port=config.overlay.holo_bridge_port,
            on_command=self.execute_text_command,
        )
        self.living_companion = LivingCompanionEngine(
            enabled=config.ui.living_companion_enabled,
            on_bubble=self.speech_bubble_requested.emit,
        )
        self.audio_peak_monitor = SystemAudioPeakMonitor(on_music_state=self._on_audio_peak_state)
        self.state_changed.connect(self._broadcast_holo_state)
        self.media_monitor = MediaSessionMonitor()
        self.media_monitor.track_changed.connect(self._on_media_track_changed)
        self.audio_hub = AudioHub()
        self.recorder = AudioRecorder(on_rms=self._on_rms, audio_hub=self.audio_hub)
        self.audio_cues = AudioCuePlayer(
            enabled=config.audio_cues.enabled,
            volume=config.audio_cues.volume,
        )
        self.soundscapes = SoundscapeEngine(
            enabled=config.audio_cues.soundscapes_enabled,
            volume=0.20,
        )
        self.process_watcher = ProcessWatcher(on_notify=self._on_process_finished)
        self.hardware_bridge = HardwareBridge()
        self.drop_manager = HolocronDropManager()
        self.app_mixer = AppAudioMixer()
        self.companion_sync = CompanionSyncManager(
            notes_vault=self.notes_vault,
            clipboard_manager=self.clipboard_history,
        )
        self.lan_bridge = LanBridgeServer(
            port=config.bridge.port,
            auth_token=config.bridge.auth_token,
            on_command=self.execute_text_command,
            on_command_v2=self._on_bridge_command_v2,
            on_clipboard=self._on_bridge_clipboard,
            get_status=self._get_bridge_status,
            drop_manager=self.drop_manager,
            on_file_uploaded=lambda p: self.toast_ready.emit(f"Phone drop saved: {p.name}", 0.0),
            sync_manager=self.companion_sync,
        )
        self.feature_catalog = FeatureCatalog()
        self.ocr_engine = NativeOcrEngine()
        self.snip_solver = SnipSolver(ocr_engine=self.ocr_engine)
        self.drive_guard = DriveGuard(
            low_disk_gb=config.system.low_disk_gb,
            on_low_disk=lambda gb: self.island_banner_requested.emit(
                "Drive Guard",
                f"Low C: Drive Space — {gb:.1f} GB free",
                "#F59E0B",
                "💾",
                4500,
            ),
        )
        self.workspaces = WorkspaceSnapshotManager()
        self.macro_recorder = MacroRecorder()
        self.time_stone = TimeStoneGuard(folders=config.time_stone.folders)
        self.process_ops = ProcessOpsManager()
        self.death_note = DeathNoteManager(
            on_tick=self.timer_tick.emit,
            on_warning=lambda m: (self.audio_cues.play_timer_done(), self._emit_suit_reaction(m, source="explicit_alert", title="Death Note")),
            on_executed=lambda m: self.toast_ready.emit(m, 0.0),
        )
        self.ghost_protocol = GhostProtocolManager()
        self.latency_profiler = LatencyProfiler()
        self.vram_guard = VramMemoryGuard(
            enabled=config.system.vram_guard_enabled,
            vram_threshold_pct=config.system.vram_threshold_pct,
            ram_threshold_pct=config.system.ram_threshold_pct,
            heavy_apps=config.system.heavy_apps,
            on_pressure_enter=self._on_vram_pressure_enter,
            on_pressure_exit=self._on_vram_pressure_exit,
        )
        self.tts = OfflineTtsEngine(
            enabled=config.tts.enabled,
            engine=config.tts.engine,
            kokoro_voice=config.tts.kokoro_voice,
            kokoro_blend=config.tts.kokoro_blend,
            expressive_prosody=config.tts.expressive_prosody,
            local_api_url=config.tts.local_api_url,
            local_api_voice=config.tts.local_api_voice,
            local_api_ref_wav=config.tts.local_api_ref_wav,
            rate=config.tts.rate,
            volume=config.tts.volume,
            max_chars=config.tts.max_chars,
            on_mute_wake=lambda sec: self.hands_free.mute_for(sec),
            on_speaking_changed=self._on_tts_speaking,
        )
        self.system_audio = SystemAudioListener(
            is_tts_speaking_fn=lambda: self.tts.is_speaking,
            on_error=lambda m: self.toast_ready.emit(m, 0.0),
        )
        self.live_captions = LiveCaptionEngine(
            system_audio_listener=self.system_audio,
            on_caption_line=lambda _ln: self.live_captions_updated.emit(self.live_captions.recent_lines(2)),
            cpu_threads=max(2, config.stt.cpu_threads // 2),
        )
        self.song_search = SongSearchEngine()
        self.focus_sprint = FocusSprintManager(
            notes_vault=self.notes_vault,
            kick_guard=getattr(self, "kick_guard", None),
            on_tick=self.timer_tick.emit,
            on_complete=lambda m: self.island_banner_requested.emit("Focus Sprint", m, "#22C55E", "🎯", 4500),
        )
        self.meeting_mode = MeetingModeController(
            config=self.config,
            live_captions=self.live_captions,
            app_mixer=self.app_mixer,
            notes_vault=self.notes_vault,
        )
        self.clipboard_history.clip_added.connect(self._on_new_clipboard_text)
        self.obs_controller = ObsController(
            host=config.obs.host,
            port=config.obs.port,
            password=config.obs.password,
        )
        self._game_saved_watchers: dict[str, bool] = {}
        self.game_mode = GameModeController(
            auto_enabled=config.game_mode.auto_enabled,
            game_processes=config.game_mode.game_processes,
            on_pause_heavy=self._on_game_mode_pause,
            on_restore_heavy=self._on_game_mode_restore,
            on_state_changed=lambda active: self.toast_ready.emit(
                "Game Mode ON (background watchers paused)" if active else "Game Mode OFF",
                0.0,
            ),
        )
        self.rewind_manager = ScreenRewindManager(
            retention_hours=config.rewind.retention_hours,
            max_disk_mb=config.rewind.max_disk_mb,
            capture_fn=self._capture_rewind_frame,
            is_game_active_fn=lambda: self.game_mode.is_active,
        )
        self.gestures = AirGestureController(
            on_palm_hold=self._on_gesture_palm,
            on_pinch_drag=self._on_gesture_pinch,
            on_swipe=self._on_gesture_swipe,
            on_peace_hold=lambda: self.screen_watcher.react_now() if hasattr(self, "screen_watcher") else None,
            on_error=lambda m: self.toast_ready.emit(m, 0.0),
            frame_provider=self.camera_hub.get_latest_frame,
            camera_hub=self.camera_hub,
        )
        self.automations = AutomationEngine(
            get_rules_fn=lambda: list(self.config.automations),
            on_trigger=self._on_automation_triggered,
        )
        self.persona_engine = PersonaEngine(
            active_persona=config.persona.active_persona,
            banter_level=config.persona.banter_level,
            humor_dial=config.persona.dials.humor,
        )
        self.house_party = HousePartySwarm()
        self.multiverse_council = MultiverseCouncil()
        self.mood_sensor = MoodSensor()
        self.domain_manager = DomainExpansionManager()
        self.the_kick = TheKickGuard(
            enabled=config.focus.enabled,
            kick_minutes=config.focus.kick_minutes,
            watched_titles=config.focus.watched_titles,
        )
        self.suit_protocols = SuitProtocols()
        self.screen_watcher = ScreenWatcher(
            rules=config.screen_watch.rules,
            banter_level=config.persona.banter_level,
            persona=config.persona.active_persona,
            cooldown_sec=config.screen_watch.cooldown_sec,
            vision_enabled=config.screen_watch.vision_enabled,
            vision_cooldown_sec=config.screen_watch.vision_cooldown_sec,
            local_vlm_url=config.screen_watch.local_vlm_url,
            local_vlm_model=config.screen_watch.local_vlm_model,
            allow_inprivate_watch=config.screen_watch.allow_inprivate_watch,
            auto_commentary_enabled=config.screen_watch.auto_commentary_enabled,
            smart_router=self.smart_router,
            on_reaction=lambda t: self._emit_suit_reaction(t, source="proactive_banter"),
        )
        self.suit_sense = SuitSenseMonitor(
            startup_greeting=config.suit_sense.startup_greeting,
            low_battery_alert=config.suit_sense.low_battery_alert,
            high_ram_alert=config.suit_sense.high_ram_alert,
            hydration_nudge=config.suit_sense.hydration_nudge,
            hydration_minutes=config.suit_sense.hydration_minutes,
            on_nudge=self._emit_suit_reaction,
        )
        self.stt_engine: SpeechEngine = self._build_stt_engine()

        self.web_agent = WebAgent(
            cdp_url=config.web_agent.cdp_url,
            max_steps=config.web_agent.max_steps,
            preferred_channel=config.web_agent.preferred_channel,
        )
        self.desktop_agent = DesktopAgent(
            inspector=self.inspector,
            action_executor=self.action_executor,
            max_steps=config.desktop_agent.max_steps,
        )
        self.hands_free = HandsFreeListener(
            audio_hub=self.audio_hub,
            model_name=config.hands_free.wake_word_model,
            custom_model_path=config.hands_free.custom_model_path,
            threshold=config.hands_free.threshold,
            silence_timeout_sec=config.hands_free.trailing_silence_sec,
            min_utterance_sec=config.hands_free.min_utterance_sec,
            max_utterance_sec=config.hands_free.max_command_sec,
            post_wake_discard_ms=config.hands_free.post_wake_discard_ms,
            initial_speech_wait_sec=config.hands_free.initial_speech_wait_sec,
            speech_confirm_ms=config.hands_free.speech_confirm_ms,
            trailing_silence_sec=config.hands_free.trailing_silence_sec,
            max_command_sec=config.hands_free.max_command_sec,
            follow_up_window_enabled=config.hands_free.follow_up_window_enabled,
            follow_up_window_sec=config.hands_free.follow_up_window_sec,
            on_wake=self._on_wake_triggered,
            on_rms=self._on_rms,
            on_utterance=self._on_hands_free_utterance,
            on_follow_up_expired=self._on_follow_up_expired,
            on_no_speech=self._on_wake_no_speech,
            on_status=self.hands_free_status_changed.emit,
            on_barge_in=self.tts.stop,
        )
        self._confirm_event = threading.Event()
        self._confirm_approved = False

        self.hotkeys = HotkeyManager(
            ptt_key_name=config.hotkeys.push_to_talk,
            double_tap_ms=config.hotkeys.double_tap_ms,
            on_ptt_start=self.start_listening,
            on_ptt_stop=self.stop_and_process,
            on_mode_cycle=self.cycle_mode,
            on_abort=self.abort_all,
            on_radial_menu=self.radial_menu_requested.emit,
        )

    def _build_stt_prompt(self) -> str:
        base = self.learning_engine.build_adaptive_stt_prompt(
            bookmarks=self.config.custom_bookmarks,
            workspace_names=self.config.suit_sense.pinned_repos,
        )
        extra = self.cartridge_manager.get_vocab_terms()
        if not extra:
            return base
        merged = ", ".join(extra) + (", " + base if base else "")
        return merged[:190]

    def _on_new_clipboard_text(self, text: str) -> None:
        sugg = classify_clipboard_text(text)
        if sugg is not None:
            self.clipboard_action_chip_requested.emit(sugg.label, sugg.preview, sugg.action_cmd)

    def poke_companion(self) -> str:
        """React with a lively persona quip when the user clicks/pokes the Living Orb."""
        reply = self.living_companion.handle_poke(self.config.persona.active_persona)
        if self.config.tts.enabled:
            self.tts.speak(reply, persona=self.config.persona.active_persona, event_type="explicit_reply")
        return reply

    def _broadcast_holo_state(self, state_str: str) -> None:
        if hasattr(self, "holo_bridge"):
            self.holo_bridge.broadcast(state_str)

    def _on_audio_peak_state(self, is_playing: bool) -> None:
        if self.config.music.dance_mode_enabled:
            self.dance_mode_changed.emit(is_playing, "synth" if is_playing else "chill")
            if hasattr(self, "holo_bridge"):
                self.holo_bridge.broadcast("DANCE" if is_playing else "IDLE")

    def _on_tts_speaking(self, speaking: bool) -> None:
        self.hands_free.set_tts_speaking(speaking)
        self.tts_speaking_changed.emit(speaking)
        if hasattr(self, "holo_bridge"):
            self.holo_bridge.broadcast("SPEAKING" if speaking else "IDLE")
        if self.config.audio.auto_duck_enabled:
            if speaking:
                self.app_mixer.duck_for_voice(self.config.audio.duck_level)
            elif not self.recorder.is_recording and not self.hands_free.is_capturing:
                self.app_mixer.restore_duck()

    def _on_process_finished(self, title: str, spoken_msg: str, _proc_name: str) -> None:
        self.soundscapes.play("process_done", persona=self.config.persona.active_persona)
        self.speech_bubble_requested.emit(spoken_msg)
        self.toast_ready.emit(title, 0.0)
        self.tts.speak(spoken_msg, persona=self.config.persona.active_persona, event_type="process_done")

    def _on_bridge_clipboard(self, text: str, open_url: bool) -> None:
        if open_url and text.strip().startswith(("http://", "https://")):
            self.action_executor.execute_step(
                ActionStep(type=ActionType.OPEN_URL, args={"url": text.strip()})
            )
            return
        import pyperclip

        self.clipboard_history.pause(0.6)
        pyperclip.copy(text)
        self.toast_ready.emit("Clipboard synced from phone", 0.0)

    def _get_bridge_status(self) -> dict:
        import psutil

        batt = psutil.sensors_battery()
        batt_pct = int(batt.percent) if batt else None
        batt_str = f"{batt_pct}%" if batt_pct is not None else "AC"
        np_info = self.media_monitor.get_now_playing() or {}
        _, _, active_title = ContextInspector.get_foreground_metadata()
        return {
            "version": "8.3",
            "persona": self.config.persona.active_persona,
            "cartridge": self.config.active_cartridge,
            "proactive_speech_mode": self.config.speech.proactive_speech_mode,
            "active_window": active_title,
            "battery_pct": batt_pct,
            "battery": batt_str,
            "c_drive_free_gb": self.drive_guard.get_free_gb(),
            "island_state": "IDLE" if not self.hands_free.is_capturing else "LISTENING",
            "companion_connected": self.companion_sync.is_connected(),
            "cpu_pct": int(psutil.cpu_percent(interval=0.05)),
            "ram_pct": int(psutil.virtual_memory().percent),
            "now_playing": np_info.get("title", ""),
        }

    def _on_bridge_command_v2(self, text: str, speak_on_pc: bool = False) -> dict:
        clean = (text or "").strip()
        if not clean:
            return {"intent": "NONE", "reply": ""}
        res = self.fast_path.try_route(clean, mode=self.config.mode)
        if res is not None:
            ok, msg = self._execute_v2_actions(res.actions, WindowContext(), clean, had_screenshot=False)
            if speak_on_pc and msg:
                self.tts.speak(msg, persona=self.config.persona.active_persona, event_type="explicit_reply")
            return {"intent": res.intent.value, "reply": msg or ("Done" if ok else "Failed")}
        self.execute_text_command(clean)
        return {"intent": "ACTION", "reply": f"Dispatched: {clean}"}

    def execute_text_command(self, text: str) -> None:
        """Route a remote or programmatic text command through FastPath/SmartRouter."""
        clean = (text or "").strip()
        if not clean:
            return

        def _worker() -> None:
            self.state_changed.emit(PillState.THINKING.value)
            ctx = self.inspector.capture(include_tree=False)
            res = asyncio.run(self.smart_router.route(clean, self.config.mode, ctx))
            if not res.actions and res.cleaned_text:
                self.answer_card_requested.emit(res.cleaned_text)
                if self.config.tts.enabled:
                    self.tts.speak(res.cleaned_text, persona=self.config.persona.active_persona, event_type="explicit_reply")
                self.state_changed.emit(PillState.IDLE.value)
                return
            self.state_changed.emit(PillState.EXECUTING.value)
            ok, summary = self._execute_v2_actions(res.actions, ctx, clean)
            if not summary.startswith("__METER__"):
                self.toast_ready.emit(summary if ok else f"Failed: {summary}", 0.0)
            self.state_changed.emit(PillState.IDLE.value)

        self._executor.submit(_worker)

    def _build_local_whisper_engine(self) -> LocalWhisperEngine:
        return LocalWhisperEngine(
            model_name=self.config.stt.local_model,
            language_mode=self.config.language_mode,
            mic_conditioning=self.config.stt.mic_conditioning,
            prompt_provider=self._build_stt_prompt,
            cpu_fallback_model=self.config.stt.cpu_fallback_model,
            cpu_threads=self.config.stt.cpu_threads,
            language=self.config.stt.language,
            prompt_hint=self.config.stt.prompt_hint,
        )

    def _build_stt_engine(self) -> SpeechEngine:
        self._fallback_local_stt: LocalWhisperEngine | None = None
        if self.config.stt.backend == "api":
            return ApiWhisperEngine(
                base_url=self.config.stt.api_base_url,
                api_key=self.config.stt.api_key,
                model=self.config.stt.api_model,
                timeout_sec=self.config.stt.timeout_sec,
                language=self.config.stt.language,
                prompt_hint=self.config.stt.prompt_hint,
            )
        whisper_eng = self._build_local_whisper_engine()
        if self.config.stt.local_backend == "parakeet_onnx":
            return ParakeetSttEngine(
                mic_conditioning=self.config.stt.mic_conditioning,
                fallback_whisper=whisper_eng,
                on_hint=lambda msg: self.toast_ready.emit(msg, 0.0),
            )
        return whisper_eng

    def _transcribe_with_hybrid_fallback(self, audio, sample_rate: int = 16000) -> str:
        try:
            return self.stt_engine.transcribe(audio, sample_rate=sample_rate)
        except Exception as exc:
            if isinstance(self.stt_engine, ApiWhisperEngine) and self.config.stt.hybrid_fallback:
                logger.warning("API STT failed (%s); falling back to LocalWhisperEngine.", exc)
                if getattr(self, "_fallback_local_stt", None) is None:
                    self._fallback_local_stt = self._build_local_whisper_engine()
                return self._fallback_local_stt.transcribe(audio, sample_rate=sample_rate)
            raise

    def startup(self) -> None:
        """Start hotkeys and preload STT + Start Menu app index + FileFinder + Skills in the background."""
        self.hotkeys.start()
        self.clipboard_history.start()
        self.media_monitor.start()
        self.drive_guard.start()
        self._executor.submit(self.app_launcher.build_index)
        self._executor.submit(self.file_finder.build_index)
        self._executor.submit(self.skill_registry.reload_skills)
        self._executor.submit(self._preload_stt)
        if self.config.hands_free.enabled:
            self.hands_free.start()
        if self.config.screen_watch.enabled:
            self.screen_watcher.start()
        if self.config.sentry.enabled:
            self.sentry.start()
        if self.config.overlay.holo_bridge_enabled:
            self.holo_bridge.start()
        if self.config.music.dance_mode_enabled:
            self.audio_peak_monitor.start()
        if self.config.bridge.enabled:
            self.lan_bridge.start()
        if self.config.system_audio.enabled:
            self.system_audio.start()
        if self.config.rewind.enabled:
            self.rewind_manager.start()
        if self.config.gestures.enabled:
            self.gestures.start()
        self._executor.submit(self.mcp_hub.start)
        if self.config.knowledge.folders:
            self._executor.submit(self.knowledge_base.index_folders, self.config.knowledge.folders)
        self.automations.start()
        self.game_mode.start()
        if self.config.time_stone.folders:
            self.time_stone.start()
        self.vram_guard.start()
        self.suit_sense.start(persona=self.config.persona.active_persona)
        if self.config.suit_sense.boot_briefing:
            self._executor.submit(self._run_tactical_briefing)
        self._schedule_idle_sleep_check()

    def _schedule_idle_sleep_check(self) -> None:
        if self._cancel_event.is_set():
            return
        t = threading.Timer(900.0, self._idle_sleep_tick)
        t.daemon = True
        t.start()

    def _idle_sleep_tick(self) -> None:
        try:
            if self.learning_engine.should_run_idle_sleep_cycle():
                self.learning_engine.run_sleep_cycle(self.notes_vault)
                self.evolution_updated.emit()
        except Exception:
            pass
        self._schedule_idle_sleep_check()

    def _run_tactical_briefing(self) -> dict:
        brief = build_tactical_briefing(
            persona=self.config.persona.active_persona,
            notes_vault=self.notes_vault,
            pinned_repos=self.config.suit_sense.pinned_repos,
        )
        self._ask_card_open = True
        self.answer_card_requested.emit(brief["card_markdown"])
        self.tts.speak(
            brief["spoken_summary"],
            persona=self.config.persona.active_persona,
            event_type="briefing",
        )
        return brief

    def _preload_stt(self) -> None:
        if self.config.stt.backend == "api":
            self.stt_status_changed.emit(self.stt_engine.status())
            return
        self.stt_engine.preload()
        for _ in range(120):
            status = self.stt_engine.status()
            self.stt_status_changed.emit(status)
            if not status.startswith("Loading"):
                break
            time.sleep(0.5)

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self.abort_all()
        self.suit_protocols.unmute_instant_kill_browsers(self.system_controls)
        self.spotlight_toggled.emit(False)
        self.process_watcher.stop_watching()
        self.lan_bridge.stop()
        self.holo_bridge.stop()
        self.audio_peak_monitor.stop()
        self.system_audio.stop()
        self.rewind_manager.stop()
        self.gestures.stop()
        self.automations.stop()
        self.game_mode.stop()
        self.time_stone.stop()
        self.death_note.stop()
        self.vram_guard.stop()
        self.drive_guard.stop()
        self.focus_sprint.stop()
        if self.meeting_mode.is_active:
            self.meeting_mode.end()
        self.live_captions.stop()
        self.app_mixer.restore_all()
        restore_all_opacity()
        self.process_ops.resume_all_on_shutdown()
        if self.domain_manager.is_active:
            self.domain_manager.collapse(restore_theme=self.config.ui.theme)
        self.detective_hide_requested.emit()
        self.mcp_hub.shutdown()
        self.timer_manager.cancel_timer(silent=True)
        self.clipboard_history.stop()
        self.media_monitor.stop()
        self.sentry.stop()
        self.camera_hub.stop()
        self.tts.stop()
        self.screen_watcher.stop()
        self.suit_sense.stop()
        self.hands_free.stop()
        self.audio_hub.close_all()
        self.web_agent.shutdown()
        self.hotkeys.stop()
        self.smart_router.close()
        if hasattr(self.stt_engine, "close"):
            try:
                self.stt_engine.close()
            except Exception:
                pass
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _speak_if_allowed(
        self,
        text: str,
        source: str = "user_command",
        persona: str = "",
        event_type: str = "",
        title: str = "Vibes",
        force: bool = False,
    ) -> bool:
        """Central Proactive Speech Gate: proactive_banter never speaks unless mode == 'voice'."""
        if not text:
            return False
        if source == "proactive_banter":
            policy = getattr(self.config.speech, "proactive_speech_mode", "visual_only")
            if policy == "off":
                return False
            if policy != "voice":
                self.island_banner_requested.emit(title, text, "#38BDF8", "✦", 3500)
                return False
        self.tts.speak(
            text,
            force=force,
            persona=persona or self.config.persona.active_persona,
            event_type=event_type,
        )
        return True

    def _emit_suit_reaction(
        self,
        text: str,
        source: str = "proactive_banter",
        title: str = "Karen",
    ) -> None:
        if not text:
            return
        if source != "proactive_banter" or self.config.speech.proactive_speech_mode == "voice":
            self.speech_bubble_requested.emit(text)
        self._speak_if_allowed(text, source=source, title=title)

    def _on_media_track_changed(self, title: str, artist: str, status: str, source_app: str) -> None:
        is_playing = status == "PLAYING" and bool(title)
        if self.config.music.now_playing_ticker:
            self.now_playing_changed.emit(title, is_playing)
        else:
            self.now_playing_changed.emit("", False)

        if self.config.music.dance_mode_enabled:
            style = classify_dance_style(title, artist)
            self.dance_mode_changed.emit(is_playing, style)
            if hasattr(self, "holo_bridge"):
                self.holo_bridge.broadcast("DANCE" if is_playing else "IDLE", {"style": style})
        else:
            self.dance_mode_changed.emit(False, "chill")

        if is_playing and self.config.music.song_banter_enabled and self.screen_watcher.is_running:
            quip = self.screen_watcher.match_layer1_rule(f"{title} {artist}", source_app)
            if quip:
                self._emit_suit_reaction(quip)

    def _on_shoulder_surf(self, warning: str, action: str) -> None:
        self._emit_suit_reaction(warning)
        if action == "minimize_active":
            self.action_executor.execute_step(ActionStep(type=ActionType.WINDOW_OP, args={"op": "MINIMIZE"}))
        elif action == "next_desktop":
            self.action_executor.execute_step(ActionStep(type=ActionType.HOTKEY, args={"keys": ["ctrl", "win", "right"]}))

    def handle_radial_action(self, key: str) -> None:
        """Execute one of the 6 Web-Shooter Radial HUD slices."""
        def _worker() -> None:
            ctx = self.inspector.capture(include_tree=True)
            if key == "ask_screen":
                from vibes.windows_control.screen_capture import ScreenCapture

                self.scanner_sweep_requested.emit([])
                b64, _, _ = ScreenCapture.capture_active_window(ctx.hwnd)
                res = asyncio.run(self.smart_router.route("explain what is on my screen", VibesMode.AUTO, ctx, screenshot_b64=b64))
                self.answer_card_requested.emit(res.cleaned_text)
            elif key == "click_hints":
                ok, msg = self._execute_v2_actions([ActionStep(type=ActionType.SHOW_HINTS)], ctx, "show numbers")
                self.toast_ready.emit(msg, 0.0)
            elif key == "karen_react":
                self.scanner_sweep_requested.emit([])
                quip = self.screen_watcher.react_to_screen_once(ctx.hwnd, ctx.process_name, ctx.window_title)
                if quip:
                    self._emit_suit_reaction(quip)
            elif key == "clipboard_vault":
                self._execute_v2_actions([ActionStep(type=ActionType.CLIPBOARD_SHOW)], ctx, "show clipboard")
            elif key == "vibes_vault":
                self._execute_v2_actions([ActionStep(type=ActionType.NOTE_RECALL, args={"query": ""})], ctx, "show my notes")
            elif key == "instant_kill":
                ok, msg = self._execute_v2_actions([ActionStep(type=ActionType.SUIT_PROTOCOL, args={"protocol": "instant_kill"})], ctx, "instant kill mode")
                self.toast_ready.emit(msg, 0.0)

        self._executor.submit(_worker)

    def run_routine_by_name(self, name: str) -> None:
        for r in self.config.routines:
            if r.name.strip().lower() == name.strip().lower():
                def _worker() -> None:
                    ok, msg = RoutineRunner.run(
                        r,
                        self.system_controls,
                        self.action_executor,
                        self.timer_manager,
                        webhooks=self.config.webhooks,
                    )
                    self.toast_ready.emit(msg if ok else f"Routine failed: {msg}", 0.0)
                self._executor.submit(_worker)
                return

    def _on_timer_finished(self, label: str) -> None:
        self.audio_cues.play_timer_done()
        self.toast_ready.emit(f"{label} finished!", 0.0)

    def _capture_rewind_frame(self):
        from PIL import Image
        import mss

        ctx = self.inspector.capture(include_tree=False)
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
        return img, ctx.process_name, ctx.window_title

    def _on_gesture_palm(self) -> None:
        if self.tts.is_speaking:
            self.tts.stop()
        else:
            self.media_monitor.play_pause()

    def _on_gesture_pinch(self, delta: float) -> None:
        pct = self.system_controls.adjust_volume(int(round(delta)))
        self.meter_ready.emit("Volume", pct, "#38BDF8")

    def _on_gesture_swipe(self, direction: str) -> None:
        ctx = self.inspector.capture(include_tree=False)
        is_browser = (ctx.process_name or "").lower() in {"msedge.exe", "chrome.exe", "firefox.exe"}
        if is_browser:
            keys = ["ctrl", "tab"] if direction == "right" else ["ctrl", "shift", "tab"]
        else:
            keys = ["ctrl", "win", "right"] if direction == "right" else ["ctrl", "win", "left"]
        self.action_executor.execute_step(ActionStep(type=ActionType.HOTKEY, args={"keys": keys}))

    def _on_game_mode_pause(self) -> None:
        self._game_saved_watchers = {
            "screen_watch": self.screen_watcher.is_running,
            "rewind": self.rewind_manager.is_running,
            "gestures": self.gestures.is_running,
        }
        if self.screen_watcher.is_running:
            self.screen_watcher.stop()
        if self.rewind_manager.is_running:
            self.rewind_manager.stop()
        if self.gestures.is_running:
            self.gestures.stop()

    def _on_game_mode_restore(self) -> None:
        if self._game_saved_watchers.get("screen_watch"):
            self.screen_watcher.start()
        if self._game_saved_watchers.get("rewind"):
            self.rewind_manager.start()
        if self._game_saved_watchers.get("gestures"):
            self.gestures.start()
        self._game_saved_watchers.clear()

    def _on_automation_triggered(self, rule: AutomationRule) -> None:
        act = (rule.action_type or "").lower()
        val = rule.action_value
        if act == "speak_alert":
            self._emit_suit_reaction(val)
        elif act == "switch_theme":
            self.config.ui.theme = val  # type: ignore[assignment]
            self.theme_changed.emit(val)
        elif act == "switch_persona":
            msg = self.persona_engine.switch_persona(val)
            self.persona_changed.emit(val)
            self._emit_suit_reaction(msg)
        elif act == "set_volume" and val.isdigit():
            self.system_controls.set_volume(int(val))
        elif act == "launch_app":
            self.action_executor.execute_step(ActionStep(type=ActionType.OPEN_APP, args={"app": val}))
        elif act == "open_url":
            self.action_executor.execute_step(ActionStep(type=ActionType.OPEN_URL, args={"url": val}))
        elif act == "run_routine":
            self._run_routine_by_name(val)
        elif act == "obs_action":
            self.obs_controller.execute_action(val)
        elif act == "enable_protocol":
            self.suit_protocols.execute(val, self.system_controls, self.action_executor, preferred_browser=self.config.web_agent.preferred_browser)

    def _on_vram_pressure_enter(self, reason: str) -> None:
        if isinstance(self.stt_engine, LocalWhisperEngine):
            self.stt_engine.shift_to_cpu_fallback()
        if self.screen_watcher.vision_enabled:
            self.screen_watcher.vision_cooldown_sec = max(self.screen_watcher.vision_cooldown_sec, 120.0)
        self.toast_ready.emit(f"VRAM Guard ({reason}): shifted STT to CPU {self.config.stt.cpu_fallback_model}", 0.0)

    def _on_vram_pressure_exit(self) -> None:
        if isinstance(self.stt_engine, LocalWhisperEngine):
            self.stt_engine.restore_primary_device()
        self.screen_watcher.vision_cooldown_sec = self.config.screen_watch.vision_cooldown_sec

    def _answer_ask_screen(self, question: str, ctx: WindowContext) -> str:
        """Capture 1280px q=80 screenshot, ground with WinRT OCR + A1-C3 grid, and query local VLM."""
        import base64
        import io
        from PIL import Image

        b64, sw, sh = ScreenCapture.capture_active_window(ctx.hwnd, max_width=1280, quality=80)
        logger.info("[ASK_SCREEN] Captured %dx%d q=80 screenshot", sw, sh)

        ocr_text = ""
        vlm_b64 = b64
        try:
            pil_img = Image.open(io.BytesIO(base64.b64decode(b64)))
            ocr_res = self.ocr_engine.extract_from_pil(pil_img)
            ocr_text = str(ocr_res.get("text", "")).strip()[:1200]
            # Draw subtle A1-C3 sector grid onto in-memory copy for VLM localization
            grid_img = ScreenWatcher.annotate_sector_grid(pil_img)
            buf = io.BytesIO()
            grid_img.save(buf, format="JPEG", quality=80, optimize=False)
            vlm_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as exc:
            logger.debug("ASK_SCREEN OCR/grid grounding skipped: %s", exc)

        local_ans = self.screen_watcher.answer_visual_question(
            question=question,
            b64=vlm_b64,
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            ocr_text=ocr_text,
        )
        if local_ans:
            return local_ans

        logger.info("[ASK_SCREEN] route=cloud_fallback (local VLM unconfigured or unreachable)")

        # Fallback to SmartRouter cloud vision with OCR-grounded prompt
        grounded_q = ScreenWatcher.build_visual_qa_prompt(
            question=question,
            window_title=ctx.window_title,
            process_name=ctx.process_name,
            ocr_text=ocr_text,
        )
        res = asyncio.run(
            self.smart_router.route(grounded_q, self.config.mode, ctx, screenshot_b64=b64)
        )
        return res.cleaned_text or "I couldn't analyze the screen right now."

    def apply_config(self, new_config: VibesConfig) -> None:
        old_ptt_key = self.config.hotkeys.push_to_talk
        old_stt = (
            self.config.stt.backend,
            self.config.stt.local_backend,
            self.config.stt.local_model,
            self.config.stt.cpu_fallback_model,
            self.config.stt.language,
            self.config.stt.mic_conditioning,
            self.config.stt.api_base_url,
        )
        new_stt = (
            new_config.stt.backend,
            new_config.stt.local_backend,
            new_config.stt.local_model,
            new_config.stt.cpu_fallback_model,
            new_config.stt.language,
            new_config.stt.mic_conditioning,
            new_config.stt.api_base_url,
        )
        self.config = new_config
        self.smart_router.config = new_config
        self.smart_router.site_resolver.update_bookmarks(new_config.custom_bookmarks)
        self.action_executor.preferred_browser = new_config.web_agent.preferred_browser
        self.notes_vault.markdown_folder = new_config.notes.markdown_folder
        self.file_finder.set_extra_folders(new_config.file_finder.extra_folders)
        self.tts.enabled = new_config.tts.enabled
        self.tts.engine = new_config.tts.engine
        self.tts.kokoro_voice = new_config.tts.kokoro_voice
        self.tts.kokoro_blend = new_config.tts.kokoro_blend
        self.tts.expressive_prosody = new_config.tts.expressive_prosody
        self.tts.local_api_url = new_config.tts.local_api_url
        self.tts.local_api_voice = new_config.tts.local_api_voice
        self.tts.local_api_ref_wav = new_config.tts.local_api_ref_wav
        self.tts.rate = new_config.tts.rate
        self.tts.volume = new_config.tts.volume
        self.tts.max_chars = new_config.tts.max_chars
        self.soundscapes.enabled = new_config.audio_cues.soundscapes_enabled
        self.lan_bridge.port = new_config.bridge.port
        self.lan_bridge.auth_token = new_config.bridge.auth_token
        if new_config.bridge.enabled and not self.lan_bridge.is_running:
            self.lan_bridge.start()
        elif not new_config.bridge.enabled and self.lan_bridge.is_running:
            self.lan_bridge.stop()
        if new_config.system_audio.enabled and not self.system_audio.is_running:
            self.system_audio.start()
        elif not new_config.system_audio.enabled and self.system_audio.is_running:
            self.system_audio.stop()
        self.rewind_manager.retention_hours = new_config.rewind.retention_hours
        self.rewind_manager.max_disk_mb = new_config.rewind.max_disk_mb
        if new_config.rewind.enabled and not self.rewind_manager.is_running:
            self.rewind_manager.start()
        elif not new_config.rewind.enabled and self.rewind_manager.is_running:
            self.rewind_manager.stop()
        if new_config.gestures.enabled and not self.gestures.is_running:
            self.gestures.start()
        elif not new_config.gestures.enabled and self.gestures.is_running:
            self.gestures.stop()
        self.obs_controller.host = new_config.obs.host
        self.obs_controller.port = new_config.obs.port
        self.obs_controller.password = new_config.obs.password
        self.game_mode.auto_enabled = new_config.game_mode.auto_enabled
        self.game_mode.game_processes = list(new_config.game_mode.game_processes)
        self.persona_engine.switch_persona(new_config.persona.active_persona)
        self.persona_engine.set_banter_level(new_config.persona.banter_level)
        self.screen_watcher.rules = list(new_config.screen_watch.rules)
        self.screen_watcher.banter_level = new_config.persona.banter_level
        self.screen_watcher.persona = new_config.persona.active_persona
        self.screen_watcher.vision_enabled = new_config.screen_watch.vision_enabled
        self.screen_watcher.vision_cooldown_sec = new_config.screen_watch.vision_cooldown_sec
        self.screen_watcher.local_vlm_url = new_config.screen_watch.local_vlm_url
        self.screen_watcher.local_vlm_model = new_config.screen_watch.local_vlm_model
        self.screen_watcher.allow_inprivate_watch = new_config.screen_watch.allow_inprivate_watch
        self.screen_watcher.auto_commentary_enabled = new_config.screen_watch.auto_commentary_enabled
        if new_config.screen_watch.enabled and not self.screen_watcher.is_running:
            self.screen_watcher.start()
        elif not new_config.screen_watch.enabled and self.screen_watcher.is_running:
            self.screen_watcher.stop()
        self.hud_style_changed.emit(new_config.ui.hud_style)
        self.theme_changed.emit(new_config.ui.theme)
        self.persona_changed.emit(new_config.persona.active_persona)
        self.sentry.welcome_back_enabled = new_config.sentry.welcome_back_enabled
        self.sentry.shoulder_surf_enabled = new_config.sentry.shoulder_surf_enabled
        self.sentry.shoulder_surf_action = new_config.sentry.shoulder_surf_action
        if new_config.sentry.enabled and not self.sentry.is_running:
            self.sentry.start()
        elif not new_config.sentry.enabled and self.sentry.is_running:
            self.sentry.stop()
        if new_config.hotkeys.push_to_talk != old_ptt_key:
            self.hotkeys.set_ptt_key(new_config.hotkeys.push_to_talk)
        self.hotkeys.double_tap_ms = new_config.hotkeys.double_tap_ms
        self.text_injector.clipboard_settle_ms = new_config.injection.clipboard_settle_ms
        self.text_injector.clipboard_restore_ms = new_config.injection.clipboard_restore_ms
        self.text_injector.prefer_unicode_fallback = new_config.injection.prefer_unicode_fallback
        self.audio_cues.enabled = new_config.audio_cues.enabled
        self.audio_cues.volume = new_config.audio_cues.volume
        self.web_agent.cdp_url = new_config.web_agent.cdp_url
        self.web_agent.max_steps = new_config.web_agent.max_steps
        self.desktop_agent.max_steps = new_config.desktop_agent.max_steps
        self.hands_free.threshold = new_config.hands_free.threshold
        self.hands_free.silence_timeout_sec = new_config.hands_free.silence_timeout_sec
        self.hands_free.follow_up_window_enabled = new_config.hands_free.follow_up_window_enabled
        if new_config.hands_free.enabled and not self.hands_free.is_enabled:
            self.hands_free.start()
        elif not new_config.hands_free.enabled and self.hands_free.is_enabled:
            self.hands_free.stop()
        if isinstance(self.stt_engine, LocalWhisperEngine):
            self.stt_engine.set_language_mode(new_config.language_mode)
        if old_stt != new_stt:
            if isinstance(self.stt_engine, LocalWhisperEngine):
                self.stt_engine.unload()
            self.stt_engine = self._build_stt_engine()
            self._executor.submit(self._preload_stt)
        self.mode_changed.emit(self.config.mode.value)

    def set_mode(self, mode: VibesMode) -> None:
        self.config.mode = mode
        self.config.save()
        self.mode_changed.emit(mode.value)

    def cycle_mode(self) -> None:
        self.set_mode(self.config.mode.next_mode())

    def _on_rms(self, rms: float) -> None:
        self.rms_updated.emit(rms)

    def start_listening(self) -> None:
        if self.recorder.is_recording:
            return
        self._cancel_event.clear()
        self.tts.stop()
        self.hands_free.set_ptt_override(True)
        self.hands_free.mute_for(0.4)
        self.state_changed.emit(PillState.LISTENING.value)
        self.audio_cues.play_start()
        _, proc_name, _ = self.inspector.get_foreground_metadata()
        logger.info("[PIPE] Recording started (mode=%s, app=%s)", self.config.mode.value, proc_name or "unknown")
        try:
            self.recorder.start()
        except Exception as exc:
            logger.exception("[PIPE] Microphone start failed: %s", exc)
            self.audio_cues.play_error()
            self.state_changed.emit(PillState.ERROR.value)
            self.toast_ready.emit(f"Mic error: {exc}", 0.0)
            return

        self._executor.submit(self._capture_context_snapshot)

    def _capture_context_snapshot(self) -> None:
        try:
            include_tree = self.config.mode != VibesMode.DICTATE
            self._captured_context = self.inspector.capture(include_tree=include_tree)
        except Exception as exc:
            logger.debug("Context snapshot failed: %s", exc)
            self._captured_context = WindowContext()

    def stop_and_process(self) -> None:
        if not self.recorder.is_recording:
            return
        self.hands_free.mute_for(0.4)
        self.audio_cues.play_stop()
        audio = self.recorder.stop(trim=True)
        self.hands_free.set_ptt_override(False)
        raw_dur = self.recorder.last_raw_duration_sec
        trimmed_dur = len(audio) / 16000.0
        logger.info("[PIPE] Recording stopped (duration=%.2fs, trimmed=%.2fs)", raw_dur, trimmed_dur)
        if audio.size < 1600:
            logger.info("[PIPE] Audio skipped (too short or silent: trimmed=%.2fs)", trimmed_dur)
            self.state_changed.emit(PillState.IDLE.value)
            return
        self.state_changed.emit(PillState.THINKING.value)
        self._executor.submit(self._run_pipeline, audio)

    def abort_all(self) -> None:
        self._cancel_event.set()
        self._confirm_approved = False
        self._confirm_event.set()
        self.tts.stop()
        self.system_controls.cancel_sleep()
        self.hands_free.set_ptt_override(False)
        if self.recorder.is_recording:
            self.recorder.abort()
        if self._hints_active:
            self._hints_active = False
            self._hint_nodes.clear()
            self.hints_hide_requested.emit()
        if self._clipboard_active:
            self._clipboard_active = False
            self.clipboard_hide_requested.emit()
        self._ask_card_open = False
        self.mission_finished.emit()
        self.answer_card_hide_requested.emit()
        self.state_changed.emit(PillState.IDLE.value)

    def resolve_confirmation(self, approved: bool) -> None:
        self._confirm_approved = approved
        self._confirm_event.set()

    def _request_confirmation(self, title: str, description: str) -> bool:
        self._confirm_approved = False
        self._confirm_event.clear()
        self.confirm_requested.emit(title, description)
        self._confirm_event.wait(timeout=30.0)
        return self._confirm_approved

    def _on_wake_triggered(self) -> None:
        self._cancel_event.clear()
        self.tts.stop()
        if self.config.audio.auto_duck_enabled:
            self.app_mixer.duck_for_voice(self.config.audio.duck_level)
        self.hands_free.mute_for(0.25)
        self.audio_cues.play_start()
        self.state_changed.emit(PillState.LISTENING.value)
        self._executor.submit(self._capture_context_snapshot)

    def _on_wake_no_speech(self) -> None:
        self.app_mixer.restore_duck()
        self.state_changed.emit(PillState.IDLE.value)

    def _on_hands_free_utterance(self, audio, was_follow_up: bool) -> None:
        self.hands_free.mute_for(0.25)
        self.audio_cues.play_stop()
        self.state_changed.emit(PillState.THINKING.value)
        self._executor.submit(self._run_pipeline, audio, True, was_follow_up)

    def _on_follow_up_expired(self) -> None:
        self.app_mixer.restore_duck()
        self.state_changed.emit(PillState.IDLE.value)

    def solve_snip_bytes(self, png_bytes: bytes, question: str = "") -> None:
        def _run() -> None:
            res = self.snip_solver.solve_image(
                png_bytes=png_bytes,
                question=question or "Explain or solve what is shown in this region clearly and step by step.",
                local_vlm_url=self.config.screen_watch.local_vlm_url,
                local_vlm_model=self.config.screen_watch.local_vlm_model,
                smart_router=self.smart_router,
            )
            self.answer_card_with_ocr_requested.emit(res.answer, res.ocr_text)
        self._executor.submit(_run)

    def _run_song_search(self, query: str = "") -> None:
        import numpy as np

        if query:
            matches = self.song_search.identify_from_lyrics_or_query(query, smart_router=self.smart_router)
            transcript = query
        else:
            self.island_banner_requested.emit("Song Search", "Listening for music / lyrics...", "#38BDF8", "🎵", 4000)
            audio = None
            if self.system_audio.is_running:
                sys_buf = self.system_audio.get_recent_audio(seconds=5.0)
                if sys_buf is not None and sys_buf.size > 8000 and float(np.sqrt(np.mean(sys_buf ** 2))) >= 0.005:
                    audio = sys_buf
            if audio is None:
                chunks: list[np.ndarray] = []
                done_ev = threading.Event()

                def _on_frame(mono: np.ndarray) -> None:
                    chunks.append(mono.copy())
                    if sum(c.size for c in chunks) >= 16000 * 4:
                        done_ev.set()

                self.audio_hub.subscribe("song_search", _on_frame)
                done_ev.wait(timeout=4.5)
                self.audio_hub.unsubscribe("song_search")
                audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)

            matches, transcript = self.song_search.identify_from_audio(
                audio=audio,
                sample_rate=16000,
                stt_engine=self.stt_engine,
                smart_router=self.smart_router,
                media_monitor=self.media_monitor,
            )

        if not matches:
            msg = f"Couldn't identify the song{f' (heard: {transcript})' if transcript else ''}."
            self.island_banner_requested.emit("Song Search", "No match found", "#94A3B8", "🎵", 2800)
            self.answer_card_requested.emit(msg)
            return

        top = matches[0]
        self.island_banner_requested.emit(top.title, top.artist, "#38BDF8", "🎵", 4000)
        md = "\n\n---\n\n".join(m.to_markdown() for m in matches[:3])
        self.answer_card_requested.emit(md)
        self.tts.speak(
            f"That sounds like {top.title} by {top.artist}.",
            persona=self.config.persona.active_persona,
            event_type="explicit_reply",
        )

    def summarize_live_captions(self, minutes: float = 2.0, save_notes: bool = False) -> str:
        summary = self.live_captions.summarize_recent(minutes=minutes, smart_router=self.smart_router)
        if save_notes and summary:
            try:
                self.notes_vault.add_note(summary, tags=["live_captions"])
            except Exception:
                pass
        self.answer_card_requested.emit(summary)
        return summary

    def insert_text_from_card(self, text: str) -> None:
        """Called when user clicks 'Insert at Cursor' on AskScreenCard."""
        if not text:
            return
        self._executor.submit(self.text_injector.inject, text, False)

    def _execute_v2_actions(
        self,
        actions: list[ActionStep],
        ctx: WindowContext,
        raw_transcript: str,
        had_screenshot: bool = False,
    ) -> tuple[bool, str]:
        if not actions:
            return True, "No actions"

        first = actions[0]
        if first.type == ActionType.SHOW_HINTS:
            nodes = ctx.nodes
            if not nodes and ctx.hwnd:
                nodes = self.inspector.prune_ui_tree(ctx.hwnd)
            valid = [
                n for n in nodes[:60]
                if len(n.bounds) == 4 and n.bounds[2] > n.bounds[0] and n.bounds[3] > n.bounds[1]
            ]
            if not valid:
                return False, "No clickable elements found"
            self._hint_nodes = {i + 1: n for i, n in enumerate(valid)}
            self._hints_active = True
            self.hints_show_requested.emit(valid, ctx.hwnd)
            return True, f"Showing {len(valid)} hints"

        if first.type == ActionType.HIDE_HINTS:
            self._hints_active = False
            self._hint_nodes.clear()
            self.hints_hide_requested.emit()
            return True, "Hid hints"

        if first.type == ActionType.CLICK_HINT:
            num = int(first.args.get("number", 0))
            node = self._hint_nodes.get(num)
            self._hints_active = False
            self._hint_nodes.clear()
            self.hints_hide_requested.emit()
            if node is None:
                return False, f"Hint #{num} not found"
            click_step = ActionStep(
                type=ActionType.CLICK,
                args={"node_id": node.id, "label": node.name},
            )
            return self.action_executor.execute_plan([click_step], context=ctx, cancel_event=self._cancel_event)

        if first.type == ActionType.ASK_CAMERA:
            question = str(first.args.get("question", "") or raw_transcript).strip()
            frame_b64 = self.sentry.capture_latest_frame_b64()
            if not frame_b64:
                answer = "Camera feed unavailable. Make sure a webcam is connected and OpenCV is installed."
            else:
                vis_res = asyncio.run(
                    self.smart_router.route(
                        question,
                        mode=VibesMode.NAVIGATE,
                        context=ctx,
                        screenshot_b64=frame_b64,
                    )
                )
                answer = vis_res.cleaned_text or "I couldn't interpret the camera frame."
            self._ask_card_open = True
            self.smart_router.add_conversation_turn(raw_transcript, answer)
            self.answer_card_requested.emit(answer)
            self.tts.speak(answer)
            return True, "Displayed Ask Camera answer"

        if first.type == ActionType.ASK_SCREEN:
            answer = str(first.args.get("answer", "")).strip() if had_screenshot else ""
            if not answer:
                question = str(first.args.get("question", "") or raw_transcript).strip()
                answer = self._answer_ask_screen(question, ctx)
            self._ask_card_open = True
            self.smart_router.add_conversation_turn(raw_transcript, answer)
            self.answer_card_requested.emit(answer)
            self.tts.speak(answer)
            return True, "Displayed Ask Screen answer"

        if first.type == ActionType.WEBHOOK:
            phrase = str(first.args.get("trigger_phrase", "")).lower()
            for wh in self.config.webhooks:
                if wh.trigger_phrase.strip().lower() == phrase:
                    return asyncio.run(
                        fire_webhook(wh, transcript=raw_transcript, app=ctx.process_name)
                    )
            return False, f"Webhook not found: {phrase}"

        if first.type == ActionType.SCRATCH_THAT:
            if self._last_injection_hwnd and ctx.hwnd and ctx.hwnd != self._last_injection_hwnd:
                return False, "Window changed since last dictation"
            ok, msg = self.action_executor.execute_plan([first], context=ctx, cancel_event=self._cancel_event)
            if ok:
                self._last_injection_hwnd = 0
                self._last_injection_text = ""
            return ok, msg

        # --- v3.0 System Controls, Timers, and Routines ---
        if first.type == ActionType.VOLUME_SET:
            pct = self.system_controls.set_volume(int(first.args.get("percent", 50)))
            self.meter_ready.emit("Volume", pct, "#38BDF8")
            return True, f"__METER__Volume {pct}%"

        if first.type == ActionType.VOLUME_ADJUST:
            pct = self.system_controls.adjust_volume(int(first.args.get("delta", 10)))
            self.meter_ready.emit("Volume", pct, "#38BDF8")
            return True, f"__METER__Volume {pct}%"

        if first.type == ActionType.VOLUME_MUTE:
            muted = self.system_controls.set_mute(first.args.get("muted"))
            return True, "Muted" if muted else "Unmuted"

        if first.type == ActionType.APP_VOLUME:
            app_q = str(first.args.get("app", ""))
            if "delta" in first.args:
                ok, msg = self.app_mixer.adjust_app_volume(app_q, int(first.args["delta"]))
                return ok, msg
            pct = int(first.args.get("percent", 50))
            ok, msg = self.app_mixer.set_app_volume(app_q, pct)
            if not ok:
                ok, app_name, pct = self.system_controls.set_app_volume(app_q, pct)
                if ok:
                    self.meter_ready.emit(app_name, pct, "#A855F7")
                    return True, f"__METER__{app_name} {pct}%"
            else:
                self.meter_ready.emit(app_q or "App", pct, "#A855F7")
            return ok, msg

        if first.type == ActionType.APP_MUTE:
            muted = bool(first.args.get("muted", True))
            app_q = str(first.args.get("app", ""))
            ok, msg = self.app_mixer.set_app_mute(app_q, muted)
            if not ok:
                ok, app_name = self.system_controls.set_app_mute(app_q, muted)
                if ok:
                    return True, f"{'Muted' if muted else 'Unmuted'} {app_name}"
            return ok, msg

        if first.type == ActionType.APP_SOLO:
            app_q = str(first.args.get("app", "")).strip() or ctx.process_name
            return self.app_mixer.solo_app(app_q)

        if first.type == ActionType.UNMUTE_ALL_APPS:
            return self.app_mixer.unmute_all()

        if first.type == ActionType.SNIP_TO_SOLVE:
            self.snip_requested.emit()
            return True, "Select region to solve"

        if first.type == ActionType.LIVE_CAPTIONS_TOGGLE:
            en = bool(first.args.get("enabled", True))
            if en:
                self.live_captions.start()
            else:
                self.live_captions.stop()
            self.live_captions_toggled.emit(en)
            self.island_banner_requested.emit(
                "Live Captions",
                "Babel Fish subtitles ON (CPU int8)" if en else "Live Captions OFF",
                "#38BDF8",
                "CC",
                2600,
            )
            return True, f"Live Captions {'ON' if en else 'OFF'}"

        if first.type == ActionType.LIVE_CAPTIONS_SUMMARIZE:
            mins = float(first.args.get("minutes", 2.0))
            save_n = bool(first.args.get("save_notes", False))
            self._executor.submit(self.summarize_live_captions, mins, save_n)
            return True, f"Summarizing last {mins:g} minute(s) of captions"

        if first.type == ActionType.SNAP_WINDOW:
            side = str(first.args.get("side", "center"))
            ok, msg = snap_window(side, hwnd=ctx.hwnd)
            self.island_banner_requested.emit("Window Magic", msg, "#38BDF8", "🪟", 2200)
            return ok, msg

        if first.type == ActionType.CLIPBOARD_SYNC_PHONE:
            clip_txt = self.companion_sync.get_clipboard()
            return True, f"Clipboard ready for phone ({len(clip_txt)} chars)"

        if first.type == ActionType.DISK_CHECK:
            gb, _ = self.drive_guard.check_now()
            msg = f"C: Drive Free Space: {gb:.2f} GB"
            self.island_banner_requested.emit("Drive Guard", msg, "#38BDF8", "💾", 3200)
            return True, msg

        if first.type == ActionType.CLEAN_TEMP:
            removed, mb = self.drive_guard.clean_temp_files()
            msg = f"Cleaned {removed} temp file(s) ({mb:.1f} MB freed)"
            self.island_banner_requested.emit("Drive Guard", msg, "#22C55E", "🧹", 3200)
            return True, msg

        if first.type == ActionType.GIT_BACKUP:
            from pathlib import Path

            repo_dir = Path(__file__).resolve().parent.parent
            if self._request_user_confirmation(
                "Safe GitHub Backup",
                f"Audit .gitignore/secrets and push '{repo_dir}' to origin/main?",
            ):
                ok, msg = execute_git_backup(repo_dir)
                self.island_banner_requested.emit(
                    "GitHub Backup",
                    msg[:60],
                    "#22C55E" if ok else "#EF4444",
                    "☁",
                    3600,
                )
                return ok, msg
            return False, "GitHub backup cancelled."

        if first.type == ActionType.COMMAND_PALETTE_OPEN:
            self.command_palette_requested.emit()
            return True, "Opened Command Palette"

        if first.type == ActionType.FOCUS_SPRINT_START:
            mins = int(first.args.get("minutes", 25))
            msg = self.focus_sprint.start(minutes=mins)
            self.island_banner_requested.emit("Focus Sprint", msg, "#22C55E", "🎯", 2800)
            return True, msg

        if first.type == ActionType.FOCUS_SPRINT_STOP:
            msg = self.focus_sprint.stop(completed=False)
            self.island_banner_requested.emit("Focus Sprint", msg, "#94A3B8", "🎯", 2400)
            return True, msg

        if first.type == ActionType.MEETING_MODE_START:
            msg = self.meeting_mode.start()
            self.live_captions_toggled.emit(True)
            self.island_banner_requested.emit("Meeting Mode", "Captions ON • Media Ducked • Quiet", "#38BDF8", "🎙", 3200)
            return True, msg

        if first.type == ActionType.MEETING_MODE_END:
            msg, note_body = self.meeting_mode.end(smart_router=self.smart_router)
            self.live_captions_toggled.emit(False)
            if note_body:
                self.answer_card_requested.emit(note_body)
            self.island_banner_requested.emit("Meeting Mode", "Saved summary to Notes", "#22C55E", "📝", 3200)
            return True, msg

        if first.type == ActionType.PIN_REGION:
            self.pin_region_requested.emit()
            return True, "Select region to pin"

        if first.type == ActionType.SONG_SEARCH:
            q = str(first.args.get("query", "")).strip()
            self._executor.submit(self._run_song_search, q)
            return True, ("Searching for song..." if q else "Listening for song...")

        if first.type == ActionType.BRIGHTNESS_SET:
            ok, pct, err = self.system_controls.set_brightness(
                int(first.args.get("percent", 80)),
                allow_zero=bool(first.args.get("allow_zero", False)),
            )
            if ok:
                self.meter_ready.emit("Brightness", pct, "#38BDF8")
                return True, f"__METER__Brightness {pct}%"
            return False, err

        if first.type == ActionType.BRIGHTNESS_ADJUST:
            ok, pct, err = self.system_controls.adjust_brightness(int(first.args.get("delta", 15)))
            if ok:
                self.meter_ready.emit("Brightness", pct, "#38BDF8")
                return True, f"__METER__Brightness {pct}%"
            return False, err

        if first.type == ActionType.SYSTEM_TELEMETRY:
            kind = str(first.args.get("kind", "stats"))
            if kind == "battery":
                return True, self.system_controls.get_battery_status()
            return True, self.system_controls.get_system_stats()

        if first.type == ActionType.THEME_MODE:
            return self.system_controls.set_theme_mode(str(first.args.get("mode", "dark")))

        if first.type == ActionType.SCREENSHOT:
            return self.system_controls.take_screenshot()

        if first.type == ActionType.OPEN_FOLDER:
            return self.system_controls.open_quick_target(str(first.args.get("target", "")))

        if first.type == ActionType.LOCK_PC:
            return self.system_controls.lock_pc()

        if first.type == ActionType.SLEEP_PC:
            self.system_controls.request_sleep(self.toast_ready.emit, delay_sec=3.0)
            return True, "__METER__Sleep countdown started"

        if first.type == ActionType.TIMER_START:
            secs = int(first.args.get("seconds", 60))
            label = str(first.args.get("label", "Timer"))
            mm_ss = self.timer_manager.start_timer(secs, label=label)
            return True, f"{label} set for {mm_ss}"

        if first.type == ActionType.TIMER_CANCEL:
            cancelled = self.timer_manager.cancel_timer()
            return True, "Timer cancelled" if cancelled else "No active timer"

        if first.type == ActionType.TIMER_STATUS:
            rem = self.timer_manager.time_left_str()
            return True, f"Time left: {rem}" if rem else "No active timer"

        if first.type == ActionType.RUN_ROUTINE:
            rname = str(first.args.get("name", "")).strip().lower()
            for r in self.config.routines:
                if r.name.strip().lower() == rname:
                    return RoutineRunner.run(
                        r,
                        self.system_controls,
                        self.action_executor,
                        self.timer_manager,
                        webhooks=self.config.webhooks,
                    )
            return False, f"Routine not found: {rname}"

        if first.type == ActionType.HANDS_FREE_ON:
            self.config.hands_free.enabled = True
            self.config.save()
            self.hands_free.start()
            return True, "Hands-Free Wake Word enabled"

        if first.type == ActionType.HANDS_FREE_OFF:
            self.hands_free.set_workshop_mode(False)
            self.workshop_mode_changed.emit(False)
            self.config.hands_free.enabled = False
            self.config.save()
            self.hands_free.stop()
            return True, "Hands-Free Wake Word disabled"

        if first.type == ActionType.WEB_AGENT:
            goal = str(first.args.get("goal", "")).strip()
            try:
                return self.web_agent.run_mission_sync(
                    goal=goal,
                    planner_fn=self.smart_router.plan_web_step,
                    on_progress=lambda s, m, d: self.mission_updated.emit(f"WebAgent: {goal[:24]}", s, m, d),
                    on_extract=self.answer_card_requested.emit,
                    confirm_fn=self._request_confirmation,
                    abort_event=self._cancel_event,
                )
            finally:
                self.mission_finished.emit()

        if first.type == ActionType.DESKTOP_AGENT:
            goal = str(first.args.get("goal", "")).strip()
            try:
                return self.desktop_agent.run_mission(
                    goal=goal,
                    planner_fn=self.smart_router.plan_desktop_step,
                    on_progress=lambda s, m, d: self.mission_updated.emit(f"DesktopAgent: {goal[:20]}", s, m, d),
                    confirm_fn=self._request_confirmation,
                    abort_event=self._cancel_event,
                )
            finally:
                self.mission_finished.emit()

        # --- v4.1 JARVIS Suite ---
        if first.type == ActionType.PIN_WINDOW:
            pinned = set_window_topmost(ctx.hwnd, first.args.get("topmost"))
            return True, "Window pinned on top" if pinned else "Window unpinned"

        if first.type == ActionType.WINDOW_OPACITY:
            pct = set_window_opacity(ctx.hwnd, int(first.args.get("percent", 100)))
            self.meter_ready.emit("Opacity", pct, "#A855F7")
            return True, f"__METER__Opacity {pct}%"

        if first.type == ActionType.CENTER_WINDOW:
            ok = center_window(ctx.hwnd)
            return ok, "Centered window" if ok else "Could not center window"

        if first.type == ActionType.NOTE_SAVE:
            content = str(first.args.get("content", "")).strip()
            nid = self.notes_vault.save_note(content, app_name=ctx.process_name)
            return nid > 0, "Saved to Vibes Vault"

        if first.type == ActionType.NOTE_RECALL:
            query = str(first.args.get("query", "")).strip()
            md = self.notes_vault.format_notes_markdown(query=query)
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, "Displayed Vibes Vault notes"

        if first.type == ActionType.CLIPBOARD_SHOW:
            clips = self.clipboard_history.get_clips(limit=9)
            self._clipboard_active = True
            self.clipboard_show_requested.emit(clips)
            return True, f"Showing {len(clips)} clips"

        if first.type == ActionType.CLIPBOARD_PASTE:
            idx = int(first.args.get("index", 1))
            self._clipboard_active = False
            self.clipboard_hide_requested.emit()
            clip = self.clipboard_history.get_clip(idx)
            if clip is None:
                return False, f"Clip #{idx} not found"
            ok = self.text_injector.inject(clip)
            return ok, f"Pasted clip #{idx}" if ok else "Paste failed"

        if first.type == ActionType.CALCULATE:
            if "convert" in first.args:
                c = first.args["convert"]
                _val, fmt = convert_units(float(c["value"]), str(c["src"]), str(c["dst"]))
                ans = f"{c['value']} {c['src']} = **{fmt} {c['dst']}**"
            else:
                _val, fmt = safe_eval_math(str(first.args.get("expr", "")))
                ans = f"`{first.args.get('expr')}` = **{fmt}**"
            if first.args.get("type_result"):
                ok = self.text_injector.inject(fmt)
                return ok, f"Typed {fmt}"
            import pyperclip

            with self.clipboard_history.paused():
                pyperclip.copy(fmt)
            self._ask_card_open = True
            self.answer_card_requested.emit(ans)
            self.tts.speak(fmt)
            return True, f"= {fmt}"

        if first.type == ActionType.TERMINAL_CMD:
            req = str(first.args.get("request", "")).strip()
            ok, md = CommandRunner.run_with_gate(
                req, confirm_fn=self._request_confirmation, smart_router=self.smart_router
            )
            if md.startswith("### PowerShell"):
                self._ask_card_open = True
                self.answer_card_requested.emit(md)
                return ok, "Command finished"
            return ok, md

        if first.type == ActionType.TTS_TOGGLE:
            enabled = bool(first.args.get("enabled", False))
            self.config.tts.enabled = enabled
            self.config.save()
            self.tts.enabled = enabled
            if not enabled:
                self.tts.stop()
            return True, "Voice replies ON" if enabled else "Quiet mode ON"

        if first.type == ActionType.TTS_STOP:
            self.tts.stop()
            return True, "Stopped speaking"

        if first.type == ActionType.CLEAR_CHAT:
            self.smart_router.clear_conversation()
            return True, "Cleared conversation memory"

        if first.type == ActionType.FILE_FIND:
            q = str(first.args.get("query", "")).strip()
            matches = self.file_finder.search(q, limit=8)
            if not matches:
                return False, f"No files found for '{q}'"
            md = f"### Files matching `{q}`\n" + "\n".join(f"- `{p}`" for p in matches)
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, f"Found {len(matches)} files"

        if first.type == ActionType.FILE_OPEN:
            special = first.args.get("special")
            if special == "latest_download":
                p = self.file_finder.get_latest_download()
            elif special == "latest_screenshot":
                p = self.file_finder.get_latest_screenshot()
            else:
                matches = self.file_finder.search(str(first.args.get("query", "")), limit=1)
                p = matches[0] if matches else None
            if p is None:
                return False, "No matching file found"
            return self.file_finder.launch_path(p)

        if first.type == ActionType.MAP_BOOKMARK:
            name = str(first.args.get("name", "")).strip().lower()
            dom = str(first.args.get("domain", "")).strip()
            url = dom if dom.startswith(("http://", "https://")) else f"https://{dom}"
            if name and dom:
                self.config.custom_bookmarks[name] = url
                self.config.save()
                self.smart_router.site_resolver.update_bookmarks(self.config.custom_bookmarks)
                return True, f"Mapped '{name}' → {url}"
            return False, "Invalid bookmark mapping"

        # --- v5.0 Suit OS: Personas, Protocols, Screen Watch, HUD Styles ---
        if first.type == ActionType.SWITCH_PERSONA:
            p = str(first.args.get("persona", "karen"))
            greeting = self.persona_engine.switch_persona(p)
            self.config.persona.active_persona = self.persona_engine.active_persona  # type: ignore[assignment]
            self.config.tts.kokoro_voice = PERSONA_DEFAULT_VOICES.get(p, "af_bella")
            self.config.save()
            self.tts.kokoro_voice = self.config.tts.kokoro_voice
            self.screen_watcher.persona = self.persona_engine.active_persona
            self.persona_changed.emit(self.persona_engine.active_persona)
            self._emit_suit_reaction(greeting, source="user_command")
            return True, f"Persona: {self.persona_engine.active_persona.title()}"

        if first.type == ActionType.SUIT_PROTOCOL:
            proto = str(first.args.get("protocol", ""))
            if proto == "training_wheels":
                ok, msg = self.suit_protocols.activate_training_wheels(self.system_controls, self.timer_manager)
                self.screen_watcher.training_wheels_active = True
                self.instant_kill_changed.emit(False)
                self._emit_suit_reaction(msg, source="user_command")
                return ok, msg
            if proto == "deactivate_training_wheels":
                ok, msg = self.suit_protocols.deactivate_training_wheels(self.timer_manager)
                self.screen_watcher.training_wheels_active = False
                self._emit_suit_reaction(msg, source="user_command")
                return ok, msg
            if proto == "instant_kill":
                ok, msg = self.suit_protocols.activate_instant_kill(self.system_controls, hwnd=ctx.hwnd)
                self.instant_kill_changed.emit(True)
                self._emit_suit_reaction(msg, source="user_command")
                return ok, msg
            if proto == "stand_down":
                ok, msg = self.suit_protocols.stand_down(self.system_controls)
                self.screen_watcher.training_wheels_active = False
                self.instant_kill_changed.emit(False)
                self._emit_suit_reaction(msg, source="user_command")
                return ok, msg
            if proto == "run_diagnostics":
                self.scanner_sweep_requested.emit([])
                md, spoken = self.suit_protocols.run_diagnostics(
                    self.system_controls,
                    self.persona_engine.active_persona,
                    self.stt_engine.status(),
                    "Active" if self.hands_free.is_enabled else "Off",
                )
                self._ask_card_open = True
                self.answer_card_requested.emit(md)
                self._emit_suit_reaction(spoken, source="user_command")
                return True, "Diagnostics complete"

        if first.type == ActionType.SCREEN_WATCH_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.config.screen_watch.enabled = en
            self.config.save()
            if en:
                self.screen_watcher.start()
            else:
                self.screen_watcher.stop()
            return True, "Screen Watcher ON" if en else "Privacy Mode (Screen Watcher OFF)"

        if first.type == ActionType.SCREEN_REACT:
            self.scanner_sweep_requested.emit([])
            quip = self.screen_watcher.react_now(ctx.hwnd, ctx.process_name, ctx.window_title)
            if quip:
                self._emit_suit_reaction(quip, source="user_command")
                return True, quip
            return True, "Nothing unusual on screen"

        if first.type == ActionType.HUD_STYLE:
            style = str(first.args.get("style", "dynamic_island"))
            self.config.ui.hud_style = style  # type: ignore[assignment]
            self.config.save()
            self.hud_style_changed.emit(style)
            return True, f"HUD: {style.replace('_', ' ').title()}"

        # --- v5.1 GYAL Fusion: Direct Music, Media, Modular Skills, Sentry ---
        if first.type == ActionType.PLAY_MUSIC:
            q = str(first.args.get("query", "")).strip()
            ok, title = DirectMusicEngine.play(q, preferred_browser=self.config.web_agent.preferred_browser)
            if ok:
                msg = f"Cueing up {title}"
                quip = self.persona_engine.react_to_event("open_url", title, mode=self.config.mode)
                if quip:
                    self._emit_suit_reaction(f"Cueing up {title}.", source="user_command")
                return True, msg
            return False, f"Could not play {q}"

        if first.type == ActionType.NOW_PLAYING:
            info = self.media_monitor.get_now_playing()
            if not info or not info.get("title"):
                return True, "Nothing is currently playing"
            line = f"{info['title']} — {info['artist']}" if info.get("artist") else info["title"]
            self._emit_suit_reaction(f"Now playing: {line}", source="user_command")
            return True, line

        if first.type == ActionType.MEDIA_CONTROL:
            op = str(first.args.get("op", "play_pause"))
            if op == "next":
                self.media_monitor.next_track()
                return True, "Skipped track"
            if op == "previous":
                self.media_monitor.previous_track()
                return True, "Previous track"
            self.media_monitor.play_pause()
            return True, "Toggled playback"

        if first.type == ActionType.RUN_SKILL:
            sk_name = str(first.args.get("name", ""))
            q = str(first.args.get("query", ""))
            ok, msg = self.skill_registry.execute_with_retry(
                sk_name,
                q,
                {"process_name": ctx.process_name, "window_title": ctx.window_title},
            )
            if not ok:
                skill_meta = next((s for s in self.skill_registry.list_skills() if s.name == sk_name), None)
                if skill_meta is not None and skill_meta.path.exists():
                    rep_ok, rep_msg = repair_failed_skill(
                        skill_meta.path,
                        traceback_str=msg,
                        query=q,
                        smart_router=self.smart_router,
                        registry=self.skill_registry,
                        confirm_fn=self._request_confirmation,
                    )
                    if rep_ok:
                        return self.skill_registry.execute_with_retry(
                            sk_name,
                            q,
                            {"process_name": ctx.process_name, "window_title": ctx.window_title},
                        )
                    return False, rep_msg
            return ok, msg

        if first.type == ActionType.SYNTHESIZE_SKILL:
            desc = str(first.args.get("description", ""))
            return synthesize_and_save_with_gate(
                desc,
                smart_router=self.smart_router,
                registry=self.skill_registry,
                confirm_fn=self._request_confirmation,
            )

        if first.type == ActionType.RELOAD_SKILLS:
            cnt = self.skill_registry.reload_skills()
            return True, f"Reloaded {cnt} skills"

        if first.type == ActionType.LIST_SKILLS:
            skills = self.skill_registry.list_skills()
            if not skills:
                return True, "No custom skills loaded"
            md = "### Loaded Modular Skills\n" + "\n".join(
                f"- **{s.name}**: {s.description}" for s in skills
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, f"{len(skills)} skills active"

        if first.type == ActionType.SENTRY_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.config.sentry.enabled = en
            self.config.save()
            if en:
                self.sentry.start()
            else:
                self.sentry.stop()
            return True, "Suit Sentry ON" if en else "Suit Sentry OFF"

        # --- v6.0 Self-Evolving J.A.R.V.I.S. Edition ---
        if first.type == ActionType.WORKSHOP_MODE_ON:
            self.hands_free.set_workshop_mode(True)
            self.workshop_mode_changed.emit(True)
            self.soundscapes.play("workshop_enter", persona=self.config.persona.active_persona)
            self._emit_suit_reaction("Workshop mode live. I'm right here with you.", source="user_command")
            return True, "Workshop Mode LIVE"

        if first.type == ActionType.WORKSHOP_MODE_OFF:
            self.hands_free.set_workshop_mode(False)
            self.workshop_mode_changed.emit(False)
            self.soundscapes.play("workshop_exit", persona=self.config.persona.active_persona)
            return True, "Workshop Mode standing by"

        if first.type == ActionType.TACTICAL_BRIEFING:
            self.soundscapes.play("scanner_sweep", persona=self.config.persona.active_persona)
            self._run_tactical_briefing()
            return True, "Tactical briefing delivered"

        if first.type == ActionType.WATCH_PROCESS:
            target = str(first.args.get("target", ""))
            ok, msg = self.process_watcher.start_watching(target_name=target)
            if ok:
                self.soundscapes.play("target_lock", persona=self.config.persona.active_persona)
            return ok, msg

        if first.type == ActionType.STOP_WATCH_PROCESS:
            self.process_watcher.stop_watching()
            return True, "Stopped watching process"

        if first.type == ActionType.RESEARCH_TOPIC:
            topic = str(first.args.get("topic", "")).strip()
            self.soundscapes.play("scanner_sweep", persona=self.config.persona.active_persona)
            res = research_and_brief(
                topic,
                smart_router=self.smart_router,
                markdown_folder=self.config.notes.markdown_folder,
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(res["card_markdown"])
            self.tts.speak(
                res["executive_brief"],
                persona=self.config.persona.active_persona,
                event_type="research",
            )
            return True, f"Research brief ready: {topic}"

        if first.type == ActionType.DEV_COPILOT:
            self.soundscapes.play("scanner_sweep", persona=self.config.persona.active_persona)
            diag = diagnose_dev_error(
                self.smart_router,
                screen_capture=ScreenCapture,
                window_title=ctx.window_title,
                clipboard_history=self.clipboard_history,
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(diag["card_markdown"])
            self.tts.speak(
                diag["root_cause"],
                persona=self.config.persona.active_persona,
                event_type="urgent",
            )
            return True, diag["root_cause"]

        if first.type == ActionType.SPLIT_WINDOWS:
            left = str(first.args.get("left", ""))
            right = str(first.args.get("right", ""))
            ok, msg = split_windows(left, right, app_launcher=self.app_launcher)
            if ok:
                self.soundscapes.play("target_lock", persona=self.config.persona.active_persona)
            return ok, msg

        if first.type == ActionType.TILE_WINDOWS:
            ok, msg = tile_top_windows()
            if ok:
                self.soundscapes.play("target_lock", persona=self.config.persona.active_persona)
            return ok, msg

        if first.type == ActionType.SPOTLIGHT_DIMMER_ON:
            self.spotlight_toggled.emit(True)
            return True, "Spotlight dimmer ON"

        if first.type == ActionType.SPOTLIGHT_DIMMER_OFF:
            self.spotlight_toggled.emit(False)
            return True, "Spotlight dimmer OFF"

        if first.type == ActionType.HARDWARE_CMD:
            dev = str(first.args.get("device", ""))
            act = str(first.args.get("action", ""))
            ok, msg = self.hardware_bridge.dispatch(self.config.bridge.devices, dev, act)
            return ok, msg

        if first.type == ActionType.CORRECTION_LEARN:
            corrected = str(first.args.get("corrected_text", "")).strip()
            info = self.learning_engine.apply_correction(corrected)
            self.soundscapes.play("evolution_learned", persona=self.config.persona.active_persona)
            self.evolution_updated.emit()
            if corrected:
                res = asyncio.run(
                    self.smart_router.route(corrected, self.config.mode, ctx)
                )
                ok, msg = self._execute_v2_actions(res.actions, ctx, corrected)
                return ok, f"Learned & executed: {msg}"
            return True, "Correction logged"

        if first.type == ActionType.COMPILE_REFLEX:
            cands = self.learning_engine.get_reflex_candidates(min_hits=1)
            if not cands:
                return True, "No repeated tasks to compile yet"
            top = cands[0]
            ok, msg = synthesize_and_save_with_gate(
                top["raw_example"],
                smart_router=self.smart_router,
                registry=self.skill_registry,
                confirm_fn=self._request_confirmation,
            )
            if ok:
                self.learning_engine.mark_pattern_compiled(top["pattern"], top["pattern"][:28])
                self.evolution_updated.emit()
            return ok, msg

        if first.type == ActionType.SHOW_EVOLUTION:
            stats = self.learning_engine.get_stats()
            cands = self.learning_engine.get_reflex_candidates(min_hits=3)
            lines = [
                "### Self-Evolution Status",
                f"- **Learned Corrections / Aliases**: {stats['aliases']}",
                f"- **Reflex Candidates (>=3 runs)**: {len(cands)}",
            ]
            for c in cands[:5]:
                lines.append(f"  - `{c['raw_example']}` ({c['hit_count']}x, avg {c['avg_latency_ms']}ms)")
            self._ask_card_open = True
            self.answer_card_requested.emit("\n".join(lines))
            return True, "Displayed evolution suggestions"

        if first.type == ActionType.SLEEP_CYCLE:
            rep = self.learning_engine.run_sleep_cycle(self.notes_vault)
            self.evolution_updated.emit()
            self.soundscapes.play("evolution_learned", persona=self.config.persona.active_persona)
            return True, rep["summary"]

        # --- v7.0 Omni-Sensory & MCP Edition ---
        if first.type == ActionType.SYSTEM_AUDIO_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.config.system_audio.enabled = en
            self.config.save()
            ok = self.system_audio.start() if en else (self.system_audio.stop() or True)
            return ok, "System Audio Ears ON" if en else "System Audio Ears OFF"

        if first.type == ActionType.SYSTEM_AUDIO_RECAP:
            secs = int(first.args.get("seconds", 60))
            audio = self.system_audio.get_recent_audio(seconds=secs)
            if audio.size < 16000:
                return False, "No recent system audio buffered. Turn on System Audio Ears first."
            transcript = self._transcribe_with_hybrid_fallback(audio, sample_rate=16000).strip()
            if not transcript:
                return True, "No clear speech detected in recent system audio."
            summary = asyncio.run(
                self.smart_router.summarize_text(
                    f"Summarize what was just said in the last {secs} seconds in 2 concise sentences.",
                    transcript,
                )
            )
            ans = summary or transcript
            self._ask_card_open = True
            self.answer_card_requested.emit(f"### System Audio Recap ({secs}s)\n{ans}\n\n> {transcript[:500]}")
            self.tts.speak(ans, persona=self.config.persona.active_persona, event_type="briefing")
            return True, "Recapped recent system audio"

        if first.type == ActionType.AUDIO_NOTES_START:
            ok = self.system_audio.start_audio_notes(
                self.stt_engine,
                self.notes_vault,
                on_note_appended=lambda b: self.toast_ready.emit(f"Audio note: {b[:40]}", 0.0),
            )
            return ok, "Taking timestamped audio notes" if ok else "Failed to start audio notes"

        if first.type == ActionType.AUDIO_NOTES_STOP:
            self.system_audio.stop_audio_notes()
            return True, "Stopped audio notes"

        if first.type == ActionType.MCP_RELOAD:
            states = self.mcp_hub.reload_servers()
            connected = sum(1 for s in states.values() if s.status == "connected")
            return True, f"MCP reloaded: {connected}/{len(states)} servers connected"

        if first.type == ActionType.MCP_LIST_TOOLS:
            tools = self.mcp_hub.list_tools()
            if not tools:
                return True, "No MCP tools available. Configure mcp_servers.json in Omni & MCP."
            md = "### Connected MCP Tools\n" + "\n".join(
                f"- `{t.server}.{t.name}` [{t.safety}]: {t.description[:80]}" for t in tools[:30]
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, f"{len(tools)} MCP tools available"

        if first.type == ActionType.MCP_TOOL:
            srv = str(first.args.get("server", ""))
            tool = str(first.args.get("tool", ""))
            args = dict(first.args.get("arguments") or {})
            ok, out = self.mcp_hub.call_tool(srv, tool, args, confirm_fn=self._request_confirmation)
            if ok:
                self._ask_card_open = True
                self.answer_card_requested.emit(f"### MCP: {srv}.{tool}\n{out[:2500]}")
                self.tts.speak(out[:200], persona=self.config.persona.active_persona)
            return ok, out[:120]

        if first.type == ActionType.RAG_INDEX:
            p = str(first.args.get("path", "")).strip()
            if p:
                if p not in self.config.knowledge.folders:
                    self.config.knowledge.folders.append(p)
                    self.config.save()
                res = self.knowledge_base.index_path(p)
            else:
                res = self.knowledge_base.index_folders(self.config.knowledge.folders)
            return True, f"Indexed {res['indexed_files']} files ({res['chunks_added']} chunks)"

        if first.type == ActionType.RAG_QUERY:
            q = str(first.args.get("query", "")).strip()
            folder_f = str(first.args.get("folder", "")).strip() or None
            hits = self.knowledge_base.hybrid_search(q, folder_filter=folder_f, top_k=6)
            if not hits:
                return True, f"No matching passages found for '{q}'."
            ctx_txt = "\n\n".join(f"[{h['citation']}]\n{h['chunk_text']}" for h in hits)
            ans = asyncio.run(
                self.smart_router.summarize_text(f"Answer '{q}' citing sources.", ctx_txt)
            )
            cites = "\n".join(f"- `{h['citation']}` (score {h['score']})" for h in hits)
            md = f"### Knowledge Answer: {q}\n{ans or hits[0]['chunk_text'][:400]}\n\n**Citations:**\n{cites}"
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            self.tts.speak(ans or hits[0]["chunk_text"][:160], persona=self.config.persona.active_persona)
            return True, f"Answered from {len(hits)} local passages"

        if first.type == ActionType.REWIND_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.config.rewind.enabled = en
            self.config.save()
            if en:
                self.rewind_manager.start()
            else:
                self.rewind_manager.stop()
            return True, "Screen Rewind ON" if en else "Screen Rewind OFF"

        if first.type == ActionType.REWIND_CLEAR:
            cnt = self.rewind_manager.clear_history()
            return True, f"Cleared {cnt} rewind snapshots"

        if first.type == ActionType.REWIND_QUERY:
            q = str(first.args.get("query", "")).strip()
            mins = first.args.get("minutes_ago")
            rows = self.rewind_manager.query_timeline(query=q, minutes_ago=mins, limit=5)
            if not rows:
                return True, "No matching Screen Rewind snapshots found."
            lines = ["### Screen Rewind Matches"]
            for r in rows:
                lines.append(f"- **{r['created_at'][:19]}** `{r['process_name']}` — {r['window_title'][:70]}")
            self._ask_card_open = True
            self.answer_card_requested.emit("\n".join(lines))
            top = rows[0]
            self.tts.speak(
                f"You were in {top['process_name'].replace('.exe', '')}: {top['window_title'][:60]}",
                persona=self.config.persona.active_persona,
            )
            return True, f"Found {len(rows)} rewind snapshots"

        if first.type == ActionType.GESTURES_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.config.gestures.enabled = en
            self.config.save()
            ok = self.gestures.start() if en else (self.gestures.stop() or True)
            return ok, "Air-Gestures ON" if (en and ok) else "Air-Gestures OFF"

        if first.type == ActionType.AUTOMATION_LIST:
            if not self.config.automations:
                return True, "No automations configured"
            md = "### Event Automations\n" + "\n".join(
                f"- **{'ON' if a.enabled else 'OFF'}** `{a.name}`: {a.trigger_type}={a.trigger_value} -> {a.action_type}"
                for a in self.config.automations
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, f"{len(self.config.automations)} automations"

        if first.type == ActionType.AUTOMATION_TOGGLE:
            name = str(first.args.get("name", "")).strip().lower()
            en = bool(first.args.get("enabled", True))
            for a in self.config.automations:
                if name in a.name.lower():
                    a.enabled = en
                    self.config.save()
                    return True, f"Automation '{a.name}' {'enabled' if en else 'disabled'}"
            return False, f"Automation '{name}' not found"

        if first.type == ActionType.OBS_ACTION:
            act = str(first.args.get("action", ""))
            scene = str(first.args.get("scene", ""))
            return self.obs_controller.execute_action(act, scene_name=scene)

        if first.type == ActionType.GAME_MODE_TOGGLE:
            en = bool(first.args.get("enabled", True))
            self.game_mode.set_manual_override(en)
            return True, "Game Mode ON" if en else "Game Mode OFF"

        # --- v8.0 Feature Atlas & Tactical Core ---
        if first.type == ActionType.OPEN_FEATURE_ATLAS:
            self.feature_atlas_requested.emit()
            return True, "Opened Feature Atlas"

        if first.type == ActionType.OCR_COPY_SCREEN:
            res = self.ocr_engine.capture_and_ocr()
            txt = res.get("text", "").strip()
            if not txt:
                return False, res.get("error") or "No text detected on screen"
            import pyperclip

            self.clipboard_history.pause(0.6)
            pyperclip.copy(txt)
            return True, f"Copied {len(txt)} chars via WinRT OCR"

        if first.type == ActionType.SCOUTER_TOGGLE:
            en = bool(first.args.get("enabled", True))
            if not en:
                self.detective_hide_requested.emit()
                return True, "Scouter Eyes OFF"
            res = self.ocr_engine.capture_and_ocr()
            lines = res.get("lines") or []
            if not lines:
                return False, res.get("error") or "No OCR text lines detected"
            self.scouter_requested.emit(lines)
            return True, f"Scouter Eyes locked {len(lines)} text lines"

        if first.type == ActionType.DETECTIVE_VISION:
            import mss
            from PIL import Image
            import psutil
            from PySide6.QtGui import QCursor

            pos = QCursor.pos()
            hex_color = "#000000"
            try:
                with mss.mss() as sct:
                    shot = sct.grab({"left": pos.x(), "top": pos.y(), "width": 1, "height": 1})
                    im = Image.frombytes("RGB", shot.size, shot.rgb)
                    r, g, b = im.getpixel((0, 0))
                    hex_color = f"#{r:02X}{g:02X}{b:02X}"
            except Exception:
                pass
            conns: list[str] = []
            pid = get_target_pid(ctx.hwnd)
            if pid:
                try:
                    for c in psutil.Process(pid).net_connections(kind="inet")[:8]:
                        if c.raddr:
                            conns.append(f"{c.raddr.ip}:{c.raddr.port}")
                except Exception:
                    pass
            self.detective_requested.emit(ctx.nodes, hex_color, conns)
            return True, "Detective Vision active"

        if first.type == ActionType.ENHANCE_LOUPE:
            import mss
            from PIL import Image
            from PySide6.QtGui import QCursor

            pos = QCursor.pos()
            region = (max(0, pos.x() - 65), max(0, pos.y() - 65), 130, 130)
            with mss.mss() as sct:
                shot = sct.grab({"left": region[0], "top": region[1], "width": region[2], "height": region[3]})
                crop = Image.frombytes("RGB", shot.size, shot.rgb)
            ocr_res = self.ocr_engine.extract_from_pil(crop)
            self.enhance_requested.emit(crop, ocr_res.get("text", ""), pos)
            return True, "Enhance! Loupe active"

        if first.type == ActionType.CLIPBOARD_PIPE:
            return run_clipboard_pipeline(
                str(first.args.get("op", "format_json")),
                clipboard_history=self.clipboard_history,
            )

        if first.type == ActionType.DOWNLOADS_SORT:
            return sort_downloads()

        if first.type == ActionType.DOWNLOADS_UNDO:
            return undo_downloads_sort()

        if first.type == ActionType.FILE_TOOLKIT:
            op = str(first.args.get("op", ""))
            fpath = str(first.args.get("path", "")).strip()
            if not fpath:
                import pyperclip

                fpath = (pyperclip.paste() or "").strip().strip('"')
            if op == "compress_pdf":
                return compress_pdf(fpath)
            if op == "to_webp":
                return convert_image_to_webp(fpath)
            if op == "extract_audio":
                return extract_audio_from_video(fpath)
            return False, f"Unknown file toolkit op: {op}"

        if first.type == ActionType.HOLOCRON_DROP:
            import pyperclip
            from pathlib import Path
            from vibes.bridge.server import get_lan_ip

            if not self.lan_bridge.is_running:
                self.lan_bridge.start()
            clip = (pyperclip.paste() or "").strip().strip('"')
            p = Path(clip) if clip and len(clip) < 260 else None
            if p is not None and p.is_file():
                drop = self.drop_manager.create_drop(file_path=p, ttl_sec=300.0, max_downloads=1)
            else:
                drop = self.drop_manager.create_drop(text_content=clip or "Empty Holocron", ttl_sec=300.0, max_downloads=1)
            url = f"http://{get_lan_ip()}:{self.config.bridge.port}/api/drop/{drop.drop_id}"
            qr_img = self.drop_manager.generate_qr_pil(url)
            self.holocron_qr_requested.emit(qr_img, url, 300)
            return True, f"Holocron QR ready ({drop.filename})"

        if first.type == ActionType.WORKSPACE_SAVE:
            name = str(first.args.get("name", "baseline"))
            snap = self.workspaces.save_workspace(name)
            return True, f"Saved workspace '{name}' ({len(snap)} windows)"

        if first.type == ActionType.WORKSPACE_LOAD:
            return self.workspaces.load_workspace(str(first.args.get("name", "baseline")))

        if first.type == ActionType.WORKSPACE_PRUNE:
            return self.workspaces.prune_branch()

        if first.type == ActionType.MACRO_RECORD_START:
            ok = self.macro_recorder.start_recording()
            if ok:
                self.theme_changed.emit("iron_spider")
            return ok, "Sharingan Macro Recording active" if ok else "Macro recorder failed"

        if first.type == ActionType.MACRO_RECORD_STOP:
            steps = self.macro_recorder.stop_recording()
            self.theme_changed.emit(self.config.ui.theme)
            return save_macro_with_gate(
                str(first.args.get("name", "custom_macro")),
                steps,
                registry=self.skill_registry,
                confirm_fn=self._request_confirmation,
            )

        if first.type == ActionType.TIMESTONE_GUARD:
            fld = str(first.args.get("folder", "")).strip()
            if fld:
                self.time_stone.add_folder(fld)
                if fld not in self.config.time_stone.folders:
                    self.config.time_stone.folders.append(fld)
                    self.config.save()
                self.time_stone.start()
                cnt = self.time_stone.scan_once([fld])
                return True, f"Time Stone guarding {fld} ({cnt} snapshots)"
            return True, f"Time Stone guarding {len(self.time_stone.folders)} folder(s)"

        if first.type == ActionType.TIMESTONE_REWIND:
            fname = str(first.args.get("filename", "")).strip()
            vers = self.time_stone.list_versions(fname, limit=6)
            if not vers:
                return True, f"No Time Stone snapshots found for '{fname or 'any file'}'"
            if fname and len(vers) >= 2:
                return self.time_stone.restore_version(vers[1]["id"])
            md = "### Time Stone Snapshots\n" + "\n".join(
                f"- **#{v['id']}** `{v['file_name']}` ({v['saved_at'][:19]}): {v['diff_summary'][:80]}"
                for v in vers
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, f"Listed {len(vers)} Time Stone snapshots"

        if first.type == ActionType.PROCESS_OP:
            op = str(first.args.get("op", "ping"))
            pid = get_target_pid(ctx.hwnd)
            if op == "resume":
                return self.process_ops.resume_pid(None)
            if not pid:
                return False, "No foreground process found"
            if op == "freeze":
                return self.process_ops.freeze_pid(pid)
            if op == "overclock":
                return self.process_ops.overclock_pid(pid)
            if op == "kill":
                return self.process_ops.kill_pid(pid, confirm_fn=self._request_confirmation)
            if op == "ping":
                ok, md = self.process_ops.ping_pid(pid)
                if ok:
                    self._ask_card_open = True
                    self.answer_card_requested.emit(md)
                return ok, "Displayed process telemetry" if ok else md
            return False, f"Unknown process op: {op}"

        if first.type == ActionType.DEATH_NOTE_ADD:
            return self.death_note.add_entry(
                str(first.args.get("app", "")),
                float(first.args.get("minutes", 5)),
            )

        if first.type == ActionType.DEATH_NOTE_SPARE:
            return self.death_note.spare(str(first.args.get("app", "")))

        if first.type == ActionType.GHOST_PROTOCOL_TOGGLE:
            en = bool(first.args.get("enabled", True))
            return self.ghost_protocol.engage(self) if en else self.ghost_protocol.disengage(self)

        if first.type == ActionType.PLAYBOOK_RUN:
            pname = str(first.args.get("name", "valencia")).lower()
            pb = next((p for p in self.config.playbooks if p.name.lower() == pname), None)
            if pb is None:
                return False, f"Playbook '{pname}' not configured"
            return execute_playbook(pb, self)

        # --- v8.1 Cinema OS & Anime Intelligence ---
        if first.type == ActionType.SWARM_LAUNCH:
            mission = str(first.args.get("mission", "")).strip()
            self.swarm_started.emit()
            try:
                res = self.house_party.run(
                    mission,
                    knowledge_base=self.knowledge_base,
                    smart_router=self.smart_router,
                    pinned_repos=self.config.suit_sense.pinned_repos,
                    on_progress=self.swarm_progress.emit,
                )
            finally:
                self.swarm_finished.emit()
            self._ask_card_open = True
            self.answer_card_requested.emit(res["card_markdown"])
            self.tts.speak(res["executive_brief"], persona=self.config.persona.active_persona)
            return True, f"House Party complete: {mission}"

        if first.type == ActionType.TARS_DIAL_SET:
            dial = str(first.args.get("dial", "humor")).lower()
            val = clamp_dial(int(first.args.get("value", 75)))
            setattr(self.config.persona.dials, dial, val)
            if dial == "humor":
                self.persona_engine.set_humor_dial(val)
            self.config.save()
            self.meter_ready.emit(f"TARS {dial.title()}", val, "#38BDF8")
            return True, f"__METER__TARS {dial.title()} {val}%"

        if first.type == ActionType.TARS_DIAL_STATUS:
            self._ask_card_open = True
            self.answer_card_requested.emit(dial_status_markdown(self.config.persona.dials))
            return True, "Displayed TARS dials"

        if first.type == ActionType.CARTRIDGE_LIST:
            md = self.cartridge_manager.list_markdown(
                self.config.cartridges,
                self.cartridge_manager.active_name,
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            return True, "Listed skill cartridges"

        if first.type == ActionType.CARTRIDGE_LOAD:
            cname = str(first.args.get("name", "")).strip()
            if not cname:
                msg = self.cartridge_manager.unload()
                self.theme_changed.emit(self.config.ui.theme)
                return True, msg
            ok, cart, msg = self.cartridge_manager.load(cname, self.config.cartridges)
            if ok and cart is not None:
                self.config.active_cartridge = cart.name
                self.config.save()
                if cart.preferred_theme:
                    self.theme_changed.emit(cart.preferred_theme)
                self.speech_bubble_requested.emit(f"CARTRIDGE: {cart.name.upper()}")
            return ok, msg

        if first.type == ActionType.COUNCIL_DEBATE:
            q = str(first.args.get("question", "")).strip()
            debate = self.multiverse_council.generate(q, smart_router=self.smart_router)
            self.council_debate_requested.emit(q, debate)
            self._executor.submit(
                self.multiverse_council.speak_sequence,
                debate,
                self.tts,
                self._cancel_event,
            )
            return True, "Multiverse Council convened"

        if first.type == ActionType.MIND_PALACE_OPEN:
            self.mind_palace_requested.emit()
            return True, "Opened Mind Palace"

        if first.type == ActionType.MIND_PALACE_CONNECT:
            from vibes.ui.mind_palace import build_mind_palace_graph, connect_the_dots

            a = str(first.args.get("a", ""))
            b = str(first.args.get("b", ""))
            nodes, edges = build_mind_palace_graph(
                notes_vault=self.notes_vault,
                knowledge_base=self.knowledge_base,
                learning_engine=self.learning_engine,
            )
            path = connect_the_dots(a, b, nodes, edges)
            if not path:
                return True, f"No semantic link found between '{a}' and '{b}'."
            chain = " → ".join(n["label"] for n in path)
            self._ask_card_open = True
            self.answer_card_requested.emit(f"### Mind Palace Connection\n`{chain}`")
            return True, f"Connected {a} to {b}"

        if first.type == ActionType.EPISODE_RECALL:
            threads = self.episodic_memory.recall_open_threads(exclude_today=False, limit=5)
            if not threads:
                return True, "No open work threads recorded yet."
            md = "### Open Work Threads\n" + "\n".join(
                f"- **{t['topic']}** ({t['last_seen_date']}): {t['summary']}" for t in threads
            )
            self._ask_card_open = True
            self.answer_card_requested.emit(md)
            self.tts.speak(f"We still have {threads[0]['topic']} open.", persona=self.config.persona.active_persona)
            return True, f"Recalled {len(threads)} open thread(s)"

        if first.type == ActionType.DOMAIN_EXPAND:
            dname = str(first.args.get("name", "infinite void"))
            color = "#F43F5E" if "shrine" in dname.lower() else "#38BDF8"
            self.domain_shockwave_requested.emit(color)
            return self.domain_manager.expand(dname, theme_cb=self.theme_changed.emit)

        if first.type == ActionType.DOMAIN_COLLAPSE:
            return self.domain_manager.collapse(
                restore_theme=self.config.ui.theme,
                theme_cb=self.theme_changed.emit,
            )

        if first.type == ActionType.PRECOG_ACCEPT:
            act = self.precog_engine.pending_action
            if not act:
                return True, "No pending Precog suggestion."
            self.execute_text_command(act)
            return True, f"Precog executing: {act}"

        if first.type == ActionType.KICK_SNOOZE:
            return True, self.the_kick.snooze(5.0)

        if first.type == ActionType.PROACTIVE_SPEECH_SET:
            mode = str(first.args.get("mode", "visual_only"))
            if mode not in ("off", "visual_only", "voice"):
                mode = "visual_only"
            self.config.speech.proactive_speech_mode = mode  # type: ignore[assignment]
            self.config.save()
            labels = {
                "off": "Silent mode (proactive speech OFF)",
                "visual_only": "Quiet mode (visual Dynamic Island banners only)",
                "voice": "Proactive voice ON",
            }
            self.island_banner_requested.emit("Speech Policy", labels[mode], "#38BDF8", "🔇" if mode != "voice" else "🔊", 3000)
            return True, labels[mode]

        ok, msg = self.action_executor.execute_plan(actions, context=ctx, cancel_event=self._cancel_event)
        if ok and any(a.type == ActionType.TYPE for a in actions):
            typed_texts = [str(a.args.get("text", "")) for a in actions if a.type == ActionType.TYPE]
            self._last_injection_hwnd = ctx.hwnd
            self._last_injection_text = " ".join(typed_texts)
            self._last_injection_ts = time.monotonic()
        return ok, msg

    def _run_pipeline(
        self,
        audio,
        from_hands_free: bool = False,
        was_follow_up: bool = False,
    ) -> None:
        acquired = self._pipeline_lock.acquire(blocking=False)
        if not acquired:
            logger.warning("[PIPE] Pipeline already busy; returning to IDLE.")
            self.state_changed.emit(PillState.IDLE.value)
            return

        t_total_start = time.perf_counter()
        raw_transcript = ""
        ctx = WindowContext()

        try:
            ctx = self._captured_context or self.inspector.capture(
                include_tree=self.config.mode != VibesMode.DICTATE
            )
            if self._cancel_event.is_set():
                return

            # 1. STT
            t_stt = time.perf_counter()
            raw_transcript = self._transcribe_with_hybrid_fallback(audio, sample_rate=16000)
            stt_ms = (time.perf_counter() - t_stt) * 1000.0
            logger.info('[PIPE] STT transcript="%s" (%.1fms)', raw_transcript, stt_ms)
            self.stt_status_changed.emit(self.stt_engine.status())

            if not raw_transcript or self._cancel_event.is_set():
                logger.info("[PIPE] Empty transcript or cancelled; returning to idle.")
                return

            if was_follow_up and raw_transcript.strip().lower().rstrip(".!?") in ("thanks", "thank you", "done", "never mind", "nevermind"):
                logger.info("[PIPE] Follow-up ended by user phrase: %s", raw_transcript)
                return

            # 2. Optional Vision / Selected-Text Context Capture
            screenshot_b64: str | None = None
            selected_text: str | None = None
            use_local_vlm_ask = (
                is_ask_screen_trigger(raw_transcript)
                and bool(self.config.screen_watch.local_vlm_url.strip())
                and bool(self.config.screen_watch.local_vlm_model.strip())
            )
            if is_ask_screen_trigger(raw_transcript) and not use_local_vlm_ask:
                screenshot_b64, sw, sh = ScreenCapture.capture_active_window(ctx.hwnd, max_width=1280, quality=80)
                logger.info("[PIPE] Captured screen %dx%d for Ask Screen", sw, sh)
            elif (not self._hints_active) and (ctx.is_input_focused or is_rewrite_trigger(raw_transcript)):
                if is_rewrite_trigger(raw_transcript):
                    selected_text = self.text_injector.capture_selected_text()
                    if selected_text:
                        logger.info("[PIPE] Captured %d chars of selected text for Magic Rewrite", len(selected_text))

            # 3. Router (FastPath <30ms -> SmartRouter async)
            t_router = time.perf_counter()
            if use_local_vlm_ask:
                from vibes.models import RouterResult

                result = RouterResult(
                    intent=RouterIntent.ASK_SCREEN,
                    actions=[ActionStep(type=ActionType.ASK_SCREEN, args={"question": raw_transcript})],
                    source="local_vlm",
                )
            else:
                result = asyncio.run(
                    self.smart_router.route(
                        raw_transcript,
                        self.config.mode,
                        ctx,
                        hints_active=self._hints_active,
                        clipboard_active=self._clipboard_active,
                        selected_text=selected_text,
                        screenshot_b64=screenshot_b64,
                    )
                )
            router_ms = (time.perf_counter() - t_router) * 1000.0
            router_label = "FastPath" if result.source == "fast_path" else f"SmartRouter({result.source})"
            logger.info(
                "[PIPE] Routed via %s -> intent=%s (%.1fms)",
                router_label,
                result.intent.value,
                router_ms,
            )

            if self._cancel_event.is_set():
                return

            # 4. Execute actions
            self.state_changed.emit(PillState.EXECUTING.value)
            t_act = time.perf_counter()
            ok, summary = self._execute_v2_actions(
                result.actions,
                ctx,
                raw_transcript,
                had_screenshot=bool(screenshot_b64),
            )
            action_ms = (time.perf_counter() - t_act) * 1000.0
            total_ms = (time.perf_counter() - t_total_start) * 1000.0
            logger.info("[PIPE] Executed action(s) / injected text: %s (%.1fms)", summary, action_ms)
            logger.info(
                "[PIPE] Total turn latency=%.1fms (stt=%.1fms, route=%.1fms, exec=%.1fms)",
                total_ms,
                stt_ms,
                router_ms,
                action_ms,
            )

            if not (result.actions and result.actions[0].type == ActionType.CORRECTION_LEARN):
                reflex_sug = self.learning_engine.record_turn(
                    raw_transcript,
                    summary,
                    latency_ms=total_ms,
                    source=result.source,
                )
                if reflex_sug is not None:
                    self.evolution_updated.emit()
                    self._emit_suit_reaction(
                        "You've run that sequence three times — want me to compile it into an instant local skill? Say 'compile my last task'."
                    )

            if result.intent in (RouterIntent.DICTATE, RouterIntent.REWRITE) and result.cleaned_text:
                toast_msg = f"{raw_transcript} → {result.cleaned_text}"
                self.toast_ready.emit(toast_msg, round(total_ms, 1))
            elif not summary.startswith("__METER__"):
                toast_msg = summary if ok else f"Failed: {summary}"
                self.toast_ready.emit(toast_msg, round(total_ms, 1))

            record = InvocationRecord(
                mode=self.config.mode,
                process_name=ctx.process_name,
                window_title=ctx.window_title,
                is_input_focused=ctx.is_input_focused,
                uia_nodes=ctx.nodes,
                raw_transcript=raw_transcript,
                cleaned_text=result.cleaned_text,
                actions=result.actions,
                router_source=result.source,
                latency=LatencyBreakdown(
                    stt_ms=round(stt_ms, 1),
                    router_ms=round(router_ms, 1),
                    action_ms=round(action_ms, 1),
                    total_ms=round(total_ms, 1),
                ),
                error=None if ok else summary,
            )
            self.latency_profiler.record(
                stt_ms=stt_ms,
                router_ms=router_ms,
                action_ms=action_ms,
                total_ms=total_ms,
                route_source=result.source,
            )
            self.invocation_recorded.emit(record)

        except Exception as exc:
            logger.exception("[PIPE] Pipeline error: %s", exc)
            self.audio_cues.play_error()
            total_ms = (time.perf_counter() - t_total_start) * 1000.0
            short_err = str(exc).splitlines()[0][:64] or type(exc).__name__
            self.toast_ready.emit(f"Error: {short_err}", round(total_ms, 1))
            self.invocation_recorded.emit(
                InvocationRecord(
                    mode=self.config.mode,
                    process_name=ctx.process_name,
                    window_title=ctx.window_title,
                    is_input_focused=ctx.is_input_focused,
                    raw_transcript=raw_transcript,
                    error=str(exc),
                )
            )
        finally:
            self._pipeline_lock.release()
            self.state_changed.emit(PillState.IDLE.value)
            if from_hands_free and self.hands_free.is_enabled and not self._cancel_event.is_set():
                self.hands_free.open_follow_up_window()
