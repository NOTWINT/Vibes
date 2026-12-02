"""Direct Microsoft Edge (and fallback browser) launcher for instant tab opening."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys

logger = logging.getLogger("vibes.browser_launcher")

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000


def find_edge_executable() -> str | None:
    """Locate msedge.exe across standard Windows install paths and PATH."""
    if not IS_WINDOWS:
        return shutil.which("microsoft-edge") or shutil.which("msedge")
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return shutil.which("msedge")


def find_chrome_executable() -> str | None:
    if not IS_WINDOWS:
        return shutil.which("google-chrome")
    candidates = [
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return shutil.which("chrome")


def open_url_in_edge(
    url: str,
    inprivate: bool = False,
    popen_fn=subprocess.Popen,
) -> bool:
    """Open URL directly in Microsoft Edge as a new tab with zero console flash."""
    target = url.strip()
    if not target:
        return False

    msedge = find_edge_executable()
    if msedge:
        try:
            args = [msedge] + (["-inprivate"] if inprivate else []) + [target]
            kwargs = {"shell": False}
            if IS_WINDOWS:
                kwargs["creationflags"] = CREATE_NO_WINDOW
            popen_fn(args, **kwargs)
            return True
        except Exception as exc:
            logger.debug("Direct msedge.exe launch failed: %s", exc)

    if IS_WINDOWS:
        try:
            os.startfile(f"microsoft-edge:{target}")  # noqa: S606
            return True
        except Exception:
            pass
        try:
            os.startfile(target)  # noqa: S606
            return True
        except Exception as exc:
            logger.error("Fallback os.startfile failed for %s: %s", target, exc)
    return False


def open_url_in_browser(
    url: str,
    preferred_browser: str = "edge",
    inprivate: bool = False,
) -> bool:
    """Route URL opening to Edge, Chrome, or system default browser."""
    pref = (preferred_browser or "edge").strip().lower()
    if pref == "edge":
        return open_url_in_edge(url, inprivate=inprivate)
    if pref == "chrome":
        chrome = find_chrome_executable()
        if chrome:
            try:
                args = [chrome] + (["--incognito"] if inprivate else []) + [url]
                kwargs = {"shell": False}
                if IS_WINDOWS:
                    kwargs["creationflags"] = CREATE_NO_WINDOW
                subprocess.Popen(args, **kwargs)
                return True
            except Exception:
                pass
    if IS_WINDOWS:
        try:
            os.startfile(url)  # noqa: S606
            return True
        except Exception:
            return False
    return False

