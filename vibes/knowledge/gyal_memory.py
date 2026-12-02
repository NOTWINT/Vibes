"""Optional LanceDB vector memory bridge with automatic NotesVault hybrid-search fallback."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
import uuid
from typing import Any

from vibes.actions.notes import NotesVault
from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.knowledge.gyal_memory")


class GyalSemanticMemory:
    """Stores and retrieves long-term memories using LanceDB when available, else NotesVault."""

    def __init__(
        self,
        notes_vault: NotesVault | None = None,
        lancedb_dir: Path | None = None,
        enable_vector: bool = True,
    ) -> None:
        self.notes_vault = notes_vault or NotesVault()
        self.lancedb_dir = lancedb_dir or (get_app_data_dir() / "gyal_memory_store")
        self._table: Any = None
        self._embedder: Any = None
        self._vector_ready = False

        if enable_vector and importlib.util.find_spec("lancedb") and importlib.util.find_spec("sentence_transformers"):
            self._init_lancedb()

    def _init_lancedb(self) -> None:
        try:
            import lancedb  # noqa: PLC0415
            import pyarrow as pa  # noqa: PLC0415
            from sentence_transformers import SentenceTransformer  # noqa: PLC0415

            self.lancedb_dir.mkdir(parents=True, exist_ok=True)
            self._embedder = SentenceTransformer("all-MiniLM-L6-v2")
            db = lancedb.connect(str(self.lancedb_dir))
            table_name = "gyal_memories"
            schema = pa.schema(
                [
                    ("id", pa.string()),
                    ("text", pa.string()),
                    ("vector", pa.list_(pa.float32(), 384)),
                    ("category", pa.string()),
                ]
            )
            if table_name not in db.table_names():
                self._table = db.create_table(table_name, schema=schema)
            else:
                self._table = db.open_table(table_name)
            self._vector_ready = True
            logger.info("GyalSemanticMemory LanceDB backend online at %s", self.lancedb_dir)
        except Exception as exc:
            logger.warning("LanceDB init failed, using NotesVault fallback: %s", exc)
            self._vector_ready = False

    @property
    def backend_name(self) -> str:
        return "lancedb" if self._vector_ready else "notes_vault"

    def add_memory(self, text: str, category: str = "general") -> bool:
        clean = (text or "").strip()
        if not clean:
            return False
        self.notes_vault.save_note(clean, tags=category)
        if self._vector_ready and self._table is not None and self._embedder is not None:
            try:
                vec = self._embedder.encode(clean).tolist()
                self._table.add([{"id": str(uuid.uuid4()), "text": clean, "vector": vec, "category": category}])
            except Exception as exc:
                logger.warning("LanceDB add_memory warning: %s", exc)
        return True

    def search_memory(self, query: str, limit: int = 3) -> list[str]:
        q = (query or "").strip()
        if not q:
            return []
        if self._vector_ready and self._table is not None and self._embedder is not None:
            try:
                if self._table.count_rows() > 0:
                    vec = self._embedder.encode(q).tolist()
                    rows = self._table.search(vec).limit(limit).to_list()
                    return [str(r["text"]) for r in rows if r.get("text")]
            except Exception as exc:
                logger.warning("LanceDB search_memory warning: %s", exc)
        hits = self.notes_vault.hybrid_search(q, limit=limit)
        return [str(h["content"]) for h in hits if h.get("content")]

