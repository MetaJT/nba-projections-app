import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from nba_bot.seasons import nba_date, previous_seasons, season_for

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


@pytest.mark.parametrize(
    ("season", "count", "expected"),
    [
        ("2026-27", 3, ["2025-26", "2024-25", "2023-24"]),
        ("2026-27", 1, ["2025-26"]),
        ("2026-27", 0, []),
        ("2000-01", 2, ["1999-00", "1998-99"]),
        ("1999-00", 1, ["1998-99"]),
    ],
)
def test_previous_seasons_newest_first(season: str, count: int, expected: list[str]) -> None:
    assert previous_seasons(season, count) == expected


@pytest.mark.parametrize(
    "season",
    ["", "2026", "2026-2027", "26-27", "2026_27", " 2026-27", "abcd-ef", "2026/27", "2026-27x"],
)
def test_previous_seasons_rejects_malformed_shape(season: str) -> None:
    with pytest.raises(ValueError, match=re.escape(repr(season))):
        previous_seasons(season, 1)


@pytest.mark.parametrize("season", ["2026-28", "2026-26", "1999-01"])
def test_previous_seasons_rejects_wrong_second_part(season: str) -> None:
    with pytest.raises(ValueError, match=re.escape(repr(season))):
        previous_seasons(season, 1)


def test_previous_seasons_rejects_negative_count() -> None:
    with pytest.raises(ValueError, match="count must not be negative: -1"):
        previous_seasons("2026-27", -1)


def test_previous_seasons_checks_season_when_count_is_zero() -> None:
    with pytest.raises(ValueError, match=re.escape(repr("2026-28"))):
        previous_seasons("2026-28", 0)


def test_previous_seasons_checks_season_before_count() -> None:
    with pytest.raises(ValueError, match=re.escape(repr("2026-28"))):
        previous_seasons("2026-28", -1)
