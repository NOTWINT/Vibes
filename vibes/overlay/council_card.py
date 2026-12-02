"""CouncilCardWindow: 3-column side-by-side debate card with Esc barge-in stop."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class CouncilCardWindow(QWidget):
    """Displays J.A.R.V.I.S., E.D.I.T.H., and Karen takes side-by-side with Final Verdict."""

    def __init__(self, on_abort_speech: Callable[[], None] | None = None) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._on_abort_speech = on_abort_speech
        self.setStyleSheet(
            "QWidget { background: rgba(10, 14, 24, 0.96); color: #e2e8f0; border: 1px solid #38bdf8; border-radius: 12px; }"
        )
        self.setFixedWidth(740)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        self._lbl_q = QLabel("MULTIVERSE COUNCIL")
        self._lbl_q.setStyleSheet("font-weight: 800; font-size: 13px; color: #38bdf8; border: none;")
        btn_close = QPushButton("Stop & Close (Esc)")
        btn_close.clicked.connect(self.dismiss)
        head.addWidget(self._lbl_q, 1)
        head.addWidget(btn_close)
        root.addLayout(head)

        cols = QHBoxLayout()
        cols.setSpacing(10)
        self._col_labels: dict[str, QLabel] = {}
        for key, title, color in (
            ("jarvis_take", "J.A.R.V.I.S.", "#60A5FA"),
            ("edith_take", "E.D.I.T.H.", "#F43F5E"),
            ("karen_take", "KAREN", "#22D3EE"),
        ):
            box = QFrame()
            box.setStyleSheet(f"QFrame {{ background: #111827; border: 1px solid {color}; border-radius: 8px; padding: 8px; }}")
            blay = QVBoxLayout(box)
            t_lbl = QLabel(title)
            t_lbl.setStyleSheet(f"font-weight: 700; color: {color}; border: none;")
            b_lbl = QLabel("")
            b_lbl.setWordWrap(True)
            b_lbl.setStyleSheet("font-size: 11px; color: #cbd5e1; border: none;")
            blay.addWidget(t_lbl)
            blay.addWidget(b_lbl, 1)
            cols.addWidget(box, 1)
            self._col_labels[key] = b_lbl
        root.addLayout(cols)

        self._lbl_verdict = QLabel("")
        self._lbl_verdict.setWordWrap(True)
        self._lbl_verdict.setStyleSheet("font-weight: 600; color: #fbbf24; padding: 6px; border: none;")
        root.addWidget(self._lbl_verdict)

    def show_debate(self, question: str, debate: dict[str, str]) -> None:
        self._lbl_q.setText(f"MULTIVERSE COUNCIL — {question[:60]}")
        for key, lbl in self._col_labels.items():
            lbl.setText(debate.get(key, ""))
        self._lbl_verdict.setText(f"Verdict: {debate.get('final_verdict', '')}")
        self.adjustSize()
        self.show()
        self.raise_()

    def dismiss(self) -> None:
        if self._on_abort_speech:
            self._on_abort_speech()
        self.hide()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()

