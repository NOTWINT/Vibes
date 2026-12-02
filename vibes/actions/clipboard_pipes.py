"""Smart Clipboard Pipelines: pure local instant transforms on clipboard text."""

from __future__ import annotations

import csv
import io
import json
import re

import pyperclip


def transform_clipboard_text(text: str, op: str) -> tuple[bool, str, str]:
    """Transform text according to op; returns (ok, result_text, summary)."""
    raw = text or ""
    if not raw.strip():
        return False, raw, "Clipboard is empty"

    if op == "format_json":
        try:
            obj = json.loads(raw)
            out = json.dumps(obj, indent=2, ensure_ascii=False)
            return True, out, "Formatted JSON on clipboard"
        except Exception as exc:
            return False, raw, f"Invalid JSON: {exc}"

    if op == "strip_formatting":
        s = re.sub(r"<[^>]+>", " ", raw)
        s = re.sub(r"[`*_~]+", "", s)
        s = "\n".join(" ".join(ln.split()) for ln in s.splitlines())
        return True, s.strip(), "Stripped formatting from clipboard"

    if op == "extract_links":
        urls = re.findall(r"https?://[^\s<>\"')]+", raw)
        seen: set[str] = set()
        unique = []
        for u in urls:
            u_clean = u.rstrip(".,;:")
            if u_clean not in seen:
                seen.add(u_clean)
                unique.append(u_clean)
        if not unique:
            return False, raw, "No URLs found on clipboard"
        return True, "\n".join(unique), f"Extracted {len(unique)} link(s)"

    if op == "redact_secrets":
        s = raw
        # Bearer tokens
        s = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", r"\1[REDACTED]", s)
        # JWTs
        s = re.sub(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b", "[REDACTED_JWT]", s)
        # OpenAI / GitHub / AWS / Google API keys
        s = re.sub(r"\b(sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{12,}|AKIA[0-9A-Z]{12,}|AIza[0-9A-Za-z_-]{16,})\b", "[REDACTED_KEY]", s)
        # Generic key=value secrets
        s = re.sub(r"(?i)((?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?)([^\s'\";,]{6,})", r"\1[REDACTED]", s)
        # Emails
        s = re.sub(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", s)
        return True, s, "Redacted secrets & emails on clipboard"

    if op == "markdown_table":
        lines = [ln for ln in raw.strip().splitlines() if ln.strip()]
        if len(lines) < 2:
            return False, raw, "Need at least 2 rows to build a Markdown table"
        if "\t" in lines[0]:
            rows = [[c.strip() for c in ln.split("\t")] for ln in lines]
        elif "," in lines[0]:
            rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO("\n".join(lines)))]
        else:
            rows = [[c.strip() for c in re.split(r"\s{2,}", ln.strip())] for ln in lines]
        cols = max(len(r) for r in rows)
        norm_rows = [r + [""] * (cols - len(r)) for r in rows]
        md = [
            "| " + " | ".join(norm_rows[0]) + " |",
            "| " + " | ".join(["---"] * cols) + " |",
        ]
        for r in norm_rows[1:]:
            md.append("| " + " | ".join(r) + " |")
        return True, "\n".join(md), f"Converted {len(norm_rows)} rows to Markdown table"

    return False, raw, f"Unknown clipboard pipeline: {op}"


def run_clipboard_pipeline(op: str, clipboard_history=None) -> tuple[bool, str]:
    try:
        raw = pyperclip.paste() or ""
    except Exception as exc:
        return False, f"Clipboard read failed: {exc}"
    ok, out, msg = transform_clipboard_text(raw, op)
    if ok:
        if clipboard_history is not None:
            clipboard_history.pause(0.6)
        pyperclip.copy(out)
    return ok, msg

