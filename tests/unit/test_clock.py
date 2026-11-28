from datetime import UTC, datetime, timedelta

from nba_bot.clock import Clock, FixedClock, SystemClock


def test_system_clock_is_utc_aware() -> None:
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_fixed_clock_returns_and_advances() -> None:
    clock = FixedClock(datetime(2026, 11, 28, 23, 35, tzinfo=UTC))
    assert clock.now() == datetime(2026, 11, 28, 23, 35, tzinfo=UTC)
    clock.advance(timedelta(minutes=30))
    assert clock.now() == datetime(2026, 11, 29, 0, 5, tzinfo=UTC)


def test_clocks_satisfy_protocol() -> None:
    clocks: list[Clock] = [SystemClock(), FixedClock(datetime(2026, 1, 1, tzinfo=UTC))]
    assert len(clocks) == 2
