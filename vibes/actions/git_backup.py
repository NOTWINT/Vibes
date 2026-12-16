"""Safe GitHub Backup: verifies .gitignore, blocks secrets/DBs/large files, and pushes origin main."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import logging
from pathlib import Path
import subprocess
import sys

logger = logging.getLogger("vibes.actions.git_backup")

_CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
MAX_BACKUP_FILE_BYTES = 25 * 1024 * 1024
REQUIRED_GITIGNORE_TOKENS = (".env", "config.json", "*.db", ".venv")
FORBIDDEN_NAMES = {".env", "config.json"}
FORBIDDEN_PREFIXES = (".venv/", ".venv\\")


@dataclass
class GitBackupAudit:
    ok: bool
    blocked_reasons: list[str] = field(default_factory=list)
    candidate_files: list[str] = field(default_factory=list)


def is_forbidden_backup_path(rel_path: str, file_size_bytes: int = 0) -> str | None:
    norm = rel_path.replace("\\", "/").lstrip("/")
    if norm.startswith("./"):
        norm = norm[2:]
    lower = norm.lower()
    name = Path(norm).name.lower()
    if name in FORBIDDEN_NAMES or name.startswith(".env."):
        return f"Sensitive file blocked: {norm}"
    if lower.endswith(".db") or lower.endswith(".sqlite") or lower.endswith(".sqlite3"):
        return f"Database file blocked: {norm}"
    if lower.startswith(".venv/") or "/.venv/" in lower:
        return f"Virtualenv path blocked: {norm}"
    if file_size_bytes > MAX_BACKUP_FILE_BYTES:
        mb = round(file_size_bytes / (1024 * 1024), 1)
        return f"Oversized file blocked ({mb} MB > 25 MB): {norm}"
    return None


def audit_git_backup(repo_dir: Path | str) -> GitBackupAudit:
    root = Path(repo_dir)
    reasons: list[str] = []

    gi = root / ".gitignore"
    if not gi.exists():
        reasons.append("Missing .gitignore file.")
    else:
        gi_text = gi.read_text(encoding="utf-8", errors="ignore").lower()
        missing = [tok for tok in REQUIRED_GITIGNORE_TOKENS if tok.lower() not in gi_text]
        if missing:
            reasons.append(f".gitignore missing safety entries: {', '.join(missing)}")

    candidates: list[str] = []
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if len(line) < 4:
                    continue
                rel = line[3:].strip().strip('"')
                if " -> " in rel:
                    rel = rel.split(" -> ", 1)[1].strip()
                candidates.append(rel)
                fp = root / rel
                sz = fp.stat().st_size if fp.exists() and fp.is_file() else 0
                blk = is_forbidden_backup_path(rel, sz)
                if blk:
                    reasons.append(blk)
    except Exception as exc:
        reasons.append(f"Git status failed: {exc}")

    return GitBackupAudit(ok=len(reasons) == 0, blocked_reasons=reasons, candidate_files=candidates)


def execute_git_backup(repo_dir: Path | str, commit_message: str = "") -> tuple[bool, str]:
    root = Path(repo_dir)
    audit = audit_git_backup(root)
    if not audit.ok:
        return False, "Backup blocked: " + "; ".join(audit.blocked_reasons)

    msg = commit_message.strip() or f"Vibes backup {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    try:
        subprocess.run(["git", "add", "-A"], cwd=str(root), check=True, capture_output=True, text=True, creationflags=_CREATE_NO_WINDOW)
        commit_res = subprocess.run(
            ["git", "commit", "-m", msg],
            cwd=str(root),
            capture_output=True,
            text=True,
            creationflags=_CREATE_NO_WINDOW,
        )
        if commit_res.returncode != 0 and "nothing to commit" not in (commit_res.stdout + commit_res.stderr).lower():
            return False, f"Git commit failed: {commit_res.stderr.strip() or commit_res.stdout.strip()}"

        push_res = subprocess.run(
            ["git", "push", "origin", "main"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=30.0,
            creationflags=_CREATE_NO_WINDOW,
        )
        if push_res.returncode != 0:
            return False, f"Git push failed: {push_res.stderr.strip() or push_res.stdout.strip()}"
        return True, f"Backed up and pushed to origin/main ({msg})."
    except Exception as exc:
        return False, f"Git backup error: {exc}"
