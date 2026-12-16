"""Universal Command Palette / Spotlight ('Ctrl+Space') unifying Features, Apps, Notes, Workspaces & Clipboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)


@dataclass
class PaletteItem:
    kind: str       # "feature" | "app" | "note" | "workspace" | "clipboard"
    title: str
    subtitle: str
    action_type: str  # "command" | "open_app" | "paste" | "workspace_load" | "copy_note"
    payload: str


class CommandPaletteIndex:
    """Fast unified search across FeatureCatalog, AppLauncher, NotesVault, Workspaces, and Clipboard."""

    @staticmethod
    def _matches(query: str, *fields: str) -> bool:
        q = (query or "").strip().lower()
        if not q:
            return True
        hay = " ".join(f for f in fields if f).lower()
        return all(tok in hay for tok in q.split())

    def search(
        self,
        query: str = "",
        feature_catalog: Any = None,
        app_launcher: Any = None,
        notes_vault: Any = None,
        workspaces: Any = None,
        clipboard_history: Any = None,
        limit: int = 12,
    ) -> list[PaletteItem]:
        items: list[PaletteItem] = []

        if feature_catalog is not None:
            feat_cap = 5 if not (query or "").strip() else limit
            for e in feature_catalog.search(query=query)[:feat_cap]:
                cmd = e.launch_action or (e.voice_triggers[0] if e.voice_triggers else e.name.lower())
                items.append(
                    PaletteItem(
                        kind="feature",
                        title=e.name,
                        subtitle=f"[{e.category}] {e.summary[:68]}",
                        action_type="command",
                        payload=cmd,
                    )
                )

        if workspaces is not None and hasattr(workspaces, "list_names"):
            try:
                for ws in workspaces.list_names():
                    if self._matches(query, ws, "workspace"):
                        items.append(
                            PaletteItem(
                                kind="workspace",
                                title=f"Workspace: {ws}",
                                subtitle="Restore saved window layout",
                                action_type="workspace_load",
                                payload=ws,
                            )
                        )
            except Exception:
                pass

        if app_launcher is not None and hasattr(app_launcher, "list_apps"):
            try:
                for name in app_launcher.list_apps():
                    if self._matches(query, name, "app"):
                        items.append(
                            PaletteItem(
                                kind="app",
                                title=f"App: {name}",
                                subtitle="Launch application",
                                action_type="open_app",
                                payload=name,
                            )
                        )
            except Exception:
                pass

        if notes_vault is not None and hasattr(notes_vault, "search"):
            try:
                rows = notes_vault.search(query, limit=4) if query.strip() else notes_vault.list_recent(limit=4)
                for r in rows:
                    content = r.get("content", "") if isinstance(r, dict) else str(r)
                    if content and self._matches(query, content, "note"):
                        items.append(
                            PaletteItem(
                                kind="note",
                                title=content.splitlines()[0][:52],
                                subtitle="Note (click to copy)",
                                action_type="copy_note",
                                payload=content,
                            )
                        )
            except Exception:
                pass

        if clipboard_history is not None and hasattr(clipboard_history, "recent"):
            try:
                for idx, entry in enumerate(clipboard_history.recent(limit=5), start=1):
                    txt = entry.text if hasattr(entry, "text") else str(entry)
                    if txt and self._matches(query, txt, "clipboard"):
                        items.append(
                            PaletteItem(
                                kind="clipboard",
                                title=f"Clip #{idx}: {txt.splitlines()[0][:44]}",
                                subtitle="Copy to clipboard",
                                action_type="paste",
                                payload=txt,
                            )
                        )
            except Exception:
                pass

        return items[:limit]


class CommandPaletteWindow(QWidget):
    """Floating Spotlight-style Command Palette."""

    item_activated = Signal(object)  # PaletteItem

    def __init__(self, search_provider=None) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._search_provider = search_provider
        self._current_items: list[PaletteItem] = []
        self.resize(560, 360)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Search Vibes features, apps, notes, workspaces, clipboard...")
        self._input.setStyleSheet(
            "QLineEdit { background: rgba(255,255,255,14); color: #F8FAFC; border: 0; "
            "border-radius: 12px; padding: 10px 14px; font-size: 13px; font-weight: 600; }"
        )
        self._input.textChanged.connect(self._refresh)
        self._input.returnPressed.connect(self._activate_selected)
        lay.addWidget(self._input)

        self._list = QListWidget()
        self._list.setStyleSheet(
            "QListWidget { background: transparent; color: #E2E8F0; border: 0; font-size: 12px; outline: none; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 9px; margin-bottom: 2px; }"
            "QListWidget::item:selected { background: rgba(56,189,248,68); color: #FFFFFF; }"
        )
        self._list.itemActivated.connect(lambda _it: self._activate_selected())
        self._list.itemClicked.connect(lambda _it: self._activate_selected())
        lay.addWidget(self._list, 1)

    def set_search_provider(self, provider) -> None:
        self._search_provider = provider

    def open_palette(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            sg = screen.availableGeometry()
            self.move(sg.x() + (sg.width() - self.width()) // 2, sg.y() + int(sg.height() * 0.18))
        self._input.clear()
        self._refresh("")
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    def _refresh(self, query: str) -> None:
        self._list.clear()
        self._current_items = self._search_provider(query) if self._search_provider else []
        for it in self._current_items:
            row = QListWidgetItem(f"{it.title}  —  {it.subtitle}")
            self._list.addItem(row)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def _activate_selected(self) -> None:
        row = self._list.currentRow()
        if 0 <= row < len(self._current_items):
            item = self._current_items[row]
            self.hide()
            self.item_activated.emit(item)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        if event.key() == Qt.Key.Key_Down and self._list.count() > 0:
            self._list.setCurrentRow(min(self._list.count() - 1, self._list.currentRow() + 1))
            return
        if event.key() == Qt.Key.Key_Up and self._list.count() > 0:
            self._list.setCurrentRow(max(0, self._list.currentRow() - 1))
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, 20.0, 20.0)
        painter.fillPath(path, QColor(7, 8, 12, 246))
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.drawPath(path)
