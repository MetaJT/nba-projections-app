import dataclasses
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

import pytest

from nba_bot import domain
from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    PostKind,
    PostStatus,
    ScheduledGame,
    StatLine,
    StatusLevel,
    Team,
    TeamSeasonStats,
)


@pytest.mark.parametrize(
    ("enum", "values"),
    [
        (GameStatus, ["scheduled", "in_progress", "final", "postponed"]),
        (
            StatusLevel,
            ["available", "probable", "questionable", "doubtful", "out", "unknown"],
        ),
        (PostKind, ["pregame", "out", "eval"]),
        (PostStatus, ["claimed", "sent", "failed", "abandoned"]),
    ],
)
def test_enum_values(enum: type[StrEnum], values: list[str]) -> None:
    assert [m.value for m in enum] == values
    assert issubclass(enum, StrEnum)
    assert enum(values[0]) == values[0]


NOW = datetime(2026, 11, 28, tzinfo=UTC)
DAY = date(2026, 11, 28)

EXPECTED_FIELDS: dict[str, list[str]] = {
    "Team": ["team_id", "abbr", "name"],
    "PlayerInfo": ["player_id", "full_name", "team_id"],
    "ScheduledGame": [
        "game_id",
        "season",
        "game_date",
        "tipoff_utc",
        "home_team_id",
        "away_team_id",
        "status",
    ],  # fmt: skip
    "PlayerGameLog": [
        "game_id",
        "player_id",
        "team_id",
        "opponent_team_id",
        "season",
        "game_date",
        "is_home",
        "minutes",
        "pts",
        "reb",
        "ast",
        "oreb",
        "dreb",
        "fgm",
        "fga",
        "fg3m",
        "fg3a",
        "ftm",
        "fta",
        "stl",
        "blk",
        "tov",
        "pf",
        "plus_minus",
    ],  # fmt: skip
    "TeamSeasonStats": [
        "team_id",
        "season",
        "games_played",
        "pace",
        "def_rating",
        "opp_pts_per100",
        "opp_reb_per100",
        "opp_ast_per100",
    ],  # fmt: skip
    "PlayerStatus": ["player_id", "level", "detail", "source", "fetched_at"],
    "StatLine": ["pts", "reb", "ast"],
}


def _make(name: str) -> Any:  # noqa: ANN401
    cls = getattr(domain, name)
    values: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        t = f.type
        if f.name == "status":
            values[f.name] = GameStatus.FINAL
        elif f.name == "level":
            values[f.name] = StatusLevel.OUT
        elif f.name in ("game_date",):
            values[f.name] = DAY
        elif f.name in ("tipoff_utc", "fetched_at"):
            values[f.name] = NOW
        elif t == "bool":
            values[f.name] = True
        elif t == "float":
            values[f.name] = 1.5
        elif t == "int" or t == "int | None":
            values[f.name] = 1
        else:
            values[f.name] = "x"
    return cls(**values)


@pytest.mark.parametrize("name", list(EXPECTED_FIELDS))
def test_field_order(name: str) -> None:
    assert [f.name for f in dataclasses.fields(getattr(domain, name))] == EXPECTED_FIELDS[name]


def test_player_game_log_has_24_fields() -> None:
    assert len(dataclasses.fields(PlayerGameLog)) == 24


@pytest.mark.parametrize("name", list(EXPECTED_FIELDS))
def test_frozen_equal_hashable(name: str) -> None:
    a, b = _make(name), _make(name)
    first = dataclasses.fields(a)[0].name
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(a, first, getattr(a, first))
    assert a == b
    assert hash(a) == hash(b)


def test_construct_explicit() -> None:
    assert Team(1, "BOS", "Celtics").abbr == "BOS"
    assert PlayerInfo(1, "A B", None).team_id is None
    assert StatLine(1.0, 2.0, 3.0).ast == 3.0
    assert ScheduledGame("g", "2026-27", DAY, NOW, 1, 2, GameStatus.SCHEDULED).home_team_id == 1
    assert TeamSeasonStats(1, "2026-27", 10, 1.0, 2.0, 3.0, 4.0, 5.0).games_played == 10
    assert PlayerStatus(1, StatusLevel.OUT, None, "s", NOW).level == "out"


def test_projection_fields_and_frozen() -> None:
    from nba_bot.domain import Projection

    names = [f.name for f in dataclasses.fields(Projection)]
    assert names == [
        "player_id",
        "game_id",
        "model_name",
        "model_version",
        "stats",
        "expected_minutes",
        "details",
    ]
    p = Projection(1, "g", "baseline", "1.0.0", StatLine(1.0, 2.0, 3.0), 30.0, {"a": 1.0})
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.player_id = 2  # type: ignore[misc]
