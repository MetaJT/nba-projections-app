"""Ingest job: fill the store from the stats provider."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Final

from nba_bot.clock import Clock
from nba_bot.config import BotConfig
from nba_bot.providers.base import ProviderError, StatsProvider
from nba_bot.seasons import nba_date, season_for
from nba_bot.storage.base import Store

log = logging.getLogger(__name__)

DEFAULT_MAX_AGE: Final = timedelta(hours=24)


@dataclass(frozen=True)
class IngestSummary:
    skipped: bool
    games: int
    players: int
    logs: int
    team_stats: int


def run_ingest(
    store: Store,
    provider: StatsProvider,
    clock: Clock,
    config: BotConfig,
    max_age: timedelta | None,
) -> IngestSummary:
    """Refresh every resource unless all are fresh. See design 4.6 (R23)."""
    now = clock.now()
    as_of = nba_date(now, config.league_tz)
    season = season_for(as_of)
    resources = [f"{name}:{season}" for name in ("schedule", "players", "game_logs", "team_stats")]

    if max_age is not None:
        fresh = True
        for resource in resources:
            fetched = store.last_fetched(resource)
            if fetched is None or now - fetched >= max_age:
                fresh = False
                break
        if fresh:
            return IngestSummary(True, 0, 0, 0, 0)

    first_error: ProviderError | None = None
    counts: dict[str, int] = {}

    def step(name: str, resource: str | None, run: Callable[[], int]) -> None:
        nonlocal first_error
        try:
            counts[name] = run()
        except ProviderError as exc:
            log.error("ingest: %s failed: %s", resource or name, exc)
            if first_error is None:
                first_error = exc
            return
        if resource is not None:
            store.mark_fetched(resource, now)

    def teams() -> int:
        items = provider.get_teams()
        store.upsert_teams(items)
        return len(items)

    def schedule() -> int:
        items = provider.get_season_schedule(season)
        store.upsert_games(items, at=now)
        return len(items)

    def players() -> int:
        items = provider.get_players(season)
        store.upsert_players(items, at=now)
        return len(items)

    def logs() -> int:
        items = provider.get_player_game_logs(season, config.season_type)
        store.upsert_player_game_logs(items)
        return len(items)

    def team_stats() -> int:
        items = provider.get_team_stats(season, config.season_type)
        store.save_team_stats(items, as_of=as_of, at=now)
        return len(items)

    step("teams", None, teams)
    step("schedule", resources[0], schedule)
    step("players", resources[1], players)
    step("game_logs", resources[2], logs)
    step("team_stats", resources[3], team_stats)

    if first_error is not None:
        raise first_error
    return IngestSummary(
        False,
        counts["schedule"],
        counts["players"],
        counts["game_logs"],
        counts["team_stats"],
    )
