"""Async local webhook trigger execution for n8n, home automation, and local scripts."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging

import httpx

from vibes.models import WebhookTrigger

logger = logging.getLogger("vibes.actions.webhooks")


def render_payload(
    template: str,
    transcript: str,
    app: str,
    timestamp: str | None = None,
) -> tuple[dict | None, str]:
    """Substitute {transcript}, {app}, {timestamp} into template and parse JSON if valid."""
    ts = timestamp or datetime.now(timezone.utc).astimezone().isoformat()
    safe_t = transcript.replace('"', '\\"')
    safe_a = app.replace('"', '\\"')
    rendered = (
        (template or '{"transcript": "{transcript}", "app": "{app}", "timestamp": "{timestamp}"}')
        .replace("{transcript}", safe_t)
        .replace("{app}", safe_a)
        .replace("{timestamp}", ts)
    )
    try:
        return json.loads(rendered), rendered
    except Exception:
        return None, rendered


async def fire_webhook(
    trigger: WebhookTrigger,
    transcript: str = "",
    app: str = "",
    timeout_sec: float = 5.0,
) -> tuple[bool, str]:
    """Fire an HTTP webhook asynchronously and return (ok, summary)."""
    url = trigger.url.strip()
    if not url:
        return False, "Webhook URL is empty"
    method = (trigger.method or "POST").strip().upper()
    headers = dict(trigger.headers or {})
    json_body, raw_body = render_payload(trigger.payload_template, transcript=transcript, app=app)

    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            if method == "GET":
                resp = await client.get(url, headers=headers)
            elif json_body is not None:
                resp = await client.request(method, url, headers=headers, json=json_body)
            else:
                resp = await client.request(method, url, headers=headers, content=raw_body)
        if 200 <= resp.status_code < 300:
            return True, f"Webhook OK {resp.status_code}"
        return False, f"Webhook HTTP {resp.status_code}"
    except Exception as exc:
        logger.warning("Webhook '%s' failed: %s", trigger.trigger_phrase, exc)
        return False, f"Webhook error: {str(exc).splitlines()[0][:50]}"

