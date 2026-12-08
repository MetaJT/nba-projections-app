"""Validator tests for ticket core/06 (store games and player game logs).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; stored text is read through a separate sqlite3 connection.
"""

from __future__ import annotations

import hashlib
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

import pytest

from nba_bot.domain import GameStatus, PlayerGameLog, ScheduledGame, Team
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 11, 28, 0, 30, tzinfo=UTC)
LATER = datetime(2026, 11, 29, 6, 0, tzinfo=UTC)
PID = 203999

# (name, type, notnull, pk) per section 3.2
GAMES_COLUMNS = [
    ("game_id", "TEXT", 0, 1),
    ("season", "TEXT", 1, 0),
    ("game_date", "TEXT", 1, 0),
    ("tipoff_utc", "TEXT", 1, 0),
    ("home_team_id", "INTEGER", 1, 0),
    ("away_team_id", "INTEGER", 1, 0),
    ("status", "TEXT", 1, 0),
    ("updated_at", "TEXT", 1, 0),
]
_INT_STATS = [
    "pts", "reb", "ast", "oreb", "dreb", "fgm", "fga", "fg3m", "fg3a",
    "ftm", "fta", "stl", "blk", "tov", "pf", "plus_minus",
]  # fmt: skip
LOGS_COLUMNS: list[tuple[str, str, int]] = [
    ("game_id", "TEXT", 1),
    ("player_id", "INTEGER", 1),
    ("team_id", "INTEGER", 1),
    ("opponent_team_id", "INTEGER", 1),
    ("season", "TEXT", 1),
    ("game_date", "TEXT", 1),
    ("is_home", "INTEGER", 1),
    ("minutes", "REAL", 1),
    *[(n, "INTEGER", 1) for n in _INT_STATS],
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
    game_date: date = date(2026, 11, 27),
    status: GameStatus = GameStatus.SCHEDULED,
) -> ScheduledGame:
    return ScheduledGame(
        game_id=game_id,
        season="2026-27",
        game_date=game_date,
        tipoff_utc=datetime(2026, 11, 28, 0, 30, tzinfo=UTC),
        home_team_id=1610612743,
        away_team_id=1610612738,
        status=status,
    )


def _log(
    game_id: str = "0022600301",
    player_id: int = PID,
    game_date: date = date(2026, 11, 27),
    season: str = "2026-27",
    minutes: float = 34.5,
    is_home: bool = True,
    pts: int = 25,
) -> PlayerGameLog:
    return PlayerGameLog(
        game_id=game_id,
        player_id=player_id,
        team_id=1610612743,
        opponent_team_id=1610612738,
        season=season,
        game_date=game_date,
        is_home=is_home,
        minutes=minutes,
        pts=pts,
        reb=11,
        ast=9,
        oreb=2,
        dreb=9,
        fgm=9,
        fga=17,
        fg3m=2,
        fg3a=5,
        ftm=5,
        fta=6,
        stl=1,
        blk=0,
        tov=3,
        pf=2,
        plus_minus=-4,
    )


# ---- criterion 1 ----


def test_criterion_1_games_and_logs_tables_and_columns(db: Path) -> None:
    SqliteStore(db).close()
    games = _query(db, "PRAGMA table_info(games)")
    assert [(r[1], r[2].upper(), r[3] if r[5] == 0 else 0, r[5]) for r in games] == GAMES_COLUMNS
    logs = _query(db, "PRAGMA table_info(player_game_logs)")
    assert [(r[1], r[2].upper(), r[3]) for r in logs] == LOGS_COLUMNS
    pk = sorted((r[5], r[1]) for r in logs if r[5] > 0)
    assert pk == [(1, "game_id"), (2, "player_id")]


def test_criterion_1_memory_store_has_tables_and_indexes() -> None:
    store = SqliteStore(":memory:")
    conn = store._conn  # a :memory: database cannot be opened by a second connection
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"games", "player_game_logs"} <= names
    indexes: set[tuple[str, tuple[str, ...]]] = set()
    for table, index_name in conn.execute(
        "SELECT tbl_name, name FROM sqlite_master WHERE type='index' "
        "AND tbl_name IN ('games', 'player_game_logs') AND sql IS NOT NULL"
    ).fetchall():
        cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({index_name})"))
        indexes.add((table, cols))
    assert {
        ("games", ("tipoff_utc",)),
        ("games", ("game_date",)),
        ("player_game_logs", ("player_id", "game_date")),
    } <= indexes
    store.close()


