"""Deterministic Wispr Flow-style dictation cleanup, self-corrections, and custom vocabulary."""

from __future__ import annotations

import re

_FILLER_RE = re.compile(
    r"\b(?:um+|uh+|er+|ah+|you know|basically|literally|i mean)\b[,\s]*",
    re.IGNORECASE,
)

# Matches self-corrections like:
# "send it at 4 actually make that 5" -> "send it at 5"
# "meet on Tuesday no wait Wednesday" -> "meet on Wednesday"
_CORRECTION_PATTERNS = [
    re.compile(
        r"^(?P<prefix>.*?)\b\S+\s+(?:actually|sorry|no wait|wait no|make that|i meant)\s+(?:make that\s+)?(?P<replacement>.+)$",
        re.IGNORECASE,
    ),
]


def apply_custom_vocabulary(text: str, vocab: dict[str, str] | None) -> str:
    if not text or not vocab:
        return text
    result = text
    for src, dst in vocab.items():
        s = src.strip()
        if not s:
            continue
        pattern = re.compile(rf"\b{re.escape(s)}\b", re.IGNORECASE)
        result = pattern.sub(dst, result)
    return result


def resolve_self_corrections(text: str) -> str:
    result = text
    for pat in _CORRECTION_PATTERNS:
        m = pat.match(result.strip())
        if m:
            prefix = m.group("prefix").rstrip(" ,")
            repl = m.group("replacement").lstrip(" ,")
            result = f"{prefix} {repl}".strip() if prefix else repl
            break
    return result


def deterministic_cleanup(
    raw_text: str,
    vocab: dict[str, str] | None = None,
    tone: str = "professional",
) -> str:
    """Clean filler words, resolve self-corrections, apply vocab, and normalize casing."""
    if not raw_text or not raw_text.strip():
        return ""

    text = raw_text.strip()
    text = _FILLER_RE.sub(" ", text)
    text = resolve_self_corrections(text)
    text = re.sub(r"\s+([,.!?;:])", r"\1", text)
    text = re.sub(r"\s{2,}", " ", text).strip()

    if text and text[0].islower():
        text = text[0].upper() + text[1:]

    if tone == "professional" and text and text[-1] not in ".!?":
        text += "."

    text = apply_custom_vocabulary(text, vocab)
    return text

