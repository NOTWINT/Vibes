"""Safe Voice Terminal: offline read-only lookup, LLM PowerShell generation, and strict confirmation gate."""

from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from typing import Callable

from vibes.models import ShellCommandPlan

_OFFLINE_COMMANDS: dict[str, ShellCommandPlan] = {
    "local ip": ShellCommandPlan(
        command="Get-NetIPAddress -AddressFamily IPv4 | Where-Object {$_.IPAddress -ne '127.0.0.1'} | Select-Object InterfaceAlias, IPAddress",
        explanation="List active IPv4 addresses.",
        destructive=False,
    ),
    "disk space": ShellCommandPlan(
        command="Get-PSDrive -PSProvider FileSystem | Select-Object Name, @{N='FreeGB';E={[math]::Round($_.Free/1GB,2)}}, @{N='UsedGB';E={[math]::Round($_.Used/1GB,2)}}",
        explanation="Show free and used disk space in GB.",
        destructive=False,
    ),
    "running ports": ShellCommandPlan(
        command="Get-NetTCPConnection -State Listen | Select-Object LocalPort, OwningProcess | Sort-Object LocalPort -Unique",
        explanation="List listening TCP ports and PIDs.",
        destructive=False,
    ),
    "uptime": ShellCommandPlan(
        command="(Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime",
        explanation="Show system uptime since last boot.",
        destructive=False,
    ),
}

_DANGEROUS_RE = re.compile(
    r"\b(?:Remove-Item|rm|del|erase|Format-Volume|Stop-Process|kill|taskkill|reg\s+delete|shutdown|Restart-Computer)\b",
    re.IGNORECASE,
)


def classify_risk(plan: ShellCommandPlan) -> str:
    if plan.destructive or _DANGEROUS_RE.search(plan.command):
        return "DANGEROUS"
    if re.search(r"\b(?:Set-|New-|Start-|Restart-|Invoke-|pip|npm|git\s+push)\b", plan.command, re.IGNORECASE):
        return "CAUTION"
    return "SAFE"


class CommandRunner:
    """Generates PowerShell commands and strictly gates execution behind CommandConfirmCard."""

    @staticmethod
    def resolve_plan(request: str, smart_router=None) -> ShellCommandPlan:
        norm = request.strip().lower()
        for key, plan in _OFFLINE_COMMANDS.items():
            if key in norm:
                return plan
        if smart_router is not None:
            return asyncio.run(smart_router.generate_shell_command(request))
        raise RuntimeError("No offline match and LLM is unavailable.")

    @staticmethod
    def run_with_gate(
        request: str,
        confirm_fn: Callable[[str, str], bool],
        smart_router=None,
        subprocess_run=subprocess.run,
    ) -> tuple[bool, str]:
        plan = CommandRunner.resolve_plan(request, smart_router=smart_router)
        risk = classify_risk(plan)
        title = f"Run PowerShell [{risk}]"
        desc = f"{plan.explanation}\n\n{plan.command}"

        # STRICT SAFETY GATE: NEVER execute without explicit confirmation
        approved = confirm_fn(title, desc)
        if not approved:
            return False, "Command cancelled"

        creationflags = 0x08000000 if sys.platform == "win32" else 0
        proc = subprocess_run(
            ["powershell", "-NoProfile", "-Command", plan.command],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=creationflags,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        combined = "\n".join(p for p in (out, err) if p)[:1800] or "(no output)"
        md = f"### PowerShell (Exit {proc.returncode})\n```powershell\n{plan.command}\n```\n```\n{combined}\n```"
        return proc.returncode == 0, md

