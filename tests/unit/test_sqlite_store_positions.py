"""Unit tests for migration 6, player positions and the league-wide log reads."""

import hashlib
import inspect
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import fields
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, get_type_hints

import pytest

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerPosition,
    PositionGroup,
    ScheduledGame,
    Team,
)
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

G, F, C = PositionGroup.GUARD, PositionGroup.FORWARD, PositionGroup.CENTER
AT = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
AT2 = datetime(2026, 12, 8, 16, 30, tzinfo=UTC)


def _pos(pid: int, raw: str, groups: tuple[PositionGroup, ...], season: str) -> PlayerPosition:
    return PlayerPosition(pid, raw, groups, season)


def _raw_rows(store: SqliteStore) -> list[tuple[Any, ...]]:
    return store._conn.execute(
        "SELECT player_id, position_raw, groups, season, updated_at FROM player_positions "
        "ORDER BY player_id"
    ).fetchall()


def _log(game_id: str, player_id: int, team_id: int, day: date, season: str = "2026-27",
         minutes: float = 30.0) -> PlayerGameLog:  # fmt: skip
    return PlayerGameLog(
        game_id, player_id, team_id, 99, season, day, True, minutes,
        11, 12, 13, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 14, 15, 16,
    )  # fmt: skip


def _keys(logs: list[PlayerGameLog]) -> list[tuple[str, int, int]]:
    return [(x.game_id, x.team_id, x.player_id) for x in logs]


def _log_store() -> SqliteStore:
    store = SqliteStore(":memory:")
    d1, d2, d3 = date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20)
    store.upsert_player_game_logs(
        [
            _log("g3", 9, 1, d3),
            _log("g1", 5, 1, d1),
            _log("g1", 2, 1, d1),
            _log("g1", 1, 2, d1),
            _log("g2", 8, 2, d2),
            _log("g2", 3, 1, d2),
            _log("g2", 4, 1, d2, minutes=0.0),
            _log("g2b", 6, 3, d2),
            _log("g0", 5, 1, d1, season="2025-26"),
        ]
    )
    return store


# schema and migration


