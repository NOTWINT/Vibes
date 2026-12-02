"""Unit tests for TextInjector clipboard save/restore and fallback behavior."""

from vibes.windows_control.text_injector import TextInjector


def test_text_injector_saves_and_restores_clipboard():
    clipboard = {"value": "original clipboard text"}
    events: list[tuple[str, object]] = []

    def get_clip() -> str:
        events.append(("get", clipboard["value"]))
        return clipboard["value"]

    def set_clip(val: str) -> None:
        events.append(("set", val))
        clipboard["value"] = val

    def fake_hotkey(keys: list[str]) -> bool:
        events.append(("hotkey", keys))
        if keys == ["ctrl", "v"]:
            assert clipboard["value"] == "Hello Vibes!"
        return True

    def fake_sleep(sec: float) -> None:
        events.append(("sleep", round(sec * 1000)))

    injector = TextInjector(
        clipboard_settle_ms=15,
        clipboard_restore_ms=120,
        clipboard_get=get_clip,
        clipboard_set=set_clip,
        hotkey_fn=fake_hotkey,
        sleep_fn=fake_sleep,
    )

    ok = injector.inject("Hello Vibes!", submit=True)
    assert ok is True
    assert clipboard["value"] == "original clipboard text"
    assert ("hotkey", ["ctrl", "v"]) in events
    assert ("hotkey", ["enter"]) in events
    assert ("sleep", 15) in events
    assert ("sleep", 120) in events


def test_text_injector_unicode_fallback_skips_clipboard():
    typed: list[str] = []

    def fail_clip_get() -> str:
        raise AssertionError("Clipboard should not be touched in unicode fallback mode")

    injector = TextInjector(
        prefer_unicode_fallback=True,
        clipboard_get=fail_clip_get,
        unicode_fn=lambda t: typed.append(t) or True,
        hotkey_fn=lambda _k: True,
        sleep_fn=lambda _s: None,
    )

    ok = injector.inject("git status")
    assert ok is True
    assert typed == ["git status"]
