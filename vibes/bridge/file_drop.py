"""Two-Way Wi-Fi File Drop & 'Holocron' Burn-After-Reading QR manager."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import threading
import time

from PIL import Image
import qrcode


def sanitize_upload_filename(name: str) -> str:
    """Strip path traversal and unsafe characters from uploaded filenames."""
    base = Path((name or "").replace("\\", "/")).name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    if not clean:
        clean = f"upload_{secrets.token_hex(4)}.bin"
    return clean[:120]


@dataclass
class HolocronDrop:
    drop_id: str
    filename: str
    file_path: Path | None
    text_content: str
    expires_at: float
    remaining_downloads: int


class HolocronDropManager:
    """Manages one-time burn-after-reading drops and sanitized phone-to-PC uploads."""

    def __init__(self, upload_dir: Path | None = None) -> None:
        self.upload_dir = upload_dir or (Path.home() / "Downloads" / "VibesDrop")
        self._lock = threading.Lock()
        self._drops: dict[str, HolocronDrop] = {}

    def create_drop(
        self,
        file_path: Path | None = None,
        text_content: str = "",
        ttl_sec: float = 300.0,
        max_downloads: int = 1,
        now_ts: float | None = None,
    ) -> HolocronDrop:
        ts = now_ts if now_ts is not None else time.time()
        drop_id = secrets.token_urlsafe(9)
        fname = file_path.name if file_path is not None else "holocron_note.txt"
        drop = HolocronDrop(
            drop_id=drop_id,
            filename=fname,
            file_path=file_path,
            text_content=text_content,
            expires_at=ts + max(10.0, float(ttl_sec)),
            remaining_downloads=max(1, int(max_downloads)),
        )
        with self._lock:
            self._drops[drop_id] = drop
        return drop

    def consume_drop(self, drop_id: str, now_ts: float | None = None) -> HolocronDrop | None:
        ts = now_ts if now_ts is not None else time.time()
        with self._lock:
            drop = self._drops.get(drop_id)
            if drop is None:
                return None
            if ts > drop.expires_at or drop.remaining_downloads <= 0:
                self._drops.pop(drop_id, None)
                return None
            drop.remaining_downloads -= 1
            if drop.remaining_downloads <= 0:
                self._drops.pop(drop_id, None)
            return drop

    def save_upload(self, filename: str, data: bytes, dest_dir: Path | None = None) -> Path:
        target_dir = dest_dir or self.upload_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        safe = sanitize_upload_filename(filename)
        out = target_dir / safe
        if out.exists():
            out = target_dir / f"{out.stem}_{secrets.token_hex(2)}{out.suffix}"
        out.write_bytes(data)
        return out

    @staticmethod
    def generate_qr_pil(url: str) -> Image.Image:
        qr = qrcode.QRCode(box_size=8, border=2)
        qr.add_data(url)
        qr.make(fit=True)
        return qr.make_image(fill_color="#38BDF8", back_color="#0A0E17").convert("RGB")

