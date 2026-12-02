"""Main entry point for Vibes desktop voice assistant."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
if not os.environ.get("HF_HOME") and Path(r"D:\AI_Models\huggingface").exists():
    os.environ["HF_HOME"] = r"D:\AI_Models\huggingface"

import ctypes
from ctypes import wintypes
import logging
import sys

from PySide6.QtWidgets import QApplication

from vibes.config import VibesConfig, setup_logging
from vibes.models import VibesMode
from vibes.orchestrator import VibesOrchestrator
from vibes.overlay.agent_hud import AgentMissionHud, CommandConfirmCard
from vibes.overlay.answer_card import AskScreenCard
from vibes.overlay.caption_bar import CaptionBarWindow
from vibes.overlay.clipboard_card import ClipboardVaultCard
from vibes.overlay.command_palette import CommandPaletteIndex, CommandPaletteWindow
from vibes.overlay.council_card import CouncilCardWindow
from vibes.overlay.detective_overlay import DetectiveOverlay
from vibes.overlay.file_shelf import extract_dropped_file_preview
from vibes.overlay.hint_overlay import HintOverlayWindow
from vibes.overlay.liquid_island import LiquidIslandController
from vibes.overlay.pill_window import VibesPillWindow
from vibes.overlay.quick_chat import QuickChatPopover
from vibes.overlay.qr_popup import QrPopupWindow
from vibes.overlay.radial_menu import RadialMenuWindow
from vibes.overlay.reticle_overlay import ReticleOverlayWindow
from vibes.overlay.snip_overlay import SnipOverlayWindow
from vibes.overlay.spotlight_overlay import SpotlightOverlay
from vibes.overlay.sticky_pin import StickyPinManager
from vibes.overlay.suit_orb import SuitOrbWindow
from vibes.overlay.swarm_dock import SwarmDockWindow
from vibes.overlay.telemetry_strip import TelemetryStripWindow
from vibes.overlay.tray_icon import VibesTrayIcon
from vibes.persona.domain import DomainShockwaveOverlay
from vibes.ui.control_center import ControlCenterWindow
from vibes.ui.mind_palace import MindPalaceWindow
from vibes.ui.themes import get_theme

logger = logging.getLogger("vibes.main")

ERROR_ALREADY_EXISTS = 183
MUTEX_NAME = "Global\\VibesVoiceAssistantSingleInstance"


class SingleInstanceGuard:
    """Win32 named-mutex guard preventing duplicate Vibes instances."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = name
        self.handle: int | None = None
        self.already_running = False

    def acquire(self) -> bool:
        if sys.platform != "win32":
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, self.name)
        err = ctypes.get_last_error()
        if err == ERROR_ALREADY_EXISTS:
            if handle:
                kernel32.CloseHandle(handle)
            self.already_running = True
            return False
        self.handle = handle
        self.already_running = False
        return True

    def release(self) -> None:
        if sys.platform != "win32" or not self.handle:
            return
        try:
            ctypes.windll.kernel32.CloseHandle(self.handle)
        finally:
            self.handle = None


