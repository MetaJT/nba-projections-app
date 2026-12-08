"""Shared domain types used across the bot."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum


class GameStatus(StrEnum):
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    FINAL = "final"
    POSTPONED = "postponed"


class StatusLevel(StrEnum):
    AVAILABLE = "available"
    PROBABLE = "probable"
    QUESTIONABLE = "questionable"
    DOUBTFUL = "doubtful"
    OUT = "out"
    UNKNOWN = "unknown"


class PostKind(StrEnum):
    PREGAME = "pregame"
    OUT = "out"
    EVAL = "eval"


class PostStatus(StrEnum):
    CLAIMED = "claimed"
    SENT = "sent"
    FAILED = "failed"
    ABANDONED = "abandoned"


@dataclass(frozen=True)
class Team:
    team_id: int
    abbr: str
    name: str


@dataclass(frozen=True)
class PlayerInfo:
    player_id: int
    full_name: str
    team_id: int | None


@dataclass(frozen=True)
class ScheduledGame:
    game_id: str
    season: str
    game_date: date
    tipoff_utc: datetime
    home_team_id: int
    away_team_id: int
    status: GameStatus


@dataclass(frozen=True)
class PlayerGameLog:
    game_id: str
    player_id: int
    team_id: int
    opponent_team_id: int
    season: str
    game_date: date
    is_home: bool
    minutes: float
    pts: int
    reb: int
    ast: int
    oreb: int
    dreb: int
    fgm: int
    fga: int
    fg3m: int
    fg3a: int
    ftm: int
    fta: int
    stl: int
    blk: int
    tov: int
    pf: int
    plus_minus: int


@dataclass(frozen=True)
class TeamSeasonStats:
    team_id: int
    season: str
    games_played: int
    pace: float
    def_rating: float
    opp_pts_per100: float
    opp_reb_per100: float
    opp_ast_per100: float


@dataclass(frozen=True)
class PlayerStatus:
    player_id: int
    level: StatusLevel
    detail: str | None
    source: str
    fetched_at: datetime


@dataclass(frozen=True)
class StatLine:
    pts: float
    reb: float
    ast: float


@dataclass(frozen=True)
class Projection:
    player_id: int
    game_id: str
    model_name: str
    model_version: str
    stats: StatLine
    expected_minutes: float
    details: Mapping[str, float]


class PositionGroup(StrEnum):
    GUARD = "G"
    FORWARD = "F"
    CENTER = "C"


@dataclass(frozen=True)
class PlayerPosition:
    player_id: int
    position_raw: str
    groups: tuple[PositionGroup, ...]
    season: str
