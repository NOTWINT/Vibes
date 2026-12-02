"""Native 0-VRAM WinRT OCR ('Scouter Eyes') with structured bounding boxes."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from PIL import Image

logger = logging.getLogger("vibes.vision.ocr")


class NativeOcrEngine:
    """Offline Windows WinRT OCR returning word/line bounding boxes and full text."""

    def __init__(self) -> None:
        self._engine: Any = None

    def _get_engine(self):
        if self._engine is not None:
            return self._engine
        from winrt.windows.media.ocr import OcrEngine

        eng = OcrEngine.try_create_from_user_profile_languages()
        if eng is None:
            from winrt.windows.globalization import Language

            eng = OcrEngine.try_create_from_language(Language("en-US"))
        self._engine = eng
        return self._engine

    def extract_from_pil(self, image: Image.Image) -> dict[str, Any]:
        """Run WinRT OCR on a PIL Image and return {text, lines, words, available}."""
        try:
            from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
            from winrt.windows.storage.streams import DataWriter

            engine = self._get_engine()
            if engine is None:
                return {"text": "", "lines": [], "words": [], "available": False, "error": "No WinRT OCR language pack"}

            rgba = image.convert("RGBA") if image.mode != "RGBA" else image
            w, h = rgba.size
            raw_bytes = rgba.tobytes()

            writer = DataWriter()
            writer.write_bytes(raw_bytes)
            ibuf = writer.detach_buffer()

            try:
                sb = SoftwareBitmap.create_copy_from_buffer(ibuf, BitmapPixelFormat.RGBA8, w, h, BitmapAlphaMode.PREMULTIPLIED)
            except TypeError:
                sb = SoftwareBitmap.create_copy_from_buffer(ibuf, BitmapPixelFormat.RGBA8, w, h)

            async def _recognize():
                return await engine.recognize_async(sb)

            result = asyncio.run(_recognize())
            lines_out: list[dict[str, Any]] = []
            words_out: list[dict[str, Any]] = []
            for line in result.lines:
                line_words = list(line.words)
                if not line_words:
                    continue
                min_x = min(float(wd.bounding_rect.x) for wd in line_words)
                min_y = min(float(wd.bounding_rect.y) for wd in line_words)
                max_x = max(float(wd.bounding_rect.x + wd.bounding_rect.width) for wd in line_words)
                max_y = max(float(wd.bounding_rect.y + wd.bounding_rect.height) for wd in line_words)
                lines_out.append(
                    {
                        "text": str(line.text),
                        "x": int(min_x),
                        "y": int(min_y),
                        "w": int(max(1.0, max_x - min_x)),
                        "h": int(max(1.0, max_y - min_y)),
                    }
                )
                for wd in line_words:
                    r = wd.bounding_rect
                    words_out.append(
                        {
                            "text": str(wd.text),
                            "x": int(r.x),
                            "y": int(r.y),
                            "w": int(max(1.0, r.width)),
                            "h": int(max(1.0, r.height)),
                        }
                    )
            full_text = str(result.text or "\n".join(ln["text"] for ln in lines_out)).strip()
            return {"text": full_text, "lines": lines_out, "words": words_out, "available": True}
        except Exception as exc:
            logger.warning("NativeOcrEngine failed: %s", exc)
            return {"text": "", "lines": [], "words": [], "available": False, "error": str(exc)}

    def capture_and_ocr(self, region: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
        """Capture primary screen or region (left, top, width, height) and run OCR."""
        import mss

        with mss.mss() as sct:
            if region is not None:
                l, t, w, h = region
                mon = {"left": int(l), "top": int(t), "width": int(w), "height": int(h)}
                off_x, off_y = int(l), int(t)
            else:
                mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                off_x, off_y = int(mon.get("left", 0)), int(mon.get("top", 0))
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)

        res = self.extract_from_pil(img)
        if region is None and (off_x or off_y):
            for item in res["lines"] + res["words"]:
                item["x"] += off_x
                item["y"] += off_y
        return res

