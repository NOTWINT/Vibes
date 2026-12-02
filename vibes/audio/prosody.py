"""Expressive prosody classification, text humanization, and sentence chunking for TTS."""

from __future__ import annotations

import re

MOODS = ("warm", "witty", "excited", "sarcastic", "urgent", "calm", "whisper")

_EDGE_MOOD_PARAMS: dict[str, tuple[str, str]] = {
    "warm": ("+2%", "+1Hz"),
    "witty": ("+4%", "+2Hz"),
    "excited": ("+8%", "+3Hz"),
    "sarcastic": ("-5%", "-3Hz"),
    "urgent": ("+10%", "+2Hz"),
    "calm": ("-4%", "-2Hz"),
    "whisper": ("-8%", "-4Hz"),
}

_KOKORO_MOOD_SPEED: dict[str, float] = {
    "warm": 1.00,
    "witty": 1.04,
    "excited": 1.10,
    "sarcastic": 0.96,
    "urgent": 1.12,
    "calm": 0.95,
    "whisper": 0.94,
}

_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
)
_TENS = (
    "", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
)


def _int_to_words(n: int) -> str:
    if n < 0:
        return f"minus {_int_to_words(-n)}"
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return f"{_TENS[t]}-{_ONES[o]}" if o else _TENS[t]
    if n < 1000:
        h, rem = divmod(n, 100)
        if rem == 0:
            return f"{_ONES[h]} hundred"
        return f"{_ONES[h]} hundred {_int_to_words(rem)}"
    return str(n)


class ProsodyEngine:
    """Makes spoken text sound natural, expressive, and well-paced."""

    def classify_mood(
        self,
        text: str,
        persona: str = "karen",
        event_type: str = "",
    ) -> str:
        low = (text or "").lower()
        ev = (event_type or "").lower()

        if ev in {"urgent", "error", "low_battery", "instant_kill", "shoulder_surf"}:
            return "urgent"
        if ev in {"whisper", "stealth"}:
            return "whisper"
        if ev in {"briefing", "timer", "process_done", "research"}:
            return "calm" if persona in {"jarvis", "edith"} else "warm"
        if ev in {"banter", "roast", "screen_react"}:
            return "sarcastic" if "..." in low or "really" in low else "witty"

        if any(tok in low for tok in ("warning", "critical", "alert", "error", "failed", "watch out")):
            return "urgent"
        if any(tok in low for tok in ("...", "sure,", "right.", "caught in 4k", "seriously")):
            return "sarcastic"
        if "!" in low and any(tok in low for tok in ("nice", "awesome", "ready", "boom", "done", "online")):
            return "excited"
        if persona == "edith":
            return "calm"
        if persona == "jarvis":
            return "warm" if "sir" in low or "welcome" in low else "calm"
        if persona == "homie":
            return "witty"
        return "warm"

    def humanize_text(self, text: str) -> str:
        if not text:
            return ""
        s = text.strip()
        # Strip markdown bullets, headers, backticks, bold/italic
        s = re.sub(r"(?m)^\s*[-*•]\s+", "", s)
        s = re.sub(r"(?m)^\s*#{1,6}\s+", "", s)
        s = s.replace("`", "").replace("**", "").replace("*", "")

        # Replace raw URLs with domain or "that link"
        def _url_sub(m: re.Match[str]) -> str:
            url = m.group(0)
            host_m = re.match(r"https?://(?:www\.)?([^/\s]+)", url, re.I)
            if host_m:
                return host_m.group(1)
            return "the link"

        s = re.sub(r"https?://\S+", _url_sub, s)

        # Convert percentages like 42% -> forty-two percent
        def _pct_sub(m: re.Match[str]) -> str:
            val = int(m.group(1))
            words = _int_to_words(val) if 0 <= val <= 999 else str(val)
            return f"{words} percent"

        s = re.sub(r"\b(\d{1,3})\s*%", _pct_sub, s)

        # Smooth abbreviations
        s = re.sub(r"\be\.g\.", "for example", s, flags=re.I)
        s = re.sub(r"\bi\.e\.", "that is", s, flags=re.I)
        s = re.sub(r"\betc\.", "and so on", s, flags=re.I)
        s = re.sub(r"\bvs\.", "versus", s, flags=re.I)

        # Normalize whitespace and breathing pauses
        s = re.sub(r"\s*—\s*", " — ", s)
        s = " ".join(s.split())
        return s

    def enrich_short_utterance(self, text: str) -> str:
        """Prevent Kokoro/StyleTTS2 from clipping very short (<5 words) utterances."""
        clean = " ".join((text or "").split())
        if not clean:
            return clean
        words = clean.split()
        if len(words) == 1 and not clean.endswith((".", "!", "?", "...")):
            clean = f"{clean}."
        return clean

    def split_sentences(self, text: str) -> list[str]:
        """Split multi-sentence text into natural speakable chunks."""
        clean = " ".join((text or "").split())
        if not clean:
            return []
        # Split on sentence-ending punctuation followed by space, avoiding decimals/abbreviations
        parts = re.split(r"(?<!\d)(?<=[.!?])\s+(?=[A-Z0-9\"'“])", clean)
        out = [p.strip() for p in parts if p.strip()]
        return out or [clean]

    @staticmethod
    def parse_voice_blend(blend_str: str) -> list[tuple[str, float]]:
        """Parse 'af_heart:65,af_bella:35' into normalized [(voice, weight), ...]."""
        raw = (blend_str or "").strip()
        if not raw:
            return []
        items: list[tuple[str, float]] = []
        for part in raw.split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                v, w_str = part.split(":", 1)
                try:
                    w = float(w_str.strip())
                except ValueError:
                    w = 1.0
            else:
                v, w = part, 1.0
            v = v.strip()
            if v and w > 0:
                items.append((v, w))
        if not items:
            return []
        total = sum(w for _, w in items)
        return [(v, w / total) for v, w in items]

    @staticmethod
    def edge_prosody_params(mood: str) -> tuple[str, str]:
        return _EDGE_MOOD_PARAMS.get(mood, ("+0%", "+0Hz"))

    @staticmethod
    def kokoro_mood_speed(mood: str, base_rate: int = 1) -> float:
        base = _KOKORO_MOOD_SPEED.get(mood, 1.0)
        adj = base + (base_rate * 0.02)
        return round(max(0.94, min(1.12, adj)), 3)
