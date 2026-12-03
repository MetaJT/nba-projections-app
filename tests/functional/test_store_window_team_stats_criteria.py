"""Validator tests for ticket core/07 (window query, back-to-back check, team stats).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; stored text is read through a separate sqlite3 connection.
"""

from __future__ import annotations

import inspect
import sqlite3
import subprocess
import sys
import typing
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nba_bot.domain import GameStatus, ScheduledGame, TeamSeasonStats
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
T = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
DEN = 1610612743
BOS = 1610612738
LAL = 1610612747

TEAM_STATS_COLUMNS = [
    ("season", "TEXT", 1, 1),
    ("team_id", "INTEGER", 1, 2),
    ("as_of_date", "TEXT", 1, 3),
    ("games_played", "INTEGER", 1, 0),
    ("pace", "REAL", 1, 0),
    ("def_rating", "REAL", 1, 0),
    ("opp_pts_per100", "REAL", 1, 0),
    ("opp_reb_per100", "REAL", 1, 0),
    ("opp_ast_per100", "REAL", 1, 0),
    ("saved_at", "TEXT", 1, 0),
]


def _query(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "bot.db"


def _game(
    game_id: str = "0022600301",
    tipoff: datetime = T,
    status: GameStatus = GameStatus.SCHEDULED,
    game_date: date = date(2026, 11, 27),
    home: int = DEN,
    away: int = BOS,
) -> ScheduledGame:
    return ScheduledGame(
        game_id=game_id,
        season="2026-27",
        game_date=game_date,
        tipoff_utc=tipoff,
        home_team_id=home,
        away_team_id=away,
        status=status,
    )


def _stats(
    team_id: int, season: str = "2026-27", pace: float = 99.5, gp: int = 20
) -> TeamSeasonStats:
    return TeamSeasonStats(
        team_id=team_id,
        season=season,
        games_played=gp,
        pace=pace,
        def_rating=112.3,
        opp_pts_per100=110.1,
        opp_reb_per100=44.2,
        opp_ast_per100=25.3,
    )


def _ids(games: list[ScheduledGame]) -> list[str]:
    return [g.game_id for g in games]


# ---- criterion 1 ----


def test_criterion_1_team_stats_table_shape() -> None:
    store = SqliteStore(":memory:")
    conn: Any = store._conn
    rows = conn.execute("SELECT name FROM sqlite_master WHERE name='team_stats'").fetchall()
    assert len(rows) == 1
    info = conn.execute("PRAGMA table_info(team_stats)").fetchall()
    assert [(r[1], r[2], r[3], r[5]) for r in info] == TEAM_STATS_COLUMNS
    store.close()


# ---- criterion 2 ----


def test_criterion_2_migration_3_applies_on_top_of_version_2_db(db: Path) -> None:
    assert len(MIGRATIONS) >= 3
    conn = sqlite3.connect(db)
    for migration in MIGRATIONS[:2]:
        conn.executescript(migration)
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    store = SqliteStore(db)
    store.upsert_games([_game()], AT)
    store.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    names = {r[0] for r in _query(db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "team_stats" in names
    # Reopen: nothing re-runs, data kept.
    store = SqliteStore(db)
    assert store.get_game("0022600301") == _game()
    store.close()


def test_criterion_2_migration_3_with_game_present_before_open(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(MIGRATIONS[0])
    conn.executescript(MIGRATIONS[1])
    conn.execute(
        "INSERT INTO games VALUES ('0022600301','2026-27','2026-11-27',"
        "'2026-11-28T00:00:00+00:00',?,?,'scheduled','2026-11-27T12:00:00+00:00')",
        (DEN, BOS),
    )
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    store = SqliteStore(db)
    assert store.get_game("0022600301") == _game()
    store.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    assert _query(db, "SELECT count(*) FROM team_stats") == [(0,)]


# ---- criteria 3 to 9: games_tipping_between ----


def test_criterion_3_start_inclusive_end_exclusive(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games(
        [
            _game("A", T),
            _game("B", T + timedelta(minutes=30)),
            _game("C", T + timedelta(hours=1)),
        ],
        AT,
    )
    assert _ids(store.games_tipping_between(T, T + timedelta(hours=1))) == ["A", "B"]
    store.close()


def test_criterion_4_adjacent_windows_return_boundary_game_once(db: Path) -> None:
    store = SqliteStore(db)
    mid = T + timedelta(minutes=30)
    store.upsert_games([_game("A", mid)], AT)
    first = store.games_tipping_between(T, mid)
    second = store.games_tipping_between(mid, T + timedelta(minutes=60))
    assert first == []
    assert _ids(second) == ["A"]
    store.close()


def test_criterion_5_all_statuses_returned(db: Path) -> None:
    store = SqliteStore(db)
    games = [
        _game("A", T, GameStatus.SCHEDULED),
        _game("B", T + timedelta(minutes=5), GameStatus.IN_PROGRESS),
        _game("C", T + timedelta(minutes=10), GameStatus.FINAL),
        _game("D", T + timedelta(minutes=15), GameStatus.POSTPONED),
    ]
    store.upsert_games(games, AT)
    assert store.games_tipping_between(T, T + timedelta(hours=1)) == games
    store.close()


def test_criterion_6_ordered_by_tipoff_then_game_id(db: Path) -> None:
    store = SqliteStore(db)
    later = T + timedelta(minutes=30)
    store.upsert_games(
        [_game("0022600302", later), _game("0022600301", later), _game("0022600300", T)], AT
    )
    result = store.games_tipping_between(T, T + timedelta(hours=1))
    assert _ids(result) == ["0022600300", "0022600301", "0022600302"]
    store.close()


def test_criterion_7_other_timezone_compared_as_instant(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game("A", datetime(2026, 11, 28, 0, 30, tzinfo=UTC))], AT)
    ny = ZoneInfo("America/New_York")
    got = store.games_tipping_between(
        datetime(2026, 11, 27, 19, 0, tzinfo=ny), datetime(2026, 11, 27, 20, 0, tzinfo=ny)
    )
    assert _ids(got) == ["A"]
    # Same instant window shifted off the game does not match.
    none = store.games_tipping_between(
        datetime(2026, 11, 27, 20, 0, tzinfo=ny), datetime(2026, 11, 27, 21, 0, tzinfo=ny)
    )
    assert none == []
    store.close()


def test_criterion_7_stored_in_other_offset_still_compared_as_instant(db: Path) -> None:
    store = SqliteStore(db)
    # 2026-11-27 19:30 -05:00 == 2026-11-28 00:30 UTC
    est = ZoneInfo("America/New_York")
    store.upsert_games([_game("A", datetime(2026, 11, 27, 19, 30, tzinfo=est))], AT)
    assert _ids(store.games_tipping_between(T, T + timedelta(hours=1))) == ["A"]
    store.close()


def test_criterion_8_naive_arguments_raise_value_error(db: Path) -> None:
    store = SqliteStore(db)
    naive = datetime(2026, 11, 28, 0, 0)
    aware = T + timedelta(hours=1)
    with pytest.raises(ValueError):
        store.games_tipping_between(naive, aware)
    with pytest.raises(ValueError):
        store.games_tipping_between(T, naive)
    store.close()


def test_criterion_9_empty_store_returns_empty_list(db: Path) -> None:
    store = SqliteStore(db)
    assert store.games_tipping_between(T, T + timedelta(days=1)) == []
    store.close()


# ---- criteria 10 to 12: team_played_on ----


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (GameStatus.SCHEDULED, True),
        (GameStatus.IN_PROGRESS, True),
        (GameStatus.FINAL, True),
        (GameStatus.POSTPONED, False),
    ],
)
def test_criterion_10_home_team_by_status(db: Path, status: GameStatus, expected: bool) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game(status=status)], AT)
    assert store.team_played_on(DEN, date(2026, 11, 27)) is expected
    store.close()


