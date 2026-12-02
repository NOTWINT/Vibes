"""Instant Direct Music Engine: Tier 1 YouTube HTML parser (~400ms), Tier 2 yt-dlp fallback, Tier 3 search URL."""

from __future__ import annotations

import json
import logging
import re
from urllib.parse import quote_plus

import httpx

from vibes.windows_control.browser_launcher import open_url_in_browser

logger = logging.getLogger("vibes.music_engine")

EDGE_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
)

_YT_INITIAL_DATA_RE = re.compile(r"var\s+ytInitialData\s*=\s*(\{.*?\});\s*</script>", re.DOTALL)
_VIDEO_ID_RE = re.compile(r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})"')
_VIDEO_TITLE_RE = re.compile(
    r'"videoRenderer":\{"videoId":"([a-zA-Z0-9_-]{11})".*?"title":\{"runs":\[\{"text":"(.*?)"\}\]',
    re.DOTALL,
)


def parse_first_youtube_video(html: str) -> tuple[str, str] | None:
    """Extract (video_id, title) from YouTube search HTML ytInitialData, skipping ads."""
    if not html:
        return None

    m_json = _YT_INITIAL_DATA_RE.search(html)
    if m_json:
        try:
            data = json.loads(m_json.group(1))
            found = _walk_for_video_renderer(data)
            if found:
                return found
        except Exception:
            pass

    m_t = _VIDEO_TITLE_RE.search(html)
    if m_t:
        return m_t.group(1), m_t.group(2)

    m_id = _VIDEO_ID_RE.search(html)
    if m_id:
        return m_id.group(1), ""
    return None


def _walk_for_video_renderer(obj) -> tuple[str, str] | None:
    if isinstance(obj, dict):
        if "videoRenderer" in obj and isinstance(obj["videoRenderer"], dict):
            vr = obj["videoRenderer"]
            vid = vr.get("videoId", "")
            if vid and len(vid) == 11:
                runs = (vr.get("title") or {}).get("runs") or []
                title = str(runs[0].get("text", "")) if runs else ""
                return vid, title
        for v in obj.values():
            res = _walk_for_video_renderer(v)
            if res:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _walk_for_video_renderer(item)
            if res:
                return res
    return None


class DirectMusicEngine:
    """Resolves song/video queries into direct YouTube watch URLs and opens in Edge."""

    @staticmethod
    def resolve_youtube_url(query: str) -> tuple[str, str]:
        """Return (watch_or_search_url, display_title)."""
        q = query.strip()
        if not q:
            return "https://www.youtube.com", "YouTube"

        # Tier 1: Ultra-Fast httpx YouTube HTML parse (~400ms)
        try:
            resp = httpx.get(
                "https://www.youtube.com/results",
                params={"search_query": q},
                headers={"User-Agent": EDGE_UA, "Cookie": "CONSENT=YES+cb"},
                timeout=3.0,
                follow_redirects=True,
            )
            if resp.status_code == 200:
                parsed = parse_first_youtube_video(resp.text)
                if parsed:
                    vid, title = parsed
                    return f"https://www.youtube.com/watch?v={vid}", title or q
        except Exception as exc:
            logger.debug("Music Tier 1 httpx failed: %s", exc)

        # Tier 2: Bulletproof yt-dlp flat search fallback (~1.2s)
        try:
            import yt_dlp

            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "extract_flat": True,
                "noplaylist": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(f"ytsearch1:{q}", download=False)
            entries = (info or {}).get("entries") or []
            if entries:
                vid = entries[0].get("id")
                title = entries[0].get("title") or q
                if vid:
                    return f"https://www.youtube.com/watch?v={vid}", str(title)
        except Exception as exc:
            logger.debug("Music Tier 2 yt-dlp failed: %s", exc)

        # Tier 3: Graceful search URL fallback
        return f"https://www.youtube.com/results?search_query={quote_plus(q)}", q

    @classmethod
    def play(cls, query: str, preferred_browser: str = "edge") -> tuple[bool, str]:
        url, title = cls.resolve_youtube_url(query)
        ok = open_url_in_browser(url, preferred_browser=preferred_browser)
        return ok, title