def test_migration_six_creates_positions_table_and_season_date_index() -> None:
    store = SqliteStore(":memory:")
    cols = store._conn.execute("PRAGMA table_info(player_positions)").fetchall()
    assert [(r[1], r[2], r[3], r[5]) for r in cols] == [
        ("player_id", "INTEGER", 0, 1),
        ("position_raw", "TEXT", 1, 0),
        ("groups", "TEXT", 1, 0),
        ("season", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
    ]
    idx = store._conn.execute(
        "SELECT tbl_name FROM sqlite_master WHERE type = 'index' "
        "AND name = 'idx_player_game_logs_season_date'"
    ).fetchall()
    assert idx == [("player_game_logs",)]
    info = store._conn.execute("PRAGMA index_info(idx_player_game_logs_season_date)").fetchall()
    assert [r[2] for r in info] == ["season", "game_date"]
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_only_migration_six_creates_positions_table_and_index() -> None:
    conn = sqlite3.connect(":memory:")
    for script in MIGRATIONS[0:5]:
        conn.executescript(script)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "player_positions" not in names
    assert "idx_player_game_logs_season_date" not in names
    conn.executescript(MIGRATIONS[5])
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert {"player_positions", "idx_player_game_logs_season_date"} <= names


# sha256 of each migration text on feature/projection-data before ticket 03
# (`git show origin/feature/projection-data:nba_bot/storage/migrations.py`).
_OLD_MIGRATION_HASHES = [
    "7220835e45a82b1f1130b7c926da8848097b710b6e7d42a471b5d21baebc7871",
    "ea74b457266e97099d294086701ac53711c758e4e79eb6b73f8e5a75570aa2b6",
    "7408e49013af8264f37e4d4b87d0069fe56bb0623f6182bc99accff95c3789b1",
    "e4d0881486f298b57db673fad8a44d32eda0cecdbedb6d56df975a0246acf07b",
    "1ec74b5e9025022543f9e310ae7f70415fa4e7e52790ff1d26560a87871818d7",
]


def test_first_five_migrations_are_unchanged() -> None:
    assert [hashlib.sha256(m.encode()).hexdigest() for m in MIGRATIONS[0:5]] == (
        _OLD_MIGRATION_HASHES
    )


def test_opens_a_version_five_database_and_upgrades_it(tmp_path: Path) -> None:
    path = tmp_path / "v5.db"
    team = Team(1, "BOS", "Celtics")
    game = ScheduledGame(
        "g1", "2026-27", date(2026, 11, 20), datetime(2026, 11, 21, 0, 30, tzinfo=UTC),
        1, 2, GameStatus.FINAL,
    )  # fmt: skip
    log = _log("g1", 5, 1, date(2026, 11, 20))
    conn = sqlite3.connect(path)
    for script in MIGRATIONS[0:5]:
        conn.executescript(script)
    conn.execute("PRAGMA user_version = 5")
    conn.execute("INSERT INTO teams VALUES (?, ?, ?)", (1, "BOS", "Celtics"))
    conn.execute(
        "INSERT INTO games VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("g1", "2026-27", "2026-11-20", "2026-11-21T00:30:00+00:00", 1, 2, "final", "x"),
    )
    values = [log.game_date.isoformat() if f == "game_date" else int(v) if f == "is_home" else v
              for f, v in ((f.name, getattr(log, f.name)) for f in fields(log))]  # fmt: skip
    conn.execute(f"INSERT INTO player_game_logs VALUES ({', '.join('?' for _ in values)})", values)
    conn.commit()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "player_positions" not in names
    conn.close()

    store = SqliteStore(path)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert _raw_rows(store) == []
    assert store.get_team(1) == team
    assert store.get_game("g1") == game
    assert store.get_game_log("g1", 5) == log


# upsert_player_positions and player_positions


def test_upsert_positions_writes_raw_rows_and_reads_back_exactly() -> None:
    store = SqliteStore(":memory:")
    store.upsert_player_positions(
        [_pos(203999, "C", (C,), "2026-27"), _pos(1628369, "F-G", (F, G), "2026-27")], AT
    )
    assert _raw_rows(store) == [
        (203999, "C", "C", "2026-27", "2026-12-07T15:00:00+00:00"),
        (1628369, "F-G", "F,G", "2026-27", "2026-12-07T15:00:00+00:00"),
    ]
    got = store.player_positions()
    assert got == {
        203999: _pos(203999, "C", (C,), "2026-27"),
        1628369: _pos(1628369, "F-G", (F, G), "2026-27"),
    }
    assert type(got[1628369].groups) is tuple
    assert [type(g) for g in got[1628369].groups] == [PositionGroup, PositionGroup]


def test_upsert_positions_converts_updated_at_to_utc() -> None:
    from zoneinfo import ZoneInfo

    store = SqliteStore(":memory:")
    local = datetime(2026, 12, 7, 10, 0, tzinfo=ZoneInfo("America/New_York"))
    store.upsert_player_positions([_pos(1, "G", (G,), "2026-27")], local)
    assert _raw_rows(store)[0][4] == "2026-12-07T15:00:00+00:00"


def test_upsert_positions_keeps_stored_row_when_new_season_is_older() -> None:
    store = SqliteStore(":memory:")
    store.upsert_player_positions([_pos(1, "G", (G,), "2025-26")], AT)
    store.upsert_player_positions([_pos(1, "F", (F,), "2023-24")], AT2)
    assert store.player_positions()[1] == _pos(1, "G", (G,), "2025-26")
    assert _raw_rows(store) == [(1, "G", "G", "2025-26", "2026-12-07T15:00:00+00:00")]


def test_upsert_positions_replaces_stored_row_when_season_is_same_or_newer() -> None:
    store = SqliteStore(":memory:")
    store.upsert_player_positions([_pos(1, "G", (G,), "2025-26")], AT)
    store.upsert_player_positions([_pos(1, "F", (F,), "2025-26")], AT2)
    assert store.player_positions()[1] == _pos(1, "F", (F,), "2025-26")
    assert _raw_rows(store) == [(1, "F", "F", "2025-26", "2026-12-08T16:30:00+00:00")]
    store.upsert_player_positions([_pos(1, "C", (C,), "2026-27")], AT + timedelta(days=3))
    assert store.player_positions()[1] == _pos(1, "C", (C,), "2026-27")
    assert _raw_rows(store)[0][4] == "2026-12-10T15:00:00+00:00"


def test_upsert_positions_keeps_newest_season_whatever_the_order_in_a_call() -> None:
    old, new = _pos(1, "G", (G,), "2023-24"), _pos(1, "C", (C,), "2026-27")
    a, b = SqliteStore(":memory:"), SqliteStore(":memory:")
    a.upsert_player_positions([old, new], AT)
    b.upsert_player_positions([new, old], AT)
    assert a.player_positions() == {1: new}
    assert b.player_positions() == {1: new}


def test_upsert_positions_empty_groups_raises_and_writes_nothing() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(ValueError, match="player 2 has no position groups"):
        store.upsert_player_positions(
            [_pos(1, "G", (G,), "2026-27"), _pos(2, "", (), "2026-27")], AT
        )
    assert _raw_rows(store) == []


def test_upsert_positions_naive_at_raises_and_writes_nothing() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(ValueError, match="at must be timezone-aware"):
        store.upsert_player_positions([_pos(1, "G", (G,), "2026-27")], datetime(2026, 12, 7))
    assert _raw_rows(store) == []


def test_upsert_positions_store_failure_is_store_error_and_rolls_back() -> None:
    store = SqliteStore(":memory:")
    bad = PlayerPosition(3, None, (C,), "2026-27")  # type: ignore[arg-type]
    with pytest.raises(StoreError) as info:
        store.upsert_player_positions(
            [_pos(1, "G", (G,), "2026-27"), _pos(2, "F", (F,), "2026-27"), bad], AT
        )
    assert isinstance(info.value.__cause__, sqlite3.Error)
    assert not isinstance(info.value, sqlite3.IntegrityError)
    assert store.player_positions() == {}


def test_player_positions_empty_store_is_empty_dict() -> None:
    assert SqliteStore(":memory:").player_positions() == {}


# league-wide reads


def test_league_logs_before_filters_season_and_date_and_orders_ascending() -> None:
    store = _log_store()
    got = store.league_logs_before("2026-27", date(2026, 11, 20))
    assert _keys(got) == [
        ("g1", 2, 1), ("g1", 1, 2), ("g1", 1, 5),
        ("g2", 1, 3), ("g2", 1, 4), ("g2", 2, 8), ("g2b", 3, 6),
    ]  # fmt: skip
    assert [x.minutes for x in got if x.player_id == 4] == [0.0]
    assert got[1] == _log("g1", 2, 1, date(2026, 11, 18))


def test_league_logs_before_date_max_returns_whole_season() -> None:
    got = _log_store().league_logs_before("2026-27", date.max)
    assert [(x.game_id, x.player_id) for x in got if x.game_id == "g3"] == [("g3", 9)]
    assert len(got) == 8
    assert {x.season for x in got} == {"2026-27"}


def test_team_logs_before_filters_team_and_orders_newest_first() -> None:
    got = _log_store().team_logs_before(1, "2026-27", date(2026, 11, 20))
    assert _keys(got) == [("g2", 1, 3), ("g2", 1, 4), ("g1", 1, 2), ("g1", 1, 5)]


def test_team_logs_before_orders_games_on_one_date_by_game_id_descending() -> None:
    store = SqliteStore(":memory:")
    day = date(2026, 11, 19)
    store.upsert_player_game_logs([_log("ga", 1, 1, day), _log("gb", 2, 1, day)])
    got = store.team_logs_before(1, "2026-27", date(2026, 11, 20))
    assert [x.game_id for x in got] == ["gb", "ga"]


def test_game_logs_returns_both_teams_ordered_by_team_then_player() -> None:
    store = _log_store()
    assert _keys(store.game_logs("g1")) == [("g1", 1, 2), ("g1", 1, 5), ("g1", 2, 1)]
    assert _keys(store.game_logs("g2")) == [("g2", 1, 3), ("g2", 1, 4), ("g2", 2, 8)]
    assert store.game_logs("0029999999") == []


# closed store, protocol


def _calls(store: SqliteStore) -> dict[str, Callable[[], object]]:
    return {
        "upsert_player_positions": lambda: store.upsert_player_positions(
            [_pos(1, "G", (G,), "2026-27")], AT
        ),
        "player_positions": store.player_positions,
        "league_logs_before": lambda: store.league_logs_before("2026-27", date(2026, 11, 20)),
        "team_logs_before": lambda: store.team_logs_before(1, "2026-27", date(2026, 11, 20)),
        "game_logs": lambda: store.game_logs("g1"),
    }


@pytest.mark.parametrize(
    "name",
    ["upsert_player_positions", "player_positions", "league_logs_before",
     "team_logs_before", "game_logs"],
)  # fmt: skip
def test_new_methods_on_closed_store_raise_store_error_with_sqlite_cause(name: str) -> None:
    store = SqliteStore(":memory:")
    store.close()
    with pytest.raises(StoreError) as info:
        _calls(store)[name]()
    assert isinstance(info.value.__cause__, sqlite3.Error)
    assert str(info.value).startswith(f"{name}: ")


def test_new_methods_signatures_match_design_on_store_and_sqlite_store() -> None:
    expected: dict[str, tuple[dict[str, object], object]] = {
        "upsert_player_positions": (
            {"positions": Sequence[PlayerPosition], "at": datetime},
            type(None),
        ),
        "player_positions": ({}, dict[int, PlayerPosition]),
        "league_logs_before": ({"season": str, "before": date}, list[PlayerGameLog]),
        "team_logs_before": (
            {"team_id": int, "season": str, "before": date},
            list[PlayerGameLog],
        ),
        "game_logs": ({"game_id": str}, list[PlayerGameLog]),
    }
    for name, (params, ret) in expected.items():
        for owner in (Store, SqliteStore):
            func = getattr(owner, name)
            sig = inspect.signature(func)
            assert [p for p in sig.parameters if p != "self"] == list(params), (owner, name)
            assert get_type_hints(func) == {**params, "return": ret}, (owner, name)
