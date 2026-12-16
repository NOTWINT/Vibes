"""Region Snip-to-Solve ('E.D.I.T.H. Lens') combining 0-VRAM WinRT OCR + Local VLM / SmartRouter fallback."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import logging
from typing import Any

import httpx
from PIL import Image

from vibes.vision.ocr_engine import NativeOcrEngine

logger = logging.getLogger("vibes.vision.snip_solver")


@dataclass
class SnipSolveResult:
    answer: str
    ocr_text: str
    source: str  # "local_vlm" | "cloud_vlm" | "ocr_only"


def _normalize_vlm_url(raw_url: str) -> str:
    url = (raw_url or "").strip() or "http://127.0.0.1:1234/v1/chat/completions"
    if not url.endswith("/chat/completions"):
        url = url.rstrip("/")
        if not url.endswith("/v1"):
            url = f"{url}/v1"
        url = f"{url}/chat/completions"
    return url


class SnipSolver:
    """Runs WinRT OCR + direct zero-banter VLM analysis on a snipped region."""

    def __init__(self, ocr_engine: NativeOcrEngine | None = None) -> None:
        self.ocr_engine = ocr_engine or NativeOcrEngine()

    def solve_image(
        self,
        png_bytes: bytes,
        question: str = "Explain or solve what is shown in this region clearly and step by step.",
        local_vlm_url: str = "",
        local_vlm_model: str = "",
        smart_router: Any = None,
        timeout_sec: float = 12.0,
    ) -> SnipSolveResult:
        ocr_text = ""
        try:
            img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            ocr_res = self.ocr_engine.extract_from_pil(img)
            ocr_text = str(ocr_res.get("text", "")).strip()
        except Exception as exc:
            logger.debug("Snip OCR failed: %s", exc)

        b64 = base64.b64encode(png_bytes).decode("ascii")
        prompt = (
            "You are E.D.I.T.H. Lens. Give a direct, accurate, step-by-step answer or explanation "
            "for the snipped screen region. Zero banter.\n"
            f"Request: {question}"
        )
        if ocr_text:
            prompt += f"\n\nExtracted OCR text:\n{ocr_text[:2000]}"

        # 1. Try local OpenAI-compatible VLM first
        vlm_url = _normalize_vlm_url(local_vlm_url)
        try:
            payload = {
                "model": local_vlm_model.strip() or "local-model",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        ],
                    }
                ],
                "temperature": 0.2,
                "max_tokens": 512,
            }
            with httpx.Client(timeout=timeout_sec) as client:
                resp = client.post(vlm_url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                answer = (
                    data.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                    .strip()
                )
                if answer:
                    return SnipSolveResult(answer=answer, ocr_text=ocr_text, source="local_vlm")
        except Exception as exc:
            logger.debug("Snip local VLM unavailable (%s), trying fallback.", exc)

        # 2. Fallback to SmartRouter vision if configured
        if smart_router is not None and hasattr(smart_router, "ask_screen"):
            try:
                ans = str(smart_router.ask_screen(prompt, b64) or "").strip()
                if ans:
                    return SnipSolveResult(answer=ans, ocr_text=ocr_text, source="cloud_vlm")
            except Exception as exc:
                logger.debug("Snip SmartRouter fallback failed: %s", exc)

        if ocr_text:
            return SnipSolveResult(
                answer=f"**Extracted Text (VLM offline):**\n\n{ocr_text}",
                ocr_text=ocr_text,
                source="ocr_only",
            )
        return SnipSolveResult(
            answer="No text detected and VLM is currently offline.",
            ocr_text="",
            source="ocr_only",
        )

