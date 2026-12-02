"""Interactive 'Mind Palace' 2D Neural Graph using PySide6 QGraphicsView + NumPy."""

from __future__ import annotations

from collections import deque
import math
from typing import Any

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from vibes.actions.notes import compute_ngram_vector


def build_mind_palace_graph(
    notes_vault=None,
    knowledge_base=None,
    learning_engine=None,
    max_nodes: int = 45,
    sim_threshold: float = 0.22,
) -> tuple[list[dict[str, Any]], list[tuple[int, int, float]]]:
    """Build constellation nodes and cosine-similarity edges from Notes, RAG, and Aliases."""
    nodes: list[dict[str, Any]] = []

    if notes_vault is not None:
        for n in notes_vault.search_notes(limit=25):
            txt = str(n.get("content", "")).strip()
            if txt:
                nodes.append(
                    {
                        "id": len(nodes),
                        "label": txt[:28] + ("..." if len(txt) > 28 else ""),
                        "content": txt,
                        "source": f"Note ({n.get('app_name') or 'vault'})",
                        "color": "#38BDF8",
                        "vec": compute_ngram_vector(txt),
                    }
                )

    if knowledge_base is not None and len(nodes) < max_nodes:
        try:
            with knowledge_base._lock, knowledge_base._connect() as conn:
                rows = conn.execute(
                    "SELECT source_path, page_or_line, chunk_text FROM chunks GROUP BY source_path LIMIT 15"
                ).fetchall()
            for sp, pol, ctext in rows:
                if len(nodes) >= max_nodes:
                    break
                from pathlib import Path

                fname = Path(sp).name
                nodes.append(
                    {
                        "id": len(nodes),
                        "label": f"{fname}:{pol}",
                        "content": str(ctext)[:800],
                        "source": f"RAG ({fname})",
                        "color": "#A855F7",
                        "vec": compute_ngram_vector(f"{fname} {ctext}"),
                    }
                )
        except Exception:
            pass

    if learning_engine is not None and len(nodes) < max_nodes:
        for a in learning_engine.list_aliases()[:10]:
            if len(nodes) >= max_nodes:
                break
            txt = f"{a['raw_phrase']} -> {a['target_command']}"
            nodes.append(
                {
                    "id": len(nodes),
                    "label": a["target_command"][:26],
                    "content": txt,
                    "source": "Learned Alias",
                    "color": "#22C55E",
                    "vec": compute_ngram_vector(txt),
                }
            )

    # Radial layout
    n_cnt = len(nodes)
    for idx, nd in enumerate(nodes):
        angle = (2.0 * math.pi * idx) / max(1, n_cnt)
        ring = 140.0 + (idx % 3) * 75.0
        nd["x"] = ring * math.cos(angle)
        nd["y"] = ring * math.sin(angle)

    edges: list[tuple[int, int, float]] = []
    for i in range(n_cnt):
        cands: list[tuple[int, float]] = []
        vi = nodes[i]["vec"]
        for j in range(i + 1, n_cnt):
            vj = nodes[j]["vec"]
            sim = float(np.dot(vi, vj)) if vi.size == vj.size else 0.0
            if sim >= sim_threshold:
                cands.append((j, sim))
        cands.sort(key=lambda x: x[1], reverse=True)
        for j, sim in cands[:3]:
            edges.append((i, j, round(sim, 3)))

    return nodes, edges


def connect_the_dots(
    topic_a: str,
    topic_b: str,
    nodes: list[dict[str, Any]],
    edges: list[tuple[int, int, float]],
) -> list[dict[str, Any]]:
    """Find shortest path between nodes matching topic_a and topic_b."""
    qa, qb = (topic_a or "").lower().strip(), (topic_b or "").lower().strip()
    starts = [nd["id"] for nd in nodes if qa and qa in nd["content"].lower()]
    goals = {nd["id"] for nd in nodes if qb and qb in nd["content"].lower()}
    if not starts or not goals:
        return []

    adj: dict[int, list[int]] = {nd["id"]: [] for nd in nodes}
    for u, v, _ in edges:
        adj[u].append(v)
        adj[v].append(u)

    q = deque([[s] for s in starts])
    visited = set(starts)
    while q:
        path = q.popleft()
        cur = path[-1]
        if cur in goals:
            return [nodes[i] for i in path]
        for nxt in adj.get(cur, []):
            if nxt not in visited:
                visited.add(nxt)
                q.append(path + [nxt])
    return []


