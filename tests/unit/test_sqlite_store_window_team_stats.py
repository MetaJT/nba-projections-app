"""Unit tests for SqliteStore window query, back-to-back check, and team stats."""

import inspect
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nba_bot.domain import GameStatus, ScheduledGame, TeamSeasonStats
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

AT = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
T = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
TEAM = 1610612743


def _game(
    game_id: str = "0022600301",
    tipoff: datetime = T,
    status: GameStatus = GameStatus.SCHEDULED,
    game_date: date = date(2026, 11, 27),
    home: int = TEAM,
    away: int = 2,
) -> ScheduledGame:
    return ScheduledGame(game_id, "2026-27", game_date, tipoff, home, away, status)


def _stats(team_id: int, pace: float = 99.5, season: str = "2026-27") -> TeamSeasonStats:
    return TeamSeasonStats(team_id, season, 20, pace, 112.3, 110.1, 44.2, 25.3)


def _rows(store: SqliteStore, sql: str) -> list[tuple[object, ...]]:
    return store._conn.execute(sql).fetchall()


def test_team_stats_table_shape() -> None:
    store = SqliteStore(":memory:")
    info = _rows(store, "PRAGMA table_info(team_stats)")
    assert [(r[1], r[2], r[3], r[5]) for r in info] == [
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


def test_migration_3_applies_to_v2_database(tmp_path: Path) -> None:
    db = tmp_path / "v2.db"
    conn = sqlite3.connect(db)
    conn.executescript(f"BEGIN;{MIGRATIONS[0]}{MIGRATIONS[1]}PRAGMA user_version = 2;COMMIT;")
    conn.execute(
        "INSERT INTO games VALUES ('g1','2026-27','2026-11-27','2026-11-28T00:30:00+00:00',"
        "1,2,'scheduled','2026-11-28T01:00:00+00:00')"
    )
    conn.commit()
    conn.close()
    store = SqliteStore(db)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) >= 3
    assert store.get_game("g1") is not None
    assert _rows(store, "SELECT name FROM sqlite_master WHERE name = 'team_stats'")


def test_window_start_inclusive_end_exclusive() -> None:
    store = SqliteStore(":memory:")
    games = [
        _game("a", T),
        _game("b", T + timedelta(minutes=30)),
        _game("c", T + timedelta(hours=1)),
    ]
    store.upsert_games(games, AT)
    got = store.games_tipping_between(T, T + timedelta(hours=1))
    assert [g.game_id for g in got] == ["a", "b"]


def test_adjacent_windows_do_not_overlap() -> None:
    store = SqliteStore(":memory:")
    mid = T + timedelta(minutes=30)
    store.upsert_games([_game("a", mid)], AT)
    assert store.games_tipping_between(T, mid) == []
    assert [g.game_id for g in store.games_tipping_between(mid, T + timedelta(hours=1))] == ["a"]


def test_window_returns_every_status() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games(
        [_game(f"g{i}", T + timedelta(minutes=i), s) for i, s in enumerate(GameStatus)], AT
    )
    got = store.games_tipping_between(T, T + timedelta(hours=1))
    assert {g.status for g in got} == set(GameStatus)
    assert len(got) == len(GameStatus)


def test_window_order_ties_by_game_id() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games(
        [
            _game("0022600302", T + timedelta(minutes=10)),
            _game("0022600301", T + timedelta(minutes=10)),
            _game("0022600300", T),
        ],
        AT,
    )
    got = store.games_tipping_between(T, T + timedelta(hours=1))
    assert [g.game_id for g in got] == ["0022600300", "0022600301", "0022600302"]


def test_window_compares_instants_across_zones() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([_game("a", T + timedelta(minutes=30))], AT)
    ny = ZoneInfo("America/New_York")
    got = store.games_tipping_between(
        datetime(2026, 11, 27, 19, 0, tzinfo=ny), datetime(2026, 11, 27, 20, 0, tzinfo=ny)
    )
    assert [g.game_id for g in got] == ["a"]


def test_window_rejects_naive_datetimes() -> None:
    store = SqliteStore(":memory:")
    naive = datetime(2026, 11, 28, 0, 0)
    with pytest.raises(ValueError):
        store.games_tipping_between(naive, T)
    with pytest.raises(ValueError):
        store.games_tipping_between(T, naive)


def test_window_empty_store() -> None:
    assert SqliteStore(":memory:").games_tipping_between(T, T + timedelta(hours=1)) == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (GameStatus.SCHEDULED, True),
        (GameStatus.IN_PROGRESS, True),
        (GameStatus.FINAL, True),
        (GameStatus.POSTPONED, False),
    ],
)
def test_team_played_on_home_by_status(status: GameStatus, expected: bool) -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([_game(status=status)], AT)
    assert store.team_played_on(TEAM, date(2026, 11, 27)) is expected


