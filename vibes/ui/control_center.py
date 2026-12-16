"""Stark Command Deck Control Center UI for Vibes v5.0."""

from __future__ import annotations

import asyncio
import json
import threading

import pyperclip
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QPushButton,
    QProgressBar,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vibes import APP_VERSION
from vibes.actions.notes import NotesVault
from vibes.actions.obs_controller import ObsController
from vibes.actions.webhooks import fire_webhook
from vibes.agent.web_agent import launch_edge_with_cdp
from vibes.audio.tts import OfflineTtsEngine, download_kokoro_models, kokoro_models_exist
from vibes.bridge.server import get_lan_ip
from vibes.config import HardwareDeviceConfig, VibesConfig, set_windows_startup
from vibes.knowledge.rag_index import LocalKnowledgeBase
from vibes.learning.evolution import SelfLearningEngine
from vibes.mcp.hub import McpClientHub, get_mcp_config_path
from vibes.models import (
    AutomationRule,
    InvocationRecord,
    RoutineStep,
    ScreenBanterRule,
    VoiceSnippet,
    WebhookTrigger,
    WorkspaceRoutine,
)
from vibes.vision.gestures import AirGestureController
from vibes.vision.rewind import ScreenRewindManager
from vibes.router.app_packs import POWER_PACK_CHEATSHEET
from vibes.router.smart_router import SmartRouter
from vibes.skills.registry import SkillRegistry, get_skills_dir
from vibes.registry.catalog import FeatureCatalog
from vibes.ui.feature_atlas import FeatureAtlasPage
from vibes.ui.themes import THEMES, build_command_deck_qss, get_theme
from vibes.vision.screen_watcher import ScreenWatcher


def _make_metric_card(title: str, initial: str = "0 ms") -> tuple[QFrame, QLabel]:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    lbl_title = QLabel(title)
    lbl_title.setObjectName("CardTitle")
    lbl_val = QLabel(initial)
    lbl_val.setObjectName("MetricValue")
    layout.addWidget(lbl_title)
    layout.addWidget(lbl_val)
    return card, lbl_val


