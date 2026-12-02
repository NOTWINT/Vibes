"""Self-healing skill repair with AST safety scan, isolated dry-run, backup, and confirm gate."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
from pathlib import Path
import tempfile
from typing import Callable

from vibes.skills.registry import SkillRegistry
from vibes.skills.synthesizer import scan_skill_ast

logger = logging.getLogger("vibes.skills.repair")


def dry_run_skill_code(code: str, module_name: str = "_vibes_repair_dryrun") -> tuple[bool, str]:
    """Compile and import skill code in an isolated temp file to verify syntax & top-level imports."""
    try:
        compile(code, "<skill_repair>", "exec")
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc}"

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fh:
            fh.write(code)
            tmp_path = Path(fh.name)
        spec = importlib.util.spec_from_file_location(module_name, str(tmp_path))
        if spec is None or spec.loader is None:
            return False, "Failed to create module spec"
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "run") or not callable(mod.run):
            return False, "Repaired skill missing callable run(query, ctx)"
        return True, "Dry-run passed"
    except Exception as exc:
        return False, f"Dry-run import error: {exc}"
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def repair_failed_skill(
    skill_path: Path,
    traceback_str: str,
    query: str,
    smart_router,
    registry: SkillRegistry,
    confirm_fn: Callable[[str, str], bool],
) -> tuple[bool, str]:
    """Generate a patched skill via SmartRouter, validate AST + dry-run, gate via confirm_fn, backup & reload."""
    if not skill_path.exists():
        return False, f"Skill file not found: {skill_path}"

    source_code = skill_path.read_text(encoding="utf-8")
    patched_code = asyncio.run(
        smart_router.repair_skill(skill_path.name, source_code, traceback_str, query)
    )
    if not patched_code or not patched_code.strip():
        return False, "No repair patch returned"

    valid, risk, warnings = scan_skill_ast(patched_code)
    if not valid:
        return False, f"Patched skill has invalid syntax: {'; '.join(warnings)}"

    dry_ok, dry_msg = dry_run_skill_code(patched_code)
    if not dry_ok:
        return False, f"Patched skill failed dry-run: {dry_msg}"

    warn_line = f"Warnings: {', '.join(warnings)}\n" if warnings else "AST Scan: SAFE\n"
    diff_summary = (
        f"Skill: {skill_path.name} [{risk}]\n"
        f"{warn_line}"
        f"Dry-Run: {dry_msg}\n"
        f"Backup: {skill_path.name}.bak\n\n"
        f"{patched_code[:300].strip()}"
    )
    if not confirm_fn(f"Repair Skill [{risk}]", diff_summary):
        return False, "Skill repair cancelled"

    backup_path = skill_path.with_suffix(".py.bak")
    backup_path.write_text(source_code, encoding="utf-8")
    skill_path.write_text(patched_code, encoding="utf-8")
    count = registry.reload_skills()
    return True, f"Repaired '{skill_path.name}' ({count} skills active)"

