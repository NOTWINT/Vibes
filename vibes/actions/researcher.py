"""Autonomous Research & Debrief: background web/Wikipedia fetch + SmartRouter synthesis."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
from pathlib import Path
import re
from urllib.parse import quote

import httpx

logger = logging.getLogger("vibes.actions.researcher")


def strip_html_boilerplate(raw_html: str) -> str:
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html or "", flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return " ".join(txt.split())


def fetch_research_sources(topic: str, timeout_sec: float = 4.0) -> list[dict]:
    """Fetch compact summaries from Wikipedia REST & DuckDuckGo Instant Answer."""
    sources: list[dict] = []
    q = (topic or "").strip()
    if not q:
        return sources

    headers = {"User-Agent": "VibesAssistant/6.0"}
    with httpx.Client(timeout=timeout_sec, follow_redirects=True, headers=headers) as client:
        # 1. Wikipedia summary
        try:
            slug = quote(q.replace(" ", "_"))
            resp = client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
            if resp.status_code == 200:
                data = resp.json()
                extract = str(data.get("extract", "")).strip()
                page_url = str((data.get("content_urls") or {}).get("desktop", {}).get("page", ""))
                if extract:
                    sources.append(
                        {
                            "title": data.get("title") or q,
                            "url": page_url or f"https://en.wikipedia.org/wiki/{slug}",
                            "snippet": extract[:1200],
                        }
                    )
        except Exception as exc:
            logger.debug("Wikipedia fetch skipped: %s", exc)

        # 2. DuckDuckGo Instant Answer JSON
        try:
            resp = client.get(
                "https://api.duckduckgo.com/",
                params={"q": q, "format": "json", "no_html": "1", "skip_disambig": "1"},
            )
            if resp.status_code == 200:
                data = resp.json()
                abstract = strip_html_boilerplate(str(data.get("AbstractText", "")))
                abs_url = str(data.get("AbstractURL", ""))
                if abstract:
                    sources.append(
                        {
                            "title": str(data.get("Heading") or q),
                            "url": abs_url or "https://duckduckgo.com",
                            "snippet": abstract[:1200],
                        }
                    )
                for item in (data.get("RelatedTopics") or [])[:3]:
                    if isinstance(item, dict) and item.get("Text"):
                        sources.append(
                            {
                                "title": q,
                                "url": str(item.get("FirstURL") or ""),
                                "snippet": strip_html_boilerplate(str(item["Text"]))[:400],
                            }
                        )
        except Exception as exc:
            logger.debug("DDG fetch skipped: %s", exc)

    return sources


def research_and_brief(
    topic: str,
    smart_router=None,
    markdown_folder: str = "",
) -> dict:
    """Fetch sources, synthesize executive brief, and optionally export Obsidian-ready Markdown."""
    sources = fetch_research_sources(topic)
    combined = "\n\n".join(f"[{s['title']}] {s['snippet']}" for s in sources)

    executive_brief = ""
    if combined and smart_router is not None:
        try:
            executive_brief = asyncio.run(
                smart_router.synthesize_research_brief(topic, combined)
            )
        except Exception as exc:
            logger.debug("Research LLM synthesis fallback: %s", exc)

    if not executive_brief:
        if sources:
            executive_brief = sources[0]["snippet"][:420]
        else:
            executive_brief = f"I couldn't reach external sources for '{topic}' right now."

    bullet_lines = [f"- [{s['title']}]({s['url']})" if s.get("url") else f"- {s['title']}" for s in sources[:5]]
    card_md = f"### Research Brief: {topic}\n{executive_brief}"
    if bullet_lines:
        card_md += "\n\n**Sources:**\n" + "\n".join(bullet_lines)

    saved_path = ""
    if markdown_folder:
        try:
            folder = Path(markdown_folder)
            folder.mkdir(parents=True, exist_ok=True)
            slug = re.sub(r"[^a-z0-9_-]+", "_", topic.lower()).strip("_") or "research"
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
            out_file = folder / f"Research_{slug}_{stamp}.md"
            out_file.write_text(card_md + "\n", encoding="utf-8")
            saved_path = str(out_file)
        except Exception as exc:
            logger.debug("Failed to save research markdown: %s", exc)

    return {
        "topic": topic,
        "executive_brief": executive_brief,
        "sources": sources,
        "card_markdown": card_md,
        "saved_path": saved_path,
    }

