"""LocalKnowledgeBase: FTS5 + NumPy hybrid n-gram RAG index for local folders, PDFs, and codebases."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import sqlite3
import threading
from typing import Iterable

import numpy as np

from vibes.actions.notes import compute_ngram_vector
from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.knowledge.rag")

SUPPORTED_EXTS = {
    ".pdf", ".md", ".txt", ".py", ".js", ".ts", ".tsx",
    ".java", ".cpp", ".c", ".h", ".json", ".yaml", ".yml", ".html", ".css",
}
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}
MAX_FILE_BYTES = 15 * 1024 * 1024


def _chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    out: list[str] = []
    step = max(100, chunk_size - overlap)
    pos = 0
    while pos < len(clean):
        piece = clean[pos : pos + chunk_size].strip()
        if piece:
            out.append(piece)
        pos += step
    return out


class LocalKnowledgeBase:
    """Incremental FTS5 + NumPy cosine hybrid RAG backed by %APPDATA%\\Vibes\\knowledge.db."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_app_data_dir() / "knowledge.db")
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_path TEXT NOT NULL,
                    folder_alias TEXT NOT NULL,
                    page_or_line TEXT NOT NULL,
                    chunk_text TEXT NOT NULL,
                    mtime REAL NOT NULL,
                    embedding BLOB NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_path)"
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts
                USING fts5(chunk_text, source_path, folder_alias, content='chunks', content_rowid='id')
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
                    INSERT INTO chunks_fts(rowid, chunk_text, source_path, folder_alias)
                    VALUES (new.id, new.chunk_text, new.source_path, new.folder_alias);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
                    INSERT INTO chunks_fts(chunks_fts, rowid, chunk_text, source_path, folder_alias)
                    VALUES ('delete', old.id, old.chunk_text, old.source_path, old.folder_alias);
                END;
                """
            )

    def _extract_file_segments(self, path: Path) -> list[tuple[str, str]]:
        """Return list of (page_or_line_label, text) for a supported file."""
        ext = path.suffix.lower()
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            segments: list[tuple[str, str]] = []
            for idx, page in enumerate(reader.pages, start=1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    for ch in _chunk_text(txt):
                        segments.append((f"p.{idx}", ch))
            return segments

        raw = path.read_text(encoding="utf-8", errors="ignore")
        if not raw.strip():
            return []
        lines = raw.splitlines()
        # Group lines into ~900-char overlapping blocks preserving approximate start line
        segments = []
        buf: list[str] = []
        buf_len = 0
        start_line = 1
        for ln_no, line in enumerate(lines, start=1):
            if not buf:
                start_line = ln_no
            buf.append(line)
            buf_len += len(line) + 1
            if buf_len >= 900:
                segments.append((f"L{start_line}", "\n".join(buf)))
                # Keep last 3 lines as overlap
                overlap_lines = buf[-3:] if len(buf) > 3 else []
                start_line = max(1, ln_no - len(overlap_lines) + 1)
                buf = list(overlap_lines)
                buf_len = sum(len(x) + 1 for x in buf)
        if buf:
            segments.append((f"L{start_line}", "\n".join(buf)))
        return segments

    def index_path(self, target: str | Path, folder_alias: str | None = None) -> dict[str, int]:
        """Incrementally index a file or directory. Skips unchanged mtimes."""
        root = Path(target)
        if not root.exists():
            return {"indexed_files": 0, "skipped_files": 0, "chunks_added": 0}

        alias = (folder_alias or root.name or "default").lower()
        files: list[Path] = []
        if root.is_file():
            if root.suffix.lower() in SUPPORTED_EXTS and root.stat().st_size <= MAX_FILE_BYTES:
                files.append(root)
        else:
            for p in root.rglob("*"):
                if any(part in SKIP_DIRS for part in p.parts):
                    continue
                if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS:
                    try:
                        if p.stat().st_size <= MAX_FILE_BYTES:
                            files.append(p)
                    except OSError:
                        continue

        indexed_files = 0
        skipped_files = 0
        chunks_added = 0

        with self._lock, self._connect() as conn:
            for fpath in files:
                s_path = str(fpath.resolve())
                mtime = float(fpath.stat().st_mtime)
                row = conn.execute(
                    "SELECT mtime FROM chunks WHERE source_path = ? LIMIT 1",
                    (s_path,),
                ).fetchone()
                if row is not None and abs(float(row[0]) - mtime) < 1e-3:
                    skipped_files += 1
                    continue

                try:
                    segments = self._extract_file_segments(fpath)
                except Exception as exc:
                    logger.debug("RAG extract failed for %s: %s", fpath, exc)
                    continue

                conn.execute("DELETE FROM chunks WHERE source_path = ?", (s_path,))
                for label, ch_text in segments:
                    vec = compute_ngram_vector(ch_text)
                    conn.execute(
                        """
                        INSERT INTO chunks (source_path, folder_alias, page_or_line, chunk_text, mtime, embedding)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (s_path, alias, label, ch_text, mtime, vec.tobytes()),
                    )
                    chunks_added += 1
                indexed_files += 1

        return {
            "indexed_files": indexed_files,
            "skipped_files": skipped_files,
            "chunks_added": chunks_added,
        }

    def index_folders(self, folders: Iterable[str]) -> dict[str, int]:
        tot = {"indexed_files": 0, "skipped_files": 0, "chunks_added": 0}
        for f in folders:
            res = self.index_path(f)
            for k in tot:
                tot[k] += res[k]
        return tot

    def hybrid_search(
        self,
        question: str,
        folder_filter: str | None = None,
        top_k: int = 6,
    ) -> list[dict]:
        """Fuse FTS5 BM25 and NumPy n-gram cosine similarity."""
        q = (question or "").strip()
        if not q:
            return []

        q_vec = compute_ngram_vector(q)
        tokens = [t for t in re.findall(r"[a-zA-Z0-9_]+", q) if len(t) >= 2]
        fts_query = " OR ".join(tokens) if tokens else ""

        fts_ranks: dict[int, float] = {}
        with self._lock, self._connect() as conn:
            if fts_query:
                try:
                    sql = "SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ? LIMIT 40"
                    for rid, bm in conn.execute(sql, (fts_query,)).fetchall():
                        fts_ranks[int(rid)] = 1.0 / (1.0 + max(0.0, -float(bm)))
                except Exception:
                    pass

            if folder_filter:
                rows = conn.execute(
                    "SELECT id, source_path, folder_alias, page_or_line, chunk_text, embedding FROM chunks WHERE lower(folder_alias) = ?",
                    (folder_filter.strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, source_path, folder_alias, page_or_line, chunk_text, embedding FROM chunks"
                ).fetchall()

        scored: list[tuple[float, dict]] = []
        for cid, spath, alias, label, ctext, emb_blob in rows:
            vec = np.frombuffer(emb_blob, dtype=np.float32)
            cos = float(np.dot(q_vec, vec)) if vec.size == q_vec.size else 0.0
            fts_score = fts_ranks.get(int(cid), 0.0)
            combined = (0.65 * cos) + (0.35 * fts_score)
            fname = Path(spath).name
            scored.append(
                (
                    combined,
                    {
                        "id": cid,
                        "source_path": spath,
                        "folder_alias": alias,
                        "page_or_line": label,
                        "citation": f"{fname}:{label}",
                        "chunk_text": ctext,
                        "score": round(combined, 4),
                    },
                )
            )

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for score, item in scored[:top_k] if score > 0.05]

    def stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            files = conn.execute("SELECT COUNT(DISTINCT source_path) FROM chunks").fetchone()[0]
        return {"chunks": int(chunks), "files": int(files)}