def test_team_played_on_away_and_other_cases() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([_game(home=5, away=TEAM, status=GameStatus.FINAL)], AT)
    assert store.team_played_on(TEAM, date(2026, 11, 27)) is True
    assert store.team_played_on(TEAM, date(2026, 11, 26)) is False
    assert store.team_played_on(1610612744, date(2026, 11, 27)) is False


def test_team_played_on_postponed_plus_final_same_day() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games(
        [
            _game("a", status=GameStatus.POSTPONED),
            _game("b", status=GameStatus.FINAL, away=9),
        ],
        AT,
    )
    assert store.team_played_on(TEAM, date(2026, 11, 27)) is True


def test_save_and_read_team_stats() -> None:
    store = SqliteStore(":memory:")
    s1, s2 = _stats(1), _stats(2, pace=101.0)
    at = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
    store.save_team_stats([s1, s2], as_of=date(2026, 11, 28), at=at)
    rows = _rows(store, "SELECT as_of_date, saved_at FROM team_stats")
    assert rows == [("2026-11-28", "2026-11-28T14:00:00+00:00")] * 2
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {1: s1, 2: s2}


def test_save_team_stats_keeps_first_snapshot_of_day() -> None:
    store = SqliteStore(":memory:")
    s1, s2, s3 = _stats(1), _stats(2), _stats(3)
    day = date(2026, 11, 28)
    store.save_team_stats([s1, s2], day, datetime(2026, 11, 28, 14, 0, tzinfo=UTC))
    store.save_team_stats(
        [replace(s1, pace=50.0), s3], day, datetime(2026, 11, 28, 17, 0, tzinfo=UTC)
    )
    rows = _rows(store, "SELECT team_id, pace, saved_at FROM team_stats ORDER BY team_id")
    assert rows == [
        (1, 99.5, "2026-11-28T14:00:00+00:00"),
        (2, 99.5, "2026-11-28T14:00:00+00:00"),
        (3, 99.5, "2026-11-28T17:00:00+00:00"),
    ]


def test_save_team_stats_stores_utc_for_non_utc_at() -> None:
    store = SqliteStore(":memory:")
    at = datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    store.save_team_stats([_stats(1)], date(2026, 11, 28), at)
    assert _rows(store, "SELECT saved_at FROM team_stats") == [("2026-11-28T14:00:00+00:00",)]


def test_save_team_stats_is_one_transaction() -> None:
    store = SqliteStore(":memory:")
    bad = replace(_stats(2), season=None)  # type: ignore[arg-type]
    with pytest.raises(StoreError):
        store.save_team_stats([_stats(1), bad], date(2026, 11, 28), AT)
    assert _rows(store, "SELECT * FROM team_stats") == []
    assert not store._conn.in_transaction


def test_team_stats_as_of_picks_latest_not_after() -> None:
    store = SqliteStore(":memory:")
    for day, pace in [(20, 90.0), (25, 95.0), (28, 100.0)]:
        store.save_team_stats([_stats(1, pace)], date(2026, 11, day), AT)
    assert store.team_stats_as_of("2026-27", date(2026, 11, 26))[1].pace == 95.0
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28))[1].pace == 100.0
    assert store.team_stats_as_of("2026-27", date(2026, 11, 19)) == {}


def test_team_stats_as_of_is_per_season() -> None:
    store = SqliteStore(":memory:")
    store.save_team_stats([_stats(1, season="2025-26")], date(2026, 4, 1), AT)
    assert store.team_stats_as_of("2026-27", date(2026, 11, 28)) == {}
    store.save_team_stats([_stats(2)], date(2026, 11, 20), AT)
    assert list(store.team_stats_as_of("2026-27", date(2026, 11, 28))) == [2]


def test_store_protocol_new_methods() -> None:
    _store: Store = SqliteStore(":memory:")
    # mypy checks that SqliteStore conforms to Store; nothing to assert at runtime.
    expected = {
        "games_tipping_between": ["start_utc", "end_utc"],
        "team_played_on": ["team_id", "game_date"],
        "save_team_stats": ["stats", "as_of", "at"],
        "team_stats_as_of": ["season", "on_or_before"],
    }
    for name, params in expected.items():
        assert list(inspect.signature(getattr(Store, name)).parameters)[1:] == params
    public = [n for n in vars(Store) if not n.startswith("_")]
    sixteen = {
        "upsert_teams", "get_team", "upsert_players", "get_player", "upsert_games",
        "get_game", "games_tipping_between", "games_on", "team_played_on",
        "upsert_player_game_logs", "player_logs_before", "get_game_log",
        "save_team_stats", "team_stats_as_of", "last_fetched", "mark_fetched",
    }  # fmt: skip
    assert sixteen <= set(public)
