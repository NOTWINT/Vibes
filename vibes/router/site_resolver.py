"""Natural-language website resolver with STT normalization, 3-tier resolution, and bare site matching."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import socket
from urllib.parse import quote_plus

_SPOKEN_TLDS = [
    (re.compile(r"\bdot\s+com\b", re.IGNORECASE), ".com"),
    (re.compile(r"\bdot\s+org\b", re.IGNORECASE), ".org"),
    (re.compile(r"\bdot\s+in\b", re.IGNORECASE), ".in"),
    (re.compile(r"\bdot\s+io\b", re.IGNORECASE), ".io"),
    (re.compile(r"\bdot\s+ai\b", re.IGNORECASE), ".ai"),
    (re.compile(r"\bdot\s+net\b", re.IGNORECASE), ".net"),
    (re.compile(r"\bdot\s+co\b", re.IGNORECASE), ".co"),
    (re.compile(r"\bdot\s+dev\b", re.IGNORECASE), ".dev"),
]

_STT_SPLITS = {
    "you tube": "youtube",
    "get hub": "github",
    "git hub": "github",
    "porn hub": "pornhub",
    "whats app": "whatsapp",
    "chat gpt": "chatgpt",
    "hugging face": "huggingface",
    "stack overflow": "stackoverflow",
}

_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?:/.*)?$", re.IGNORECASE)


def normalize_site_query(raw: str) -> tuple[str, bool]:
    """Normalize raw STT website utterance into (clean_target, inprivate)."""
    s = (raw or "").strip()
    s = re.sub(r"[.!?,;:]+$", "", s).strip()
    s_low = s.lower()

    inprivate = False
    for flag in ("in private", "inprivate", "incognito", "private mode"):
        if flag in s_low:
            inprivate = True
            s_low = re.sub(rf"\b{re.escape(flag)}\b", "", s_low).strip()

    # Strip leading verbs
    s_low = re.sub(
        r"^(?:open|go to|launch|visit|load|take me to)\s+",
        "",
        s_low,
    ).strip()

    # Strip trailing possessives & filler words
    s_low = re.sub(r"(?:'s|’s)\s+(?:website|site|homepage|page)\b", "", s_low)
    s_low = re.sub(r"\b(?:website|site|homepage|page)\b", "", s_low)
    s_low = re.sub(r"^the\s+", "", s_low)
    s_low = re.sub(r"\s{2,}", " ", s_low).strip()

    # Fix common STT splits
    for bad, good in _STT_SPLITS.items():
        s_low = re.sub(rf"\b{re.escape(bad)}\b", good, s_low)

    # Normalize spoken TLDs ("wikipedia dot org" -> "wikipedia.org")
    for pat, tld in _SPOKEN_TLDS:
        s_low = pat.sub(tld, s_low)
    s_low = re.sub(r"\s+\.", ".", s_low)
    s_low = re.sub(r"\s{2,}", " ", s_low).strip()
    return s_low, inprivate


def _dns_check_com(slug: str, timeout_sec: float = 1.2) -> bool:
    """Quick non-blocking DNS check for <slug>.com within timeout_sec."""
    host = f"{slug}.com"

    def _lookup() -> bool:
        try:
            socket.getaddrinfo(host, 443)
            return True
        except Exception:
            return False

    ex = ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(_lookup)
    try:
        return fut.result(timeout=timeout_sec)
    except Exception:
        return False
    finally:
        ex.shutdown(wait=False, cancel_futures=True)


class SiteResolver:
    """Resolves natural-language site requests to HTTPS URLs without stalling."""

    def __init__(self, bookmarks: dict[str, str] | None = None, smart_router=None) -> None:
        self.bookmarks: dict[str, str] = {
            k.strip().lower(): v.strip() for k, v in (bookmarks or {}).items()
        }
        self.smart_router = smart_router

    def update_bookmarks(self, bookmarks: dict[str, str]) -> None:
        self.bookmarks = {k.strip().lower(): v.strip() for k, v in bookmarks.items()}

    def is_bare_site(self, raw_transcript: str) -> bool:
        """Return True if bare utterance (e.g. 'Pornhub', 'Apple's website') matches a known bookmark or domain."""
        target, _ = normalize_site_query(raw_transcript)
        if not target:
            return False
        return (target in self.bookmarks) or bool(_DOMAIN_RE.match(target))

    def resolve_fast(self, raw_transcript: str) -> tuple[str | None, bool]:
        """Tier 1 (Bookmarks) & Tier 2 (Explicit domain) <5ms synchronous check."""
        target, inprivate = normalize_site_query(raw_transcript)
        if not target:
            return None, inprivate

        if target in self.bookmarks:
            return self.bookmarks[target], inprivate

        if _DOMAIN_RE.match(target):
            url = target if target.startswith(("http://", "https://")) else f"https://{target}"
            return url, inprivate

        return None, inprivate

    def resolve_full(self, raw_transcript: str) -> tuple[str, bool]:
        """Full 3-tier resolution: Bookmarks -> Explicit Domain -> DNS .com -> LLM -> Google Search."""
        fast_url, inprivate = self.resolve_fast(raw_transcript)
        if fast_url:
            return fast_url, inprivate

        target, inprivate = normalize_site_query(raw_transcript)
        if not target:
            return "https://www.google.com", inprivate

        # Tier 3a: Clean single-word brand -> 1.2s DNS check for <slug>.com
        if re.match(r"^[a-z0-9-]+$", target) and _dns_check_com(target, timeout_sec=1.2):
            return f"https://www.{target}.com", inprivate

        # Tier 3b: Optional SmartRouter 3.5s lookup
        if self.smart_router is not None:
            try:
                llm_url = asyncio.run(self.smart_router.resolve_official_url(target))
                if llm_url:
                    return llm_url, inprivate
            except Exception:
                pass

        # Tier 3c: Safe Google search fallback
        return f"https://www.google.com/search?q={quote_plus(target)}", inprivate

