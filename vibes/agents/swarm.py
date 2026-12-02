"""'House Party Protocol': 3-suit parallel swarm (Mark-Scout, Mark-Forge, Mark-Ops)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
from typing import Callable

import psutil

from vibes.actions.briefing import _inspect_git_repo
from vibes.actions.researcher import fetch_research_sources

logger = logging.getLogger("vibes.agents.swarm")


class HousePartySwarm:
    """Runs Mark-Scout, Mark-Forge, and Mark-Ops concurrently and fuses an executive brief."""

    def run(
        self,
        mission: str,
        knowledge_base=None,
        smart_router=None,
        pinned_repos: list[str] | None = None,
        on_progress: Callable[[str, int, str], None] | None = None,
    ) -> dict:
        def _emit(suit: str, pct: int, msg: str) -> None:
            if on_progress:
                try:
                    on_progress(suit, pct, msg)
                except Exception:
                    pass

        def _scout() -> str:
            _emit("SCOUT", 25, "Scanning RAG & web...")
            parts: list[str] = []
            if knowledge_base is not None:
                try:
                    hits = knowledge_base.hybrid_search(mission, top_k=3)
                    for h in hits:
                        parts.append(f"[{h['citation']}] {h['chunk_text'][:180]}")
                except Exception:
                    pass
            try:
                web = fetch_research_sources(mission, timeout_sec=2.5)
                for w in web[:2]:
                    parts.append(f"[{w['title']}] {w['snippet'][:180]}")
            except Exception:
                pass
            _emit("SCOUT", 100, "Intel ready")
            return "\n".join(parts) or "No external/RAG hits found."

        def _forge() -> str:
            _emit("FORGE", 30, "Drafting solution...")
            out = ""
            if smart_router is not None:
                try:
                    out = asyncio.run(
                        smart_router.summarize_text(
                            f"Draft a concise, concrete action plan or code outline for: {mission}",
                            mission,
                        )
                    )
                except Exception as exc:
                    logger.debug("Mark-Forge LLM fallback: %s", exc)
            if not out:
                out = f"Action plan for '{mission}': break into modular steps, prototype, and verify with tests."
            _emit("FORGE", 100, "Blueprint ready")
            return out

        def _ops() -> str:
            _emit("OPS", 30, "Checking repos & telemetry...")
            lines = [
                f"CPU {int(psutil.cpu_percent(interval=0.05))}% | RAM {int(psutil.virtual_memory().percent)}%"
            ]
            for rp in (pinned_repos or []):
                info = _inspect_git_repo(rp)
                if info:
                    lines.append(
                        f"{info['name']} ({info['branch']}): {info['dirty_count']} modified"
                    )
            _emit("OPS", 100, "Telemetry nominal")
            return " | ".join(lines)

        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="HouseParty") as pool:
            f_scout = pool.submit(_scout)
            f_forge = pool.submit(_forge)
            f_ops = pool.submit(_ops)
            scout_res = f_scout.result()
            forge_res = f_forge.result()
            ops_res = f_ops.result()

        exec_brief = f"House Party complete for {mission}. {forge_res.splitlines()[0][:180]}"
        card_md = (
            f"### House Party Protocol: {mission}\n\n"
            f"**Mark-Forge (Plan / Draft):**\n{forge_res}\n\n"
            f"**Mark-Scout (RAG & Web Intel):**\n{scout_res}\n\n"
            f"**Mark-Ops (Git & System Context):**\n{ops_res}"
        )
        return {
            "mission": mission,
            "scout": scout_res,
            "forge": forge_res,
            "ops": ops_res,
            "executive_brief": exec_brief,
            "card_markdown": card_md,
        }

