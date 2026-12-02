"""Live Dev & Error Co-Pilot: inspect active terminal/IDE + clipboard traceback."""

from __future__ import annotations

import asyncio
import logging
import re

import pyperclip

logger = logging.getLogger("vibes.actions.dev_copilot")

_TRACEBACK_RE = re.compile(
    r"(Traceback \(most recent call last\):|SyntaxError:|TypeError:|ValueError:|"
    r"AttributeError:|ModuleNotFoundError:|ImportError:|KeyError:|RuntimeError:|"
    r"Exception:|ERROR:|error\[E\d+\]|at\s+\S+\s*\(.*?:\d+:\d+\))",
    re.IGNORECASE,
)


def extract_traceback_from_text(text: str) -> str:
    """Return the relevant traceback/error block from clipboard text if present."""
    raw = (text or "").strip()
    if not raw:
        return ""
    if _TRACEBACK_RE.search(raw):
        return raw[-3500:]
    return ""


def diagnose_dev_error(
    smart_router,
    screen_capture=None,
    window_title: str = "",
    clipboard_history=None,
) -> dict:
    """Capture active screen + clipboard traceback, ask SmartRouter, and copy patch_snippet."""
    clip_text = ""
    try:
        clip_text = pyperclip.paste() or ""
    except Exception:
        pass
    tb_text = extract_traceback_from_text(clip_text)

    screenshot_b64: str | None = None
    if screen_capture is not None:
        try:
            screenshot_b64 = screen_capture.capture_active_or_screen_base64()
        except Exception as exc:
            logger.debug("DevCopilot screen capture skipped: %s", exc)

    if smart_router is not None:
        result = asyncio.run(
            smart_router.analyze_dev_error(
                traceback_text=tb_text,
                screenshot_b64=screenshot_b64,
                window_title=window_title,
            )
        )
    else:
        result = {
            "root_cause": "SmartRouter unavailable.",
            "plain_english_fix": "Inspect the traceback in your terminal.",
            "patch_snippet": "",
        }

    root_cause = str(result.get("root_cause", "")).strip() or "Unknown error."
    fix = str(result.get("plain_english_fix", "")).strip()
    patch = str(result.get("patch_snippet", "")).strip()

    if patch:
        try:
            if clipboard_history is not None:
                clipboard_history.pause(0.6)
            pyperclip.copy(patch)
        except Exception as exc:
            logger.debug("Failed to copy patch_snippet: %s", exc)

    card_md = f"**Root Cause:** {root_cause}\n\n**Fix:** {fix}"
    if patch:
        card_md += f"\n\n```text\n{patch}\n```\n*(Patch copied to clipboard)*"

    return {
        "root_cause": root_cause,
        "plain_english_fix": fix,
        "patch_snippet": patch,
        "card_markdown": card_md,
    }

