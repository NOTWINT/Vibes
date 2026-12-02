"""Unified Obsidian Glass design tokens and QSS helpers for all Vibes floating overlays."""

from __future__ import annotations

BG_OBSIDIAN = "#07080C"
BG_ELEVATED = "#0E1017"
BORDER_SPECULAR = "rgba(255, 255, 255, 34)"
TEXT_PRIMARY = "#F4F6FA"
TEXT_MUTED = "#8E96A8"

RADIUS_CARD = 14
RADIUS_PILL = 16
RADIUS_BTN = 8


def input_qss(accent: str = "#38BDF8") -> str:
    return (
        f"QLineEdit {{ background: {BG_OBSIDIAN}; color: {TEXT_PRIMARY}; "
        f"border: 1px solid {BORDER_SPECULAR}; border-radius: {RADIUS_PILL}px; "
        f"padding: 7px 14px; font-family: 'Segoe UI'; font-size: 12px; }}"
        f"QLineEdit:focus {{ border: 1px solid {accent}; background: {BG_ELEVATED}; }}"
    )


def button_qss(accent: str = "#38BDF8") -> str:
    return (
        f"QPushButton {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
        f"border: 1px solid {BORDER_SPECULAR}; border-radius: {RADIUS_BTN}px; "
        f"padding: 6px 10px; font-family: 'Segoe UI'; font-weight: 600; font-size: 11px; }}"
        f"QPushButton:hover {{ border-color: {accent}; color: #FFFFFF; }}"
    )


def primary_button_qss(accent: str = "#38BDF8") -> str:
    return (
        f"QPushButton {{ background: #0284C7; color: #FFFFFF; border: 1px solid {accent}; "
        f"border-radius: {RADIUS_BTN}px; padding: 6px 12px; font-family: 'Segoe UI'; font-weight: 700; font-size: 11px; }}"
        f"QPushButton:hover {{ background: #0EA5E9; }}"
    )


def browser_qss() -> str:
    return (
        f"QTextBrowser {{ background: {BG_ELEVATED}; color: {TEXT_PRIMARY}; "
        f"border: 1px solid {BORDER_SPECULAR}; border-radius: {RADIUS_BTN}px; "
        f"padding: 10px; font-family: 'Segoe UI'; font-size: 13px; }}"
    )

