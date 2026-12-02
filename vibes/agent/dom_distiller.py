"""Token-efficient DOM distiller and destructive-action safety detector for WebAgent."""

from __future__ import annotations

import re

DESTRUCTIVE_KEYWORDS_RE = re.compile(
    r"\b(?:buy|purchase|checkout|place order|pay|delete|remove account|send|publish|post|submit payment|transfer)\b",
    re.IGNORECASE,
)

DISTILL_DOM_JS = """
() => {
  const selector = [
    'a[href]', 'button', 'input', 'textarea', 'select',
    '[role="button"]', '[role="link"]', '[role="textbox"]',
    '[role="searchbox"]', '[contenteditable="true"]'
  ].join(',');

  const vw = window.innerWidth || document.documentElement.clientWidth || 1280;
  const vh = window.innerHeight || document.documentElement.clientHeight || 720;
  const nodes = Array.from(document.querySelectorAll(selector));
  const elements = [];
  let nextId = 1;

  for (const el of nodes) {
    if (elements.length >= 45) break;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
      continue;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    if (rect.bottom < 0 || rect.top > vh || rect.right < 0 || rect.left > vw) continue;

    const id = nextId++;
    el.setAttribute('data-vibes-id', String(id));

    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || el.getAttribute('type') || '';
    const rawText = (
      el.innerText ||
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      el.getAttribute('title') ||
      el.value ||
      ''
    ).replace(/\\s+/g, ' ').trim().slice(0, 80);

    const href = tag === 'a' ? (el.getAttribute('href') || '').slice(0, 120) : '';
    elements.push({ id, tag, role, text: rawText, href });
  }

  const mainEl = document.querySelector('main, article, [role="main"]') || document.body;
  const pageExcerpt = (mainEl ? mainEl.innerText : '')
    .replace(/\\s+/g, ' ')
    .trim()
    .slice(0, 600);

  return {
    url: window.location.href,
    title: document.title || '',
    elements,
    page_excerpt: pageExcerpt,
  };
}
"""


def is_destructive_element_text(text: str) -> bool:
    """Return True if an element's label/text matches a high-risk destructive action."""
    return bool(DESTRUCTIVE_KEYWORDS_RE.search(text or ""))

