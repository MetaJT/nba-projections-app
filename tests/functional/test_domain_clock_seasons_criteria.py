"""Validator tests for ticket core/03 (domain types, clock, season helpers)."""

from __future__ import annotations

import dataclasses
import enum
import re
import subprocess
import sys
import typing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nba_bot import domain
from nba_bot.clock import FixedClock, SystemClock
from nba_bot.seasons import nba_date, season_for

ROOT = Path(__file__).resolve().parents[2]
NY = ZoneInfo("America/New_York")

EXPECTED_ENUMS: dict[str, list[str]] = {
    "GameStatus": ["scheduled", "in_progress", "final", "postponed"],
    "StatusLevel": ["available", "probable", "questionable", "doubtful", "out", "unknown"],
    "PostKind": ["pregame", "out", "eval"],
    "PostStatus": ["claimed", "sent", "failed", "abandoned"],
}

EXPECTED_FIELDS: dict[str, list[str]] = {
    "Team": ["team_id", "abbr", "name"],
    "PlayerInfo": ["player_id", "full_name", "team_id"],
    "ScheduledGame": [
        "game_id", "season", "game_date", "tipoff_utc",
        "home_team_id", "away_team_id", "status",
    ],
    "PlayerGameLog": [
        "game_id", "player_id", "team_id", "opponent_team_id", "season",
        "game_date", "is_home", "minutes",
        "pts", "reb", "ast", "oreb", "dreb", "fgm", "fga", "fg3m",
        "fg3a", "ftm", "fta", "stl", "blk", "tov", "pf", "plus_minus",
    ],
    "TeamSeasonStats": [
        "team_id", "season", "games_played", "pace", "def_rating",
        "opp_pts_per100", "opp_reb_per100", "opp_ast_per100",
    ],
    "PlayerStatus": ["player_id", "level", "detail", "source", "fetched_at"],
    "StatLine": ["pts", "reb", "ast"],
}  # fmt: skip


def _non_none(annotation: Any) -> Any:  # noqa: ANN401
    """Return the annotated type, or the non-None member of `X | None`."""
    args = typing.get_args(annotation)
    if args:
        members = [a for a in args if a is not type(None)]
        assert len(members) == 1, annotation
        return members[0]
    return annotation


def _sample_value(name: str, annotation: Any) -> Any:  # noqa: ANN401
    t = _non_none(annotation)
    if t is domain.GameStatus:
        return domain.GameStatus.FINAL
    if t is domain.StatusLevel:
        return domain.StatusLevel.OUT
    if t is datetime:
        return datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
    if t is date:
        return date(2026, 11, 28)
    if t is bool:
        return True
    if t is int:
        return 3
    if t is float:
        return 1.5
    if t is str:
        return "x"
    raise AssertionError(f"no sample value for {name}: {annotation!r}")


def _build(cls_name: str) -> Any:  # noqa: ANN401
    cls = getattr(domain, cls_name)
    kwargs = {f.name: _sample_value(f.name, f.type) for f in dataclasses.fields(cls)}
    return cls(**kwargs)


# Criterion 1 of ticket test-cleanup/02
@pytest.mark.parametrize("name", EXPECTED_FIELDS)
def test_build_values_have_exactly_the_annotated_type(name: str) -> None:
    obj = _build(name)
    for f in dataclasses.fields(obj):
        assert type(getattr(obj, f.name)) is _non_none(f.type), f.name


# Criterion 1
@pytest.mark.parametrize("name", EXPECTED_ENUMS)
def test_criterion_1_enum_values_exact_and_strenum(name: str) -> None:
    enum_cls = getattr(domain, name)
    assert issubclass(enum_cls, enum.StrEnum)
    assert [m.value for m in enum_cls] == EXPECTED_ENUMS[name]
    for value in EXPECTED_ENUMS[name]:
        assert enum_cls(value) == value
        assert isinstance(enum_cls(value), str)


# Criterion 2
@pytest.mark.parametrize("name", EXPECTED_FIELDS)
def test_criterion_2_dataclass_field_names_and_order(name: str) -> None:
    cls = getattr(domain, name)
    assert dataclasses.is_dataclass(cls)
    assert [f.name for f in dataclasses.fields(cls)] == EXPECTED_FIELDS[name]


def test_criterion_2_player_game_log_has_24_fields() -> None:
    fields = dataclasses.fields(domain.PlayerGameLog)
    assert len(fields) == 24
    assert fields[0].name == "game_id"
    assert fields[-1].name == "plus_minus"


# Criterion 3
@pytest.mark.parametrize("name", EXPECTED_FIELDS)
def test_criterion_3_frozen_and_hashable_equal(name: str) -> None:
    a, b = _build(name), _build(name)
    first_field = dataclasses.fields(a)[0].name
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(a, first_field, getattr(a, first_field))
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1


def test_criterion_3_unequal_values_not_equal() -> None:
    assert domain.Team(1, "BOS", "Celtics") != domain.Team(2, "BOS", "Celtics")


# Criterion 4
def test_criterion_4_system_clock_is_aware_utc() -> None:
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