def test_criterion_1_indexes_exist_on_required_columns(db: Path) -> None:
    SqliteStore(db).close()

    def index_cols(table: str) -> set[tuple[str, ...]]:
        out: set[tuple[str, ...]] = set()
        for row in _query(db, f"PRAGMA index_list({table})"):
            cols = tuple(r[2] for r in _query(db, f"PRAGMA index_info({row[1]})"))
            out.add(cols)
        return out

    assert ("tipoff_utc",) in index_cols("games")
    assert ("game_date",) in index_cols("games")
    assert ("player_id", "game_date") in index_cols("player_game_logs")


# ---- criterion 2 ----


def test_criterion_2_migration_2_applies_on_top_of_ticket_05_database(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(MIGRATIONS[0])
    conn.execute("INSERT INTO teams VALUES (1610612743, 'DEN', 'Denver Nuggets')")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    assert len(MIGRATIONS) >= 2

    store = SqliteStore(db)
    assert store.get_team(1610612743) == Team(1610612743, "DEN", "Denver Nuggets")
    store.upsert_games([_game()], AT)
    store.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    names = {r[0] for r in _query(db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"games", "player_game_logs"} <= names
    assert _query(db, "SELECT count(*) FROM teams") == [(1,)]


def test_criterion_2_reopen_after_upgrade_preserves_data(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game()], AT)
    store.upsert_player_game_logs([_log()])
    store.close()
    again = SqliteStore(db)
    assert again.get_game("0022600301") == _game()
    assert again.get_game_log("0022600301", PID) == _log()
    again.close()


# SHA-256 of MIGRATIONS[0] (UTF-8) exactly as merged in ticket core/05, commit ca02b2d
# (nba_bot/storage/migrations.py). Migrations are append-only, so this never changes.
MIGRATION_1_SHA256 = "7220835e45a82b1f1130b7c926da8848097b710b6e7d42a471b5d21baebc7871"


def test_criterion_2_migration_1_text_is_not_edited() -> None:
    assert hashlib.sha256(MIGRATIONS[0].encode()).hexdigest() == MIGRATION_1_SHA256


# ---- criterion 3 ----


def test_criterion_3_game_roundtrip_and_stored_text(db: Path) -> None:
    store = SqliteStore(db)
    g = _game()
    store.upsert_games([g], AT)
    got = store.get_game("0022600301")
    assert got == g
    assert got is not None
    assert got.tipoff_utc.utcoffset() == timedelta(0)
    assert isinstance(got.status, GameStatus)
    assert store.get_game("missing") is None
    store.close()
    row = _query(db, "SELECT tipoff_utc, game_date, status FROM games")
    assert row == [("2026-11-28T00:30:00+00:00", "2026-11-27", "scheduled")]


def test_criterion_3_non_utc_tipoff_is_stored_as_utc(db: Path) -> None:
    from zoneinfo import ZoneInfo

    store = SqliteStore(db)
    local = datetime(2026, 11, 27, 19, 30, tzinfo=ZoneInfo("America/New_York"))
    store.upsert_games([replace(_game(), tipoff_utc=local)], AT)
    got = store.get_game("0022600301")
    assert got is not None
    assert got.tipoff_utc == local
    assert got.tipoff_utc.utcoffset() == timedelta(0)
    store.close()
    assert _query(db, "SELECT tipoff_utc FROM games") == [("2026-11-28T00:30:00+00:00",)]


# ---- criterion 4 ----


def test_criterion_4_game_upsert_updates_status_and_updated_at(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game()], AT)
    store.upsert_games([_game(status=GameStatus.FINAL)], LATER)
    got = store.get_game("0022600301")
    assert got is not None
    assert got.status is GameStatus.FINAL
    store.close()
    assert _query(db, "SELECT status, updated_at FROM games") == [
        ("final", "2026-11-29T06:00:00+00:00")
    ]


def test_criterion_4_first_write_stores_at_as_updated_at(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game()], AT)
    store.close()
    assert _query(db, "SELECT updated_at FROM games") == [("2026-11-28T00:30:00+00:00",)]


def test_criterion_4_batch_mixes_new_and_existing(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game("A")], AT)
    store.upsert_games([_game("A", status=GameStatus.IN_PROGRESS), _game("B")], LATER)
    store.close()
    assert _query(db, "SELECT game_id, status FROM games ORDER BY game_id") == [
        ("A", "in_progress"),
        ("B", "scheduled"),
    ]


# ---- criterion 5 ----


def test_criterion_5_games_on_returns_every_status_for_date(db: Path) -> None:
    store = SqliteStore(db)
    a = _game("A", date(2026, 11, 27), GameStatus.SCHEDULED)
    b = _game("B", date(2026, 11, 27), GameStatus.POSTPONED)
    c = _game("C", date(2026, 11, 28), GameStatus.SCHEDULED)
    store.upsert_games([a, b, c], AT)
    assert set(store.games_on(date(2026, 11, 27))) == {a, b}
    assert len(store.games_on(date(2026, 11, 27))) == 2
    assert store.games_on(date(2026, 11, 26)) == []
    store.close()


