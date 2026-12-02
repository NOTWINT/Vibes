"""Live TARS Personality Dials (humor, honesty, verbosity, proactivity)."""

from __future__ import annotations

import re

from vibes.config import TarsDialsConfig

VALID_DIALS = ("humor", "honesty", "verbosity", "proactivity")

_DIAL_RE = re.compile(
    r"^(?:set\s+)?(?P<dial>humor|honesty|verbosity|proactivity)(?:\s+to)?\s+(?P<val>-?\d{1,3})\s*(?:percent|%)?$",
    re.IGNORECASE,
)


def clamp_dial(value: int) -> int:
    return max(0, min(100, int(value)))


def parse_dial_command(text: str) -> tuple[str, int] | None:
    """Parse 'set humor to 90 percent' or 'honesty 85 percent' -> (dial, clamped_val)."""
    m = _DIAL_RE.match((text or "").strip())
    if not m:
        return None
    dial = m.group("dial").lower()
    val = clamp_dial(int(m.group("val")))
    return dial, val


def format_dial_directives(dials: TarsDialsConfig) -> str:
    brevity = "very concise (1-2 sentences)" if dials.verbosity <= 35 else ("balanced" if dials.verbosity <= 70 else "detailed")
    candor = "bluntly honest" if dials.honesty >= 80 else "diplomatic"
    return (
        f"TARS PERSONALITY DIALS: humor={dials.humor}%, honesty={dials.honesty}% ({candor}), "
        f"verbosity={dials.verbosity}% ({brevity}), proactivity={dials.proactivity}%."
    )


def dial_status_markdown(dials: TarsDialsConfig) -> str:
    def _bar(v: int) -> str:
        filled = max(0, min(10, int(round(v / 10.0))))
        return "█" * filled + "░" * (10 - filled)

    return (
        "### TARS Personality Dials\n"
        f"- **Humor**: `{_bar(dials.humor)}` {dials.humor}%\n"
        f"- **Honesty**: `{_bar(dials.honesty)}` {dials.honesty}%\n"
        f"- **Verbosity**: `{_bar(dials.verbosity)}` {dials.verbosity}%\n"
        f"- **Proactivity**: `{_bar(dials.proactivity)}` {dials.proactivity}%"
    )

