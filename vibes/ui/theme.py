"""Obsidian / Cyan / Violet dark theme QSS for Vibes Control Center."""

DARK_QSS = """
QWidget {
    background-color: #0B0D12;
    color: #E2E8F0;
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #1E2433;
    border-radius: 10px;
    background-color: #0E1118;
    padding: 8px;
}
QTabBar::tab {
    background-color: #151924;
    color: #94A3B8;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #1E2536;
    color: #38BDF8;
    border-bottom: 2px solid #38BDF8;
}
QFrame#Card {
    background-color: #151924;
    border: 1px solid #232A3B;
    border-radius: 10px;
}
QLabel#CardTitle {
    color: #94A3B8;
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
}
QLabel#MetricValue {
    color: #38BDF8;
    font-size: 22px;
    font-weight: 700;
}
QPushButton {
    background-color: #1E2536;
    color: #E2E8F0;
    border: 1px solid #2E374D;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #0EA5E9;
}
QLineEdit, QComboBox, QTextEdit, QListWidget, QTreeWidget, QTableWidget {
    background-color: #0F131C;
    border: 1px solid #252D40;
    border-radius: 6px;
    padding: 6px 8px;
    color: #E2E8F0;
}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border-color: #38BDF8;
}
QProgressBar {
    background-color: #0F131C;
    border: 1px solid #252D40;
    border-radius: 6px;
    height: 12px;
    text-align: center;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #38BDF8, stop:1 #A855F7);
    border-radius: 5px;
}
QCheckBox {
    spacing: 8px;
}
QHeaderView::section {
    background-color: #151924;
    color: #94A3B8;
    border: none;
    padding: 6px;
    font-weight: 600;
}
"""