def test_criterion_5_games_on_includes_in_progress_and_final(db: Path) -> None:
    store = SqliteStore(db)
    gs = [
        _game("A", status=GameStatus.IN_PROGRESS),
        _game("B", status=GameStatus.FINAL),
    ]
    store.upsert_games(gs, AT)
    assert set(store.games_on(date(2026, 11, 27))) == set(gs)
    store.close()


# ---- criterion 6 ----


def test_criterion_6_log_roundtrip_bool_and_stored_int(db: Path) -> None:
    store = SqliteStore(db)
    log = _log(is_home=True, minutes=34.5)
    store.upsert_player_game_logs([log])
    got = store.get_game_log(log.game_id, log.player_id)
    assert got == log
    assert got is not None
    assert type(got.is_home) is bool
    assert store.get_game_log("nope", 1) is None
    assert store.get_game_log(log.game_id, 1) is None
    store.close()
    rows = _query(db, "SELECT is_home, minutes, game_date FROM player_game_logs")
    assert rows == [(1, 34.5, "2026-11-27")]
    assert isinstance(rows[0][0], int)


def test_criterion_6_away_log_stored_as_zero_and_reads_false(db: Path) -> None:
    store = SqliteStore(db)
    log = _log(is_home=False)
    store.upsert_player_game_logs([log])
    got = store.get_game_log(log.game_id, log.player_id)
    assert got is not None
    assert got.is_home is False
    store.close()
    assert _query(db, "SELECT is_home FROM player_game_logs") == [(0,)]


def test_criterion_6_negative_plus_minus_roundtrips(db: Path) -> None:
    store = SqliteStore(db)
    log = replace(_log(), plus_minus=-17)
    store.upsert_player_game_logs([log])
    assert store.get_game_log(log.game_id, log.player_id) == log
    store.close()


# ---- criterion 7 ----


