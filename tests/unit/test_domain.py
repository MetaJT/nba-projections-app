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


def _value_for(t: object) -> Any:  # noqa: ANN401
    """Pick a sample value by the field's annotation (a type object, not a string)."""
    if t is bool:
        return True
    if t is int or t == int | None:
        return 1
    if t is float:
        return 1.5
    if t is str or t == str | None:
        return "x"
    if t is date:
        return DAY
    if t is datetime:
        return NOW
    if t is GameStatus:
        return GameStatus.FINAL
    if t is StatusLevel:
        return StatusLevel.OUT
    raise AssertionError(f"no sample value for annotation {t!r}")


def _expected_type(t: object) -> type:
    """The exact type a value of annotation `t` must have (non-None member of X | None)."""
    if t == int | None:
        return int
    if t == str | None:
        return str
    assert isinstance(t, type)
    return t


def _make(name: str) -> Any:  # noqa: ANN401
    cls = getattr(domain, name)
    return cls(**{f.name: _value_for(f.type) for f in dataclasses.fields(cls)})


@pytest.mark.parametrize("name", list(EXPECTED_FIELDS))
def test_make_values_match_annotations_exactly(name: str) -> None:
    obj = _make(name)
    for f in dataclasses.fields(obj):
        assert type(getattr(obj, f.name)) is _expected_type(f.type), f.name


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


def test_position_group_values_and_names() -> None:
    assert [(g.name, g.value) for g in domain.PositionGroup] == [
        ("GUARD", "G"),
        ("FORWARD", "F"),
        ("CENTER", "C"),
    ]


def test_player_position_fields_types_and_frozen() -> None:
    from typing import get_type_hints

    fields = dataclasses.fields(domain.PlayerPosition)
    assert [f.name for f in fields] == ["player_id", "position_raw", "groups", "season"]
    hints = get_type_hints(domain.PlayerPosition)
    assert hints == {
        "player_id": int,
        "position_raw": str,
        "groups": tuple[domain.PositionGroup, ...],
        "season": str,
    }
    position = domain.PlayerPosition(7, "F-G", (domain.PositionGroup.FORWARD,), "2026-27")
    with pytest.raises(dataclasses.FrozenInstanceError):
        position.season = "2025-26"  # type: ignore[misc]
