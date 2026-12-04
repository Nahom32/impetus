from datetime import datetime, timedelta

import pytest

from impetus.core.clock import ManualClock, SystemClock
from impetus.core.protocols import Clock
from tests.factories import NOW


def test_system_clock_is_aware() -> None:
    clock: Clock = SystemClock()
    assert clock.now().tzinfo is not None


def test_manual_clock_advances() -> None:
    clock = ManualClock(NOW)
    assert clock.now() == NOW
    assert clock.advance(timedelta(minutes=5)) == NOW + timedelta(minutes=5)
    assert clock.now() == NOW + timedelta(minutes=5)


def test_manual_clock_rejects_backwards_and_naive() -> None:
    with pytest.raises(ValueError, match="backwards"):
        ManualClock(NOW).advance(timedelta(seconds=-1))
    with pytest.raises(ValueError, match="timezone-aware"):
        ManualClock(datetime(2026, 1, 1))