def test_criterion_7_log_upsert_updates_pts_single_row(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_player_game_logs([_log(pts=25)])
    store.upsert_player_game_logs([_log(pts=31)])
    got = store.get_game_log("0022600301", PID)
    assert got is not None
    assert got.pts == 31
    store.close()
    assert _query(db, "SELECT count(*), max(pts) FROM player_game_logs") == [(1, 31)]


def test_criterion_7_same_game_different_player_is_separate_row(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_player_game_logs([_log(player_id=1), _log(player_id=2)])
    store.close()
    assert _query(db, "SELECT count(*) FROM player_game_logs") == [(2,)]


# ---- criterion 8 ----


def _seed_window(store: SqliteStore) -> None:
    store.upsert_player_game_logs(
        [
            _log("G20", PID, date(2026, 11, 20)),
            _log("G22", PID, date(2026, 11, 22)),
            _log("G24", PID, date(2026, 11, 24), minutes=0.0),
            _log("G25", PID, date(2026, 11, 25)),
            _log("G27", PID, date(2026, 11, 27)),
            _log("G25P", PID, date(2025, 4, 1), season="2025-26"),
            _log("G22X", 7, date(2026, 11, 22)),
            _log("G24X", 7, date(2026, 11, 24)),
        ]
    )


def test_criterion_8_player_logs_before_strict_season_filtered_newest_first(db: Path) -> None:
    store = SqliteStore(db)
    _seed_window(store)
    got = store.player_logs_before(PID, "2026-27", date(2026, 11, 25))
    assert [g.game_date for g in got] == [
        date(2026, 11, 24),
        date(2026, 11, 22),
        date(2026, 11, 20),
    ]
    assert all(g.player_id == PID and g.season == "2026-27" for g in got)
    assert got[0].minutes == 0.0  # zero-minute log is included
    store.close()


def test_criterion_8_before_is_strict_exclusive_boundary(db: Path) -> None:
    store = SqliteStore(db)
    _seed_window(store)
    on_boundary = store.player_logs_before(PID, "2026-27", date(2026, 11, 20))
    assert on_boundary == []
    day_after = store.player_logs_before(PID, "2026-27", date(2026, 11, 21))
    assert [g.game_date for g in day_after] == [date(2026, 11, 20)]
    store.close()


def test_criterion_8_season_filter_excludes_other_season(db: Path) -> None:
    store = SqliteStore(db)
    _seed_window(store)
    old = store.player_logs_before(PID, "2025-26", date(2027, 1, 1))
    assert [g.game_id for g in old] == ["G25P"]
    new = store.player_logs_before(PID, "2026-27", date(2027, 1, 1))
    assert len(new) == 5
    assert [g.game_date for g in new] == sorted((g.game_date for g in new), reverse=True)
    store.close()


def test_criterion_8_same_date_ties_are_deterministic_and_complete(db: Path) -> None:
    store = SqliteStore(db)
    d = date(2026, 11, 22)
    store.upsert_player_game_logs(
        [
            _log("T3", PID, d),
            _log("T1", PID, d),
            _log("T2", PID, d),
            _log("E", PID, date(2026, 11, 20)),
        ]
    )
    first = store.player_logs_before(PID, "2026-27", date(2026, 11, 23))
    second = store.player_logs_before(PID, "2026-27", date(2026, 11, 23))
    assert first == second
    assert {g.game_id for g in first[:3]} == {"T1", "T2", "T3"}
    assert first[3].game_id == "E"
    store.close()


def test_criterion_8_returns_full_log_fields(db: Path) -> None:
    store = SqliteStore(db)
    log = _log("G1", PID, date(2026, 11, 20))
    store.upsert_player_game_logs([log])
    assert store.player_logs_before(PID, "2026-27", date(2026, 11, 21)) == [log]
    store.close()


# ---- criterion 9 ----


def test_criterion_9_no_logs_returns_empty_list(db: Path) -> None:
    store = SqliteStore(db)
    assert store.player_logs_before(PID, "2026-27", date(2026, 11, 25)) == []
    store.upsert_player_game_logs([_log(player_id=1)])
    assert store.player_logs_before(PID, "2026-27", date(2026, 11, 25)) == []
    store.close()


# ---- criterion 10 ----


def test_criterion_10_store_protocol_declares_six_new_methods() -> None:
    # exact parameter and return types from design section 4.4
    expected: dict[str, dict[str, Any]] = {
        "upsert_games": {"games": Sequence[ScheduledGame], "at": datetime, "return": type(None)},
        "get_game": {"game_id": str, "return": ScheduledGame | None},
        "games_on": {"game_date": date, "return": list[ScheduledGame]},
        "upsert_player_game_logs": {"logs": Sequence[PlayerGameLog], "return": type(None)},
        "player_logs_before": {
            "player_id": int,
            "season": str,
            "before": date,
            "return": list[PlayerGameLog],
        },
        "get_game_log": {"game_id": str, "player_id": int, "return": PlayerGameLog | None},
    }
    for name, hints in expected.items():
        assert typing.get_type_hints(getattr(Store, name)) == hints, name
        assert list(inspect.signature(getattr(Store, name)).parameters) == [
            "self",
            *[k for k in hints if k != "return"],
        ], name
    for name in (
        "upsert_teams", "get_team", "upsert_players", "get_player", "last_fetched", "mark_fetched"
    ):  # fmt: skip
        assert hasattr(Store, name)  # ticket-05 methods are still there

    store: Store = SqliteStore(":memory:")  # mypy strict checks conformance in CI
    store.upsert_games([_game()], AT)
    assert store.get_game("0022600301") == _game()


# ---- criterion 11 ----


def test_criterion_11_lint_format_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}\n{result.stderr}"


# ---- design 4.4: one Store call is one transaction ----


def _bad_game(game_id: str) -> ScheduledGame:
    bad: Any = None  # violates games.season NOT NULL
    return replace(_game(game_id), season=bad)


def _bad_log(game_id: str, player_id: int = PID) -> PlayerGameLog:
    bad: Any = None  # violates player_game_logs.team_id NOT NULL
    return replace(_log(game_id, player_id), team_id=bad)


def test_design_4_4_game_batch_with_bad_later_row_is_atomic(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_games([_game("A")], AT)
    with pytest.raises(StoreError):
        store.upsert_games([_game("B"), _bad_game("C")], LATER)
    with pytest.raises(StoreError):
        store.upsert_games([_game("A", status=GameStatus.FINAL), _bad_game("D")], LATER)
    assert _query(db, "SELECT game_id, status, updated_at FROM games") == [
        ("A", "scheduled", "2026-11-28T00:30:00+00:00")
    ]
    store.upsert_games([_game("B")], LATER)  # still usable
    assert store.get_game("B") == _game("B")
    store.close()


def test_design_4_4_log_batch_with_bad_later_row_is_atomic(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_player_game_logs([_log("A", pts=10)])
    with pytest.raises(StoreError):
        store.upsert_player_game_logs([_log("B"), _bad_log("C")])
    with pytest.raises(StoreError):
        store.upsert_player_game_logs([_log("A", pts=99), _bad_log("D")])
    assert _query(db, "SELECT game_id, pts FROM player_game_logs") == [("A", 10)]
    store.upsert_player_game_logs([_log("B")])  # still usable
    assert store.get_game_log("B", PID) == _log("B")
    store.close()
