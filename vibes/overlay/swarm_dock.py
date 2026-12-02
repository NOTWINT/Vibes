"""SwarmDockWindow: sleek drop-down HUD showing live progress for SCOUT, FORGE, OPS."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget


class SwarmDockWindow(QWidget):
    """Floating drop-down dock displaying Mark-Scout, Mark-Forge, and Mark-Ops progress."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setStyleSheet(
            "QWidget { background: rgba(10, 14, 24, 0.94); color: #e2e8f0; border: 1px solid #38bdf8; border-radius: 10px; }"
            "QProgressBar { background: #0f172a; border: 1px solid #1e293b; border-radius: 4px; height: 10px; text-align: center; font-size: 9px; }"
            "QProgressBar::chunk { background: #38bdf8; border-radius: 3px; }"
        )
        self.setFixedWidth(280)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        hdr = QLabel("HOUSE PARTY PROTOCOL")
        hdr.setStyleSheet("font-weight: 800; font-size: 11px; color: #38bdf8; border: none;")
        lay.addWidget(hdr)

        self._bars: dict[str, tuple[QLabel, QProgressBar]] = {}
        for suit in ("SCOUT", "FORGE", "OPS"):
            lbl = QLabel(f"Mark-{suit.title()}: Standby")
            lbl.setStyleSheet("font-size: 10px; border: none;")
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(0)
            lay.addWidget(lbl)
            lay.addWidget(bar)
            self._bars[suit] = (lbl, bar)

    def reset_and_show(self) -> None:
        for suit, (lbl, bar) in self._bars.items():
            lbl.setText(f"Mark-{suit.title()}: Launching...")
            bar.setValue(5)
        self.adjustSize()
        self.show()

    def update_suit(self, suit: str, pct: int, status: str) -> None:
        pair = self._bars.get(suit.upper())
        if not pair:
            return
        lbl, bar = pair
        lbl.setText(f"Mark-{suit.title()}: {status}")
        bar.setValue(max(0, min(100, int(pct))))

