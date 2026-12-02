"""ScreenWatcher: Layer 1 instant keyword banter + Layer 2 Vision commentary with Privacy Guard."""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import logging
import random
import re
import sys
import threading
import time
from typing import Callable

import httpx

from vibes.models import ScreenBanterRule
from vibes.windows_control.context_inspector import ContextInspector
from vibes.windows_control.screen_capture import ScreenCapture

logger = logging.getLogger("vibes.screen_watcher")

IS_WINDOWS = sys.platform == "win32"

SENSITIVE_RE = re.compile(
    r"\b(?:bitwarden|keepass|1password|bank|netbanking|upi|passwords|incognito)\b",
    re.IGNORECASE,
)

DISTRACTION_SITES_RE = re.compile(
    r"\b(?:youtube|instagram|reddit|pornhub)\b",
    re.IGNORECASE,
)


def normalize_vlm_endpoint(base_url: str) -> str:
    """Normalize local VLM URL so /v1, /v1/, and /v1/chat/completions all resolve cleanly."""
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    if u.endswith("/v1"):
        return f"{u}/chat/completions"
    return f"{u}/v1/chat/completions"


def is_sensitive_window(title: str, process_name: str, allow_inprivate: bool = False) -> bool:
    combined = f"{title} {process_name}".lower()
    if not allow_inprivate and ("inprivate" in combined or "incognito" in combined):
        return True
    if "settings" in (process_name or "").lower() or "systemsettings" in (process_name or "").lower():
        return True
    return bool(SENSITIVE_RE.search(combined))


