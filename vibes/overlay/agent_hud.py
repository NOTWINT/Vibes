"""Live AgentMissionHud and CommandConfirmCard overlays for Vibes v4.0."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget

from vibes.overlay.pill_window import apply_no_activate_style


class AgentMissionHud(QWidget):
    """Non-focus-stealing live status bar docked above the Vibes pill during agent missions."""

    stop_requested = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.resize(440, 74)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(6)

        top = QHBoxLayout()
        self._lbl_title = QLabel("Agent Mission")
        self._lbl_title.setStyleSheet(
            "color: #38BDF8; font-family: 'Segoe UI'; font-size: 12px; font-weight: 700;"
        )
        self._lbl_step = QLabel("Step 0 / 12")
        self._lbl_step.setStyleSheet(
            "color: #A855F7; font-family: 'Segoe UI'; font-size: 11px; font-weight: 700;"
        )
        btn_stop = QPushButton("Stop (Esc)")
        btn_stop.setStyleSheet(
            "QPushButton { background: #991B1B; color: #FFFFFF; border: 1px solid #EF4444; "
            "border-radius: 6px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: #DC2626; }"
        )
        btn_stop.clicked.connect(self.stop_requested.emit)
        top.addWidget(self._lbl_title)
        top.addStretch()
        top.addWidget(self._lbl_step)
        top.addWidget(btn_stop)
        root.addLayout(top)

        self._lbl_action = QLabel("Starting...")
        self._lbl_action.setStyleSheet("color: #E2E8F0; font-family: 'Segoe UI'; font-size: 12px;")
        root.addWidget(self._lbl_action)

        self._bar = QProgressBar()
        self._bar.setRange(0, 12)
        self._bar.setValue(0)
        self._bar.setFixedHeight(6)
        self._bar.setTextVisible(False)
        self._bar.setStyleSheet(
            "QProgressBar { background: #1E293B; border: none; border-radius: 3px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #38BDF8, stop:1 #A855F7); border-radius: 3px; }"
        )
        root.addWidget(self._bar)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def update_mission(
        self,
        title: str,
        step: int,
        max_steps: int,
        action_desc: str,
        anchor_center: QPoint,
    ) -> None:
        self._lbl_title.setText(title[:36])
        self._lbl_step.setText(f"Step {step} / {max_steps}")
        self._lbl_action.setText(action_desc[:62])
        self._bar.setRange(0, max(1, max_steps))
        self._bar.setValue(min(step, max_steps))

        x = max(12, anchor_center.x() - self.width() // 2)
        y = max(12, anchor_center.y() - self.height() - 14)
        self.move(x, y)
        if not self.isVisible():
            self.show()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor(11, 13, 18, 238))
        painter.setPen(QPen(QColor(56, 189, 248, 125), 1.25))
        painter.drawPath(path)


class CommandConfirmCard(QWidget):
    """Safety gate card pausing destructive Web/Desktop/Shell actions until Run or Cancel."""

    confirmed = Signal()
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.resize(440, 130)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        self._lbl_title = QLabel("Confirm Action")
        self._lbl_title.setStyleSheet(
            "color: #FBBF24; font-family: 'Segoe UI'; font-size: 13px; font-weight: 700;"
        )
        self._lbl_desc = QLabel("")
        self._lbl_desc.setWordWrap(True)
        self._lbl_desc.setStyleSheet("color: #E2E8F0; font-family: 'Segoe UI'; font-size: 12px;")

        btns = QHBoxLayout()
        btn_cancel = QPushButton("Cancel (Esc)")
        btn_cancel.setStyleSheet(
            "QPushButton { background: #1E2536; color: #E2E8F0; border: 1px solid #2E374D; "
            "border-radius: 7px; padding: 5px 14px; font-weight: 600; }"
            "QPushButton:hover { border-color: #F87171; }"
        )
        btn_run = QPushButton("Run")
        btn_run.setStyleSheet(
            "QPushButton { background: #B45309; color: #FFFFFF; border: 1px solid #FBBF24; "
            "border-radius: 7px; padding: 5px 16px; font-weight: 700; }"
            "QPushButton:hover { background: #D97706; }"
        )
        btn_cancel.clicked.connect(self._on_cancel)
        btn_run.clicked.connect(self._on_confirm)
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_run)

        root.addWidget(self._lbl_title)
        root.addWidget(self._lbl_desc)
        root.addLayout(btns)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_no_activate_style(int(self.winId()))

    def prompt(self, title: str, description: str, anchor_center: QPoint) -> None:
        self._lbl_title.setText(title)
        self._lbl_desc.setText(description)
        x = max(12, anchor_center.x() - self.width() // 2)
        y = max(12, anchor_center.y() - self.height() - 14)
        self.move(x, y)
        self.show()

    def _on_confirm(self) -> None:
        self.hide()
        self.confirmed.emit()

    def _on_cancel(self) -> None:
        self.hide()
        self.cancelled.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor(15, 19, 28, 242))
        painter.setPen(QPen(QColor(251, 191, 36, 150), 1.4))
        painter.drawPath(path)

