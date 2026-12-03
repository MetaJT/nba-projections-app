"""Unit tests for SqliteStore games and player game log methods."""

import inspect
import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from nba_bot.domain import GameStatus, PlayerGameLog, ScheduledGame, Team
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

AT = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
GAME = ScheduledGame(
    "0022600301",
    "2026-27",
    date(2026, 11, 27),
    datetime(2026, 11, 28, 0, 30, tzinfo=UTC),
    1,
    2,
    GameStatus.SCHEDULED,
)


def _log(
    game_id: str = "g1",
    player_id: int = 203999,
    day: date = date(2026, 11, 20),
    season: str = "2026-27",
    minutes: float = 34.5,
    pts: int = 20,
) -> PlayerGameLog:
    return PlayerGameLog(
        game_id,
        player_id,
        1,
        2,
        season,
        day,
        True,
        minutes,
        pts,
        10,
        5,
        2,
        8,
        7,
        14,
        1,
        3,
        5,
        6,
        1,
        1,
        2,
        3,
        4,
    )


def _count(store: SqliteStore, table: str) -> int:
    return int(store._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_schema() -> None:
    store = SqliteStore(":memory:")
    games = store._conn.execute("PRAGMA table_info(games)").fetchall()
    assert [(r[1], r[2], r[3], r[5]) for r in games] == [
        ("game_id", "TEXT", 0, 1),
        ("season", "TEXT", 1, 0),
        ("game_date", "TEXT", 1, 0),
        ("tipoff_utc", "TEXT", 1, 0),
        ("home_team_id", "INTEGER", 1, 0),
        ("away_team_id", "INTEGER", 1, 0),
        ("status", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
    ]
    logs = store._conn.execute("PRAGMA table_info(player_game_logs)").fetchall()
    pk = {r[1]: r[5] for r in logs if r[5]}
    assert pk == {"game_id": 1, "player_id": 2}
    assert all(r[3] == 1 for r in logs)
    types = {r[1]: r[2] for r in logs}
    assert types["minutes"] == "REAL" and types["pts"] == "INTEGER"
    assert types["game_id"] == "TEXT" and len(logs) == 24

    def index_cols(table: str) -> set[tuple[str, ...]]:
        out = set()
        for idx in store._conn.execute(f"PRAGMA index_list({table})").fetchall():
            info = store._conn.execute(f"PRAGMA index_info({idx[1]})").fetchall()
            out.add(tuple(i[2] for i in info))
        return out

    assert {("tipoff_utc",), ("game_date",)} <= index_cols("games")
    assert ("player_id", "game_date") in index_cols("player_game_logs")


def test_migrates_from_version_one(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(MIGRATIONS[0])
    conn.execute("PRAGMA user_version = 1")
    conn.execute("INSERT INTO teams VALUES (1, 'DEN', 'Denver')")
    conn.commit()
    conn.close()
    store = SqliteStore(path)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) >= 2
    assert store.get_team(1) == Team(1, "DEN", "Denver")
    assert _count(store, "games") == 0


def test_game_roundtrip_and_stored_text() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([GAME], AT)
    got = store.get_game("0022600301")
    assert got == GAME
    assert got is not None
    assert got.tipoff_utc.utcoffset() == timedelta(0)
    assert isinstance(got.status, GameStatus)
    row = store._conn.execute("SELECT tipoff_utc, game_date FROM games").fetchone()
    assert tuple(row) == ("2026-11-28T00:30:00+00:00", "2026-11-27")
    assert store.get_game("missing") is None


def test_game_upsert_updates() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([GAME], AT)
    later = AT + timedelta(hours=3)
    store.upsert_games([replace(GAME, status=GameStatus.FINAL)], later)
    got = store.get_game(GAME.game_id)
    assert got is not None and got.status is GameStatus.FINAL
    assert store._conn.execute("SELECT updated_at FROM games").fetchone()[0] == (
        "2026-11-28T04:00:00+00:00"
    )
    assert _count(store, "games") == 1


def test_games_on() -> None:
    store = SqliteStore(":memory:")
    g2 = replace(GAME, game_id="b", status=GameStatus.POSTPONED)
    g3 = replace(GAME, game_id="c", game_date=date(2026, 11, 28))
    store.upsert_games([GAME, g2, g3], AT)
    assert set(store.games_on(date(2026, 11, 27))) == {GAME, g2}
    assert store.games_on(date(2026, 11, 26)) == []


def test_games_batch_is_atomic() -> None:
    store = SqliteStore(":memory:")
    bad = replace(GAME, game_id="bad", season=None)  # type: ignore[arg-type]
    with pytest.raises(StoreError):
        store.upsert_games([GAME, bad], AT)
    assert _count(store, "games") == 0


def test_log_roundtrip() -> None:
    store = SqliteStore(":memory:")
    log = _log()
    store.upsert_player_game_logs([log])
    got = store.get_game_log("g1", 203999)
    assert got == log
    assert got is not None and type(got.is_home) is bool
    assert store._conn.execute("SELECT is_home FROM player_game_logs").fetchone()[0] == 1
    assert store.get_game_log("g1", 5) is None


def test_log_upsert_updates() -> None:
    store = SqliteStore(":memory:")
    store.upsert_player_game_logs([_log()])
    store.upsert_player_game_logs([_log(pts=44)])
    got = store.get_game_log("g1", 203999)
    assert got is not None and got.pts == 44
    assert _count(store, "player_game_logs") == 1


def test_logs_batch_is_atomic() -> None:
    store = SqliteStore(":memory:")
    bad = replace(_log("g2"), pts=None)  # type: ignore[arg-type]
    with pytest.raises(StoreError):
        store.upsert_player_game_logs([_log("g1"), bad])
    assert _count(store, "player_game_logs") == 0


def test_player_logs_before() -> None:
    store = SqliteStore(":memory:")
    store.upsert_player_game_logs(
        [
            _log("a", day=date(2026, 11, 20)),
            _log("b", day=date(2026, 11, 22)),
            _log("c", day=date(2026, 11, 25)),
            _log("d", day=date(2026, 11, 27)),
            _log("e", day=date(2026, 11, 24), minutes=0.0),
            _log("f", day=date(2026, 4, 1), season="2025-26"),
            _log("g", player_id=7, day=date(2026, 11, 21)),
        ]
    )
    got = store.player_logs_before(203999, "2026-27", date(2026, 11, 25))
    assert [x.game_date for x in got] == [
        date(2026, 11, 24),
        date(2026, 11, 22),
        date(2026, 11, 20),
    ]
    assert store.player_logs_before(99, "2026-27", date(2026, 12, 1)) == []


def test_store_protocol_signatures() -> None:
    _store: Store = SqliteStore(":memory:")
    # mypy checks that SqliteStore conforms to Store; nothing to assert at runtime.
    expected = {
        "upsert_games": ["games", "at"],
        "get_game": ["game_id"],
        "games_on": ["game_date"],
        "upsert_player_game_logs": ["logs"],
        "player_logs_before": ["player_id", "season", "before"],
        "get_game_log": ["game_id", "player_id"],
    }
    for name, params in expected.items():
        sig = inspect.signature(getattr(Store, name))
        assert list(sig.parameters)[1:] == params
