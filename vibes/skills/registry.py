"""Hot-reloadable SkillRegistry with regex trigger matching and reflexive retry."""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib.util
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable

from vibes.config import get_app_data_dir

logger = logging.getLogger("vibes.skills.registry")


def get_skills_dir() -> Path:
    d = get_app_data_dir() / "skills"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class LoadedSkill:
    name: str
    description: str
    triggers: list[re.Pattern[str]]
    path: Path
    run_fn: Callable[[str, dict[str, Any]], str]
    raw_triggers: list[str] = field(default_factory=list)


class SkillRegistry:
    """Loads drop-in %APPDATA%\\Vibes\\skills\\*.py plugins and executes them safely."""

    def __init__(
        self,
        skills_dir: Path | None = None,
        builtin_dirs: list[Path] | None = None,
    ) -> None:
        self.skills_dir = skills_dir or get_skills_dir()
        self.builtin_dirs = list(builtin_dirs or [])
        self._lock = threading.Lock()
        self._skills: list[LoadedSkill] = []

    def reload_skills(self) -> int:
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        loaded: list[LoadedSkill] = []
        seen_names: set[str] = set()
        scan_dirs = [self.skills_dir, *self.builtin_dirs]
        for folder in scan_dirs:
            if not folder.exists():
                continue
            for py_file in sorted(folder.glob("*.py")):
                if py_file.name.startswith("_"):
                    continue
                try:
                    skill = self._load_file(py_file)
                    if skill is not None and skill.name not in seen_names:
                        seen_names.add(skill.name)
                        loaded.append(skill)
                except Exception as exc:
                    logger.warning("Failed to load skill %s: %s", py_file.name, exc)

        with self._lock:
            self._skills = loaded
        logger.info("SkillRegistry loaded %d skills from %s.", len(loaded), self.skills_dir)
        return len(loaded)

    @staticmethod
    def _load_file(py_file: Path) -> LoadedSkill | None:
        mod_name = f"vibes_user_skill_{py_file.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, str(py_file))
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        meta = getattr(module, "SKILL_META", None)
        run_fn = getattr(module, "run", None)
        if not callable(run_fn):
            return None

        if isinstance(meta, dict):
            raw_triggers = [str(t) for t in meta.get("triggers", []) if str(t).strip()]
            compiled = [re.compile(t, re.IGNORECASE) for t in raw_triggers]
            return LoadedSkill(
                name=str(meta.get("name") or py_file.stem),
                description=str(meta.get("description") or ""),
                triggers=compiled,
                raw_triggers=raw_triggers,
                path=py_file,
                run_fn=run_fn,
            )

        # GYAL_OS compatibility: support get_schema() + run(args, speak_func)
        get_schema_fn = getattr(module, "get_schema", None)
        if callable(get_schema_fn):
            schema = get_schema_fn() or {}
            func_info = schema.get("function", {}) if isinstance(schema, dict) else {}
            skill_name = str(func_info.get("name") or py_file.stem)
            desc = str(func_info.get("description") or "")
            phrase = skill_name.replace("_", " ").strip()
            raw_triggers = [rf"\b{re.escape(phrase)}\b"] if phrase else []
            compiled = [re.compile(t, re.IGNORECASE) for t in raw_triggers]

            def _gyal_adapter(query: str, context: dict[str, Any], _fn=run_fn) -> str:
                spoken: list[str] = []
                args = {"query": query, **(context or {})}
                res = _fn(args, lambda msg: spoken.append(str(msg)))
                if spoken:
                    return " ".join(spoken)
                return str(res or "")

            return LoadedSkill(
                name=skill_name,
                description=desc,
                triggers=compiled,
                raw_triggers=raw_triggers,
                path=py_file,
                run_fn=_gyal_adapter,
            )

        return None

    def list_skills(self) -> list[LoadedSkill]:
        with self._lock:
            return list(self._skills)

    def match(self, transcript: str) -> LoadedSkill | None:
        text = (transcript or "").strip()
        if not text:
            return None
        with self._lock:
            skills = list(self._skills)
        for sk in skills:
            for pat in sk.triggers:
                if pat.search(text):
                    return sk
        return None

    def execute_with_retry(
        self,
        skill_name: str,
        query: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Reflexive Self-Healing Wrapper: catches errors and performs 1 recovery retry."""
        with self._lock:
            target = next((s for s in self._skills if s.name == skill_name), None)
        if target is None:
            return False, f"Skill not found: {skill_name}"

        ctx = dict(context or {})
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                if attempt == 1:
                    ctx["_retry"] = True
                res = target.run_fn(query, ctx)
                return True, str(res or f"Ran {target.name}")
            except Exception as exc:
                logger.exception("Skill '%s' attempt %d failed: %s", target.name, attempt + 1, exc)
                last_exc = exc
        return False, f"Skill '{target.name}' failed: {str(last_exc).splitlines()[0][:64]}"

