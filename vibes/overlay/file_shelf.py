"""Drag-and-Drop 'AirDrop / File Shelf' model & outgoing QDrag helper."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QUrl
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import QWidget


class FileShelfModel:
    """In-memory shelf holding up to 6 pinned local file paths."""

    def __init__(self, max_items: int = 6) -> None:
        self.max_items = max(1, int(max_items))
        self._items: list[Path] = []

    def pin_file(self, path: str | Path) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        norm = p.resolve()
        if norm in self._items:
            return True
        if len(self._items) >= self.max_items:
            self._items.pop(0)
        self._items.append(norm)
        return True

    def pin_files(self, paths: list[str | Path]) -> int:
        added = 0
        for p in paths:
            if self.pin_file(p):
                added += 1
        return added

    def remove_file(self, path: str | Path) -> bool:
        norm = Path(path).resolve()
        if norm in self._items:
            self._items.remove(norm)
            return True
        return False

    def clear(self) -> None:
        self._items.clear()

    def items(self) -> list[Path]:
        return list(self._items)


def extract_dropped_file_preview(path: Path, max_chars: int = 4000) -> str:
    """Extract text from PDF/text/code files for Ask / Summarize."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            chunks = [(pg.extract_text() or "").strip() for pg in reader.pages[:6]]
            return "\n\n".join(c for c in chunks if c)[:max_chars]
        except Exception as exc:
            return f"Could not read PDF: {exc}"
    if ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        return f"[Image file: {path.name}]"
    try:
        return path.read_text(encoding="utf-8", errors="ignore")[:max_chars]
    except Exception as exc:
        return f"Could not read file: {exc}"


def start_outgoing_file_drag(widget: QWidget, file_path: Path) -> None:
    """Initiate a native Windows/Qt drag-out from a pinned shelf chip."""
    if not file_path.exists():
        return
    drag = QDrag(widget)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(file_path))])
    drag.setMimeData(mime)
    drag.exec(Qt.DropAction.CopyAction)

