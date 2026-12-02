"""Per-App Windows CoreAudio Mixer & Voice Auto-Ducking (pycaw with per-thread COM & graceful fallback)."""

from __future__ import annotations

from contextlib import contextmanager
import logging
import os
from typing import Any, Callable, Iterator

logger = logging.getLogger("vibes.windows_control.app_mixer")

APP_AUDIO_ALIASES: dict[str, list[str]] = {
    "edge": ["msedge.exe"],
    "microsoft edge": ["msedge.exe"],
    "chrome": ["chrome.exe"],
    "google chrome": ["chrome.exe"],
    "firefox": ["firefox.exe"],
    "brave": ["brave.exe"],
    "discord": ["discord.exe"],
    "spotify": ["spotify.exe"],
    "browser": ["msedge.exe", "chrome.exe", "firefox.exe", "brave.exe"],
    "browsers": ["msedge.exe", "chrome.exe", "firefox.exe", "brave.exe"],
    "vscode": ["code.exe"],
    "vs code": ["code.exe"],
    "vlc": ["vlc.exe"],
    "obs": ["obs64.exe", "obs32.exe"],
}


def resolve_app_process_candidates(app_query: str) -> list[str]:
    q = (app_query or "").strip().lower()
    if not q:
        return []
    if q in APP_AUDIO_ALIASES:
        return list(APP_AUDIO_ALIASES[q])
    if q.endswith(".exe"):
        return [q]
    return [f"{q}.exe", q]


@contextmanager
def _com_scope() -> Iterator[None]:
    initialized = False
    try:
        import comtypes

        comtypes.CoInitialize()
        initialized = True
    except Exception:
        pass
    try:
        yield
    finally:
        if initialized:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


class AppAudioMixer:
    """Controls per-app audio volumes, solo/mute, and voice auto-ducking."""

    def __init__(self, session_provider: Callable[[], list[Any]] | None = None) -> None:
        self._session_provider = session_provider
        self._duck_saved: dict[Any, float] = {}
        self._own_pid = os.getpid()

    def _iter_sessions(self) -> list[Any]:
        if self._session_provider is not None:
            return list(self._session_provider())
        try:
            from pycaw.pycaw import AudioUtilities

            return list(AudioUtilities.GetAllSessions())
        except Exception as exc:
            logger.debug("pycaw GetAllSessions unavailable: %s", exc)
            return []

    @staticmethod
    def _session_name(sess: Any) -> str:
        proc = getattr(sess, "Process", None)
        if proc is not None:
            try:
                return str(proc.name() or "").lower()
            except Exception:
                pass
        return str(getattr(sess, "process_name", "") or "").lower()

    @staticmethod
    def _session_pid(sess: Any) -> int:
        proc = getattr(sess, "Process", None)
        if proc is not None:
            try:
                return int(proc.pid)
            except Exception:
                pass
        return int(getattr(sess, "pid", id(sess)))

    @staticmethod
    def _simple_vol(sess: Any):
        return getattr(sess, "SimpleAudioVolume", None)

    def _matches(self, sess: Any, app_query: str) -> bool:
        name = self._session_name(sess)
        if not name:
            return False
        candidates = resolve_app_process_candidates(app_query)
        return any(c == name or c in name for c in candidates)

    def list_sessions(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        with _com_scope():
            for s in self._iter_sessions():
                name = self._session_name(s)
                vol = self._simple_vol(s)
                if not name or vol is None:
                    continue
                try:
                    out.append(
                        {
                            "name": name,
                            "pid": self._session_pid(s),
                            "volume_pct": int(round(float(vol.GetMasterVolume()) * 100)),
                            "muted": bool(vol.GetMute()),
                        }
                    )
                except Exception:
                    continue
        return out

    def set_app_volume(self, app_query: str, volume_pct: int) -> tuple[bool, str]:
        target = max(0, min(100, int(volume_pct)))
        scalar = target / 100.0
        matched = 0
        with _com_scope():
            for s in self._iter_sessions():
                if not self._matches(s, app_query):
                    continue
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    vol.SetMasterVolume(scalar, None)
                    matched += 1
                except Exception:
                    pass
        if matched:
            return True, f"Set {app_query} volume to {target}%."
        return False, f"No active audio session found for {app_query}."

    def adjust_app_volume(self, app_query: str, delta_pct: int) -> tuple[bool, str]:
        matched = 0
        last_pct = 0
        with _com_scope():
            for s in self._iter_sessions():
                if not self._matches(s, app_query):
                    continue
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    cur = float(vol.GetMasterVolume())
                    nxt = max(0.0, min(1.0, cur + (delta_pct / 100.0)))
                    vol.SetMasterVolume(nxt, None)
                    last_pct = int(round(nxt * 100))
                    matched += 1
                except Exception:
                    pass
        if matched:
            return True, f"Adjusted {app_query} volume to {last_pct}%."
        return False, f"No active audio session found for {app_query}."

    def set_app_mute(self, app_query: str, muted: bool) -> tuple[bool, str]:
        matched = 0
        with _com_scope():
            for s in self._iter_sessions():
                if not self._matches(s, app_query):
                    continue
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    vol.SetMute(1 if muted else 0, None)
                    matched += 1
                except Exception:
                    pass
        if matched:
            return True, f"{'Muted' if muted else 'Unmuted'} {app_query}."
        return False, f"No active audio session found for {app_query}."

    def solo_app(self, app_query: str) -> tuple[bool, str]:
        kept = 0
        muted = 0
        with _com_scope():
            for s in self._iter_sessions():
                name = self._session_name(s)
                vol = self._simple_vol(s)
                if not name or vol is None:
                    continue
                try:
                    if self._matches(s, app_query):
                        vol.SetMute(0, None)
                        kept += 1
                    else:
                        vol.SetMute(1, None)
                        muted += 1
                except Exception:
                    pass
        if kept:
            return True, f"Soloed {app_query} (muted {muted} other app(s))."
        return False, f"No active audio session found for {app_query}."

    def unmute_all(self) -> tuple[bool, str]:
        cnt = 0
        with _com_scope():
            for s in self._iter_sessions():
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    vol.SetMute(0, None)
                    cnt += 1
                except Exception:
                    pass
        return True, f"Unmuted {cnt} audio session(s)."

    def duck_for_voice(self, duck_level: float = 0.22) -> int:
        """Temporarily duck non-Vibes audio sessions while listening or speaking."""
        target = max(0.05, min(0.8, float(duck_level)))
        ducked = 0
        with _com_scope():
            for s in self._iter_sessions():
                pid = self._session_pid(s)
                name = self._session_name(s)
                if not name or pid == self._own_pid:
                    continue
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    key = (pid, name)
                    cur = float(vol.GetMasterVolume())
                    if key not in self._duck_saved:
                        self._duck_saved[key] = cur
                    if cur > target:
                        vol.SetMasterVolume(target, None)
                        ducked += 1
                except Exception:
                    pass
        return ducked

    def restore_duck(self) -> int:
        """Restore exact prior session volumes saved before voice auto-ducking."""
        if not self._duck_saved:
            return 0
        saved = dict(self._duck_saved)
        self._duck_saved.clear()
        restored = 0
        with _com_scope():
            for s in self._iter_sessions():
                key = (self._session_pid(s), self._session_name(s))
                if key not in saved:
                    continue
                vol = self._simple_vol(s)
                if vol is None:
                    continue
                try:
                    vol.SetMasterVolume(saved[key], None)
                    restored += 1
                except Exception:
                    pass
        return restored

    def restore_all(self) -> int:
        """Restore all ducked audio sessions cleanly on shutdown."""
        return self.restore_duck()

