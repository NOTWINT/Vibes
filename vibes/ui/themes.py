"""Stark Suit OS Themes for Control Center and HUD Overlays."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ThemePalette:
    name: str
    label: str
    bg_primary: str
    bg_card: str
    bg_input: str
    border: str
    accent: str
    accent_secondary: str
    text_primary: str
    text_muted: str


THEMES: dict[str, ThemePalette] = {
    "homecoming_cyan": ThemePalette(
        name="homecoming_cyan",
        label="Homecoming Cyan",
        bg_primary="#090C14",
        bg_card="#121726",
        bg_input="#0D111C",
        border="#222B42",
        accent="#38BDF8",
        accent_secondary="#8B5CF6",
        text_primary="#E2E8F0",
        text_muted="#94A3B8",
    ),
    "iron_spider": ThemePalette(
        name="iron_spider",
        label="Iron Spider",
        bg_primary="#16090C",
        bg_card="#221015",
        bg_input="#1B0C10",
        border="#451D26",
        accent="#EF4444",
        accent_secondary="#F59E0B",
        text_primary="#F8FAFC",
        text_muted="#FCA5A5",
    ),
    "edith_tactical": ThemePalette(
        name="edith_tactical",
        label="E.D.I.T.H. Tactical",
        bg_primary="#080E18",
        bg_card="#101A2B",
        bg_input="#0B1320",
        border="#1E3352",
        accent="#60A5FA",
        accent_secondary="#E2E8F0",
        text_primary="#E2E8F0",
        text_muted="#93C5FD",
    ),
    "stealth_obsidian": ThemePalette(
        name="stealth_obsidian",
        label="Stealth Obsidian",
        bg_primary="#08080A",
        bg_card="#141418",
        bg_input="#0E0E11",
        border="#27272A",
        accent="#D4D4D8",
        accent_secondary="#71717A",
        text_primary="#F4F4F5",
        text_muted="#A1A1AA",
    ),
}


def get_theme(name: str) -> ThemePalette:
    return THEMES.get((name or "").strip().lower(), THEMES["homecoming_cyan"])


def build_command_deck_qss(p: ThemePalette) -> str:
    return f"""
QWidget {{
    background-color: {p.bg_primary};
    color: {p.text_primary};
    font-family: 'Segoe UI', sans-serif;
    font-size: 13px;
}}
QFrame#Sidebar {{
    background-color: {p.bg_card};
    border-right: 1px solid {p.border};
}}
QFrame#Card {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QLabel#CardTitle {{
    color: {p.text_muted};
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
}}
QLabel#MetricValue {{
    color: {p.accent};
    font-size: 22px;
    font-weight: 700;
}}
QPushButton {{
    background-color: {p.bg_card};
    color: {p.text_primary};
    border: 1px solid {p.border};
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}}
QPushButton:hover {{
    border-color: {p.accent};
    color: #FFFFFF;
}}
QPushButton#NavBtn {{
    text-align: left;
    padding: 10px 14px;
    border: none;
    border-radius: 8px;
    background-color: transparent;
    color: {p.text_muted};
}}
QPushButton#NavBtn:checked {{
    background-color: {p.bg_input};
    color: {p.accent};
    border-left: 3px solid {p.accent};
}}
QPushButton#PrimaryBtn {{
    background-color: {p.accent};
    border-color: {p.accent};
    color: #090C14;
    font-weight: 700;
}}
QLineEdit, QComboBox, QTextEdit, QListWidget, QTreeWidget, QTableWidget {{
    background-color: {p.bg_input};
    border: 1px solid {p.border};
    border-radius: 6px;
    padding: 6px 8px;
    color: {p.text_primary};
}}
QLineEdit:focus, QComboBox:focus, QTextEdit:focus {{
    border-color: {p.accent};
}}
QProgressBar {{
    background-color: {p.bg_input};
    border: 1px solid {p.border};
    border-radius: 6px;
    height: 12px;
    text-align: center;
}}
QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p.accent}, stop:1 {p.accent_secondary});
    border-radius: 5px;
}}
QHeaderView::section {{
    background-color: {p.bg_card};
    color: {p.text_muted};
    border: none;
    padding: 6px;
    font-weight: 600;
}}
"""