# Criterion 5
def test_criterion_5_fixed_clock_returns_and_advances() -> None:
    start = datetime(2026, 11, 28, 23, 35, tzinfo=UTC)
    clock = FixedClock(start)
    assert clock.now() == start
    assert clock.now() == start  # does not drift on repeated reads
    clock.advance(timedelta(minutes=30))
    assert clock.now() == datetime(2026, 11, 29, 0, 5, tzinfo=UTC)
    clock.advance(timedelta(hours=-1))
    assert clock.now() == datetime(2026, 11, 28, 23, 5, tzinfo=UTC)


# Criterion 6
def test_criterion_6_clock_implementations_pass_mypy_strict(tmp_path: Path) -> None:
    snippet = tmp_path / "clock_check.py"
    snippet.write_text(
        "from datetime import UTC, datetime\n"
        "from nba_bot.clock import Clock, FixedClock, SystemClock\n"
        "a: Clock = SystemClock()\n"
        "b: Clock = FixedClock(datetime(2026, 1, 1, tzinfo=UTC))\n"
        "print(a.now(), b.now())\n"
    )
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--no-incremental", str(snippet)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_criterion_6_non_clock_is_rejected_by_mypy(tmp_path: Path) -> None:
    snippet = tmp_path / "not_clock.py"
    snippet.write_text("from nba_bot.clock import Clock\nc: Clock = object()\n")
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--no-incremental", str(snippet)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0


# Criterion 7
@pytest.mark.parametrize(
    ("iso", "expected"),
    [
        ("2026-11-28T03:30:00+00:00", date(2026, 11, 27)),
        ("2026-11-28T05:00:00+00:00", date(2026, 11, 28)),
        ("2026-07-01T03:30:00+00:00", date(2026, 6, 30)),
        # Just either side of midnight EST (05:00 UTC) and EDT (04:00 UTC)
        ("2026-11-28T04:59:59+00:00", date(2026, 11, 27)),
        ("2026-07-01T03:59:59+00:00", date(2026, 6, 30)),
        ("2026-07-01T04:00:00+00:00", date(2026, 7, 1)),
        # DST transitions: spring forward 2027-03-14, fall back 2026-11-01
        ("2027-03-14T04:59:59+00:00", date(2027, 3, 13)),
        ("2027-03-14T05:00:00+00:00", date(2027, 3, 14)),
        ("2026-11-01T03:59:59+00:00", date(2026, 10, 31)),
        ("2026-11-01T04:00:00+00:00", date(2026, 11, 1)),
        ("2026-11-02T04:59:59+00:00", date(2026, 11, 1)),
        ("2026-11-02T05:00:00+00:00", date(2026, 11, 2)),
    ],
)
def test_criterion_7_nba_date_eastern_conversion(iso: str, expected: date) -> None:
    assert nba_date(datetime.fromisoformat(iso), NY) == expected


def test_criterion_7_non_utc_input_is_converted_correctly() -> None:
    tokyo = datetime(2026, 11, 28, 12, 0, tzinfo=ZoneInfo("Asia/Tokyo"))  # 03:00 UTC
    assert nba_date(tokyo, NY) == date(2026, 11, 27)


def test_criterion_7_returns_plain_date() -> None:
    result = nba_date(datetime(2026, 11, 28, 12, tzinfo=UTC), NY)
    assert type(result) is date


# Criterion 8
@pytest.mark.parametrize(
    "day",
    [date(2026, 10, 1), date(2026, 12, 31), date(2027, 1, 1), date(2027, 9, 30)],
)
def test_criterion_8_season_2026_27(day: date) -> None:
    assert season_for(day) == "2026-27"


def test_criterion_8_before_october_is_previous_season() -> None:
    assert season_for(date(2026, 9, 30)) == "2025-26"


def test_criterion_8_century_rollover_suffix() -> None:
    assert season_for(date(2099, 10, 1)) == "2099-00"


def test_criterion_8_other_boundaries() -> None:
    assert season_for(date(2026, 9, 1)) == "2025-26"
    assert season_for(date(2029, 10, 1)) == "2029-30"
    assert season_for(date(2030, 1, 15)) == "2029-30"


# Criterion 9
def test_criterion_9_only_system_clock_reads_system_time() -> None:
    pattern = re.compile(r"datetime\.now\(|datetime\.utcnow\(|date\.today\(|time\.time\(")
    matches: list[tuple[str, int]] = []
    for path in sorted((ROOT / "nba_bot").rglob("*.py")):
        for lineno, line in enumerate(path.read_text().splitlines(), start=1):
            if pattern.search(line):
                matches.append((str(path.relative_to(ROOT)), lineno))
    assert len(matches) == 1, matches
    assert matches[0][0] == "nba_bot/clock.py"
    clock_lines = (ROOT / "nba_bot" / "clock.py").read_text().splitlines()
    # walk back from the match to the enclosing class
    idx = matches[0][1] - 1
    enclosing = next(line for line in reversed(clock_lines[: idx + 1]) if line.startswith("class "))
    assert enclosing.startswith("class SystemClock")


# Criterion 10 (ruff and mypy gates; pytest and coverage are the run that executes this file)
def test_criterion_10_ruff_and_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}{result.stderr}"
