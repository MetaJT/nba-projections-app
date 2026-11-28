from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from nba_bot.seasons import nba_date, season_for

NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("iso", "expected"),
    [
        ("2026-11-28T03:30:00+00:00", date(2026, 11, 27)),
        ("2026-11-28T05:00:00+00:00", date(2026, 11, 28)),
        ("2026-07-01T03:30:00+00:00", date(2026, 6, 30)),
    ],
)
def test_nba_date(iso: str, expected: date) -> None:
    assert nba_date(datetime.fromisoformat(iso), NY) == expected


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 10, 1), "2026-27"),
        (date(2026, 12, 31), "2026-27"),
        (date(2027, 1, 1), "2026-27"),
        (date(2027, 9, 30), "2026-27"),
        (date(2026, 9, 30), "2025-26"),
        (date(2099, 10, 1), "2099-00"),
    ],
)
def test_season_for(day: date, expected: str) -> None:
    assert season_for(day) == expected
