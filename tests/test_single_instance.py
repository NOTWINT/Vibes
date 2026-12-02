"""Unit tests for Windows single-instance mutex guard."""

import uuid

from vibes.main import SingleInstanceGuard, main


def test_single_instance_guard_detects_duplicate_and_releases():
    mutex_name = f"Local\\VibesTestMutex_{uuid.uuid4().hex}"
    g1 = SingleInstanceGuard(name=mutex_name)
    g2 = SingleInstanceGuard(name=mutex_name)

    try:
        assert g1.acquire() is True
        assert g1.already_running is False
        assert g1.handle is not None

        # Second guard with same name must detect duplicate and return False
        assert g2.acquire() is False
        assert g2.already_running is True
        assert g2.handle is None
    finally:
        g2.release()
        g1.release()

    # After g1 releases, a new guard can acquire the mutex cleanly
    g3 = SingleInstanceGuard(name=mutex_name)
    try:
        assert g3.acquire() is True
    finally:
        g3.release()


def test_main_exits_zero_when_duplicate_instance_detected(monkeypatch):
    monkeypatch.setattr("vibes.main.setup_logging", lambda: None)

    class FakeGuard:
        def __init__(self, *args, **kwargs):
            pass

        def acquire(self) -> bool:
            return False

        def release(self) -> None:
            pass

    monkeypatch.setattr("vibes.main.SingleInstanceGuard", FakeGuard)
    assert main() == 0

