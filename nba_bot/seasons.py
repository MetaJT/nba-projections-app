"""NBA date and season helpers."""

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo


def nba_date(moment: datetime, league_tz: ZoneInfo) -> date:
    """Return the calendar date of `moment` in the league time zone."""
    return moment.astimezone(league_tz).date()


def season_for(day: date) -> str:
    """Return the season label for `day`, such as "2026-27". Seasons start in October."""
    start = day.year if day.month >= 10 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


_SEASON_SHAPE = re.compile(r"\d{4}-\d{2}")


def previous_seasons(season: str, count: int) -> list[str]:
    """Return the `count` seasons before `season`, newest first, such as ["2025-26", "2024-25"]."""
    start = int(season[:4]) if _SEASON_SHAPE.fullmatch(season) else None
    if start is None or int(season[5:]) != (start + 1) % 100:
        raise ValueError(f"not a well-formed season: {season!r}")
    if count < 0:
        raise ValueError(f"count must not be negative: {count}")
    return [f"{y}-{(y + 1) % 100:02d}" for y in range(start - 1, start - 1 - count, -1)]
