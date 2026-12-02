"""Vibes Vault: Hybrid Semantic (numpy TF-IDF n-grams) + FTS5 SQLite memory with daily Markdown sync."""

from __future__ import annotations

from datetime import datetime
import hashlib
import logging
from pathlib import Path
import sqlite3
import threading

import numpy as np

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.notes")

VEC_DIM = 256


def compute_ngram_vector(text: str, dim: int = VEC_DIM) -> np.ndarray:
    """Compute a lightweight L2-normalized char/word n-gram hash vector using numpy."""
    vec = np.zeros(dim, dtype=np.float32)
    cleaned = " ".join((text or "").lower().split())
    if not cleaned:
        return vec

    tokens: list[str] = cleaned.split()
    padded = f" {cleaned} "
    for i in range(max(0, len(padded) - 2)):
        tokens.append(padded[i : i + 3])

    for tok in tokens:
        h = int.from_bytes(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).digest(), "little")
        vec[h % dim] += 1.0

    norm = float(np.linalg.norm(vec))
    if norm > 0.0:
        vec /= norm
    return vec


class NotesVault:
    """Hybrid semantic + FTS5-indexed voice notes persisted in %APPDATA%\\Vibes\\memory.db."""

    def __init__(self, db_path: Path | None = None, markdown_folder: str = "") -> None:
        self.db_path = db_path or (get_app_data_dir() / "memory.db")
        self.markdown_folder = markdown_folder
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self.db_path))

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    app_name TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    embedding BLOB
                )
                """
            )
            # Migrate older DBs missing embedding column
            cols = {r[1] for r in conn.execute("PRAGMA table_info(notes)").fetchall()}
            if "embedding" not in cols:
                conn.execute("ALTER TABLE notes ADD COLUMN embedding BLOB")

            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts
                USING fts5(content, app_name, tags, content='notes', content_rowid='id')
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
                    INSERT INTO notes_fts(rowid, content, app_name, tags)
                    VALUES (new.id, new.content, new.app_name, new.tags);
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
                    INSERT INTO notes_fts(notes_fts, rowid, content, app_name, tags)
                    VALUES ('delete', old.id, old.content, old.app_name, old.tags);
                END;
                """
            )
            conn.commit()

    def save_note(self, content: str, app_name: str = "", tags: str = "") -> int:
        text = content.strip()
        if not text:
            return 0
        now = datetime.now()
        created_at = now.strftime("%Y-%m-%d %H:%M:%S")
        vec_bytes = compute_ngram_vector(f"{text} {tags}").tobytes()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO notes (created_at, app_name, content, tags, embedding) VALUES (?, ?, ?, ?, ?)",
                (created_at, app_name or "", text, tags or "", vec_bytes),
            )
            conn.commit()
            note_id = int(cur.lastrowid or 0)

        self._sync_markdown(text, now)
        return note_id

    def _sync_markdown(self, content: str, now: datetime) -> None:
        folder = (self.markdown_folder or "").strip()
        if not folder:
            return
        root = Path(folder)
        if not root.exists() or not root.is_dir():
            return
        try:
            daily_file = root / f"{now.strftime('%Y-%m-%d')}.md"
            line = f"- {now.strftime('%H:%M')} — {content}\n"
            with daily_file.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception as exc:
            logger.warning("Markdown daily-note sync failed: %s", exc)

    def search_notes(self, query: str = "", limit: int = 10) -> list[dict]:
        return self.hybrid_search(query=query, limit=limit)

    def hybrid_search(self, query: str = "", limit: int = 8) -> list[dict]:
        """Fuse FTS5 BM25 keyword matches with numpy n-gram cosine similarity."""
        q = (query or "").strip()
        with self._lock, self._connect() as conn:
            conn.row_factory = sqlite3.Row
            if not q:
                rows = conn.execute(
                    "SELECT id, created_at, app_name, content, tags FROM notes ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]

            fts_scores: dict[int, float] = {}
            safe_q = " ".join(f'"{tok}"' for tok in q.replace('"', "").split() if tok)
            if safe_q:
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT n.id, bm25(notes_fts) AS rank
                        FROM notes_fts f
                        JOIN notes n ON n.id = f.rowid
                        WHERE notes_fts MATCH ?
                        LIMIT 40
                        """,
                        (safe_q,),
                    ).fetchall()
                    for idx, r in enumerate(fts_rows):
                        fts_scores[int(r["id"])] = 1.0 / (1.0 + idx)
                except sqlite3.OperationalError:
                    pass

            q_vec = compute_ngram_vector(q)
            all_rows = conn.execute(
                "SELECT id, created_at, app_name, content, tags, embedding FROM notes ORDER BY id DESC LIMIT 300"
            ).fetchall()

        scored: list[tuple[float, dict]] = []
        for r in all_rows:
            rid = int(r["id"])
            emb = r["embedding"]
            if emb:
                d_vec = np.frombuffer(emb, dtype=np.float32)
                cos = float(np.dot(q_vec, d_vec)) if d_vec.size == VEC_DIM else 0.0
            else:
                d_vec = compute_ngram_vector(f"{r['content']} {r['tags']}")
                cos = float(np.dot(q_vec, d_vec))

            bm25_bonus = fts_scores.get(rid, 0.0)
            total = (0.55 * cos) + (0.45 * bm25_bonus)
            if bm25_bonus > 0 or cos >= 0.22:
                item = {
                    "id": rid,
                    "created_at": r["created_at"],
                    "app_name": r["app_name"],
                    "content": r["content"],
                    "tags": r["tags"],
                }
                scored.append((total, item))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def format_notes_markdown(self, query: str = "", limit: int = 8) -> str:
        items = self.hybrid_search(query=query, limit=limit)
        if not items:
            return f"No notes found{f' for **{query}**' if query else ''}."
        header = f"### Vibes Vault{f' — `{query}`' if query else ' (Latest)'}\n"
        lines = []
        for it in items:
            app_part = f" ({it['app_name']})" if it["app_name"] else ""
            lines.append(f"- **{it['created_at']}**{app_part}: {it['content']}")
        return header + "\n".join(lines)