class MiniVoiceCoreWidget(QWidget):
    """Animated mini Stark arc-reactor core in the Command Deck sidebar."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(64, 64)
        self._angle = 0.0
        self._accent = QColor("#38BDF8")
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_accent(self, accent: str) -> None:
        self._accent = QColor(accent)
        self.update()

    def _tick(self) -> None:
        self._angle = (self._angle + 3.0) % 360.0
        if self.isVisible():
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        cx, cy = 32.0, 32.0
        painter.setPen(QPen(self._accent, 2.0))
        r1 = QRectF(cx - 24, cy - 24, 48, 48)
        for i in range(3):
            painter.drawArc(r1, int((self._angle + i * 120) * 16), 75 * 16)
        c2 = QColor(self._accent)
        c2.setAlpha(140)
        painter.setPen(Qt.NoPen)
        painter.setBrush(c2)
        painter.drawEllipse(QRectF(cx - 10, cy - 10, 20, 20))


class ControlCenterWindow(QMainWindow):
    """Stark Command Deck with left-sidebar navigation and live Suit OS controls."""

    pill_toggled = Signal(bool)
    config_saved = Signal(object)  # VibesConfig
    run_routine_requested = Signal(str)
    _connection_test_done = Signal(bool, str)
    _webhook_test_done = Signal(bool, str)
    _kokoro_dl_progress = Signal(str, int)
    _mcp_reload_done = Signal(str)
    _obs_test_done = Signal(bool, str)
    _rag_reindex_done = Signal(str)
    _sleep_cycle_done = Signal(str)

    def __init__(self, config: VibesConfig, skill_registry: SkillRegistry | None = None) -> None:
        super().__init__()
        self.config = config
        self._skill_registry = skill_registry
        self._records: list[InvocationRecord] = []

        self.setWindowTitle(f"Vibes v{APP_VERSION} — Now Island & Daily-Driver Core")
        self.resize(1040, 720)
        self._apply_theme_qss(config.ui.theme)

        root_widget = QWidget()
        root_lay = QHBoxLayout(root_widget)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        self.setCentralWidget(root_widget)

        # Left Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 18, 14, 18)
        sb_lay.setSpacing(8)

        core_row = QHBoxLayout()
        self._mini_core = MiniVoiceCoreWidget()
        self._mini_core.set_accent(get_theme(config.ui.theme).accent)
        core_row.addStretch()
        core_row.addWidget(self._mini_core)
        core_row.addStretch()
        sb_lay.addLayout(core_row)

        brand = QLabel("VIBES SUIT OS")
        brand.setAlignment(Qt.AlignCenter)
        brand.setStyleSheet("font-size: 14px; font-weight: 800; letter-spacing: 1px;")
        sb_lay.addWidget(brand)
        sb_lay.addSpacing(10)

        self._stack = QStackedWidget()
        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        self._feature_catalog = FeatureCatalog()
        self._feature_atlas_page = FeatureAtlasPage(
            catalog=self._feature_catalog,
            get_config_fn=lambda: self.config,
            on_toggle_config=lambda: self.config_saved.emit(self.config),
        )
        pages = [
            ("Home", self._build_home_tab()),
            ("Feature Atlas", self._feature_atlas_page),
            ("Suit & Banter", self._build_suit_banter_tab()),
            ("Evolution & Bridge", self._build_evolution_bridge_tab()),
            ("Omni & MCP", self._build_omni_mcp_tab()),
            ("Live Inspector", self._build_inspector_tab()),
            ("Power Tools", self._build_power_tools_tab()),
            ("Dictionary & Tone", self._build_dictionary_tab()),
            ("Settings", self._build_settings_tab()),
        ]
        for idx, (title, page_w) in enumerate(pages):
            self._stack.addWidget(page_w)
            btn = QPushButton(title)
            btn.setObjectName("NavBtn")
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c, i=idx: self._stack.setCurrentIndex(i))
            self._nav_group.addButton(btn, idx)
            sb_lay.addWidget(btn)

        sb_lay.addStretch()
        root_lay.addWidget(sidebar)
        root_lay.addWidget(self._stack, 1)

        self._connection_test_done.connect(self._on_test_connection_result)
        self._webhook_test_done.connect(self._on_test_webhook_result)
        self._kokoro_dl_progress.connect(self._on_kokoro_progress)
        self._mcp_reload_done.connect(self._on_mcp_reload_done)
        self._obs_test_done.connect(self._on_obs_test_done)
        self._rag_reindex_done.connect(self._on_rag_reindex_done)
        self._sleep_cycle_done.connect(self._on_sleep_cycle_done)
        self._refresh_language_warning()

    def open_feature_atlas(self) -> None:
        self._stack.setCurrentIndex(1)
        if hasattr(self, "_nav_group") and self._nav_group.button(1):
            self._nav_group.button(1).setChecked(True)
        self._feature_atlas_page.refresh_cards()
        self.show()
        self.raise_()
        self.activateWindow()

    def _apply_theme_qss(self, theme_name: str) -> None:
        pal = get_theme(theme_name)
        self.setStyleSheet(build_command_deck_qss(pal))
        if hasattr(self, "_mini_core"):
            self._mini_core.set_accent(pal.accent)

    # ------------------------------------------------------------------
    # Page 1: Home
    # ------------------------------------------------------------------
    def _build_home_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        top_card = QFrame()
        top_card.setObjectName("Card")
        top_lay = QHBoxLayout(top_card)
        self._chk_pill_master = QCheckBox("Show Suit HUD Overlay")
        self._chk_pill_master.setChecked(self.config.overlay.enabled)
        self._chk_pill_master.toggled.connect(self.pill_toggled.emit)

        self._lbl_hotkey = QLabel(
            f"PTT: {self.config.hotkeys.push_to_talk.upper()}  |  "
            f"Radial: {self.config.ui.radial_hotkey.upper()}  |  Abort: ESC"
        )
        self._lbl_hotkey.setStyleSheet("color: #94A3B8;")
        top_lay.addWidget(self._chk_pill_master)
        top_lay.addStretch()
        top_lay.addWidget(self._lbl_hotkey)
        layout.addWidget(top_card)

        quick_row = QHBoxLayout()
        btn_home_edge = QPushButton("Launch Edge with Vibes Control")
        btn_home_edge.setObjectName("PrimaryBtn")
        btn_home_edge.clicked.connect(self._launch_edge_cdp)
        self._chk_home_hf = QCheckBox("Hands-Free Wake Word")
        self._chk_home_hf.setChecked(self.config.hands_free.enabled)
        self._chk_home_hf.toggled.connect(self._on_home_hf_toggled)
        self._chk_home_tts = QCheckBox("Voice Replies (TTS)")
        self._chk_home_tts.setChecked(self.config.tts.enabled)
        self._chk_home_tts.toggled.connect(self._on_home_tts_toggled)
        quick_row.addWidget(btn_home_edge)
        quick_row.addWidget(self._chk_home_hf)
        quick_row.addWidget(self._chk_home_tts)
        quick_row.addStretch()
        layout.addLayout(quick_row)

        mic_card = QFrame()
        mic_card.setObjectName("Card")
        mic_lay = QVBoxLayout(mic_card)
        mic_title = QLabel("LIVE MICROPHONE LEVEL")
        mic_title.setObjectName("CardTitle")
        self._mic_bar = QProgressBar()
        self._mic_bar.setRange(0, 100)
        self._mic_bar.setTextVisible(False)
        mic_lay.addWidget(mic_title)
        mic_lay.addWidget(self._mic_bar)
        layout.addWidget(mic_card)

        grid = QGridLayout()
        c1, self._lbl_stt_ms = _make_metric_card("STT Latency")
        c2, self._lbl_router_ms = _make_metric_card("Router Latency")
        c3, self._lbl_action_ms = _make_metric_card("Action Latency")
        c4, self._lbl_total_ms = _make_metric_card("Total Pipeline")
        grid.addWidget(c1, 0, 0)
        grid.addWidget(c2, 0, 1)
        grid.addWidget(c3, 0, 2)
        grid.addWidget(c4, 0, 3)
        layout.addLayout(grid)

        self._lbl_stt_engine_status = QLabel("STT Engine: Initializing...")
        self._lbl_stt_engine_status.setStyleSheet("color: #94A3B8; padding: 4px;")
        layout.addWidget(self._lbl_stt_engine_status)
        layout.addStretch()
        return tab

    # ------------------------------------------------------------------
    # Page 2: Suit & Banter (v5.0)
    # ------------------------------------------------------------------
    def _build_suit_banter_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        form = QFormLayout()
        self._cmb_persona = QComboBox()
        for p_id, p_lbl in [
            ("karen", "Karen (Homecoming Suit AI)"),
            ("edith", "E.D.I.T.H. (Tactical HUD)"),
            ("jarvis", "J.A.R.V.I.S. (British)"),
            ("homie", "Homie (Unfiltered / Roast)"),
            ("minimal", "Minimal (Silent)"),
        ]:
            self._cmb_persona.addItem(p_lbl, p_id)
        p_idx = self._cmb_persona.findData(self.config.persona.active_persona)
        self._cmb_persona.setCurrentIndex(p_idx if p_idx >= 0 else 0)
        form.addRow("Active Persona:", self._cmb_persona)

        self._cmb_hud_style = QComboBox()
        for h_id, h_lbl in [
            ("dynamic_island", "Dynamic Island (Top-Center)"),
            ("suit_orb", "Holographic Suit Core (Orb)"),
            ("classic_pill", "Classic Pill (Bottom-Center)"),
        ]:
            self._cmb_hud_style.addItem(h_lbl, h_id)
        h_idx = self._cmb_hud_style.findData(self.config.ui.hud_style)
        self._cmb_hud_style.setCurrentIndex(h_idx if h_idx >= 0 else 0)
        form.addRow("HUD Style:", self._cmb_hud_style)

        self._cmb_theme = QComboBox()
        for t_id, pal in THEMES.items():
            self._cmb_theme.addItem(pal.label, t_id)
        t_idx = self._cmb_theme.findData(self.config.ui.theme)
        self._cmb_theme.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        form.addRow("Suit Theme:", self._cmb_theme)

        self._cmb_kokoro_voice = QComboBox()
        self._cmb_kokoro_voice.addItems(["af_bella", "af_sarah", "af_heart", "bm_george", "am_michael"])
        self._cmb_kokoro_voice.setCurrentText(self.config.tts.kokoro_voice)
        kokoro_row = QHBoxLayout()
        btn_dl_kokoro = QPushButton("Download Neural Voice (~310MB)")
        btn_dl_kokoro.clicked.connect(self._download_kokoro)
        btn_test_voice = QPushButton("Test Voice")
        btn_test_voice.clicked.connect(self._test_kokoro_voice)
        self._lbl_kokoro_status = QLabel("Ready" if kokoro_models_exist() else "Not downloaded (using SAPI fallback)")
        kokoro_row.addWidget(self._cmb_kokoro_voice)
        kokoro_row.addWidget(btn_dl_kokoro)
        kokoro_row.addWidget(btn_test_voice)
        kokoro_row.addWidget(self._lbl_kokoro_status)
        form.addRow("Kokoro Neural Voice:", kokoro_row)

        self._sld_banter = QSlider(Qt.Horizontal)
        self._sld_banter.setRange(0, 3)
        self._sld_banter.setValue(self.config.persona.banter_level)
        form.addRow("Banter Spice (0=Silent, 3=Unfiltered):", self._sld_banter)

        self._chk_screen_watch = QCheckBox("Enable Screen Watcher (Reactive Banter)")
        self._chk_screen_watch.setChecked(self.config.screen_watch.enabled)
        form.addRow("Screen Watcher:", self._chk_screen_watch)

        self._chk_vision_watch = QCheckBox("Enable Vision Commentary (Layer 2 LLM)")
        self._chk_vision_watch.setChecked(self.config.screen_watch.vision_enabled)
        form.addRow("", self._chk_vision_watch)

        self._edt_vlm_url = QLineEdit(self.config.screen_watch.local_vlm_url)
        self._edt_vlm_url.setPlaceholderText("Optional Local VLM Base URL (e.g. http://localhost:11434/v1)")
        form.addRow("Local VLM URL:", self._edt_vlm_url)

        self._edt_vlm_model = QLineEdit(self.config.screen_watch.local_vlm_model)
        self._edt_vlm_model.setPlaceholderText("Optional Local VLM Model (e.g. llava / qwen2.5vl)")
        form.addRow("Local VLM Model:", self._edt_vlm_model)

        sense_row = QHBoxLayout()
        self._chk_sense_greet = QCheckBox("Startup Greeting")
        self._chk_sense_greet.setChecked(self.config.suit_sense.startup_greeting)
        self._chk_sense_bat = QCheckBox("Low Battery (<20%)")
        self._chk_sense_bat.setChecked(self.config.suit_sense.low_battery_alert)
        self._chk_sense_ram = QCheckBox("High RAM (>90%)")
        self._chk_sense_ram.setChecked(self.config.suit_sense.high_ram_alert)
        self._chk_sense_hyd = QCheckBox("90m Focus Nudge")
        self._chk_sense_hyd.setChecked(self.config.suit_sense.hydration_nudge)
        for w in (self._chk_sense_greet, self._chk_sense_bat, self._chk_sense_ram, self._chk_sense_hyd):
            sense_row.addWidget(w)
        form.addRow("Suit Sense Nudges:", sense_row)

        music_row = QHBoxLayout()
        self._chk_now_playing = QCheckBox("Now Playing Ticker")
        self._chk_now_playing.setChecked(self.config.music.now_playing_ticker)
        self._chk_dance_mode = QCheckBox("Orb Dance Mode")
        self._chk_dance_mode.setChecked(self.config.music.dance_mode_enabled)
        self._chk_song_banter = QCheckBox("Song-Aware Banter")
        self._chk_song_banter.setChecked(self.config.music.song_banter_enabled)
        for w in (self._chk_now_playing, self._chk_dance_mode, self._chk_song_banter):
            music_row.addWidget(w)
        form.addRow("Music & Dance:", music_row)

        sentry_row = QHBoxLayout()
        self._chk_sentry = QCheckBox("Enable Suit Sentry (Camera Presence)")
        self._chk_sentry.setChecked(self.config.sentry.enabled)
        self._cmb_sentry_act = QComboBox()
        for s_lbl, s_val in [
            ("Notify Only", "notify_only"),
            ("Minimize Active", "minimize_active"),
            ("Next Desktop", "next_desktop"),
        ]:
            self._cmb_sentry_act.addItem(s_lbl, s_val)
        sa_idx = self._cmb_sentry_act.findData(self.config.sentry.shoulder_surf_action)
        self._cmb_sentry_act.setCurrentIndex(sa_idx if sa_idx >= 0 else 0)
        sentry_row.addWidget(self._chk_sentry)
        sentry_row.addWidget(QLabel("Shoulder-Surf:"))
        sentry_row.addWidget(self._cmb_sentry_act)
        form.addRow("Suit Sentry:", sentry_row)

        # Proactive Speech Policy & Liquid Dynamic Island (v8.2)
        self._cmb_speech_policy = QComboBox()
        for sp_lbl, sp_val in [
            ("Visual Island Only (Recommended)", "visual_only"),
            ("Off (Strictly On-Demand)", "off"),
            ("Spoken Banter (Talkative)", "voice"),
        ]:
            self._cmb_speech_policy.addItem(sp_lbl, sp_val)
        sp_idx = self._cmb_speech_policy.findData(self.config.speech.proactive_speech_mode)
        self._cmb_speech_policy.setCurrentIndex(sp_idx if sp_idx >= 0 else 0)
        form.addRow("Proactive Speech Policy:", self._cmb_speech_policy)

        island_row = QHBoxLayout()
        self._chk_island_hover = QCheckBox("Dynamic Island Hover-Expand")
        self._chk_island_hover.setChecked(self.config.ui.island_hover_expand)
        self._chk_island_shelf = QCheckBox("Drag-and-Drop File Shelf")
        self._chk_island_shelf.setChecked(self.config.ui.island_file_shelf)
        island_row.addWidget(self._chk_island_hover)
        island_row.addWidget(self._chk_island_shelf)
        form.addRow("Liquid Island:", island_row)

        # Voice Studio (v6.0)
        self._cmb_vs_tts = QComboBox()
        for t_lbl, t_val in [
            ("Auto: Edge Neural -> Kokoro", "auto"),
            ("Edge Neural", "edge_neural"),
            ("Kokoro Offline", "kokoro"),
            ("Local Speech API", "local_api"),
            ("Windows SAPI", "sapi"),
        ]:
            self._cmb_vs_tts.addItem(t_lbl, t_val)
        t_idx = self._cmb_vs_tts.findData(self.config.tts.engine)
        self._cmb_vs_tts.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        form.addRow("Voice Studio TTS:", self._cmb_vs_tts)

        blend_row = QHBoxLayout()
        self._edt_kokoro_blend = QLineEdit(self.config.tts.kokoro_blend)
        self._edt_kokoro_blend.setPlaceholderText("e.g. af_heart:65,af_bella:35")
        self._chk_prosody = QCheckBox("Expressive Mood Prosody")
        self._chk_prosody.setChecked(self.config.tts.expressive_prosody)
        blend_row.addWidget(self._edt_kokoro_blend, 1)
        blend_row.addWidget(self._chk_prosody)
        form.addRow("Kokoro Voice Blend:", blend_row)

        mood_row = QHBoxLayout()
        for mood_lbl, mood_key, sample_txt in [
            ("Warm", "warm", "Good to see you — all suit systems are nominal."),
            ("Witty", "witty", "Try not to open forty browser tabs this time."),
            ("Urgent", "urgent", "Heads up — battery is running low."),
        ]:
            btn_m = QPushButton(f"Test {mood_lbl}")
            btn_m.clicked.connect(
                lambda _c, mk=mood_key, st=sample_txt: self._preview_mood(mk, st)
            )
            mood_row.addWidget(btn_m)
        mood_row.addStretch()
        form.addRow("Test Mood:", mood_row)

        stt_row = QHBoxLayout()
        self._cmb_stt_local_backend = QComboBox()
        self._cmb_stt_local_backend.addItem("faster-whisper", "faster_whisper")
        self._cmb_stt_local_backend.addItem("Parakeet TDT ONNX", "parakeet_onnx")
        sb_idx = self._cmb_stt_local_backend.findData(self.config.stt.local_backend)
        self._cmb_stt_local_backend.setCurrentIndex(sb_idx if sb_idx >= 0 else 0)
        self._chk_mic_cond = QCheckBox("Mic Conditioning")
        self._chk_mic_cond.setChecked(self.config.stt.mic_conditioning)
        stt_row.addWidget(self._cmb_stt_local_backend)
        stt_row.addWidget(self._chk_mic_cond)
        form.addRow("STT Engine:", stt_row)

        self._lbl_adaptive_prompt = QLabel(
            SelfLearningEngine().build_adaptive_stt_prompt(
                bookmarks=self.config.custom_bookmarks,
                workspace_names=self.config.suit_sense.pinned_repos,
            )
        )
        self._lbl_adaptive_prompt.setWordWrap(True)
        self._lbl_adaptive_prompt.setStyleSheet("color: #8aa0bd; font-size: 11px;")
        form.addRow("Adaptive Vocab Prompt:", self._lbl_adaptive_prompt)

        layout.addLayout(form)

        layout.addWidget(QLabel("Custom Screen Banter Rules (Keywords -> Reactions)"))
        self._tbl_banter = QTableWidget(0, 4)
        self._tbl_banter.setHorizontalHeaderLabels(["Rule ID", "Keywords (comma-sep)", "Min Level (1-3)", "Responses (| sep)"])
        self._tbl_banter.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for r in self.config.screen_watch.rules:
            self._add_banter_row(r.id, ", ".join(r.keywords), str(r.min_banter_level), " | ".join(r.responses))
        layout.addWidget(self._tbl_banter)

        b_btns = QHBoxLayout()
        btn_add_b = QPushButton("Add Banter Rule")
        btn_add_b.clicked.connect(lambda: self._add_banter_row("custom", "keyword", "2", "Nice!"))
        btn_del_b = QPushButton("Remove Selected")
        btn_del_b.clicked.connect(lambda: self._remove_selected_row(self._tbl_banter))
        btn_sim_b = QPushButton("Simulate Trigger")
        btn_sim_b.clicked.connect(self._simulate_banter_rule)
        self._lbl_sim_result = QLabel("")
        btn_save_suit = QPushButton("Save Suit & Banter")
        btn_save_suit.setObjectName("PrimaryBtn")
        btn_save_suit.clicked.connect(self._save_all_settings)
        b_btns.addWidget(btn_add_b)
        b_btns.addWidget(btn_del_b)
        b_btns.addWidget(btn_sim_b)
        b_btns.addWidget(self._lbl_sim_result)
        b_btns.addStretch()
        b_btns.addWidget(btn_save_suit)
        layout.addLayout(b_btns)

        scroll.setWidget(tab)
        return scroll

    def _add_banter_row(self, rid: str, kws: str, lvl: str, resps: str) -> None:
        r = self._tbl_banter.rowCount()
        self._tbl_banter.insertRow(r)
        self._tbl_banter.setItem(r, 0, QTableWidgetItem(rid))
        self._tbl_banter.setItem(r, 1, QTableWidgetItem(kws))
        self._tbl_banter.setItem(r, 2, QTableWidgetItem(lvl))
        self._tbl_banter.setItem(r, 3, QTableWidgetItem(resps))

    def _simulate_banter_rule(self) -> None:
        row = self._tbl_banter.currentRow()
        if row < 0:
            self._lbl_sim_result.setText("Select a rule row first.")
            return
        kws = self._tbl_banter.item(row, 1).text().split(",") if self._tbl_banter.item(row, 1) else ["test"]
        temp_cfg = self._collect_config_from_ui()
        watcher = ScreenWatcher(rules=temp_cfg.screen_watch.rules, banter_level=temp_cfg.persona.banter_level)
        quip = watcher.match_layer1_rule(kws[0].strip(), "msedge.exe")
        self._lbl_sim_result.setText(quip or "(blocked by banter level)")

    def _download_kokoro(self) -> None:
        self._lbl_kokoro_status.setText("Downloading...")
        threading.Thread(
            target=lambda: download_kokoro_models(lambda m, p: self._kokoro_dl_progress.emit(m, p)),
            daemon=True,
        ).start()

    def _on_kokoro_progress(self, msg: str, pct: int) -> None:
        self._lbl_kokoro_status.setText(f"{msg} ({pct}%)")

    def _preview_mood(self, mood: str, text: str) -> None:
        tts = OfflineTtsEngine(
            enabled=True,
            engine=self._cmb_vs_tts.currentData() or "auto",
            kokoro_voice=self._cmb_kokoro_voice.currentText(),
            kokoro_blend=self._edt_kokoro_blend.text().strip(),
            expressive_prosody=self._chk_prosody.isChecked(),
            rate=self._sld_tts_rate.value(),
            volume=self.config.tts.volume,
        )
        tts.speak(
            text,
            force=True,
            persona=self._cmb_persona.currentData() or "karen",
            mood_override=mood,
        )

    def _build_evolution_bridge_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        hdr = QLabel("Evolution & Bridge (v6.0)")
        hdr.setObjectName("HeaderTitle")
        layout.addWidget(hdr)

        self._learning_ui = SelfLearningEngine()
        self._lbl_evo_stats = QLabel("")
        layout.addWidget(self._lbl_evo_stats)

        evo_btns = QHBoxLayout()
        btn_refresh_evo = QPushButton("Refresh Stats")
        btn_refresh_evo.clicked.connect(self._refresh_evolution_tab)
        self._btn_sleep_now = QPushButton("Run Sleep Cycle Now")
        self._btn_sleep_now.clicked.connect(self._run_sleep_cycle_from_ui)
        evo_btns.addWidget(btn_refresh_evo)
        evo_btns.addWidget(self._btn_sleep_now)
        evo_btns.addStretch()
        layout.addLayout(evo_btns)

        layout.addWidget(QLabel("Learned Corrections & Aliases"))
        self._tbl_aliases = QTableWidget(0, 3)
        self._tbl_aliases.setHorizontalHeaderLabels(["ID", "Heard Phrase", "Corrected Command"])
        self._tbl_aliases.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self._tbl_aliases)

        btn_del_alias = QPushButton("Delete Selected Alias")
        btn_del_alias.clicked.connect(self._delete_selected_alias)
        layout.addWidget(btn_del_alias)

        layout.addWidget(QLabel("Reflex Compilation Candidates (>=3 slow runs)"))
        self._tbl_reflex = QTableWidget(0, 3)
        self._tbl_reflex.setHorizontalHeaderLabels(["Pattern", "Hits", "Avg ms"])
        self._tbl_reflex.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self._tbl_reflex)

        btn_compile_reflex = QPushButton("Compile Selected to Skill")
        btn_compile_reflex.clicked.connect(self._compile_selected_reflex)
        layout.addWidget(btn_compile_reflex)

        form = QFormLayout()
        self._chk_boot_briefing = QCheckBox("Auto Tactical Briefing on First Startup")
        self._chk_boot_briefing.setChecked(self.config.suit_sense.boot_briefing)
        form.addRow("Boot Briefing:", self._chk_boot_briefing)

        self._chk_soundscapes = QCheckBox("Enable Procedural Persona Soundscapes")
        self._chk_soundscapes.setChecked(self.config.audio_cues.soundscapes_enabled)
        form.addRow("Soundscapes:", self._chk_soundscapes)

        self._edt_pinned_repos = QLineEdit("; ".join(self.config.suit_sense.pinned_repos))
        form.addRow("Pinned Git Repos (; sep):", self._edt_pinned_repos)

        self._sld_spotlight_op = QSlider(Qt.Horizontal)
        self._sld_spotlight_op.setRange(20, 85)
        self._sld_spotlight_op.setValue(int(self.config.ui.spotlight_opacity * 100))
        form.addRow("Spotlight Dimmer Opacity (%):", self._sld_spotlight_op)

        lan_row = QHBoxLayout()
        self._chk_lan_bridge = QCheckBox("Enable LAN Phone Remote")
        self._chk_lan_bridge.setChecked(self.config.bridge.enabled)
        self._lbl_lan_url = QLabel(
            f"http://{get_lan_ip()}:{self.config.bridge.port}/?token={self.config.bridge.auth_token}"
        )
        btn_copy_lan = QPushButton("Copy URL")
        btn_copy_lan.clicked.connect(self._copy_lan_url)
        lan_row.addWidget(self._chk_lan_bridge)
        lan_row.addWidget(self._lbl_lan_url, 1)
        lan_row.addWidget(btn_copy_lan)
        form.addRow("LAN Bridge:", lan_row)
        layout.addLayout(form)

        layout.addWidget(QLabel("ESP32 / Arduino Hardware Devices"))
        self._tbl_hw = QTableWidget(0, 4)
        self._tbl_hw.setHorizontalHeaderLabels(["Name", "Kind (http|serial)", "Endpoint / COM", "Commands (k=v;...)"])
        self._tbl_hw.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for d in self.config.bridge.devices:
            cmds_s = "; ".join(f"{k}={v}" for k, v in d.commands.items())
            self._add_hw_row(d.name, d.kind, d.endpoint, cmds_s)
        layout.addWidget(self._tbl_hw)

        hw_btns = QHBoxLayout()
        btn_add_hw = QPushButton("Add Device")
        btn_add_hw.clicked.connect(lambda: self._add_hw_row("desk_led", "http", "http://192.168.1.50", "on=/on; off=/off"))
        btn_del_hw = QPushButton("Remove Device")
        btn_del_hw.clicked.connect(lambda: self._remove_selected_row(self._tbl_hw))
        btn_save_evo = QPushButton("Save Evolution & Bridge")
        btn_save_evo.setObjectName("PrimaryBtn")
        btn_save_evo.clicked.connect(self._save_all_settings)
        hw_btns.addWidget(btn_add_hw)
        hw_btns.addWidget(btn_del_hw)
        hw_btns.addStretch()
        hw_btns.addWidget(btn_save_evo)
        layout.addLayout(hw_btns)

        self._refresh_evolution_tab()
        scroll.setWidget(tab)
        return scroll

    def _build_omni_mcp_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        hdr = QLabel("Omni-Sensory & MCP Hub (v7.0)")
        hdr.setObjectName("HeaderTitle")
        layout.addWidget(hdr)

        form = QFormLayout()

        # 1. System Audio Ears
        ears_row = QHBoxLayout()
        self._chk_sys_audio = QCheckBox("Enable WASAPI Loopback Ears")
        self._chk_sys_audio.setChecked(self.config.system_audio.enabled)
        self._chk_sys_audio_banter = QCheckBox("Dialogue Banter")
        self._chk_sys_audio_banter.setChecked(self.config.system_audio.banter_enabled)
        ears_row.addWidget(self._chk_sys_audio)
        ears_row.addWidget(self._chk_sys_audio_banter)
        form.addRow("System Audio Ears:", ears_row)

        # 2. MCP Hub
        mcp_row = QHBoxLayout()
        self._lbl_mcp_status = QLabel("Config: mcp_servers.json")
        btn_open_mcp = QPushButton("Open mcp_servers.json")
        btn_open_mcp.clicked.connect(self._open_mcp_json)
        self._btn_reload_mcp = QPushButton("Reload Servers")
        self._btn_reload_mcp.clicked.connect(self._reload_mcp_from_ui)
        mcp_row.addWidget(self._lbl_mcp_status, 1)
        mcp_row.addWidget(btn_open_mcp)
        mcp_row.addWidget(self._btn_reload_mcp)
        form.addRow("MCP Client Hub:", mcp_row)

        # 3. Screen Rewind
        rw_row = QHBoxLayout()
        self._chk_rewind = QCheckBox("Enable Screen Rewind (Privacy-Safe)")
        self._chk_rewind.setChecked(self.config.rewind.enabled)
        self._sld_rewind_hrs = QSlider(Qt.Horizontal)
        self._sld_rewind_hrs.setRange(1, 72)
        self._sld_rewind_hrs.setValue(self.config.rewind.retention_hours)
        self._lbl_rewind_disk = QLabel("")
        btn_clear_rw = QPushButton("Clear Rewind History")
        btn_clear_rw.clicked.connect(self._clear_rewind_from_ui)
        rw_row.addWidget(self._chk_rewind)
        rw_row.addWidget(QLabel("Retention (h):"))
        rw_row.addWidget(self._sld_rewind_hrs)
        rw_row.addWidget(self._lbl_rewind_disk)
        rw_row.addWidget(btn_clear_rw)
        form.addRow("Screen Rewind:", rw_row)

        # 4. Air-Gestures & Game Mode
        gm_row = QHBoxLayout()
        self._chk_gestures = QCheckBox("Enable Air-Gestures")
        self._chk_gestures.setChecked(self.config.gestures.enabled)
        deps_ok = AirGestureController.dependencies_available()
        self._lbl_gest_deps = QLabel("Deps: Ready" if deps_ok else "Deps: pip install opencv-python mediapipe")
        self._chk_game_mode = QCheckBox("Auto Game Mode")
        self._chk_game_mode.setChecked(self.config.game_mode.auto_enabled)
        gm_row.addWidget(self._chk_gestures)
        gm_row.addWidget(self._lbl_gest_deps)
        gm_row.addWidget(self._chk_game_mode)
        form.addRow("Gestures & Game Mode:", gm_row)

        # 5. OBS WebSocket v5
        obs_row = QHBoxLayout()
        self._edt_obs_host = QLineEdit(self.config.obs.host)
        self._edt_obs_port = QLineEdit(str(self.config.obs.port))
        self._edt_obs_port.setFixedWidth(70)
        self._edt_obs_pw = QLineEdit(self.config.obs.password)
        self._edt_obs_pw.setEchoMode(QLineEdit.Password)
        self._edt_obs_pw.setPlaceholderText("OBS Password (optional)")
        self._btn_test_obs = QPushButton("Test OBS")
        self._btn_test_obs.clicked.connect(self._test_obs_from_ui)
        self._lbl_obs_status = QLabel("")
        obs_row.addWidget(self._edt_obs_host)
        obs_row.addWidget(self._edt_obs_port)
        obs_row.addWidget(self._edt_obs_pw)
        obs_row.addWidget(self._btn_test_obs)
        obs_row.addWidget(self._lbl_obs_status)
        form.addRow("OBS WebSocket v5:", obs_row)

        layout.addLayout(form)

        # Local Knowledge RAG
        layout.addWidget(QLabel("Local Knowledge & Codebase RAG ('Ask My Folder')"))
        self._lst_rag_folders = QListWidget()
        self._lst_rag_folders.setMaximumHeight(95)
        for fld in self.config.knowledge.folders:
            self._lst_rag_folders.addItem(fld)
        layout.addWidget(self._lst_rag_folders)

        rag_btns = QHBoxLayout()
        btn_add_rag = QPushButton("Add Folder...")
        btn_add_rag.clicked.connect(self._add_rag_folder)
        btn_del_rag = QPushButton("Remove Selected")
        btn_del_rag.clicked.connect(self._remove_rag_folder)
        self._btn_reindex_rag = QPushButton("Reindex Now")
        self._btn_reindex_rag.clicked.connect(self._reindex_rag_from_ui)
        self._lbl_rag_stats = QLabel("")
        rag_btns.addWidget(btn_add_rag)
        rag_btns.addWidget(btn_del_rag)
        rag_btns.addWidget(self._btn_reindex_rag)
        rag_btns.addWidget(self._lbl_rag_stats, 1)
        layout.addLayout(rag_btns)

        # Automations CRUD Table
        layout.addWidget(QLabel("Event-Driven Automations (IF-THIS-THEN-THAT)"))
        self._tbl_auto = QTableWidget(0, 6)
        self._tbl_auto.setHorizontalHeaderLabels(
            ["Enabled", "Name", "Trigger Type", "Trigger Value", "Action Type", "Action Value"]
        )
        self._tbl_auto.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for a in self.config.automations:
            self._add_auto_row(a.enabled, a.name, a.trigger_type, a.trigger_value, a.action_type, a.action_value)
        layout.addWidget(self._tbl_auto)

        aut_btns = QHBoxLayout()
        btn_add_aut = QPushButton("Add Automation")
        btn_add_aut.clicked.connect(
            lambda: self._add_auto_row(True, "New Rule", "app_opened", "Code.exe", "switch_theme", "edith_tactical")
        )
        btn_del_aut = QPushButton("Remove Selected")
        btn_del_aut.clicked.connect(lambda: self._remove_selected_row(self._tbl_auto))
        btn_save_omni = QPushButton("Save Omni & MCP")
        btn_save_omni.setObjectName("PrimaryBtn")
        btn_save_omni.clicked.connect(self._save_all_settings)
        aut_btns.addWidget(btn_add_aut)
        aut_btns.addWidget(btn_del_aut)
        aut_btns.addStretch()
        aut_btns.addWidget(btn_save_omni)
        layout.addLayout(aut_btns)

        self._refresh_omni_stats()
        scroll.setWidget(tab)
        return scroll

    def _add_auto_row(self, enabled: bool, name: str, ttype: str, tval: str, atype: str, aval: str) -> None:
        r = self._tbl_auto.rowCount()
        self._tbl_auto.insertRow(r)
        self._tbl_auto.setItem(r, 0, QTableWidgetItem("true" if enabled else "false"))
        self._tbl_auto.setItem(r, 1, QTableWidgetItem(name))
        self._tbl_auto.setItem(r, 2, QTableWidgetItem(ttype))
        self._tbl_auto.setItem(r, 3, QTableWidgetItem(tval))
        self._tbl_auto.setItem(r, 4, QTableWidgetItem(atype))
        self._tbl_auto.setItem(r, 5, QTableWidgetItem(aval))

    def _refresh_omni_stats(self) -> None:
        kb = LocalKnowledgeBase().stats()
        self._lbl_rag_stats.setText(f"{kb['files']} files, {kb['chunks']} chunks")
        mb = ScreenRewindManager().disk_usage_bytes() / (1024.0 * 1024.0)
        self._lbl_rewind_disk.setText(f"{mb:.1f} MB")

    def _open_mcp_json(self) -> None:
        import os

        p = get_mcp_config_path()
        McpClientHub(config_path=p).ensure_config_template()
        try:
            os.startfile(str(p))
        except Exception:
            self._lbl_mcp_status.setText(str(p))

    def _reload_mcp_from_ui(self) -> None:
        self._btn_reload_mcp.setEnabled(False)
        self._lbl_mcp_status.setText("Reloading MCP servers...")

        def _worker() -> None:
            hub = None
            try:
                hub = McpClientHub()
                states = hub.reload_servers()
                conn = sum(1 for s in states.values() if s.status == "connected")
                msg = f"{conn}/{len(states)} servers connected ({len(hub.list_tools())} tools)"
            except Exception as exc:
                msg = f"MCP reload error: {str(exc)[:60]}"
            finally:
                if hub is not None:
                    try:
                        hub.shutdown()
                    except Exception:
                        pass
            self._mcp_reload_done.emit(msg)

        threading.Thread(target=_worker, daemon=True, name="McpReloadUI").start()

    def _on_mcp_reload_done(self, msg: str) -> None:
        self._lbl_mcp_status.setText(msg)
        self._btn_reload_mcp.setEnabled(True)

    def _clear_rewind_from_ui(self) -> None:
        cnt = ScreenRewindManager().clear_history()
        self._lbl_rewind_disk.setText(f"Cleared ({cnt})")

    def _test_obs_from_ui(self) -> None:
        host = self._edt_obs_host.text().strip() or "127.0.0.1"
        try:
            port = int(self._edt_obs_port.text().strip() or 4455)
        except ValueError:
            self._lbl_obs_status.setText("Invalid port")
            return
        pw = self._edt_obs_pw.text()
        self._btn_test_obs.setEnabled(False)
        self._lbl_obs_status.setText("Testing OBS...")

        def _worker() -> None:
            try:
                obs = ObsController(host, port, pw)
                ok, msg = obs.execute_action("status")
            except Exception as exc:
                ok, msg = False, str(exc)
            self._obs_test_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True, name="ObsTestUI").start()

    def _on_obs_test_done(self, ok: bool, msg: str) -> None:
        self._lbl_obs_status.setText(msg if ok else f"Failed: {msg[:40]}")
        self._btn_test_obs.setEnabled(True)

    def _add_rag_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Index")
        if folder:
            self._lst_rag_folders.addItem(folder)

    def _remove_rag_folder(self) -> None:
        row = self._lst_rag_folders.currentRow()
        if row >= 0:
            self._lst_rag_folders.takeItem(row)

    def _reindex_rag_from_ui(self) -> None:
        folders = [self._lst_rag_folders.item(i).text() for i in range(self._lst_rag_folders.count())]
        self._btn_reindex_rag.setEnabled(False)
        self._lbl_rag_stats.setText("Indexing folders...")

        def _worker() -> None:
            try:
                res = LocalKnowledgeBase().index_folders(folders)
                msg = f"Indexed {res['indexed_files']} files (+{res['chunks_added']} chunks)"
            except Exception as exc:
                msg = f"Index failed: {str(exc)[:60]}"
            self._rag_reindex_done.emit(msg)

        threading.Thread(target=_worker, daemon=True, name="RagReindexUI").start()

    def _on_rag_reindex_done(self, msg: str) -> None:
        self._lbl_rag_stats.setText(msg)
        self._btn_reindex_rag.setEnabled(True)

    def _add_hw_row(self, name: str, kind: str, endpoint: str, cmds: str) -> None:
        r = self._tbl_hw.rowCount()
        self._tbl_hw.insertRow(r)
        self._tbl_hw.setItem(r, 0, QTableWidgetItem(name))
        self._tbl_hw.setItem(r, 1, QTableWidgetItem(kind))
        self._tbl_hw.setItem(r, 2, QTableWidgetItem(endpoint))
        self._tbl_hw.setItem(r, 3, QTableWidgetItem(cmds))

    def _copy_lan_url(self) -> None:
        import pyperclip

        pyperclip.copy(self._lbl_lan_url.text())

    def _refresh_evolution_tab(self) -> None:
        stats = self._learning_ui.get_stats()
        last_s = stats["last_sleep"]["summary"] if stats.get("last_sleep") else "Not run yet"
        self._lbl_evo_stats.setText(
            f"Corrections: {stats['corrections']} | Learned Aliases: {stats['aliases']} | "
            f"Reflex Candidates: {stats['reflex_candidates']} | Last Sleep: {last_s}"
        )
        aliases = self._learning_ui.list_aliases()
        self._tbl_aliases.setRowCount(0)
        for a in aliases:
            r = self._tbl_aliases.rowCount()
            self._tbl_aliases.insertRow(r)
            self._tbl_aliases.setItem(r, 0, QTableWidgetItem(str(a["id"])))
            self._tbl_aliases.setItem(r, 1, QTableWidgetItem(a["raw_phrase"]))
            self._tbl_aliases.setItem(r, 2, QTableWidgetItem(a["target_command"]))

        cands = self._learning_ui.get_reflex_candidates(min_hits=3)
        self._tbl_reflex.setRowCount(0)
        for c in cands:
            r = self._tbl_reflex.rowCount()
            self._tbl_reflex.insertRow(r)
            self._tbl_reflex.setItem(r, 0, QTableWidgetItem(c["raw_example"]))
            self._tbl_reflex.setItem(r, 1, QTableWidgetItem(str(c["hit_count"])))
            self._tbl_reflex.setItem(r, 2, QTableWidgetItem(str(c["avg_latency_ms"])))

    def _delete_selected_alias(self) -> None:
        row = self._tbl_aliases.currentRow()
        if row < 0:
            return
        item = self._tbl_aliases.item(row, 0)
        if item and item.text().isdigit():
            self._learning_ui.delete_alias(int(item.text()))
            self._refresh_evolution_tab()

    def _run_sleep_cycle_from_ui(self) -> None:
        from vibes.actions.notes import NotesVault

        self._btn_sleep_now.setEnabled(False)
        self._lbl_evo_stats.setText("Running Sleep Cycle...")
        md_folder = self.config.notes.markdown_folder

        def _worker() -> None:
            try:
                vault = NotesVault(markdown_folder=md_folder)
                self._learning_ui.run_sleep_cycle(vault)
                msg = "Sleep Cycle complete."
            except Exception as exc:
                msg = f"Sleep Cycle failed: {str(exc)[:60]}"
            self._sleep_cycle_done.emit(msg)

        threading.Thread(target=_worker, daemon=True, name="SleepCycleUI").start()

    def _on_sleep_cycle_done(self, msg: str) -> None:
        self._refresh_evolution_tab()
        self._lbl_evo_stats.setText(f"{self._lbl_evo_stats.text()} | {msg}")
        self._btn_sleep_now.setEnabled(True)

    def _compile_selected_reflex(self) -> None:
        row = self._tbl_reflex.currentRow()
        if row < 0:
            return
        item = self._tbl_reflex.item(row, 0)
        if item:
            self._lbl_evo_stats.setText(f"Queued reflex compile hint: say 'compile my last task' for '{item.text()}'")

    def _test_kokoro_voice(self) -> None:
        tts = OfflineTtsEngine(
            enabled=True,
            engine="kokoro",
            kokoro_voice=self._cmb_kokoro_voice.currentText(),
            rate=self._sld_tts_rate.value(),
            volume=self.config.tts.volume,
        )
        tts.speak("Suit systems online. Ready when you are.", force=True)

    # ------------------------------------------------------------------
    # Page 3: Live Inspector
    # ------------------------------------------------------------------
    def _build_inspector_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)

        splitter = QSplitter(Qt.Horizontal)
        self._inv_list = QListWidget()
        self._inv_list.currentRowChanged.connect(self._on_record_selected)
        splitter.addWidget(self._inv_list)

        detail = QWidget()
        d_lay = QVBoxLayout(detail)
        self._lbl_inv_meta = QLabel("Select an invocation to inspect.")
        self._lbl_inv_meta.setStyleSheet("color: #38BDF8; font-weight: 600;")
        d_lay.addWidget(self._lbl_inv_meta)

        self._txt_transcript = QTextEdit()
        self._txt_transcript.setReadOnly(True)
        self._txt_transcript.setMaximumHeight(110)
        d_lay.addWidget(QLabel("Raw → Cleaned Transcript:"))
        d_lay.addWidget(self._txt_transcript)

        self._txt_actions = QTextEdit()
        self._txt_actions.setReadOnly(True)
        self._txt_actions.setMaximumHeight(120)
        d_lay.addWidget(QLabel("Executed Action JSON:"))
        d_lay.addWidget(self._txt_actions)

        btn_copy = QPushButton("Copy Cleaned Text / Action JSON")
        btn_copy.clicked.connect(self._copy_selected_record)
        d_lay.addWidget(btn_copy)

        self._lbl_uia_count = QLabel("Captured UIA Nodes (0):")
        d_lay.addWidget(self._lbl_uia_count)
        self._tree_uia = QTreeWidget()
        self._tree_uia.setHeaderLabels(["ID", "Type", "Name", "Bounds"])
        d_lay.addWidget(self._tree_uia)

        splitter.addWidget(detail)
        splitter.setSizes([250, 600])
        layout.addWidget(splitter)
        return tab

    # ------------------------------------------------------------------
    # Page 4: Power Tools
    # ------------------------------------------------------------------
    def _build_power_tools_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        layout.addWidget(QLabel("Voice Snippets (say '<trigger>' or 'insert <trigger>')"))
        self._tbl_snippets = QTableWidget(0, 2)
        self._tbl_snippets.setHorizontalHeaderLabels(["Trigger Phrase", "Snippet Content"])
        self._tbl_snippets.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for snip in self.config.snippets:
            self._add_snippet_row(snip.trigger_phrase, snip.content)
        layout.addWidget(self._tbl_snippets)

        s_btns = QHBoxLayout()
        btn_add_s = QPushButton("Add Snippet")
        btn_add_s.clicked.connect(lambda: self._add_snippet_row("", ""))
        btn_del_s = QPushButton("Remove Selected")
        btn_del_s.clicked.connect(lambda: self._remove_selected_row(self._tbl_snippets))
        s_btns.addWidget(btn_add_s)
        s_btns.addWidget(btn_del_s)
        s_btns.addStretch()
        layout.addLayout(s_btns)

        layout.addWidget(QLabel("Local Webhooks (n8n / Home Automation / Scripts)"))
        self._tbl_webhooks = QTableWidget(0, 4)
        self._tbl_webhooks.setHorizontalHeaderLabels(["Trigger Phrase", "URL", "Method", "Payload Template"])
        self._tbl_webhooks.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for wh in self.config.webhooks:
            self._add_webhook_row(wh.trigger_phrase, wh.url, wh.method, wh.payload_template)
        layout.addWidget(self._tbl_webhooks)

        w_btns = QHBoxLayout()
        btn_add_w = QPushButton("Add Webhook")
        btn_add_w.clicked.connect(
            lambda: self._add_webhook_row(
                "", "http://localhost:5678/webhook/vibes", "POST",
                '{"transcript": "{transcript}", "app": "{app}", "timestamp": "{timestamp}"}',
            )
        )
        btn_del_w = QPushButton("Remove Selected")
        btn_del_w.clicked.connect(lambda: self._remove_selected_row(self._tbl_webhooks))
        self._btn_test_wh = QPushButton("Test Selected Webhook")
        self._btn_test_wh.clicked.connect(self._test_selected_webhook)
        self._lbl_wh_status = QLabel("")
        btn_save_pt = QPushButton("Save Power Tools")
        btn_save_pt.setObjectName("PrimaryBtn")
        btn_save_pt.clicked.connect(self._save_all_settings)
        w_btns.addWidget(btn_add_w)
        w_btns.addWidget(btn_del_w)
        w_btns.addWidget(self._btn_test_wh)
        w_btns.addWidget(self._lbl_wh_status)
        w_btns.addStretch()
        w_btns.addWidget(btn_save_pt)
        layout.addLayout(w_btns)

        layout.addWidget(QLabel("Workspace Routines ('Vibe Modes')"))
        self._tbl_routines = QTableWidget(0, 2)
        self._tbl_routines.setHorizontalHeaderLabels(["Routine Name", "Steps (JSON array of {action, value})"])
        self._tbl_routines.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for r in self.config.routines:
            self._add_routine_row(r.name, json.dumps([s.model_dump() for s in r.steps]))
        layout.addWidget(self._tbl_routines)

        r_btns = QHBoxLayout()
        btn_add_r = QPushButton("Add Routine")
        btn_add_r.clicked.connect(
            lambda: self._add_routine_row(
                "focus mode", '[{"action": "set_volume", "value": "30"}, {"action": "start_timer", "value": "1500"}]'
            )
        )
        btn_del_r = QPushButton("Remove Selected")
        btn_del_r.clicked.connect(lambda: self._remove_selected_row(self._tbl_routines))
        btn_run_r = QPushButton("Run Routine")
        btn_run_r.clicked.connect(self._run_selected_routine)
        r_btns.addWidget(btn_add_r)
        r_btns.addWidget(btn_del_r)
        r_btns.addWidget(btn_run_r)
        r_btns.addStretch()
        layout.addLayout(r_btns)

        layout.addWidget(QLabel("Website Bookmarks (say 'open <name>' or '<name>')"))
        self._tbl_bookmarks = QTableWidget(0, 2)
        self._tbl_bookmarks.setHorizontalHeaderLabels(["Name", "URL"])
        self._tbl_bookmarks.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for bname, burl in self.config.custom_bookmarks.items():
            self._add_bookmark_row(bname, burl)
        layout.addWidget(self._tbl_bookmarks)

        bm_btns = QHBoxLayout()
        btn_add_bm = QPushButton("Add Bookmark")
        btn_add_bm.clicked.connect(lambda: self._add_bookmark_row("", "https://"))
        btn_del_bm = QPushButton("Remove Selected")
        btn_del_bm.clicked.connect(lambda: self._remove_selected_row(self._tbl_bookmarks))
        bm_btns.addWidget(btn_add_bm)
        bm_btns.addWidget(btn_del_bm)
        bm_btns.addStretch()
        layout.addLayout(bm_btns)

        layout.addWidget(QLabel("Vibes Vault — Live Search"))
        v_search_row = QHBoxLayout()
        self._edt_vault_search = QLineEdit()
        self._edt_vault_search.setPlaceholderText("Search saved voice notes...")
        self._edt_vault_search.textChanged.connect(self._refresh_vault_view)
        btn_vault_refresh = QPushButton("Refresh")
        btn_vault_refresh.clicked.connect(lambda: self._refresh_vault_view(self._edt_vault_search.text()))
        v_search_row.addWidget(self._edt_vault_search)
        v_search_row.addWidget(btn_vault_refresh)
        layout.addLayout(v_search_row)

        self._txt_vault_results = QTextEdit()
        self._txt_vault_results.setReadOnly(True)
        self._txt_vault_results.setMaximumHeight(110)
        layout.addWidget(self._txt_vault_results)
        self._refresh_vault_view("")

        cheat = QTextEdit()
        cheat.setReadOnly(True)
        cheat.setMaximumHeight(130)
        cheat.setPlainText(POWER_PACK_CHEATSHEET)
        layout.addWidget(QLabel("Suit OS Command Reference:"))
        layout.addWidget(cheat)

        layout.addWidget(QLabel("Modular Skills (%APPDATA%\\Vibes\\skills\\*.py)"))
        sk_row = QHBoxLayout()
        self._lbl_skills_list = QLabel("Loading skills...")
        btn_reload_sk = QPushButton("Reload Skills")
        btn_reload_sk.clicked.connect(lambda: self._refresh_skills_view(reload_disk=True))
        btn_open_sk = QPushButton("Open Skills Folder")
        btn_open_sk.clicked.connect(self._open_skills_folder)
        sk_row.addWidget(self._lbl_skills_list, 1)
        sk_row.addWidget(btn_reload_sk)
        sk_row.addWidget(btn_open_sk)
        layout.addLayout(sk_row)
        self._refresh_skills_view()

        scroll.setWidget(tab)
        return scroll

    def _refresh_skills_view(self, reload_disk: bool = False) -> None:
        if self._skill_registry is None:
            self._skill_registry = SkillRegistry()
        reg = self._skill_registry
        if reload_disk:
            reg.reload_skills()
        skills = reg.list_skills()
        names = ", ".join(s.name for s in skills) or "none"
        self._lbl_skills_list.setText(f"{len(skills)} skill(s): {names}")

    @staticmethod
    def _open_skills_folder() -> None:
        import os
        import sys

        if sys.platform == "win32":
            os.startfile(str(get_skills_dir()))  # noqa: S606

    # ------------------------------------------------------------------
    # Page 5: Dictionary & Tone
    # ------------------------------------------------------------------
    def _build_dictionary_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("Language / Hinglish Mode:"))
        self._cmb_lang_mode = QComboBox()
        for lbl, val in [
            ("English (Default)", "english"),
            ("Hinglish (Romanized Latin Script)", "hinglish_roman"),
            ("Hinglish / Hindi → Polished English", "hinglish_to_english"),
        ]:
            self._cmb_lang_mode.addItem(lbl, val)
        l_idx = self._cmb_lang_mode.findData(self.config.language_mode)
        self._cmb_lang_mode.setCurrentIndex(l_idx if l_idx >= 0 else 0)
        self._cmb_lang_mode.currentIndexChanged.connect(self._refresh_language_warning)
        lang_row.addWidget(self._cmb_lang_mode)
        lang_row.addStretch()
        layout.addLayout(lang_row)

        layout.addWidget(QLabel("Custom Vocabulary Replacements"))
        self._tbl_vocab = QTableWidget(0, 2)
        self._tbl_vocab.setHorizontalHeaderLabels(["Spoken Phrase", "Replacement"])
        self._tbl_vocab.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for src, dst in self.config.custom_vocabulary.items():
            self._add_vocab_row(src, dst)
        layout.addWidget(self._tbl_vocab)

        v_btns = QHBoxLayout()
        btn_add_v = QPushButton("Add Word")
        btn_add_v.clicked.connect(lambda: self._add_vocab_row("", ""))
        btn_del_v = QPushButton("Remove Selected")
        btn_del_v.clicked.connect(lambda: self._remove_selected_row(self._tbl_vocab))
        v_btns.addWidget(btn_add_v)
        v_btns.addWidget(btn_del_v)
        v_btns.addStretch()
        layout.addLayout(v_btns)

        layout.addWidget(QLabel("Per-App Tone Presets"))
        self._tbl_tones = QTableWidget(0, 2)
        self._tbl_tones.setHorizontalHeaderLabels(["Process Name", "Tone"])
        self._tbl_tones.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for proc, tone in self.config.app_tones.items():
            self._add_tone_row(proc, tone)
        layout.addWidget(self._tbl_tones)

        t_btns = QHBoxLayout()
        btn_add_t = QPushButton("Add App Preset")
        btn_add_t.clicked.connect(lambda: self._add_tone_row("", "professional"))
        btn_del_t = QPushButton("Remove Selected")
        btn_del_t.clicked.connect(lambda: self._remove_selected_row(self._tbl_tones))
        btn_save_dt = QPushButton("Save Dictionary & Tone")
        btn_save_dt.setObjectName("PrimaryBtn")
        btn_save_dt.clicked.connect(self._save_all_settings)
        t_btns.addWidget(btn_add_t)
        t_btns.addWidget(btn_del_t)
        t_btns.addStretch()
        t_btns.addWidget(btn_save_dt)
        layout.addLayout(t_btns)
        return tab

    # ------------------------------------------------------------------
    # Page 6: Settings
    # ------------------------------------------------------------------
    def _build_settings_tab(self) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(18, 18, 18, 18)
        form = QFormLayout()
        form.setSpacing(10)

        self._cmb_stt_backend = QComboBox()
        self._cmb_stt_backend.addItems(["local", "api"])
        self._cmb_stt_backend.setCurrentText(self.config.stt.backend)
        self._cmb_stt_backend.currentIndexChanged.connect(self._refresh_language_warning)
        form.addRow("STT Backend:", self._cmb_stt_backend)

        self._cmb_local_model = QComboBox()
        self._cmb_local_model.addItems(["tiny.en", "base.en", "base", "small", "large-v3-turbo"])
        self._cmb_local_model.setCurrentText(self.config.stt.local_model)
        self._cmb_local_model.currentIndexChanged.connect(self._refresh_language_warning)
        form.addRow("Local Whisper Model:", self._cmb_local_model)

        self._lbl_lang_warning = QLabel(
            "Note: Hinglish mode works best with a multilingual model ('small' or 'large-v3-turbo') or Cloud Whisper API."
        )
        self._lbl_lang_warning.setStyleSheet("color: #FBBF24; font-size: 12px;")
        self._lbl_lang_warning.setWordWrap(True)
        self._lbl_lang_warning.hide()
        form.addRow("", self._lbl_lang_warning)

        self._edt_stt_url = QLineEdit(self.config.stt.api_base_url)
        form.addRow("Whisper API Base URL:", self._edt_stt_url)
        self._edt_stt_key = QLineEdit(self.config.stt.api_key)
        self._edt_stt_key.setEchoMode(QLineEdit.Password)
        form.addRow("Whisper API Key:", self._edt_stt_key)

        self._cmb_llm_backend = QComboBox()
        self._cmb_llm_backend.addItems(["gemini", "openai_compatible"])
        self._cmb_llm_backend.setCurrentText(self.config.llm.backend)
        form.addRow("LLM Backend:", self._cmb_llm_backend)

        self._edt_gemini_key = QLineEdit(self.config.llm.gemini_api_key)
        self._edt_gemini_key.setEchoMode(QLineEdit.Password)
        form.addRow("Gemini API Key:", self._edt_gemini_key)

        self._cmb_gemini_model = QComboBox()
        self._cmb_gemini_model.setEditable(True)
        self._cmb_gemini_model.addItems(["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"])
        self._cmb_gemini_model.setCurrentText(self.config.llm.gemini_model)
        form.addRow("Gemini Model:", self._cmb_gemini_model)

        self._edt_oai_url = QLineEdit(self.config.llm.openai_base_url)
        form.addRow("OpenAI/Ollama Base URL:", self._edt_oai_url)
        self._edt_oai_key = QLineEdit(self.config.llm.openai_api_key)
        self._edt_oai_key.setEchoMode(QLineEdit.Password)
        form.addRow("OpenAI-Compat API Key:", self._edt_oai_key)
        self._edt_oai_model = QLineEdit(self.config.llm.openai_model)
        form.addRow("OpenAI-Compat Model:", self._edt_oai_model)

        self._cmb_ptt_key = QComboBox()
        for label, val in [
            ("Tilde / Backtick (`)", "tilde"),
            ("Right Alt (AltGr)", "alt_gr"),
            ("Left Ctrl + Win", "ctrl_l+win"),
            ("Caps Lock", "caps_lock"),
            ("Right Ctrl", "ctrl_r"),
        ]:
            self._cmb_ptt_key.addItem(label, val)
        cur_ptt = "alt_gr" if self.config.hotkeys.push_to_talk in ("alt_r", "alt_gr", "right_alt") else self.config.hotkeys.push_to_talk
        idx = self._cmb_ptt_key.findData(cur_ptt)
        self._cmb_ptt_key.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow("Push-to-Talk Hotkey:", self._cmb_ptt_key)

        cue_row = QHBoxLayout()
        self._chk_audio_cues = QCheckBox("Enable Audio Cues")
        self._chk_audio_cues.setChecked(self.config.audio_cues.enabled)
        self._sld_cue_vol = QSlider(Qt.Horizontal)
        self._sld_cue_vol.setRange(0, 100)
        self._sld_cue_vol.setValue(int(self.config.audio_cues.volume * 100))
        cue_row.addWidget(self._chk_audio_cues)
        cue_row.addWidget(QLabel("Volume:"))
        cue_row.addWidget(self._sld_cue_vol)
        form.addRow("Audio Feedback:", cue_row)

        self._chk_unicode = QCheckBox("Use Unicode SendInput fallback")
        self._chk_unicode.setChecked(self.config.injection.prefer_unicode_fallback)
        form.addRow("", self._chk_unicode)

        self._chk_startup = QCheckBox("Run Vibes on Windows Startup")
        self._chk_startup.setChecked(self.config.run_on_startup)
        form.addRow("", self._chk_startup)

        self._chk_hands_free = QCheckBox("Enable Hands-Free Wake Word ('Hey Jarvis')")
        self._chk_hands_free.setChecked(self.config.hands_free.enabled)
        form.addRow("Hands-Free Mode:", self._chk_hands_free)
        self._edt_wake_model = QLineEdit(self.config.hands_free.wake_word_model)
        form.addRow("Wake Word Model:", self._edt_wake_model)
        self._chk_followup = QCheckBox("6s Conversational Follow-Up Window")
        self._chk_followup.setChecked(self.config.hands_free.follow_up_window_enabled)
        form.addRow("", self._chk_followup)

        cdp_row = QHBoxLayout()
        self._edt_cdp_url = QLineEdit(self.config.web_agent.cdp_url)
        btn_launch_edge = QPushButton("Launch Edge with Vibes Control")
        btn_launch_edge.clicked.connect(self._launch_edge_cdp)
        cdp_row.addWidget(self._edt_cdp_url)
        cdp_row.addWidget(btn_launch_edge)
        form.addRow("Browser CDP URL:", cdp_row)

        self._cmb_pref_browser = QComboBox()
        self._cmb_pref_browser.addItems(["edge", "default", "chrome"])
        self._cmb_pref_browser.setCurrentText(self.config.web_agent.preferred_browser)
        form.addRow("Preferred Browser:", self._cmb_pref_browser)

        tts_row = QHBoxLayout()
        self._chk_tts = QCheckBox("Enable Voice Replies")
        self._chk_tts.setChecked(self.config.tts.enabled)
        self._cmb_tts_engine = QComboBox()
        self._cmb_tts_engine.addItems(["auto", "edge_neural", "kokoro", "local_api", "sapi"])
        self._cmb_tts_engine.setCurrentText(self.config.tts.engine)
        self._sld_tts_rate = QSlider(Qt.Horizontal)
        self._sld_tts_rate.setRange(-5, 5)
        self._sld_tts_rate.setValue(self.config.tts.rate)
        tts_row.addWidget(self._chk_tts)
        tts_row.addWidget(self._cmb_tts_engine)
        tts_row.addWidget(QLabel("Speed:"))
        tts_row.addWidget(self._sld_tts_rate)
        form.addRow("Voice Replies:", tts_row)

        md_row = QHBoxLayout()
        self._edt_md_folder = QLineEdit(self.config.notes.markdown_folder)
        btn_md_browse = QPushButton("Browse...")
        btn_md_browse.clicked.connect(self._browse_md_folder)
        md_row.addWidget(self._edt_md_folder)
        md_row.addWidget(btn_md_browse)
        form.addRow("Vault Markdown Folder:", md_row)

        self._edt_extra_folders = QLineEdit("; ".join(self.config.file_finder.extra_folders))
        form.addRow("File Finder Extra Folders:", self._edt_extra_folders)

        layout.addLayout(form)

        btn_row = QHBoxLayout()
        self._btn_test_conn = QPushButton("Test LLM Connection")
        self._btn_test_conn.clicked.connect(self._test_connection)
        self._lbl_test_status = QLabel("")
        btn_save = QPushButton("Save Settings")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_all_settings)
        btn_row.addWidget(self._btn_test_conn)
        btn_row.addWidget(self._lbl_test_status)
        btn_row.addStretch()
        btn_row.addWidget(btn_save)
        layout.addLayout(btn_row)
        layout.addStretch()

        scroll.setWidget(tab)
        return scroll

    # ------------------------------------------------------------------
    # Shared Helpers & Persistence
    # ------------------------------------------------------------------
    def _add_vocab_row(self, src: str, dst: str) -> None:
        r = self._tbl_vocab.rowCount()
        self._tbl_vocab.insertRow(r)
        self._tbl_vocab.setItem(r, 0, QTableWidgetItem(src))
        self._tbl_vocab.setItem(r, 1, QTableWidgetItem(dst))

    def _add_tone_row(self, proc: str, tone: str) -> None:
        r = self._tbl_tones.rowCount()
        self._tbl_tones.insertRow(r)
        self._tbl_tones.setItem(r, 0, QTableWidgetItem(proc))
        combo = QComboBox()
        combo.addItems(["casual", "professional", "technical"])
        combo.setCurrentText(tone if tone in ("casual", "professional", "technical") else "professional")
        self._tbl_tones.setCellWidget(r, 1, combo)

    def _add_snippet_row(self, trig: str, content: str) -> None:
        r = self._tbl_snippets.rowCount()
        self._tbl_snippets.insertRow(r)
        self._tbl_snippets.setItem(r, 0, QTableWidgetItem(trig))
        self._tbl_snippets.setItem(r, 1, QTableWidgetItem(content))

    def _add_webhook_row(self, trig: str, url: str, method: str, payload: str) -> None:
        r = self._tbl_webhooks.rowCount()
        self._tbl_webhooks.insertRow(r)
        self._tbl_webhooks.setItem(r, 0, QTableWidgetItem(trig))
        self._tbl_webhooks.setItem(r, 1, QTableWidgetItem(url))
        cmb = QComboBox()
        cmb.addItems(["POST", "GET", "PUT"])
        cmb.setCurrentText(method.upper() if method.upper() in ("POST", "GET", "PUT") else "POST")
        self._tbl_webhooks.setCellWidget(r, 2, cmb)
        self._tbl_webhooks.setItem(r, 3, QTableWidgetItem(payload))

    def _add_routine_row(self, name: str, steps_json: str) -> None:
        r = self._tbl_routines.rowCount()
        self._tbl_routines.insertRow(r)
        self._tbl_routines.setItem(r, 0, QTableWidgetItem(name))
        self._tbl_routines.setItem(r, 1, QTableWidgetItem(steps_json))

    def _add_bookmark_row(self, name: str, url: str) -> None:
        r = self._tbl_bookmarks.rowCount()
        self._tbl_bookmarks.insertRow(r)
        self._tbl_bookmarks.setItem(r, 0, QTableWidgetItem(name))
        self._tbl_bookmarks.setItem(r, 1, QTableWidgetItem(url))

    @staticmethod
    def _remove_selected_row(tbl: QTableWidget) -> None:
        row = tbl.currentRow()
        if row >= 0:
            tbl.removeRow(row)

    def _refresh_vault_view(self, query: str) -> None:
        try:
            vault = NotesVault(markdown_folder=self.config.notes.markdown_folder)
            self._txt_vault_results.setMarkdown(vault.format_notes_markdown(query=query, limit=12))
        except Exception as exc:
            self._txt_vault_results.setPlainText(f"Vault unavailable: {exc}")

    def _run_selected_routine(self) -> None:
        row = self._tbl_routines.currentRow()
        if row < 0:
            return
        name_item = self._tbl_routines.item(row, 0)
        if name_item and name_item.text().strip():
            self._save_all_settings()
            self.run_routine_requested.emit(name_item.text().strip())

    def _test_selected_webhook(self) -> None:
        row = self._tbl_webhooks.currentRow()
        if row < 0:
            self._lbl_wh_status.setText("Select a row first.")
            return
        trig = self._tbl_webhooks.item(row, 0).text().strip() if self._tbl_webhooks.item(row, 0) else "test"
        url = self._tbl_webhooks.item(row, 1).text().strip() if self._tbl_webhooks.item(row, 1) else ""
        m_widget = self._tbl_webhooks.cellWidget(row, 2)
        method = m_widget.currentText() if isinstance(m_widget, QComboBox) else "POST"
        payload = self._tbl_webhooks.item(row, 3).text() if self._tbl_webhooks.item(row, 3) else ""
        wh = WebhookTrigger(trigger_phrase=trig, url=url, method=method, payload_template=payload)
        self._btn_test_wh.setEnabled(False)
        self._lbl_wh_status.setText("Testing...")

        def _worker() -> None:
            ok, msg = asyncio.run(fire_webhook(wh, transcript="Vibes webhook test", app="control_center"))
            self._webhook_test_done.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_test_webhook_result(self, ok: bool, msg: str) -> None:
        self._btn_test_wh.setEnabled(True)
        color = "#34D399" if ok else "#F87171"
        self._lbl_wh_status.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._lbl_wh_status.setText(msg)

    def _refresh_language_warning(self) -> None:
        lang = self._cmb_lang_mode.currentData() if hasattr(self, "_cmb_lang_mode") else "english"
        backend = self._cmb_stt_backend.currentText() if hasattr(self, "_cmb_stt_backend") else "local"
        model = self._cmb_local_model.currentText() if hasattr(self, "_cmb_local_model") else "base.en"
        show_warn = (lang != "english") and (backend == "local") and model.endswith(".en")
        if hasattr(self, "_lbl_lang_warning"):
            self._lbl_lang_warning.setVisible(show_warn)

    def update_mic_level(self, rms: float) -> None:
        self._mic_bar.setValue(int(max(0, min(100, rms * 100))))

    def update_stt_status(self, status: str) -> None:
        self._lbl_stt_engine_status.setText(f"STT Engine: {status}")

    def set_pill_checked(self, checked: bool) -> None:
        self._chk_pill_master.blockSignals(True)
        self._chk_pill_master.setChecked(checked)
        self._chk_pill_master.blockSignals(False)

    def add_invocation_record(self, record: InvocationRecord) -> None:
        self._records.insert(0, record)
        if len(self._records) > 50:
            self._records.pop()
        self._lbl_stt_ms.setText(f"{record.latency.stt_ms:.0f} ms")
        self._lbl_router_ms.setText(f"{record.latency.router_ms:.0f} ms")
        self._lbl_action_ms.setText(f"{record.latency.action_ms:.0f} ms")
        self._lbl_total_ms.setText(f"{record.latency.total_ms:.0f} ms")
        label = f"[{record.timestamp}] {record.process_name or 'Desktop'} — {record.raw_transcript[:36]}"
        self._inv_list.insertItem(0, QListWidgetItem(label))
        if self._inv_list.count() > 50:
            self._inv_list.takeItem(self._inv_list.count() - 1)
        self._inv_list.setCurrentRow(0)

    def _on_record_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._records):
            return
        rec = self._records[row]
        self._lbl_inv_meta.setText(
            f"App: {rec.process_name}  |  Title: {rec.window_title[:45]}  |  "
            f"Input Focused: {rec.is_input_focused}  |  Router: {rec.router_source}"
        )
        self._txt_transcript.setPlainText(
            f"RAW: {rec.raw_transcript}\nCLEANED: {rec.cleaned_text or '(none)'}"
        )
        self._txt_actions.setPlainText(json.dumps([a.model_dump() for a in rec.actions], indent=2))
        self._lbl_uia_count.setText(f"Captured UIA Nodes ({len(rec.uia_nodes)}):")
        self._tree_uia.clear()
        for n in rec.uia_nodes:
            self._tree_uia.addTopLevelItem(QTreeWidgetItem([str(n.id), n.type, n.name, str(n.bounds)]))

    def _copy_selected_record(self) -> None:
        row = self._inv_list.currentRow()
        if 0 <= row < len(self._records):
            rec = self._records[row]
            pyperclip.copy(rec.cleaned_text or json.dumps([a.model_dump() for a in rec.actions], indent=2))

    def _collect_config_from_ui(self) -> VibesConfig:
        cfg = self.config.model_copy(deep=True)
        cfg.overlay.enabled = self._chk_pill_master.isChecked()
        cfg.language_mode = self._cmb_lang_mode.currentData() or "english"
        cfg.stt.backend = self._cmb_stt_backend.currentText()  # type: ignore[assignment]
        cfg.stt.local_model = self._cmb_local_model.currentText()
        cfg.stt.api_base_url = self._edt_stt_url.text().strip()
        cfg.stt.api_key = self._edt_stt_key.text().strip()

        cfg.llm.backend = self._cmb_llm_backend.currentText()  # type: ignore[assignment]
        cfg.llm.gemini_api_key = self._edt_gemini_key.text().strip()
        cfg.llm.gemini_model = self._cmb_gemini_model.currentText().strip() or "gemini-4-hydrogen"
        cfg.llm.openai_base_url = self._edt_oai_url.text().strip()
        cfg.llm.openai_api_key = self._edt_oai_key.text().strip()
        cfg.llm.openai_model = self._edt_oai_model.text().strip()

        cfg.hotkeys.push_to_talk = self._cmb_ptt_key.currentData() or "tilde"
        cfg.audio_cues.enabled = self._chk_audio_cues.isChecked()
        cfg.audio_cues.volume = self._sld_cue_vol.value() / 100.0
        cfg.injection.prefer_unicode_fallback = self._chk_unicode.isChecked()
        cfg.run_on_startup = self._chk_startup.isChecked()
        cfg.hands_free.enabled = self._chk_hands_free.isChecked()
        cfg.hands_free.wake_word_model = self._edt_wake_model.text().strip() or "hey_jarvis"
        cfg.hands_free.follow_up_window_enabled = self._chk_followup.isChecked()
        cfg.web_agent.cdp_url = self._edt_cdp_url.text().strip() or "http://localhost:9222"
        cfg.web_agent.preferred_browser = self._cmb_pref_browser.currentText()  # type: ignore[assignment]
        cfg.tts.enabled = self._chk_tts.isChecked()
        cfg.tts.engine = (self._cmb_vs_tts.currentData() or self._cmb_tts_engine.currentText() or "auto")  # type: ignore[assignment]
        cfg.tts.kokoro_voice = self._cmb_kokoro_voice.currentText()
        cfg.tts.kokoro_blend = self._edt_kokoro_blend.text().strip()
        cfg.tts.expressive_prosody = self._chk_prosody.isChecked()
        cfg.tts.rate = self._sld_tts_rate.value()
        cfg.stt.local_backend = self._cmb_stt_local_backend.currentData() or "faster_whisper"
        cfg.stt.mic_conditioning = self._chk_mic_cond.isChecked()
        cfg.audio_cues.soundscapes_enabled = self._chk_soundscapes.isChecked()
        cfg.suit_sense.boot_briefing = self._chk_boot_briefing.isChecked()
        cfg.suit_sense.pinned_repos = [p.strip() for p in self._edt_pinned_repos.text().split(";") if p.strip()]
        cfg.ui.spotlight_opacity = self._sld_spotlight_op.value() / 100.0
        cfg.bridge.enabled = self._chk_lan_bridge.isChecked()

        hw_devs: list[HardwareDeviceConfig] = []
        for r in range(self._tbl_hw.rowCount()):
            n_i = self._tbl_hw.item(r, 0)
            k_i = self._tbl_hw.item(r, 1)
            e_i = self._tbl_hw.item(r, 2)
            c_i = self._tbl_hw.item(r, 3)
            if n_i and n_i.text().strip():
                kind_v = (k_i.text().strip().lower() if k_i else "http")
                if kind_v not in ("http", "serial"):
                    kind_v = "http"
                cmds_map: dict[str, str] = {}
                for pair in (c_i.text() if c_i else "").split(";"):
                    if "=" in pair:
                        ck, cv = pair.split("=", 1)
                        if ck.strip():
                            cmds_map[ck.strip().lower()] = cv.strip()
                hw_devs.append(
                    HardwareDeviceConfig(
                        name=n_i.text().strip(),
                        kind=kind_v,  # type: ignore[arg-type]
                        endpoint=e_i.text().strip() if e_i else "",
                        commands=cmds_map,
                    )
                )
        cfg.bridge.devices = hw_devs

        # Omni & MCP (v7.0)
        cfg.system_audio.enabled = self._chk_sys_audio.isChecked()
        cfg.system_audio.banter_enabled = self._chk_sys_audio_banter.isChecked()
        cfg.rewind.enabled = self._chk_rewind.isChecked()
        cfg.rewind.retention_hours = self._sld_rewind_hrs.value()
        cfg.gestures.enabled = self._chk_gestures.isChecked()
        cfg.game_mode.auto_enabled = self._chk_game_mode.isChecked()
        cfg.obs.host = self._edt_obs_host.text().strip() or "127.0.0.1"
        try:
            cfg.obs.port = int(self._edt_obs_port.text().strip() or 4455)
        except ValueError:
            cfg.obs.port = 4455
        cfg.obs.password = self._edt_obs_pw.text()
        cfg.knowledge.folders = [
            self._lst_rag_folders.item(i).text()
            for i in range(self._lst_rag_folders.count())
        ]
        autos: list[AutomationRule] = []
        for r in range(self._tbl_auto.rowCount()):
            en_i = self._tbl_auto.item(r, 0)
            nm_i = self._tbl_auto.item(r, 1)
            tt_i = self._tbl_auto.item(r, 2)
            tv_i = self._tbl_auto.item(r, 3)
            at_i = self._tbl_auto.item(r, 4)
            av_i = self._tbl_auto.item(r, 5)
            if nm_i and nm_i.text().strip():
                autos.append(
                    AutomationRule(
                        name=nm_i.text().strip(),
                        enabled=(en_i.text().strip().lower() == "true") if en_i else False,
                        trigger_type=(tt_i.text().strip() if tt_i else "app_opened"),
                        trigger_value=(tv_i.text().strip() if tv_i else ""),
                        action_type=(at_i.text().strip() if at_i else "speak_alert"),
                        action_value=(av_i.text().strip() if av_i else ""),
                    )
                )
        cfg.automations = autos
        cfg.notes.markdown_folder = self._edt_md_folder.text().strip()
        cfg.file_finder.extra_folders = [f.strip() for f in self._edt_extra_folders.text().split(";") if f.strip()]

        # Suit & Banter
        cfg.persona.active_persona = self._cmb_persona.currentData() or "karen"
        cfg.persona.banter_level = self._sld_banter.value()
        cfg.ui.hud_style = self._cmb_hud_style.currentData() or "dynamic_island"
        cfg.ui.theme = self._cmb_theme.currentData() or "homecoming_cyan"
        cfg.ui.island_hover_expand = self._chk_island_hover.isChecked()
        cfg.ui.island_file_shelf = self._chk_island_shelf.isChecked()
        cfg.speech.proactive_speech_mode = self._cmb_speech_policy.currentData() or "visual_only"
        cfg.screen_watch.enabled = self._chk_screen_watch.isChecked()
        cfg.screen_watch.vision_enabled = self._chk_vision_watch.isChecked()
        cfg.screen_watch.local_vlm_url = self._edt_vlm_url.text().strip()
        cfg.screen_watch.local_vlm_model = self._edt_vlm_model.text().strip()
        cfg.suit_sense.startup_greeting = self._chk_sense_greet.isChecked()
        cfg.suit_sense.low_battery_alert = self._chk_sense_bat.isChecked()
        cfg.suit_sense.high_ram_alert = self._chk_sense_ram.isChecked()
        cfg.suit_sense.hydration_nudge = self._chk_sense_hyd.isChecked()
        cfg.music.now_playing_ticker = self._chk_now_playing.isChecked()
        cfg.music.dance_mode_enabled = self._chk_dance_mode.isChecked()
        cfg.music.song_banter_enabled = self._chk_song_banter.isChecked()
        cfg.sentry.enabled = self._chk_sentry.isChecked()
        cfg.sentry.shoulder_surf_action = self._cmb_sentry_act.currentData() or "notify_only"

        banter_rules: list[ScreenBanterRule] = []
        for r in range(self._tbl_banter.rowCount()):
            rid = self._tbl_banter.item(r, 0).text().strip() if self._tbl_banter.item(r, 0) else f"rule_{r}"
            kws = [k.strip() for k in (self._tbl_banter.item(r, 1).text() if self._tbl_banter.item(r, 1) else "").split(",") if k.strip()]
            lvl_str = self._tbl_banter.item(r, 2).text().strip() if self._tbl_banter.item(r, 2) else "1"
            resps = [x.strip() for x in (self._tbl_banter.item(r, 3).text() if self._tbl_banter.item(r, 3) else "").split("|") if x.strip()]
            if kws and resps:
                banter_rules.append(
                    ScreenBanterRule(
                        id=rid or f"rule_{r}",
                        keywords=kws,
                        responses=resps,
                        min_banter_level=int(lvl_str) if lvl_str.isdigit() else 1,
                    )
                )
        cfg.screen_watch.rules = banter_rules

        vocab: dict[str, str] = {}
        for r in range(self._tbl_vocab.rowCount()):
            k_i, v_i = self._tbl_vocab.item(r, 0), self._tbl_vocab.item(r, 1)
            if k_i and v_i and k_i.text().strip():
                vocab[k_i.text().strip()] = v_i.text().strip()
        cfg.custom_vocabulary = vocab

        tones: dict[str, str] = {}
        for r in range(self._tbl_tones.rowCount()):
            p_i, w = self._tbl_tones.item(r, 0), self._tbl_tones.cellWidget(r, 1)
            if p_i and isinstance(w, QComboBox) and p_i.text().strip():
                tones[p_i.text().strip().lower()] = w.currentText()
        cfg.app_tones = tones  # type: ignore[assignment]

        snippets: list[VoiceSnippet] = []
        for r in range(self._tbl_snippets.rowCount()):
            t_i, c_i = self._tbl_snippets.item(r, 0), self._tbl_snippets.item(r, 1)
            if t_i and c_i and t_i.text().strip():
                snippets.append(VoiceSnippet(trigger_phrase=t_i.text().strip(), content=c_i.text()))
        cfg.snippets = snippets

        webhooks: list[WebhookTrigger] = []
        for r in range(self._tbl_webhooks.rowCount()):
            t_i, u_i = self._tbl_webhooks.item(r, 0), self._tbl_webhooks.item(r, 1)
            m_w, p_i = self._tbl_webhooks.cellWidget(r, 2), self._tbl_webhooks.item(r, 3)
            if t_i and u_i and t_i.text().strip() and u_i.text().strip():
                webhooks.append(
                    WebhookTrigger(
                        trigger_phrase=t_i.text().strip(),
                        url=u_i.text().strip(),
                        method=m_w.currentText() if isinstance(m_w, QComboBox) else "POST",
                        payload_template=p_i.text() if p_i else "",
                    )
                )
        cfg.webhooks = webhooks

        routines: list[WorkspaceRoutine] = []
        for r in range(self._tbl_routines.rowCount()):
            n_i, s_i = self._tbl_routines.item(r, 0), self._tbl_routines.item(r, 1)
            if n_i and n_i.text().strip():
                try:
                    steps = [RoutineStep.model_validate(st) for st in json.loads(s_i.text() if s_i else "[]")]
                except Exception:
                    steps = []
                routines.append(WorkspaceRoutine(name=n_i.text().strip(), steps=steps))
        cfg.routines = routines

        bookmarks: dict[str, str] = {}
        for r in range(self._tbl_bookmarks.rowCount()):
            k_i, v_i = self._tbl_bookmarks.item(r, 0), self._tbl_bookmarks.item(r, 1)
            if k_i and v_i and k_i.text().strip() and v_i.text().strip():
                bookmarks[k_i.text().strip().lower()] = v_i.text().strip()
        cfg.custom_bookmarks = bookmarks
        return cfg

    def _save_all_settings(self) -> None:
        new_cfg = self._collect_config_from_ui()
        if new_cfg.run_on_startup != self.config.run_on_startup:
            set_windows_startup(new_cfg.run_on_startup)
        new_cfg.save()
        self.config = new_cfg
        self._apply_theme_qss(new_cfg.ui.theme)
        self._lbl_hotkey.setText(
            f"PTT: {new_cfg.hotkeys.push_to_talk.upper()}  |  "
            f"Radial: {new_cfg.ui.radial_hotkey.upper()}  |  Abort: ESC"
        )
        self.config_saved.emit(new_cfg)
        self._lbl_test_status.setText("Saved!")

    def _test_connection(self) -> None:
        self._btn_test_conn.setEnabled(False)
        self._lbl_test_status.setText("Testing...")
        temp_cfg = self._collect_config_from_ui()
        router = SmartRouter(temp_cfg)
        threading.Thread(
            target=lambda: self._connection_test_done.emit(*asyncio.run(router.test_connection())),
            daemon=True,
        ).start()

    def _on_test_connection_result(self, ok: bool, msg: str) -> None:
        self._btn_test_conn.setEnabled(True)
        color = "#34D399" if ok else "#F87171"
        self._lbl_test_status.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._lbl_test_status.setText(msg)

    def _launch_edge_cdp(self) -> None:
        ok, msg = launch_edge_with_cdp(9222)
        color = "#34D399" if ok else "#F87171"
        self._lbl_test_status.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._lbl_test_status.setText(msg)

    def _browse_md_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Vibes Vault Markdown Folder")
        if folder:
            self._edt_md_folder.setText(folder)

    def _on_home_hf_toggled(self, checked: bool) -> None:
        self._chk_hands_free.setChecked(checked)
        self._save_all_settings()

    def _on_home_tts_toggled(self, checked: bool) -> None:
        self._chk_tts.setChecked(checked)
        self._save_all_settings()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()
