"""Positions job: keep the current season's positions fresh."""

from datetime import timedelta

from nba_bot.clock import Clock
from nba_bot.config import BotConfig
from nba_bot.providers.base import PositionProvider
from nba_bot.seasons import nba_date, season_for
from nba_bot.storage.base import Store


def refresh_positions(
    store: Store,
    provider: PositionProvider,
    clock: Clock,
    config: BotConfig,
    max_age: timedelta | None,
) -> int:
    """Refresh the current season's positions; return the items stored, 0 if skipped."""
    now = clock.now()
    season = season_for(nba_date(now, config.league_tz))
    resource = f"positions:{season}"
    if max_age is not None:
        fetched = store.last_fetched(resource)
        if fetched is not None and now - fetched < max_age:
            return 0
    items = provider.get_player_positions(season)
    store.upsert_player_positions(items, at=now)
    store.mark_fetched(resource, now)
    return len(items)
