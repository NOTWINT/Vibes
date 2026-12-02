"""Windows System Tray icon with quick actions for Vibes."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from vibes.models import VibesMode


def create_vibes_tray_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#0B0D12"))
    painter.drawEllipse(QRectF(2, 2, 60, 60))

    grad = QLinearGradient(12, 32, 52, 32)
    grad.setColorAt(0.0, QColor("#38BDF8"))
    grad.setColorAt(1.0, QColor("#A855F7"))
    painter.setBrush(grad)

    heights = [14, 28, 38, 24, 16]
    for i, h in enumerate(heights):
        x = 14 + i * 8
        y = (64 - h) / 2
        painter.drawRoundedRect(QRectF(x, y, 5, h), 2.5, 2.5)

    painter.end()
    return QIcon(pixmap)


class VibesTrayIcon(QSystemTrayIcon):
    """System tray icon with Control Center, Pill toggle, Mode switch, Pause, Quit."""

    open_control_center_requested = Signal()
    toggle_pill_requested = Signal(bool)
    mode_selected = Signal(str)
    pause_hotkeys_toggled = Signal(bool)
    quit_requested = Signal()

    def __init__(self, current_mode: VibesMode = VibesMode.AUTO, pill_visible: bool = True) -> None:
        super().__init__(create_vibes_tray_icon())
        self.setToolTip("Vibes — Voice Assistant")

        menu = QMenu()
        menu.setStyleSheet(
            "QMenu { background: #151924; color: #E2E8F0; border: 1px solid #2A3244; padding: 4px; }"
            "QMenu::item { padding: 6px 18px; border-radius: 4px; }"
            "QMenu::item:selected { background: #1E293B; color: #38BDF8; }"
        )

        act_open = QAction("Open Control Center", menu)
        act_open.triggered.connect(self.open_control_center_requested.emit)
        menu.addAction(act_open)

        self._act_pill = QAction("Show Floating Pill", menu)
        self._act_pill.setCheckable(True)
        self._act_pill.setChecked(pill_visible)
        self._act_pill.toggled.connect(self.toggle_pill_requested.emit)
        menu.addAction(self._act_pill)

        mode_menu = menu.addMenu("Switch Mode")
        mode_group = QActionGroup(mode_menu)
        mode_group.setExclusive(True)
        self._mode_actions: dict[VibesMode, QAction] = {}
        for m in (VibesMode.AUTO, VibesMode.DICTATE, VibesMode.NAVIGATE):
            act = QAction(m.value, mode_menu)
            act.setCheckable(True)
            act.setChecked(m == current_mode)
            act.triggered.connect(lambda _chk, mv=m.value: self.mode_selected.emit(mv))
            mode_group.addAction(act)
            mode_menu.addAction(act)
            self._mode_actions[m] = act

        self._act_pause = QAction("Pause Hotkeys", menu)
        self._act_pause.setCheckable(True)
        self._act_pause.toggled.connect(self.pause_hotkeys_toggled.emit)
        menu.addAction(self._act_pause)

        menu.addSeparator()
        act_quit = QAction("Quit Vibes", menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)

        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.DoubleClick:
            self.open_control_center_requested.emit()

    def set_mode_checked(self, mode_str: str) -> None:
        try:
            m = VibesMode(mode_str)
            if m in self._mode_actions:
                self._mode_actions[m].setChecked(True)
        except ValueError:
            pass

    def set_pill_checked(self, visible: bool) -> None:
        self._act_pill.blockSignals(True)
        self._act_pill.setChecked(visible)
        self._act_pill.blockSignals(False)

