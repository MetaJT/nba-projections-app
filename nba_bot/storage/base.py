"""The Store protocol: every read and write the bot makes goes through it."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PlayerStatus,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
    Team,
    TeamSeasonStats,
)


class StoreError(Exception):
    """A store operation failed; the sqlite3 error, if any, is the `__cause__`."""


class StoreConflictError(StoreError):
    """A write would break a stored invariant; raised before anything is changed."""


@dataclass(frozen=True)
class PostRecord:
    post_key: str
    kind: PostKind
    content: str
    status: PostStatus
    run_id: str
    claimed_at: datetime
    game_id: str | None = None
    player_id: int | None = None
    eval_date: date | None = None
    projection_id: int | None = None
    sent_at: datetime | None = None
    failed_at: datetime | None = None
    discord_message_id: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class StoredProjection:
    projection_id: int
    projection: Projection
    created_at: datetime


@dataclass(frozen=True)
class ProjectionResult:
    projection_id: int
    did_play: bool
    actual: StatLine | None
    actual_minutes: float | None
    error: StatLine | None  # actual - projected
    evaluated_at: datetime


class Store(Protocol):
    # reference data
    def upsert_teams(self, teams: Sequence[Team]) -> None: ...

    def get_team(self, team_id: int) -> Team | None: ...

    def upsert_players(self, players: Sequence[PlayerInfo], at: datetime) -> None: ...

    def get_player(self, player_id: int) -> PlayerInfo | None: ...

    # schedule
    def upsert_games(self, games: Sequence[ScheduledGame], at: datetime) -> None: ...

    def get_game(self, game_id: str) -> ScheduledGame | None: ...

    def games_tipping_between(
        self, start_utc: datetime, end_utc: datetime
    ) -> list[ScheduledGame]: ...

    def games_on(self, game_date: date) -> list[ScheduledGame]: ...

    def team_played_on(self, team_id: int, game_date: date) -> bool: ...

    # game logs
    def upsert_player_game_logs(self, logs: Sequence[PlayerGameLog]) -> None: ...

    def player_logs_before(
        self, player_id: int, season: str, before: date
    ) -> list[PlayerGameLog]: ...

    def get_game_log(self, game_id: str, player_id: int) -> PlayerGameLog | None: ...

    # team stats
    def save_team_stats(
        self, stats: Sequence[TeamSeasonStats], as_of: date, at: datetime
    ) -> None: ...

    def team_stats_as_of(self, season: str, on_or_before: date) -> dict[int, TeamSeasonStats]: ...

    # freshness
    def last_fetched(self, resource: str) -> datetime | None: ...

    def mark_fetched(self, resource: str, at: datetime) -> None: ...

    # status, projections, results
    def record_status(self, game_id: str, status: PlayerStatus) -> None: ...

    def save_projection(self, projection: Projection, at: datetime) -> int: ...

    def get_projection(self, projection_id: int) -> StoredProjection | None: ...

    def projections_missing_results(self, model_name: str) -> list[StoredProjection]: ...

    def save_result(self, result: ProjectionResult) -> None: ...

    def season_results(
        self, season: str, model_name: str, player_id: int, through: date
    ) -> list[ProjectionResult]: ...

    # posts
    def get_post(self, post_key: str) -> PostRecord | None: ...

    def claim_post(self, post: PostRecord) -> bool: ...

    def claimed_posts(self, run_id: str) -> list[PostRecord]: ...

    def abandon_stale_claims(self, current_run_id: str) -> int: ...

    def mark_sent(self, post_key: str, message_id: str, at: datetime) -> None: ...

    def mark_failed(self, post_key: str, error: str, at: datetime) -> None: ...

    def sent_pregame_posts_on(self, game_date: date) -> list[PostRecord]: ...

    # positions and league-wide reads (feature 4)
    def upsert_player_positions(
        self, positions: Sequence[PlayerPosition], at: datetime
    ) -> None: ...

    def player_positions(self) -> dict[int, PlayerPosition]: ...

    def league_logs_before(self, season: str, before: date) -> list[PlayerGameLog]: ...

    def team_logs_before(self, team_id: int, season: str, before: date) -> list[PlayerGameLog]: ...

    def game_logs(self, game_id: str) -> list[PlayerGameLog]: ...