def main() -> int:
    setup_logging()
    guard = SingleInstanceGuard()
    if not guard.acquire():
        logger.info("Vibes is already running; exiting duplicate instance.")
        return 0

    try:
        config = VibesConfig.load()

        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        app.setApplicationName("Vibes")

        orchestrator = VibesOrchestrator(config)
        pill = VibesPillWindow(
            initial_x=config.overlay.pill_x,
            initial_y=config.overlay.pill_y,
            hud_style=config.ui.hud_style,
        )
        pill.set_mode(config.mode.value)
        pill.set_theme(config.ui.theme)

        liquid_island = LiquidIslandController(
            hover_expand_enabled=config.ui.island_hover_expand,
            file_shelf_enabled=config.ui.island_file_shelf,
        )
        liquid_island.set_quiet_indicator(config.speech.proactive_speech_mode != "voice")
        liquid_island.set_persona(config.persona.active_persona, get_theme(config.ui.theme).accent)
        caption_bar = CaptionBarWindow()
        snip_overlay = SnipOverlayWindow(accent_hex=get_theme(config.ui.theme).accent)
        sticky_pins = StickyPinManager()
        palette_index = CommandPaletteIndex()
        command_palette = CommandPaletteWindow(
            search_provider=lambda q: palette_index.search(
                query=q,
                feature_catalog=orchestrator.feature_catalog,
                app_launcher=orchestrator.app_launcher,
                notes_vault=orchestrator.notes_vault,
                workspaces=orchestrator.workspaces,
                clipboard_history=orchestrator.clipboard_history,
            )
        )
        snip_mode = {"kind": "solve"}  # "solve" | "pin"

        suit_orb = SuitOrbWindow(
            initial_x=config.overlay.pill_x,
            initial_y=config.overlay.pill_y,
        )
        suit_orb.set_mode(config.mode.value)
        suit_orb.set_theme(config.ui.theme)

        control_center = ControlCenterWindow(config, skill_registry=orchestrator.skill_registry)
        tray = VibesTrayIcon(current_mode=config.mode, pill_visible=config.overlay.enabled)
        hint_overlay = HintOverlayWindow()
        answer_card = AskScreenCard()
        clipboard_card = ClipboardVaultCard()
        mission_hud = AgentMissionHud()
        confirm_card = CommandConfirmCard()
        reticle_overlay = ReticleOverlayWindow()
        spotlight_overlay = SpotlightOverlay(opacity=config.ui.spotlight_opacity)
        detective_overlay = DetectiveOverlay()
        qr_popup = QrPopupWindow()
        swarm_dock = SwarmDockWindow()
        council_card = CouncilCardWindow(on_abort_speech=orchestrator.tts.stop)
        mind_palace = MindPalaceWindow()
        domain_shockwave = DomainShockwaveOverlay()
        telemetry_strip = TelemetryStripWindow()
        telemetry_strip.set_persona(config.persona.active_persona)
        telemetry_strip.set_accent(get_theme(config.ui.theme).accent)
        radial_menu = RadialMenuWindow()
        radial_menu.set_accent(get_theme(config.ui.theme).accent)

        # Wire Orchestrator -> Pill / Control Center / Tray / Overlays
        orchestrator.state_changed.connect(pill.set_state)
        orchestrator.state_changed.connect(liquid_island.set_state)
        orchestrator.state_changed.connect(suit_orb.set_state)
        orchestrator.mode_changed.connect(pill.set_mode)
        orchestrator.mode_changed.connect(suit_orb.set_mode)
        orchestrator.mode_changed.connect(tray.set_mode_checked)
        orchestrator.rms_updated.connect(pill.update_rms)
        orchestrator.rms_updated.connect(liquid_island.update_rms)
        orchestrator.rms_updated.connect(suit_orb.update_rms)
        orchestrator.rms_updated.connect(control_center.update_mic_level)
        orchestrator.toast_ready.connect(pill.show_toast)
        orchestrator.toast_ready.connect(
            lambda msg, _ms: liquid_island.show_island_banner("Vibes", msg, duration_ms=2600)
            if orchestrator.config.ui.hud_style == "dynamic_island" and msg
            else None
        )
        orchestrator.island_banner_requested.connect(liquid_island.show_island_banner)
        orchestrator.media_monitor.artwork_ready.connect(liquid_island.set_artwork)
        orchestrator.media_monitor.timeline_updated.connect(liquid_island.set_timeline)
        orchestrator.now_playing_changed.connect(liquid_island.set_now_playing)
        orchestrator.timer_tick.connect(liquid_island.set_timer_text)
        orchestrator.workshop_mode_changed.connect(liquid_island.set_workshop_live)
        orchestrator.meter_ready.connect(pill.show_meter)
        orchestrator.timer_tick.connect(pill.set_timer_text)
        orchestrator.timer_tick.connect(suit_orb.set_timer_text)
        orchestrator.timer_tick.connect(telemetry_strip.set_timer_text)
        orchestrator.speech_bubble_requested.connect(pill.show_speech_bubble)
        orchestrator.reticle_flash_requested.connect(reticle_overlay.flash_target)
        orchestrator.scanner_sweep_requested.connect(
            lambda b: reticle_overlay.run_scanner_sweep(b or None, get_theme(orchestrator.config.ui.theme).accent)
        )
        orchestrator.persona_changed.connect(telemetry_strip.set_persona)
        orchestrator.persona_changed.connect(
            lambda p: liquid_island.set_persona(p, get_theme(orchestrator.config.ui.theme).accent)
        )
        def _start_snip_solve() -> None:
            snip_mode["kind"] = "solve"
            snip_overlay.start_snip()

        def _start_pin_region() -> None:
            snip_mode["kind"] = "pin"
            snip_overlay.start_snip()

        def _on_snip_captured(png_bytes: bytes) -> None:
            if snip_mode["kind"] == "pin":
                sticky_pins.create_pin(png_bytes)
                liquid_island.show_island_banner("Sticky Pin", "Region pinned on top (scroll for opacity)", "#38BDF8", "📌", 2400)
            else:
                orchestrator.solve_snip_bytes(png_bytes)

        orchestrator.snip_requested.connect(_start_snip_solve)
        orchestrator.pin_region_requested.connect(_start_pin_region)
        snip_overlay.snip_captured.connect(_on_snip_captured)
        orchestrator.command_palette_requested.connect(command_palette.open_palette)
        orchestrator.clipboard_action_chip_requested.connect(liquid_island.show_clipboard_action_chip)

        def _on_palette_item(item) -> None:
            if item.action_type == "command":
                orchestrator.execute_text_command(item.payload)
            elif item.action_type == "open_app":
                orchestrator.execute_text_command(f"open {item.payload}")
            elif item.action_type == "workspace_load":
                orchestrator.execute_text_command(f"load workspace {item.payload}")
            elif item.action_type in ("paste", "copy_note"):
                import pyperclip

                orchestrator.clipboard_history.pause(0.5)
                pyperclip.copy(item.payload)
                liquid_island.show_island_banner("Copied", item.title, "#38BDF8", "📋", 2000)

        command_palette.item_activated.connect(_on_palette_item)

        def _on_clip_chip_action(cmd: str) -> None:
            if cmd.startswith("open_url:"):
                from vibes.models import ActionStep, ActionType

                url = cmd.split("open_url:", 1)[1]
                orchestrator.action_executor.execute_step(ActionStep(type=ActionType.OPEN_URL, args={"url": url}))
            else:
                orchestrator.execute_text_command(cmd)

        liquid_island.clipboard_chip_action_requested.connect(_on_clip_chip_action)
        orchestrator.live_captions_toggled.connect(
            lambda on: (
                caption_bar.show() if on else caption_bar.hide(),
                liquid_island.set_live_captions_active(on),
            )
        )
        orchestrator.live_captions_updated.connect(caption_bar.set_lines)
        caption_bar.summarize_requested.connect(lambda: orchestrator.summarize_live_captions(2.0, True))
        caption_bar.closed_requested.connect(lambda: orchestrator.execute_text_command("live captions off"))
        orchestrator.tts_speaking_changed.connect(suit_orb.set_speaking)
        orchestrator.now_playing_changed.connect(pill.set_now_playing)
        orchestrator.dance_mode_changed.connect(suit_orb.set_dance_mode)
        orchestrator.instant_kill_changed.connect(pill.set_instant_kill)
        orchestrator.instant_kill_changed.connect(suit_orb.set_instant_kill)
        orchestrator.workshop_mode_changed.connect(pill.set_workshop_live)
        orchestrator.workshop_mode_changed.connect(suit_orb.set_workshop_live)
        orchestrator.spotlight_toggled.connect(
            lambda on: (
                spotlight_overlay.set_dim_opacity(orchestrator.config.ui.spotlight_opacity),
                spotlight_overlay.activate(),
            )
            if on
            else spotlight_overlay.deactivate()
        )
        orchestrator.feature_atlas_requested.connect(control_center.open_feature_atlas)
        orchestrator.detective_hide_requested.connect(detective_overlay.dismiss)
        orchestrator.scouter_requested.connect(
            lambda lines: detective_overlay.show_scouter(
                lines,
                on_copy=lambda t: __import__("pyperclip").copy(t),
                on_translate=lambda t: orchestrator.execute_text_command(f"translate to english: {t}"),
                on_explain=lambda t: orchestrator.execute_text_command(f"explain: {t}"),
            )
        )
        orchestrator.detective_requested.connect(detective_overlay.show_detective)
        orchestrator.enhance_requested.connect(detective_overlay.show_enhance)
        orchestrator.holocron_qr_requested.connect(qr_popup.show_qr)
        orchestrator.swarm_started.connect(swarm_dock.reset_and_show)
        orchestrator.swarm_progress.connect(swarm_dock.update_suit)
        orchestrator.swarm_finished.connect(swarm_dock.hide)
        orchestrator.council_debate_requested.connect(council_card.show_debate)
        orchestrator.mind_palace_requested.connect(
            lambda: (
                mind_palace.load_graph(
                    notes_vault=orchestrator.notes_vault,
                    knowledge_base=orchestrator.knowledge_base,
                    learning_engine=orchestrator.learning_engine,
                ),
                mind_palace.show(),
                mind_palace.raise_(),
            )
        )
        liquid_island.media_prev_requested.connect(orchestrator.media_monitor.previous_track)
        liquid_island.media_play_pause_requested.connect(orchestrator.media_monitor.play_pause)
        liquid_island.media_next_requested.connect(orchestrator.media_monitor.next_track)
        liquid_island.volume_step_requested.connect(
            lambda d: liquid_island.flash_volume(orchestrator.system_controls.adjust_volume(d))
        )

        def _on_island_quick_action(key: str) -> None:
            if key == "toggle_quiet":
                cur = orchestrator.config.speech.proactive_speech_mode
                nxt = "voice" if cur != "voice" else "visual_only"
                orchestrator.config.speech.proactive_speech_mode = nxt  # type: ignore[assignment]
                orchestrator.config.save()
                liquid_island.set_quiet_indicator(nxt != "voice")
                liquid_island.show_island_banner("Speech Policy", f"Mode: {nxt}", duration_ms=2200)
            elif key == "react":
                orchestrator.execute_text_command("react to this screen")
            elif key == "snip_solve":
                liquid_island.set_expanded(False)
                _start_snip_solve()
            elif key == "live_captions":
                cmd = "live captions off" if orchestrator.live_captions.is_running else "live captions on"
                orchestrator.execute_text_command(cmd)
            elif key == "scouter":
                orchestrator.execute_text_command("scouter on")
            elif key == "workshop":
                cmd = "stand by" if orchestrator.hands_free.workshop_mode else "workshop mode"
                orchestrator.execute_text_command(cmd)
            elif key == "pin_window":
                orchestrator.execute_text_command("toggle pin")
            elif key == "domain":
                orchestrator.execute_text_command("domain expansion infinite void")
            elif key == "atlas":
                control_center.open_feature_atlas()

        liquid_island.app_volume_changed.connect(
            lambda app_n, val: orchestrator.app_mixer.set_app_volume(app_n, val)
            if app_n and app_n != "Master"
            else orchestrator.system_controls.set_volume(val)
        )
        liquid_island.app_mute_toggled.connect(
            lambda app_n: orchestrator.app_mixer.set_app_mute(app_n, True)
            if app_n and app_n != "Master"
            else orchestrator.system_controls.set_mute(None)
        )
        def _spare_active_countdowns() -> None:
            orchestrator.death_note.spare("")
            if orchestrator.timer_manager.is_running:
                orchestrator.timer_manager.cancel_timer(silent=True)
            liquid_island.set_timer_text("")

        def _collect_island_telemetry() -> dict:
            import shutil

            try:
                import psutil

                cpu = float(psutil.cpu_percent(interval=None))
                ram = float(psutil.virtual_memory().percent)
            except Exception:
                cpu, ram = 0.0, 0.0
            try:
                disk_gb = round(shutil.disk_usage("C:\\").free / (1024 ** 3), 1)
            except Exception:
                disk_gb = 0.0
            vram = orchestrator.vram_guard.peek_vram_pct()
            timers: list[dict] = []
            if orchestrator.timer_manager.is_running:
                timers.append({
                    "label": f"Timer {orchestrator.timer_manager.time_left_str()}",
                    "cancel_cb": lambda: orchestrator.timer_manager.cancel_timer(silent=True),
                })
            for entry in orchestrator.death_note.list_entries():
                timers.append({
                    "label": f"Death Note: {entry.app_name}",
                    "cancel_cb": lambda a=entry.app_name: orchestrator.death_note.spare(a),
                })
            return {
                "cpu_pct": cpu,
                "ram_pct": ram,
                "vram_pct": vram,
                "disk_free_gb": disk_gb,
                "bridge_linked": orchestrator.companion_sync.is_connected(),
                "active_timers": timers,
            }

        liquid_island.timer_spare_requested.connect(_spare_active_countdowns)
        liquid_island.set_telemetry_provider(_collect_island_telemetry)

        def _on_island_file_drop(action_key: str, paths: list) -> None:
            if not paths:
                return
            from pathlib import Path

            p0 = Path(paths[0])
            if action_key == "holocron":
                if not orchestrator.lan_bridge.is_running:
                    orchestrator.lan_bridge.start()
                from vibes.bridge.server import get_lan_ip

                drop = orchestrator.drop_manager.create_drop(file_path=p0, ttl_sec=300.0, max_downloads=1)
                url = f"http://{get_lan_ip()}:{orchestrator.config.bridge.port}/api/drop/{drop.drop_id}"
                qr_img = orchestrator.drop_manager.generate_qr_pil(url)
                qr_popup.show_qr(qr_img, url, 300)
            elif action_key == "summarize":
                preview = extract_dropped_file_preview(p0)
                orchestrator.execute_text_command(f"summarize {p0.name}: {preview[:1200]}")
            else:
                liquid_island.show_island_banner("File Shelf", f"Pinned {p0.name}", accent="#22C55E", icon="📌", duration_ms=2200)

        liquid_island.quick_action_requested.connect(_on_island_quick_action)
        liquid_island.file_dropped_action.connect(_on_island_file_drop)

        orchestrator.domain_shockwave_requested.connect(domain_shockwave.trigger)
        orchestrator.radial_menu_requested.connect(
            lambda: radial_menu.open_at_cursor() if orchestrator.config.ui.radial_menu_enabled else None
        )
        radial_menu.action_triggered.connect(orchestrator.handle_radial_action)

        def _apply_hud_style(style: str) -> None:
            if not orchestrator.config.overlay.enabled:
                pill.hide()
                liquid_island.hide()
                suit_orb.hide()
                return
            if style == "suit_orb":
                pill.hide()
                liquid_island.hide()
                suit_orb.show()
            elif style == "dynamic_island":
                pill.hide()
                if orchestrator.config.ui.show_living_orb:
                    suit_orb.show()
                else:
                    suit_orb.hide()
                liquid_island.show()
            else:
                liquid_island.hide()
                suit_orb.hide()
                pill.set_hud_style(style)
                pill.show()

        orchestrator.hud_style_changed.connect(_apply_hud_style)

        def _apply_theme(tname: str) -> None:
            pal = get_theme(tname)
            pill.set_theme(tname)
            suit_orb.set_theme(tname)
            telemetry_strip.set_accent(pal.accent)
            radial_menu.set_accent(pal.accent)

        orchestrator.theme_changed.connect(_apply_theme)
        orchestrator.invocation_recorded.connect(control_center.add_invocation_record)
        orchestrator.stt_status_changed.connect(control_center.update_stt_status)
        control_center.run_routine_requested.connect(orchestrator.run_routine_by_name)

        orchestrator.hints_show_requested.connect(hint_overlay.show_hints)
        orchestrator.hints_hide_requested.connect(hint_overlay.dismiss)
        orchestrator.answer_card_requested.connect(
            lambda ans: answer_card.show_answer(
                ans, pill.pos() + pill.rect().center() - pill.rect().topLeft()
            )
        )
        orchestrator.answer_card_with_ocr_requested.connect(
            lambda ans, ocr: answer_card.show_answer(
                ans, pill.pos() + pill.rect().center() - pill.rect().topLeft(), ocr_text=ocr
            )
        )
        orchestrator.answer_card_hide_requested.connect(answer_card.hide)
        answer_card.insert_requested.connect(orchestrator.insert_text_from_card)
        answer_card.save_notes_requested.connect(
            lambda txt: (
                orchestrator.notes_vault.add_note(txt, tags=["snip_solve"]),
                liquid_island.show_island_banner("Notes Vault", "Saved answer to Notes", "#22C55E", "📝", 2400),
            )
        )

        def _pill_anchor():
            return pill.pos() + pill.rect().center() - pill.rect().topLeft()

        orchestrator.mission_updated.connect(
            lambda title, s, m, d: mission_hud.update_mission(title, s, m, d, _pill_anchor())
        )
        orchestrator.mission_finished.connect(mission_hud.hide)
        mission_hud.stop_requested.connect(orchestrator.abort_all)

        orchestrator.confirm_requested.connect(
            lambda title, desc: confirm_card.prompt(title, desc, _pill_anchor())
        )
        confirm_card.confirmed.connect(lambda: orchestrator.resolve_confirmation(True))
        confirm_card.cancelled.connect(lambda: orchestrator.resolve_confirmation(False))

        orchestrator.clipboard_show_requested.connect(
            lambda clips: clipboard_card.show_clips(clips, _pill_anchor())
        )
        orchestrator.clipboard_hide_requested.connect(clipboard_card.dismiss)
        clipboard_card.clip_selected.connect(
            lambda idx: orchestrator._executor.submit(
                lambda: (
                    (c := orchestrator.clipboard_history.get_clip(idx))
                    and orchestrator.text_injector.inject(c)
                )
            )
        )

        # Wire Pill & Orb interactions
        quick_chat = QuickChatPopover()
        pill.mode_cycle_requested.connect(orchestrator.cycle_mode)
        suit_orb.mode_cycle_requested.connect(orchestrator.cycle_mode)
        suit_orb.orb_poked.connect(orchestrator.poke_companion)
        suit_orb.quick_chat_requested.connect(lambda: quick_chat.open_near(suit_orb.pos()))
        suit_orb.action_requested.connect(orchestrator.execute_text_command)
        quick_chat.command_submitted.connect(orchestrator.execute_text_command)
        orchestrator.mood_changed.connect(suit_orb.set_mood)

        def _on_pill_moved(x: int, y: int) -> None:
            orchestrator.config.overlay.pill_x = x
            orchestrator.config.overlay.pill_y = y
            orchestrator.config.save()

        pill.position_changed.connect(_on_pill_moved)
        suit_orb.position_changed.connect(_on_pill_moved)

        def _toggle_pill(visible: bool) -> None:
            orchestrator.config.overlay.enabled = visible
            orchestrator.config.save()
            _apply_hud_style(orchestrator.config.ui.hud_style)
            tray.set_pill_checked(visible)
            control_center.set_pill_checked(visible)

        tray.toggle_pill_requested.connect(_toggle_pill)
        control_center.pill_toggled.connect(_toggle_pill)

        def _open_cc() -> None:
            control_center.show()
            control_center.raise_()
            control_center.activateWindow()

        suit_orb.control_center_requested.connect(_open_cc)
        tray.open_control_center_requested.connect(_open_cc)
        tray.mode_selected.connect(lambda m: orchestrator.set_mode(VibesMode(m)))
        tray.pause_hotkeys_toggled.connect(orchestrator.hotkeys.set_paused)
        control_center.config_saved.connect(orchestrator.apply_config)

        cleaned_up = False

        def _cleanup() -> None:
            nonlocal cleaned_up
            if cleaned_up:
                return
            cleaned_up = True
            orchestrator.shutdown()
            telemetry_strip.stop()
            telemetry_strip.close()
            reticle_overlay.close()
            radial_menu.close()
            suit_orb.close()
            quick_chat.close()
            spotlight_overlay.deactivate()
            spotlight_overlay.close()
            detective_overlay.dismiss()
            detective_overlay.close()
            qr_popup.close()
            sticky_pins.close_all()
            command_palette.close()
            caption_bar.close()
            swarm_dock.close()
            council_card.close()
            mind_palace.close()
            domain_shockwave.close()
            hint_overlay.dismiss()
            hint_overlay.close()
            clipboard_card.dismiss()
            clipboard_card.close()
            mission_hud.close()
            confirm_card.close()
            answer_card.close()
            pill.close()
            liquid_island.close()
            tray.hide()
            guard.release()

        app.aboutToQuit.connect(_cleanup)

        def _quit() -> None:
            _cleanup()
            app.quit()

        tray.quit_requested.connect(_quit)

        tray.show()
        if config.overlay.enabled:
            _apply_hud_style(config.ui.hud_style)
        if config.ui.telemetry_strip_enabled:
            telemetry_strip.start()

        orchestrator.startup()
        logger.info("Vibes started.")
        return app.exec()
    finally:
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
