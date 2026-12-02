"""Confirmation-gated Voice Skill Synthesizer with AST safety scanner."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Callable

from vibes.skills.registry import SkillRegistry, get_skills_dir

PLAYBOOK_PATH = Path(__file__).resolve().parent / "developer_playbook.json"


def load_developer_playbook_rules() -> list[str]:
    """Load GYAL developer playbook rules for skill synthesis and repair."""
    if not PLAYBOOK_PATH.exists():
        return []
    try:
        data = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8"))
        return [str(r) for r in data.get("rules", []) if str(r).strip()]
    except Exception:
        return []

SENSITIVE_MODULES = {"subprocess", "shutil", "winreg", "ctypes", "socket"}
SENSITIVE_CALLS = {"eval", "exec", "remove", "unlink", "rmdir", "rmtree", "system", "Popen"}


def scan_skill_ast(code: str) -> tuple[bool, str, list[str]]:
    """Parse skill code with ast.parse and flag sensitive imports/calls. Returns (valid_syntax, risk, warnings)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, "INVALID", [f"SyntaxError: {exc}"]

    warnings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in SENSITIVE_MODULES:
                    warnings.append(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in SENSITIVE_MODULES:
                warnings.append(f"from {node.module} import ...")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in SENSITIVE_CALLS:
                warnings.append(f"call {node.func.id}()")
            elif isinstance(node.func, ast.Attribute) and node.func.attr in SENSITIVE_CALLS:
                warnings.append(f"call .{node.func.attr}()")

    risk = "DANGEROUS" if warnings else "SAFE"
    return True, risk, warnings


def slugify_skill_name(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_]+", "_", (name or "custom_skill").strip().lower()).strip("_")
    return slug or "custom_skill"


def synthesize_and_save_with_gate(
    description: str,
    smart_router,
    registry: SkillRegistry,
    confirm_fn: Callable[[str, str], bool],
    skills_dir: Path | None = None,
) -> tuple[bool, str]:
    """Generate skill code via LLM, scan AST, gate via CommandConfirmCard, and hot-reload."""
    import asyncio

    slug_hint = slugify_skill_name(description[:28])
    code = asyncio.run(smart_router.synthesize_skill(description))
    valid, risk, warnings = scan_skill_ast(code)
    if not valid:
        return False, f"Generated skill has invalid syntax: {'; '.join(warnings)}"

    target_dir = skills_dir or get_skills_dir()
    target_path = target_dir / f"{slug_hint}.py"
    warn_line = f"Warnings: {', '.join(warnings)}\n" if warnings else "AST Scan: SAFE\n"
    preview = code[:320].strip()
    desc = f"File: {target_path.name} [{risk}]\n{warn_line}\n{preview}"

    # STRICT SAFETY GATE: never save or execute without explicit confirmation
    if not confirm_fn(f"Save New Skill [{risk}]", desc):
        return False, "Skill creation cancelled"

    target_dir.mkdir(parents=True, exist_ok=True)
    target_path.write_text(code, encoding="utf-8")
    count = registry.reload_skills()
    return True, f"Saved & loaded '{target_path.name}' ({count} skills active)"

