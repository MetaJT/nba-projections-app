"""Provider protocols and the error raised when a provider gives up."""

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from nba_bot.config import TrackedPlayer
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)


class ProviderError(Exception):
    """Raised after retries are exhausted."""


class StatsProvider(Protocol):
    def get_season_schedule(self, season: str) -> list[ScheduledGame]: ...

    def get_teams(self) -> list[Team]: ...

    def get_players(self, season: str) -> list[PlayerInfo]: ...

    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]: ...

    def get_team_stats(self, season: str, season_type: str) -> list[TeamSeasonStats]: ...


class PositionProvider(Protocol):
    def get_player_positions(self, season: str) -> list[PlayerPosition]: ...

    # Every player the source lists for that season whose position parses (D18).
    # Raises only ProviderError, under the same R21 rules as StatsProvider methods.


class StatusProvider(Protocol):
    def get_statuses(
        self, players: Sequence[TrackedPlayer], game_date: date
    ) -> dict[int, PlayerStatus]:
        # Must return an entry for every requested player. A player missing from the
        # source's injury list is AVAILABLE. If the source cannot be reached, every entry
        # is UNKNOWN (it does not raise), so a status outage never blocks posting.
        ...
