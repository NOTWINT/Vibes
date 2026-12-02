"""Local File Swiss-Army Knife (PDF/WebP/PyAV) & Reversible Downloads Cleaner."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import shutil
import sqlite3
import uuid

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.actions.file_toolkit")

DOWNLOAD_CATEGORIES: dict[str, set[str]] = {
    "Images": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".ico"},
    "Documents": {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".txt", ".md", ".csv"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".msix", ".appx"},
    "Media": {".mp3", ".wav", ".flac", ".mp4", ".mkv", ".mov", ".webm", ".m4a"},
    "Code": {".py", ".js", ".ts", ".tsx", ".json", ".yaml", ".yml", ".html", ".css", ".cpp", ".java"},
}


def get_file_ops_db_path() -> Path:
    return get_app_data_dir() / "file_ops.db"


def _init_ops_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS file_moves (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT NOT NULL,
            moved_at TEXT NOT NULL,
            src_path TEXT NOT NULL,
            dst_path TEXT NOT NULL
        )
        """
    )
    return conn


def compress_pdf(pdf_path: str | Path) -> tuple[bool, str]:
    from pypdf import PdfReader, PdfWriter

    src = Path(pdf_path)
    if not src.exists():
        return False, f"File not found: {src}"
    out = src.with_name(f"{src.stem}_compressed.pdf")
    reader = PdfReader(str(src))
    writer = PdfWriter()
    for page in reader.pages:
        page.compress_content_streams()
        writer.add_page(page)
    with out.open("wb") as fh:
        writer.write(fh)
    return True, f"Saved compressed PDF: {out.name}"


def merge_pdfs(pdf_paths: list[Path], out_path: Path | None = None) -> tuple[bool, str]:
    from pypdf import PdfWriter

    valid = [Path(p) for p in pdf_paths if Path(p).exists()]
    if len(valid) < 2:
        return False, "Need at least 2 existing PDF files to merge."
    target = out_path or valid[0].with_name("merged_output.pdf")
    writer = PdfWriter()
    for p in valid:
        writer.append(str(p))
    with target.open("wb") as fh:
        writer.write(fh)
    return True, f"Merged {len(valid)} PDFs into {target.name}"


def convert_image_to_webp(img_path: str | Path, quality: int = 85) -> tuple[bool, str]:
    from PIL import Image

    src = Path(img_path)
    if not src.exists():
        return False, f"Image not found: {src}"
    out = src.with_suffix(".webp")
    with Image.open(src) as im:
        im.save(str(out), format="WEBP", quality=quality)
    return True, f"Converted to {out.name}"


def extract_audio_from_video(video_path: str | Path, fmt: str = "mp3") -> tuple[bool, str]:
    import av

    src = Path(video_path)
    if not src.exists():
        return False, f"Video not found: {src}"
    ext = fmt.lower().lstrip(".")
    if ext not in ("mp3", "wav"):
        ext = "mp3"
    out = src.with_suffix(f".{ext}")
    in_c = av.open(str(src))
    audio_streams = [s for s in in_c.streams if s.type == "audio"]
    if not audio_streams:
        in_c.close()
        return False, "No audio track found in video."
    in_stream = audio_streams[0]
    out_c = av.open(str(out), mode="w")
    codec = "libmp3lame" if ext == "mp3" else "pcm_s16le"
    out_stream = out_c.add_stream(codec, rate=in_stream.rate or 44100)
    for frame in in_c.decode(in_stream):
        frame.pts = None
        for pkt in out_stream.encode(frame):
            out_c.mux(pkt)
    for pkt in out_stream.encode(None):
        out_c.mux(pkt)
    out_c.close()
    in_c.close()
    return True, f"Extracted audio to {out.name}"


def sort_downloads(
    downloads_dir: Path | None = None,
    db_path: Path | None = None,
) -> tuple[bool, str]:
    """Sort ~/Downloads into category folders while recording every move for full undo."""
    dl = downloads_dir or (Path.home() / "Downloads")
    if not dl.exists():
        return False, f"Downloads folder not found: {dl}"

    db = db_path or get_file_ops_db_path()
    batch_id = uuid.uuid4().hex[:12]
    now_iso = datetime.now(timezone.utc).isoformat()
    moved = 0

    with _init_ops_db(db) as conn:
        for item in list(dl.iterdir()):
            if not item.is_file():
                continue
            ext = item.suffix.lower()
            target_cat = None
            for cat, exts in DOWNLOAD_CATEGORIES.items():
                if ext in exts:
                    target_cat = cat
                    break
            if target_cat is None:
                continue
            dest_dir = dl / target_cat
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / item.name
            if dest.exists():
                dest = dest_dir / f"{item.stem}_{batch_id[:4]}{item.suffix}"
            shutil.move(str(item), str(dest))
            conn.execute(
                "INSERT INTO file_moves (batch_id, moved_at, src_path, dst_path) VALUES (?, ?, ?, ?)",
                (batch_id, now_iso, str(item), str(dest)),
            )
            moved += 1

    if moved == 0:
        return True, "Downloads folder is already clean"
    return True, f"Sorted {moved} file(s) in Downloads (say 'undo downloads sort' to revert)"


def undo_downloads_sort(db_path: Path | None = None) -> tuple[bool, str]:
    """Restore every file from the most recent Downloads sort batch back to its original path."""
    db = db_path or get_file_ops_db_path()
    if not db.exists():
        return False, "No Downloads sort history found."

    with _init_ops_db(db) as conn:
        row = conn.execute("SELECT batch_id FROM file_moves ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return False, "No Downloads sort batches to undo."
        batch_id = str(row[0])
        moves = conn.execute(
            "SELECT id, src_path, dst_path FROM file_moves WHERE batch_id = ? ORDER BY id DESC",
            (batch_id,),
        ).fetchall()
        restored = 0
        for mid, src_s, dst_s in moves:
            dst_p = Path(dst_s)
            src_p = Path(src_s)
            if dst_p.exists():
                src_p.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst_p), str(src_p))
                restored += 1
            conn.execute("DELETE FROM file_moves WHERE id = ?", (mid,))
    return True, f"Restored {restored} file(s) to original Downloads locations"

