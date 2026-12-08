"""Backfill job: past seasons' league-wide game logs and every season's positions."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from nba_bot.clock import Clock
from nba_bot.config import BotConfig
from nba_bot.providers.base import PositionProvider, ProviderError, StatsProvider
from nba_bot.seasons import nba_date, previous_seasons, season_for
from nba_bot.storage.base import Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BackfillSummary:
    seasons: tuple[str, ...]
    skipped: tuple[str, ...]
    logs: int
    positions: int
    players_without_position: int


def run_backfill(
    store: Store,
    stats_provider: StatsProvider,
    position_provider: PositionProvider,
    clock: Clock,
    config: BotConfig,
    force: bool,
) -> BackfillSummary:
    """Fetch past seasons' logs and all positions once. See design 4.6 (D26, R29)."""
    now = clock.now()
    season = season_for(nba_date(now, config.league_tz))
    past = tuple(reversed(previous_seasons(season, config.backfill_past_seasons)))

    skipped: list[str] = []
    first_error: ProviderError | None = None
    counts = {"logs": 0, "positions": 0}

    def step(resource: str, kind: str, fetch_and_store: Callable[[], int]) -> None:
        nonlocal first_error
        if not force and store.last_fetched(resource) is not None:
            skipped.append(resource)
            return
        try:
            counts[kind] += fetch_and_store()
        except ProviderError as exc:
            log.error("backfill: %s failed: %s", resource, exc)
            if first_error is None:
                first_error = exc
            return
        store.mark_fetched(resource, now)

    def logs_of(s: str) -> Callable[[], int]:
        def run() -> int:
            items = stats_provider.get_player_game_logs(s, config.season_type)
            store.upsert_player_game_logs(items)
            return len(items)

        return run

    def positions_of(s: str) -> Callable[[], int]:
        def run() -> int:
            items = position_provider.get_player_positions(s)
            store.upsert_player_positions(items, at=now)
            return len(items)

        return run

    for s in past:
        step(f"game_logs:{s}", "logs", logs_of(s))
    for s in (*past, season):
        step(f"positions:{s}", "positions", positions_of(s))

    stored = store.player_positions()
    played = {
        entry.player_id
        for s in past
        for entry in store.league_logs_before(s, date.max)
        if entry.minutes > 0
    }
    without = sum(1 for player_id in played if player_id not in stored)
    if without > 0:
        log.warning("backfill: %d players with minutes have no stored position", without)

    if first_error is not None:
        raise first_error
    return BackfillSummary(past, tuple(skipped), counts["logs"], counts["positions"], without)
