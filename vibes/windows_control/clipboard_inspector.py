"""Smart Clipboard Content Classifier for 1-tap Liquid Island Action Chips."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re


@dataclass
class ClipboardSuggestion:
    kind: str        # "url" | "json" | "traceback" | "math"
    label: str       # e.g. "Open in Edge", "Format JSON", "Debug Traceback", "Calculate"
    action_cmd: str  # command / action payload
    preview: str


_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_MATH_RE = re.compile(r"^\s*[\d\.\s\(\)]+(?:[\+\-\*/%][\d\.\s\(\)]+)+\s*$")


def classify_clipboard_text(text: str) -> ClipboardSuggestion | None:
    raw = (text or "").strip()
    if not raw or len(raw) > 32768:
        return None

    if _URL_RE.match(raw) and "\n" not in raw:
        return ClipboardSuggestion(
            kind="url",
            label="Open in Edge",
            action_cmd=f"open_url:{raw}",
            preview=raw[:42],
        )

    if "Traceback (most recent call last):" in raw or (
        'File "' in raw and any(err in raw for err in ("Error:", "Exception:", "Failed"))
    ):
        return ClipboardSuggestion(
            kind="traceback",
            label="Debug Traceback",
            action_cmd="what broke",
            preview="Python traceback detected",
        )

    if (raw.startswith("{") and raw.endswith("}")) or (raw.startswith("[") and raw.endswith("]")):
        try:
            json.loads(raw)
            return ClipboardSuggestion(
                kind="json",
                label="Format JSON",
                action_cmd="format json",
                preview="Valid JSON in clipboard",
            )
        except Exception:
            pass

    if len(raw) <= 64 and _MATH_RE.match(raw):
        return ClipboardSuggestion(
            kind="math",
            label="Calculate",
            action_cmd=f"calculate {raw}",
            preview=raw,
        )

    return None