def test_criterion_11_away_team_and_other_dates_and_teams(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game(status=GameStatus.FINAL, home=BOS, away=DEN)], AT)
    assert store.team_played_on(DEN, date(2026, 11, 27)) is True
    assert store.team_played_on(DEN, date(2026, 11, 26)) is False
    assert store.team_played_on(1610612744, date(2026, 11, 27)) is False
    store.close()


def test_criterion_12_postponed_and_final_same_date_is_true(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games(
        [
            _game("A", status=GameStatus.POSTPONED),
            _game("B", status=GameStatus.FINAL, home=LAL, away=DEN),
        ],
        AT,
    )
    assert store.team_played_on(DEN, date(2026, 11, 27)) is True
    store.close()


# ---- criteria 13 to 16: team stats ----


def test_criterion_13_save_and_read_back_two_teams(db: Path) -> None:
    store = SqliteStore(db)
    s1, s2 = _stats(DEN), _stats(BOS, pace=101.0)
    at = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
    store.save_team_stats([s1, s2], as_of=date(2026, 11, 28), at=at)
    rows = _query(db, "SELECT team_id, as_of_date, saved_at FROM team_stats ORDER BY team_id")
    assert rows == [
        (BOS, "2026-11-28", "2026-11-28T14:00:00+00:00"),
        (DEN, "2026-11-28", "2026-11-28T14:00:00+00:00"),
    ]
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {DEN: s1, BOS: s2}
    store.close()


def test_criterion_14_rerun_keeps_first_snapshot_and_inserts_new_team(db: Path) -> None:
    store = SqliteStore(db)
    s1, s2, s3 = _stats(DEN), _stats(BOS), _stats(LAL)
    d = date(2026, 11, 28)
    store.save_team_stats([s1, s2], as_of=d, at=datetime(2026, 11, 28, 14, 0, tzinfo=UTC))
    store.save_team_stats(
        [replace(s1, pace=120.0), s3], as_of=d, at=datetime(2026, 11, 28, 17, 0, tzinfo=UTC)
    )
    den = _query(db, "SELECT pace, saved_at FROM team_stats WHERE team_id=?", (DEN,))
    assert den == [(99.5, "2026-11-28T14:00:00+00:00")]
    lal = _query(db, "SELECT saved_at FROM team_stats WHERE team_id=?", (LAL,))
    assert lal == [("2026-11-28T17:00:00+00:00",)]
    assert _query(db, "SELECT count(*) FROM team_stats") == [(3,)]
    assert store.team_stats_as_of("2026-27", d)[DEN] == s1
    store.close()


def test_criterion_14_identical_rerun_does_not_raise_or_change_rows(db: Path) -> None:
    store = SqliteStore(db)
    d = date(2026, 11, 28)
    store.save_team_stats([_stats(DEN)], d, datetime(2026, 11, 28, 14, 0, tzinfo=UTC))
    before = _query(db, "SELECT * FROM team_stats")
    store.save_team_stats([_stats(DEN)], d, datetime(2026, 11, 28, 17, 0, tzinfo=UTC))
    assert _query(db, "SELECT * FROM team_stats") == before
    store.close()


def test_criterion_15_latest_snapshot_on_or_before(db: Path) -> None:
    store = SqliteStore(db)
    snaps = {
        date(2026, 11, 20): _stats(DEN, pace=98.0, gp=15),
        date(2026, 11, 25): _stats(DEN, pace=99.0, gp=18),
        date(2026, 11, 28): _stats(DEN, pace=100.0, gp=20),
    }
    for d, s in snaps.items():
        store.save_team_stats([s], d, datetime(d.year, d.month, d.day, 14, tzinfo=UTC))
    assert store.team_stats_as_of("2026-27", date(2026, 11, 26)) == {DEN: snaps[date(2026, 11, 25)]}
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {DEN: snaps[date(2026, 11, 28)]}
    assert store.team_stats_as_of("2026-27", date(2026, 11, 25)) == {DEN: snaps[date(2026, 11, 25)]}
    assert store.team_stats_as_of("2026-27", date(2026, 11, 19)) == {}
    store.close()


def test_criterion_15_reproducible_after_later_snapshot_added(db: Path) -> None:
    store = SqliteStore(db)
    old = _stats(DEN, pace=98.0)
    store.save_team_stats([old], date(2026, 11, 20), datetime(2026, 11, 20, 14, tzinfo=UTC))
    first = store.team_stats_as_of("2026-27", date(2026, 11, 24))
    store.save_team_stats(
        [_stats(DEN, pace=105.0)], date(2026, 11, 28), datetime(2026, 11, 28, 14, tzinfo=UTC)
    )
    assert store.team_stats_as_of("2026-27", date(2026, 11, 24)) == first == {DEN: old}
    store.close()


def test_criterion_15_each_team_gets_its_own_latest(db: Path) -> None:
    store = SqliteStore(db)
    a, b = _stats(DEN, pace=98.0), _stats(BOS, pace=97.0)
    store.save_team_stats([a, b], date(2026, 11, 20), datetime(2026, 11, 20, 14, tzinfo=UTC))
    a2 = _stats(DEN, pace=99.0)
    store.save_team_stats([a2], date(2026, 11, 25), datetime(2026, 11, 25, 14, tzinfo=UTC))
    assert store.team_stats_as_of("2026-27", date(2026, 11, 26)) == {DEN: a2, BOS: b}
    store.close()


def test_criterion_16_other_season_is_excluded(db: Path) -> None:
    store = SqliteStore(db)
    d = date(2026, 11, 28)
    at = datetime(2026, 11, 28, 14, tzinfo=UTC)
    store.save_team_stats([_stats(DEN, season="2025-26")], date(2026, 4, 1), at)
    assert store.team_stats_as_of("2026-27", d) == {}
    new = _stats(BOS)
    store.save_team_stats([new], d, at)
    assert store.team_stats_as_of("2026-27", d) == {BOS: new}
    store.close()


def test_criterion_16_empty_store_returns_empty_dict(db: Path) -> None:
    store = SqliteStore(db)
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {}
    store.close()


# ---- criterion 17 ----


def test_criterion_17_store_declares_four_methods_with_design_signatures() -> None:
    # exact parameter and return types from design section 4.4
    expected: dict[str, dict[str, Any]] = {
        "games_tipping_between": {
            "start_utc": datetime,
            "end_utc": datetime,
            "return": list[ScheduledGame],
        },
        "team_played_on": {"team_id": int, "game_date": date, "return": bool},
        "save_team_stats": {
            "stats": Sequence[TeamSeasonStats],
            "as_of": date,
            "at": datetime,
            "return": type(None),
        },
        "team_stats_as_of": {
            "season": str,
            "on_or_before": date,
            "return": dict[int, TeamSeasonStats],
        },
    }
    for name, hints in expected.items():
        assert typing.get_type_hints(getattr(Store, name)) == hints, name
        assert list(inspect.signature(getattr(Store, name)).parameters) == [
            "self",
            *[k for k in hints if k != "return"],
        ], name
    for name in (
        "upsert_teams", "get_team", "upsert_players", "get_player", "last_fetched",
        "mark_fetched", "upsert_games", "get_game", "games_on", "upsert_player_game_logs",
        "player_logs_before", "get_game_log",
    ):  # fmt: skip
        assert hasattr(Store, name)

    store: Store = SqliteStore(":memory:")  # mypy strict checks conformance in CI
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {}


# ---- criterion 18 ----


def test_criterion_18_lint_format_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}\n{result.stderr}"


# ---- design 4.4: one Store call is one transaction ----


def test_design_4_4_save_team_stats_with_bad_later_row_is_atomic(db: Path) -> None:
    store = SqliteStore(db)
    d = date(2026, 11, 28)
    at = datetime(2026, 11, 28, 14, tzinfo=UTC)
    store.save_team_stats([_stats(DEN)], d, at)
    bad_pace: Any = None  # violates team_stats.pace NOT NULL
    with pytest.raises(StoreError):
        store.save_team_stats([_stats(BOS), replace(_stats(LAL), pace=bad_pace)], d, at)
    assert _query(db, "SELECT team_id FROM team_stats") == [(DEN,)]
    store.save_team_stats([_stats(BOS)], d, at)  # still usable
    assert _query(db, "SELECT count(*) FROM team_stats") == [(2,)]
    store.close()
