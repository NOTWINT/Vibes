"""Tactical Briefing: <2.5s system health, todos, pinned git repos, and weather."""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import socket
import subprocess
from typing import TYPE_CHECKING

import httpx
import psutil

if TYPE_CHECKING:
    from vibes.actions.notes import NotesVault

logger = logging.getLogger("vibes.actions.briefing")


def _time_greeting(persona: str = "karen") -> str:
    hour = datetime.now().hour
    part = "morning" if hour < 12 else ("afternoon" if hour < 17 else "evening")
    if persona == "jarvis":
        return f"Good {part}, sir."
    if persona == "edith":
        return f"E.D.I.T.H. tactical briefing — {part} cycle."
    if persona == "homie":
        return f"Yo, good {part} — here's your rundown."
    return f"Good {part} — here's where things stand."


def _check_network() -> bool:
    try:
        sock = socket.create_connection(("1.1.1.1", 53), timeout=0.6)
        sock.close()
        return True
    except OSError:
        return False


def _fetch_weather(timeout_sec: float = 2.5) -> str:
    try:
        with httpx.Client(timeout=timeout_sec) as client:
            resp = client.get("https://wttr.in/?format=j1")
            resp.raise_for_status()
            data = resp.json()
        cur = (data.get("current_condition") or [{}])[0]
        temp_c = cur.get("temp_C", "")
        desc = ((cur.get("weatherDesc") or [{}])[0]).get("value", "")
        area = ((data.get("nearest_area") or [{}])[0].get("areaName") or [{}])[0].get("value", "")
        if temp_c and desc:
            loc = f" in {area}" if area else ""
            return f"{temp_c}°C, {desc}{loc}"
    except Exception as exc:
        logger.debug("Weather fetch skipped/offline: %s", exc)
    return ""


def _inspect_git_repo(repo_path: str) -> dict | None:
    p = Path(repo_path)
    if not (p / ".git").exists():
        return None
    try:
        branch_res = subprocess.run(
            ["git", "-C", str(p), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        status_res = subprocess.run(
            ["git", "-C", str(p), "status", "--short"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        branch = branch_res.stdout.strip() or "HEAD"
        dirty_lines = [ln for ln in status_res.stdout.splitlines() if ln.strip()]
        return {
            "name": p.name,
            "path": str(p),
            "branch": branch,
            "dirty_count": len(dirty_lines),
            "changes": dirty_lines[:8],
        }
    except Exception:
        return None


def _get_pending_todos(notes_vault: NotesVault | None, limit: int = 5) -> list[str]:
    if notes_vault is None:
        return []
    try:
        with notes_vault._lock, notes_vault._connect() as conn:
            rows = conn.execute(
                """
                SELECT content FROM notes
                WHERE lower(tags) LIKE '%todo%' OR lower(tags) LIKE '%reminder%'
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [str(r[0]).strip() for r in rows if r and r[0]]
    except Exception:
        return []


def build_tactical_briefing(
    persona: str = "karen",
    notes_vault: NotesVault | None = None,
    pinned_repos: list[str] | None = None,
    fetch_weather: bool = True,
) -> dict:
    """Assemble spoken + AskScreenCard tactical briefing."""
    greeting = _time_greeting(persona)
    cpu = round(psutil.cpu_percent(interval=0.05), 0)
    ram = round(psutil.virtual_memory().percent, 0)
    batt = psutil.sensors_battery()
    batt_str = f"{int(batt.percent)}%{' (charging)' if batt.power_plugged else ''}" if batt else "AC Power"
    online = _check_network()
    weather = _fetch_weather(timeout_sec=2.2) if (fetch_weather and online) else ""
    todos = _get_pending_todos(notes_vault)

    repos: list[dict] = []
    for rp in (pinned_repos or []):
        info = _inspect_git_repo(rp)
        if info:
            repos.append(info)

    spoken_parts = [
        greeting,
        f"CPU is at {int(cpu)} percent, memory {int(ram)} percent, battery {batt_str}.",
    ]
    if weather:
        spoken_parts.append(f"Outside it's {weather}.")
    if todos:
        spoken_parts.append(f"You have {len(todos)} pending reminder{'s' if len(todos) != 1 else ''}: {todos[0]}.")
    if repos:
        r0 = repos[0]
        spoken_parts.append(
            f"Repo {r0['name']} is on branch {r0['branch']} with {r0['dirty_count']} uncommitted change{'s' if r0['dirty_count'] != 1 else ''}."
        )

    md_lines = [
        f"### {greeting}",
        f"- **System**: CPU {int(cpu)}% | RAM {int(ram)}% | Battery {batt_str} | Network {'Online' if online else 'Offline'}",
    ]
    if weather:
        md_lines.append(f"- **Weather**: {weather}")
    if todos:
        md_lines.append("- **Pending Todos / Reminders**:")
        for td in todos:
            md_lines.append(f"  - {td}")
    if repos:
        md_lines.append("- **Pinned Git Repositories**:")
        for rp in repos:
            md_lines.append(f"  - `{rp['name']}` (`{rp['branch']}`) — {rp['dirty_count']} modified")

    return {
        "spoken_summary": " ".join(spoken_parts),
        "card_markdown": "\n".join(md_lines),
        "weather": weather,
        "todos": todos,
        "repos": repos,
        "telemetry": {"cpu": cpu, "ram": ram, "battery": batt_str, "online": online},
    }

