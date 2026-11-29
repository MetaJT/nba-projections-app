"""NBA date and season helpers."""

from datetime import date, datetime
from zoneinfo import ZoneInfo


def nba_date(moment: datetime, league_tz: ZoneInfo) -> date:
    """Return the calendar date of `moment` in the league time zone."""
    return moment.astimezone(league_tz).date()


def season_for(day: date) -> str:
    """Return the season label for `day`, such as "2026-27". Seasons start in October."""
    start = day.year if day.month >= 10 else day.year - 1
    return f"{start}-{(start + 1) % 100:02d}"
