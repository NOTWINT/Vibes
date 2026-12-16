"""Feature Atlas UI Page: searchable, filterable dark-glassmorphic card grid."""

from __future__ import annotations

from typing import Callable

import pyperclip
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from vibes import APP_VERSION
from vibes.registry.catalog import FEATURE_CATEGORIES, FeatureCatalog, FeatureEntry, set_nested_attr


class FeatureAtlasPage(QWidget):
    """Searchable Feature Atlas dashboard for all Vibes v1.0–v8.4 capabilities."""

    def __init__(
        self,
        catalog: FeatureCatalog,
        get_config_fn: Callable,
        on_toggle_config: Callable[[], None] | None = None,
        on_run_action: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.catalog = catalog
        self._get_config = get_config_fn
        self._on_toggle_config = on_toggle_config
        self._on_run_action = on_run_action
        self._selected_category = "All"

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        hdr = QLabel(f"Feature Atlas — Every Vibes Capability (v{APP_VERSION})")
        hdr.setObjectName("HeaderTitle")
        root.addWidget(hdr)

        # Search + Active Only row
        top_row = QHBoxLayout()
        self._edt_search = QLineEdit()
        self._edt_search.setPlaceholderText("Search features, codenames (e.g. Scouter, Sharingan), or voice triggers...")
        self._edt_search.textChanged.connect(self.refresh_cards)
        self._chk_active_only = QCheckBox("Active Only")
        self._chk_active_only.toggled.connect(self.refresh_cards)
        self._lbl_count = QLabel("")
        top_row.addWidget(self._edt_search, 1)
        top_row.addWidget(self._chk_active_only)
        top_row.addWidget(self._lbl_count)
        root.addLayout(top_row)

        # Category filter pills
        cat_scroll = QScrollArea()
        cat_scroll.setWidgetResizable(True)
        cat_scroll.setFixedHeight(42)
        cat_scroll.setFrameShape(QFrame.NoFrame)
        cat_w = QWidget()
        cat_lay = QHBoxLayout(cat_w)
        cat_lay.setContentsMargins(0, 0, 0, 0)
        cat_lay.setSpacing(6)
        self._cat_buttons: dict[str, QPushButton] = {}
        for cat_name in ("All",) + FEATURE_CATEGORIES:
            btn = QPushButton(cat_name)
            btn.setCheckable(True)
            btn.setChecked(cat_name == "All")
            btn.clicked.connect(lambda _c, c=cat_name: self._select_category(c))
            self._cat_buttons[cat_name] = btn
            cat_lay.addWidget(btn)
        cat_lay.addStretch()
        cat_scroll.setWidget(cat_w)
        root.addWidget(cat_scroll)

        # Cards scroll grid
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setSpacing(10)
        self._grid.setAlignment(Qt.AlignTop)
        self._scroll.setWidget(self._grid_host)
        root.addWidget(self._scroll, 1)

        self.refresh_cards()

    def _select_category(self, cat: str) -> None:
        self._selected_category = cat
        for k, btn in self._cat_buttons.items():
            btn.setChecked(k == cat)
        self.refresh_cards()

    def refresh_cards(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        cfg = self._get_config()
        matches = self.catalog.search(
            query=self._edt_search.text(),
            category=self._selected_category,
            active_only=self._chk_active_only.isChecked(),
            config=cfg,
        )
        self._lbl_count.setText(f"{len(matches)} features")

        cols = 2
        for idx, entry in enumerate(matches):
            card = self._build_card(entry, cfg)
            self._grid.addWidget(card, idx // cols, idx % cols)

    def _build_card(self, entry: FeatureEntry, cfg) -> QFrame:
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background: rgba(18, 25, 39, 0.92); border: 1px solid #1e2d44; border-radius: 10px; padding: 10px; }"
        )
        lay = QVBoxLayout(card)
        lay.setSpacing(6)

        head = QHBoxLayout()
        title_txt = f"{entry.name}" + (f" ({entry.codename})" if entry.codename else "")
        lbl_title = QLabel(title_txt)
        lbl_title.setStyleSheet("font-weight: 700; font-size: 13px; border: none;")
        status = self.catalog.resolve_status(entry, cfg)
        badge_color = "#22C55E" if status == "ACTIVE" else ("#38BDF8" if status == "READY" else "#64748B")
        lbl_badge = QLabel(f"{entry.version} · {status}")
        lbl_badge.setStyleSheet(
            f"color: {badge_color}; font-size: 11px; font-weight: 700; border: none;"
        )
        head.addWidget(lbl_title, 1)
        head.addWidget(lbl_badge)
        lay.addLayout(head)

        lbl_sum = QLabel(entry.summary)
        lbl_sum.setWordWrap(True)
        lbl_sum.setStyleSheet("color: #94a3b8; font-size: 11px; border: none;")
        lay.addWidget(lbl_sum)

        if entry.voice_triggers:
            trig_row = QHBoxLayout()
            trig_row.setSpacing(4)
            for trig in entry.voice_triggers[:3]:
                chip = QPushButton(f'"{trig}"')
                chip.setToolTip("Click to copy voice phrase")
                chip.setStyleSheet(
                    "QPushButton { background: #0f172a; color: #38bdf8; border: 1px solid #1e3a5f; "
                    "border-radius: 6px; padding: 2px 6px; font-size: 10px; }"
                )
                chip.clicked.connect(lambda _c, t=trig: pyperclip.copy(t))
                trig_row.addWidget(chip)
            trig_row.addStretch()
            lay.addLayout(trig_row)

        act_row = QHBoxLayout()
        if entry.config_toggle_path:
            chk = QCheckBox("Enabled")
            chk.setChecked(status == "ACTIVE")
            chk.toggled.connect(lambda val, p=entry.config_toggle_path: self._toggle_feature(p, val))
            act_row.addWidget(chk)
        if entry.hotkey:
            hk_lbl = QLabel(f"Hotkey: {entry.hotkey}")
            hk_lbl.setStyleSheet("color: #cbd5e1; font-size: 10px; border: none;")
            act_row.addWidget(hk_lbl)
        act_row.addStretch()
        if entry.launch_action and self._on_run_action is not None:
            btn_run = QPushButton("Run / Test")
            btn_run.clicked.connect(lambda _c, cmd=entry.launch_action: self._on_run_action(cmd))
            act_row.addWidget(btn_run)
        lay.addLayout(act_row)
        return card

    def _toggle_feature(self, dotted_path: str, value: bool) -> None:
        cfg = self._get_config()
        if set_nested_attr(cfg, dotted_path, value):
            if hasattr(cfg, "save"):
                cfg.save()
            if self._on_toggle_config is not None:
                self._on_toggle_config()
            self.refresh_cards()