class _PalaceNodeItem(QGraphicsEllipseItem):
    def __init__(self, node: dict[str, Any], on_select) -> None:
        super().__init__(-12, -12, 24, 24)
        self.node = node
        self._on_select = on_select
        self.setPos(node["x"], node["y"])
        self.setBrush(QBrush(QColor(node["color"])))
        self.setPen(QPen(QColor("#E2E8F0"), 1.5))
        self.setFlag(QGraphicsEllipseItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsEllipseItem.GraphicsItemFlag.ItemIsSelectable, True)
        lbl = QGraphicsTextItem(node["label"], self)
        lbl.setDefaultTextColor(QColor("#CBD5E1"))
        lbl.setPos(14, -10)

    def mousePressEvent(self, event) -> None:
        super().mousePressEvent(event)
        self._on_select(self.node)


class MindPalaceWindow(QWidget):
    """Interactive 2D constellation graph explorer with search & node inspector."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Vibes v8.1 — Mind Palace 2D Neural Graph")
        self.resize(980, 660)
        self.setStyleSheet("background: #0a0e17; color: #e2e8f0;")

        self._nodes: list[dict[str, Any]] = []
        self._edges: list[tuple[int, int, float]] = []
        self._node_items: list[_PalaceNodeItem] = []

        root = QVBoxLayout(self)
        top = QHBoxLayout()
        self._edt_search = QLineEdit()
        self._edt_search.setPlaceholderText("Search Mind Palace constellations...")
        self._edt_search.setStyleSheet("background: #111827; border: 1px solid #1e2d44; border-radius: 6px; padding: 6px;")
        self._edt_search.textChanged.connect(self._highlight_search)
        top.addWidget(QLabel("MIND PALACE"))
        top.addWidget(self._edt_search, 1)
        root.addLayout(top)

        body = QHBoxLayout()
        self._scene = QGraphicsScene()
        self._view = QGraphicsView(self._scene)
        self._view.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

        inspector = QWidget()
        inspector.setFixedWidth(290)
        ins_lay = QVBoxLayout(inspector)
        self._lbl_src = QLabel("Click a constellation node")
        self._lbl_src.setStyleSheet("font-weight: 700; color: #38bdf8;")
        self._txt_content = QTextEdit()
        self._txt_content.setReadOnly(True)
        self._txt_content.setStyleSheet("background: #111827; border: 1px solid #1e2d44;")
        ins_lay.addWidget(self._lbl_src)
        ins_lay.addWidget(self._txt_content, 1)

        body.addWidget(self._view, 1)
        body.addWidget(inspector)
        root.addLayout(body, 1)

    def load_graph(self, notes_vault=None, knowledge_base=None, learning_engine=None) -> None:
        self._scene.clear()
        self._node_items.clear()
        self._nodes, self._edges = build_mind_palace_graph(
            notes_vault=notes_vault,
            knowledge_base=knowledge_base,
            learning_engine=learning_engine,
        )
        edge_pen = QPen(QColor(56, 189, 248, 80), 1.2)
        for u, v, _sim in self._edges:
            nu, nv = self._nodes[u], self._nodes[v]
            self._scene.addLine(nu["x"], nu["y"], nv["x"], nv["y"], edge_pen)

        for nd in self._nodes:
            item = _PalaceNodeItem(nd, self._inspect_node)
            self._scene.addItem(item)
            self._node_items.append(item)

    def _inspect_node(self, node: dict[str, Any]) -> None:
        self._lbl_src.setText(node["source"])
        connected = [
            self._nodes[v if u == node["id"] else u]["label"]
            for u, v, _ in self._edges
            if u == node["id"] or v == node["id"]
        ]
        conn_txt = ("\n\nConnected:\n- " + "\n- ".join(connected)) if connected else ""
        self._txt_content.setPlainText(node["content"] + conn_txt)

    def _highlight_search(self, query: str) -> None:
        q = (query or "").strip().lower()
        for item in self._node_items:
            matched = bool(q and q in item.node["content"].lower())
            item.setPen(QPen(QColor("#FBBF24" if matched else "#E2E8F0"), 3.0 if matched else 1.5))
            item.setOpacity(1.0 if (not q or matched) else 0.35)