def is_fullscreen_window(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        return (rect.right - rect.left) >= sw and (rect.bottom - rect.top) >= sh
    except Exception:
        return False


class ScreenWatcher:
    """Polls foreground window every 1.5s for reactive banter & optional Vision commentary."""

    def __init__(
        self,
        rules: list[ScreenBanterRule] | None = None,
        banter_level: int = 2,
        persona: str = "karen",
        cooldown_sec: float = 30.0,
        vision_enabled: bool = False,
        vision_cooldown_sec: float = 45.0,
        local_vlm_url: str = "",
        local_vlm_model: str = "",
        allow_inprivate_watch: bool = False,
        auto_commentary_enabled: bool = False,
        smart_router=None,
        on_reaction: Callable[[str], None] | None = None,
    ) -> None:
        self.rules = list(rules or [])
        self.banter_level = banter_level
        self.persona = persona
        self.cooldown_sec = cooldown_sec
        self.vision_enabled = vision_enabled
        self.vision_cooldown_sec = vision_cooldown_sec
        self.local_vlm_url = local_vlm_url
        self.local_vlm_model = local_vlm_model
        self.allow_inprivate_watch = allow_inprivate_watch
        self.auto_commentary_enabled = auto_commentary_enabled
        self.smart_router = smart_router
        self.on_reaction = on_reaction
        self.training_wheels_active = False

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sig: tuple[int, str] = (0, "")
        self._rule_cooldowns: dict[str, float] = {}
        self._last_vision_ts: float = 0.0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="ScreenWatcher")
        self._thread.start()
        logger.info("ScreenWatcher started.")

    def stop(self) -> None:
        self._stop_event.set()
        logger.info("ScreenWatcher stopped.")

    def _loop(self) -> None:
        while not self._stop_event.wait(1.5):
            try:
                hwnd, proc, title = ContextInspector.get_foreground_metadata()
                if not hwnd or not title:
                    continue
                if is_fullscreen_window(hwnd):
                    continue
                self.process_window_event(hwnd, proc, title)
            except Exception as exc:
                logger.debug("ScreenWatcher loop error: %s", exc)

    def match_layer1_rule(
        self,
        title: str,
        process_name: str,
        now_ts: float | None = None,
    ) -> str | None:
        """Layer 1: 0ms local keyword banter match with banter_level & cooldown enforcement."""
        if self.banter_level <= 0:
            return None
        now = now_ts if now_ts is not None else time.monotonic()
        haystack = f"{title} {process_name}".lower()

        if self.training_wheels_active and DISTRACTION_SITES_RE.search(haystack):
            last_tw = self._rule_cooldowns.get("__training_wheels__", 0.0)
            if (now - last_tw) >= self.cooldown_sec:
                self._rule_cooldowns["__training_wheels__"] = now
                return "Training Wheels Protocol is active! Back to work—closing distraction tab recommended."

        # Prefer highest-specificity rules matching current banter_level
        eligible: list[ScreenBanterRule] = []
        for rule in self.rules:
            if not rule.enabled or self.banter_level < rule.min_banter_level:
                continue
            if any(kw.lower() in haystack for kw in rule.keywords if kw.strip()):
                last = self._rule_cooldowns.get(rule.id, 0.0)
                if (now - last) >= self.cooldown_sec:
                    eligible.append(rule)

        if not eligible:
            return None

        # Prefer higher min_banter_level if multiple match (e.g. level 3 unfiltered pool)
        eligible.sort(key=lambda r: r.min_banter_level, reverse=True)
        chosen = eligible[0]
        if not chosen.responses:
            return None
        self._rule_cooldowns[chosen.id] = now
        return random.choice(chosen.responses)

    def process_window_event(self, hwnd: int, proc: str, title: str) -> str | None:
        sig = (hwnd, title)
        if sig == self._last_sig:
            return None
        self._last_sig = sig

        if not self.auto_commentary_enabled:
            return None

        # Layer 1 local banter
        quip = self.match_layer1_rule(title, proc)
        if quip:
            if self.on_reaction:
                self.on_reaction(quip)
            return quip

        # Layer 2 Vision commentary (if enabled & not sensitive)
        if self.vision_enabled:
            now = time.monotonic()
            if (now - self._last_vision_ts) >= self.vision_cooldown_sec:
                if not is_sensitive_window(title, proc, allow_inprivate=self.allow_inprivate_watch):
                    self._last_vision_ts = now
                    react = self.react_to_screen_once(hwnd, proc, title)
                    if react and self.on_reaction:
                        self.on_reaction(react)
                    return react
        return None

    def react_now(
        self,
        hwnd: int,
        proc: str,
        title: str,
        screenshot_b64: str | None = None,
    ) -> str | None:
        return self.react_to_screen_once(hwnd, proc, title, screenshot_b64=screenshot_b64, allow_skip=False)

    @staticmethod
    def annotate_sector_grid(pil_img):
        """Draw a subtle 3x3 labeled grid (A1-C3) onto an in-memory copy for VLM localization."""
        from PIL import Image, ImageDraw

        base = pil_img.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = base.size
        cw, ch = max(1, w // 3), max(1, h // 3)

        for col in (1, 2):
            x = col * cw
            draw.line([(x, 0), (x, h)], fill=(56, 189, 248, 95), width=2)
        for row in (1, 2):
            y = row * ch
            draw.line([(0, y), (w, y)], fill=(56, 189, 248, 95), width=2)

        rows_lbl = ("A", "B", "C")
        for r_idx, r_ch in enumerate(rows_lbl):
            for c_idx in range(3):
                label = f"{r_ch}{c_idx + 1}"
                bx = c_idx * cw + 6
                by = r_idx * ch + 6
                draw.rectangle([bx, by, bx + 28, by + 18], fill=(10, 14, 24, 175))
                draw.text((bx + 6, by + 3), label, fill=(56, 189, 248, 240))

        return Image.alpha_composite(base, overlay).convert("RGB")

    @staticmethod
    def build_visual_qa_prompt(
        question: str,
        window_title: str = "",
        process_name: str = "",
        ocr_text: str = "",
    ) -> str:
        """Build a strict, neutral, OCR- & A1-C3-grid-grounded visual Q&A prompt."""
        ocr_block = (ocr_text or "").strip()[:1200]
        parts = [
            f"Active window: '{window_title}' ({process_name}).",
            f"User question: {question}",
            "Answer the user's exact visual question directly. Do NOT make jokes, refuse, or add "
            "meta-commentary about the website. The screenshot has a 3x3 sector grid labeled A1-C3 "
            "(A1 top-left through C3 bottom-right). Name ONE concrete visible thumbnail or item, "
            "its sector/position (e.g., 'top-left / sector A1' or 'middle row right / sector B3'), "
            "and its visible title or details in 1-2 direct sentences.",
        ]
        if ocr_block:
            parts.append(f"Visible OCR text on screen:\n{ocr_block}")
        return "\n\n".join(parts)

    def build_vlm_payload(self, prompt: str, b64: str, temperature: float = 0.5) -> dict:
        return {
            "model": self.local_vlm_model.strip(),
            "temperature": temperature,
            "top_p": 0.8,
            "presence_penalty": 1.2,
            "max_tokens": 120,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a neutral, precise visual assistant. Answer the user's question "
                        "directly from the screenshot and OCR text with zero banter, jokes, or refusals."
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                },
            ],
        }

    def answer_visual_question(
        self,
        question: str,
        b64: str,
        window_title: str = "",
        process_name: str = "",
        ocr_text: str = "",
    ) -> str | None:
        """Query the configured local VLM for visual Q&A; returns None if unconfigured or unreachable."""
        if not (self.local_vlm_url.strip() and self.local_vlm_model.strip()):
            return None
        prompt = self.build_visual_qa_prompt(
            question=question,
            window_title=window_title,
            process_name=process_name,
            ocr_text=ocr_text,
        )
        url = normalize_vlm_endpoint(self.local_vlm_url)
        body = self.build_vlm_payload(prompt, b64, temperature=0.5)

        async def _post() -> str:
            t0 = time.perf_counter()
            async with httpx.AsyncClient(timeout=18.0) as client:
                resp = await client.post(url, json=body)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                resp.raise_for_status()
                data = resp.json()
            reply = str((data.get("choices") or [{}])[0].get("message", {}).get("content", "")).strip()
            logger.info(
                "[ASK_SCREEN] route=local_vlm status=%d elapsed=%.1fms reply=%r",
                resp.status_code,
                elapsed_ms,
                reply[:100],
            )
            return reply

        try:
            ans = asyncio.run(_post())
            return ans or None
        except Exception as exc:
            logger.warning("[ASK_SCREEN] route=local_vlm status=err(%s) reply=fallback", exc)
            return None

    def react_to_screen_once(
        self,
        hwnd: int,
        proc: str,
        title: str,
        screenshot_b64: str | None = None,
        allow_skip: bool = True,
    ) -> str | None:
        """Capture active window (unless provided) and request a <=16-word quip."""
        if is_sensitive_window(title, proc, allow_inprivate=self.allow_inprivate_watch):
            return None
        b64 = screenshot_b64
        if not b64:
            b64, _, _ = ScreenCapture.capture_active_window(hwnd)

        if allow_skip:
            prompt = (
                f"You are {self.persona} (banter_level={self.banter_level}/3). "
                f"Active window: '{title}' ({proc}). "
                "React to this screenshot with ONE punchy witty quip (<= 16 words) OR reply with the single word SKIP "
                "if nothing interesting is on screen."
            )
        else:
            prompt = (
                f"You are {self.persona} (banter_level={self.banter_level}/3). "
                f"Active window: '{title}' ({proc}). "
                "The user explicitly asked you to react to their screen. Reply with ONE punchy witty quip (<= 16 words)."
            )
        try:
            text = asyncio.run(self._call_vision_llm(prompt, b64))
            cleaned = (text or "").strip().strip('"')
            if not cleaned or (allow_skip and cleaned.upper() == "SKIP"):
                return None
            return cleaned
        except Exception as exc:
            logger.debug("Vision commentary skipped: %s", exc)
            return None

    async def _call_vision_llm(self, prompt: str, b64: str) -> str:
        # Optional local VLM override (e.g. Ollama / LM Studio)
        if self.local_vlm_url.strip() and self.local_vlm_model.strip():
            url = normalize_vlm_endpoint(self.local_vlm_url)
            body = {
                "model": self.local_vlm_model.strip(),
                "temperature": 0.4,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    }
                ],
            }
            t0 = time.perf_counter()
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(url, json=body)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                logger.info("Local VLM %s -> HTTP %d (%.1fms)", url, resp.status_code, elapsed_ms)
                resp.raise_for_status()
                data = resp.json()
            return str((data.get("choices") or [{}])[0].get("message", {}).get("content", ""))

        if self.smart_router is not None:
            from vibes.models import VibesMode, WindowContext

            ctx = WindowContext(hwnd=0, process_name="screen_watch", window_title="ScreenWatch")
            res = await self.smart_router.route(
                prompt, VibesMode.AUTO, ctx, screenshot_b64=b64
            )
            return res.cleaned_text
        return "SKIP"

