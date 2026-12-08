"""Validator tests for projection-data ticket 03 (migration 6, positions, league-wide reads).

Each test names the acceptance criterion it checks. Databases are real SQLite files under
tmp_path or `:memory:`; data goes in through the public Store methods, except where a test
needs a database at the old schema (criterion 2) or the raw stored text (criteria 8, 9).
Nothing touches the network.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import importlib.util
import inspect
import sqlite3
import subprocess
import sys
import types
import typing
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerPosition,
    PositionGroup,
    ScheduledGame,
    Team,
)
from nba_bot.seasons import previous_seasons
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
FUNCTIONAL = ROOT / "tests" / "functional"
G, F, C = PositionGroup.GUARD, PositionGroup.FORWARD, PositionGroup.CENTER
AT = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
AT_TEXT = "2026-12-07T15:00:00+00:00"

# sha256 of each of the five migration texts on feature/projection-data before ticket 03.
OLD_MIGRATION_SHA256 = [
    "7220835e45a82b1f1130b7c926da8848097b710b6e7d42a471b5d21baebc7871",
    "ea74b457266e97099d294086701ac53711c758e4e79eb6b73f8e5a75570aa2b6",
    "7408e49013af8264f37e4d4b87d0069fe56bb0623f6182bc99accff95c3789b1",
    "e4d0881486f298b57db673fad8a44d32eda0cecdbedb6d56df975a0246acf07b",
    "1ec74b5e9025022543f9e310ae7f70415fa4e7e52790ff1d26560a87871818d7",
]


@pytest.fixture
def store() -> Iterator[SqliteStore]:
    s = SqliteStore(":memory:")
    yield s
    s.close()


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _index_names(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}


def _raw_positions(store: SqliteStore) -> list[tuple[object, ...]]:
    return store._conn.execute(
        "SELECT player_id, position_raw, groups, season, updated_at "
        "FROM player_positions ORDER BY player_id"
    ).fetchall()


# ---------------------------------------------------------------- criterion 1


def test_criterion_1_player_positions_columns_in_order(store: SqliteStore) -> None:
    info = store._conn.execute("PRAGMA table_info(player_positions)").fetchall()
    # (cid, name, type, notnull, default, pk)
    assert [(r[1], r[2], r[3], r[5]) for r in info] == [
        ("player_id", "INTEGER", 0, 1),
        ("position_raw", "TEXT", 1, 0),
        ("groups", "TEXT", 1, 0),
        ("season", "TEXT", 1, 0),
        ("updated_at", "TEXT", 1, 0),
    ]
    assert [r[4] for r in info] == [None] * 5


def test_criterion_1_season_date_index_columns_exactly(store: SqliteStore) -> None:
    row = store._conn.execute(
        "SELECT tbl_name FROM sqlite_master WHERE type='index' "
        "AND name='idx_player_game_logs_season_date'"
    ).fetchone()
    assert row == ("player_game_logs",)
    cols = [
        r[2] for r in store._conn.execute("PRAGMA index_info(idx_player_game_logs_season_date)")
    ]
    assert cols == ["season", "game_date"]


def test_criterion_1_user_version_equals_len_migrations(store: SqliteStore) -> None:
    assert store._conn.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
    assert len(MIGRATIONS) >= 6


def test_criterion_1_migration_index_5_creates_both_and_first_five_create_neither() -> None:
    old = sqlite3.connect(":memory:")
    for text in MIGRATIONS[0:5]:
        old.executescript(text)
    assert "player_positions" not in _tables(old)
    assert "idx_player_game_logs_season_date" not in _index_names(old)
    old.executescript(MIGRATIONS[5])
    assert "player_positions" in _tables(old)
    assert "idx_player_game_logs_season_date" in _index_names(old)
    old.close()


def test_criterion_1_first_five_migrations_are_unchanged() -> None:
    got = [hashlib.sha256(t.encode()).hexdigest() for t in MIGRATIONS[0:5]]
    assert got == OLD_MIGRATION_SHA256


# ---------------------------------------------------------------- criterion 2


def test_criterion_2_old_database_upgrades_and_keeps_rows(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    for text in MIGRATIONS[0:5]:
        conn.executescript(text)
    conn.execute("PRAGMA user_version = 5")
    conn.execute("INSERT INTO teams VALUES (1610612742, 'DAL', 'Dallas Mavericks')")
    conn.execute(
        "INSERT INTO games VALUES ('0022600123', '2026-27', '2026-11-19', "
        "'2026-11-20T00:30:00+00:00', 1610612742, 1610612738, 'final', "
        "'2026-11-20T12:00:00+00:00')"
    )
    conn.execute(
        "INSERT INTO player_game_logs VALUES ('0022600123', 203999, 1610612742, 1610612738, "
        "'2026-27', '2026-11-19', 1, 31.5, 21, 7, 5, 2, 6, 8, 17, 3, 9, 2, 4, 1, 0, 3, 2, -6)"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db)
    s.close()

    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
    assert "player_positions" in _tables(conn)
    conn.close()

    s = SqliteStore(db)
    assert s.get_team(1610612742) == Team(1610612742, "DAL", "Dallas Mavericks")
    assert s.get_game("0022600123") == ScheduledGame(
        "0022600123",
        "2026-27",
        date(2026, 11, 19),
        datetime(2026, 11, 20, 0, 30, tzinfo=UTC),
        1610612742,
        1610612738,
        GameStatus.FINAL,
    )
    assert s.get_game_log("0022600123", 203999) == PlayerGameLog(
        "0022600123", 203999, 1610612742, 1610612738, "2026-27", date(2026, 11, 19), True,
        31.5, 21, 7, 5, 2, 6, 8, 17, 3, 9, 2, 4, 1, 0, 3, 2, -6,
    )  # fmt: skip
    s.close()


# ---------------------------------------------------------------- criterion 3


def test_criterion_3_position_group_members() -> None:
    assert [g.value for g in PositionGroup] == ["G", "F", "C"]
    assert [g.name for g in PositionGroup] == ["GUARD", "FORWARD", "CENTER"]


def test_criterion_3_player_position_fields_and_types() -> None:
    assert [f.name for f in dataclasses.fields(PlayerPosition)] == [
        "player_id",
        "position_raw",
        "groups",
        "season",
    ]
    assert typing.get_type_hints(PlayerPosition) == {
        "player_id": int,
        "position_raw": str,
        "groups": tuple[PositionGroup, ...],
        "season": str,
    }


def test_criterion_3_player_position_is_frozen() -> None:
    p = PlayerPosition(1, "C", (C,), "2026-27")
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.season = "2025-26"  # type: ignore[misc]
    assert p.season == "2026-27"


# ---------------------------------------------------------------- criteria 4 to 7


@pytest.mark.parametrize(
    ("season", "count", "want"),
    [
        ("2026-27", 3, ["2025-26", "2024-25", "2023-24"]),
        ("2026-27", 1, ["2025-26"]),
        ("2026-27", 0, []),
        ("2000-01", 2, ["1999-00", "1998-99"]),
    ],
)
def test_criterion_4_previous_seasons_values(season: str, count: int, want: list[str]) -> None:
    got = previous_seasons(season, count)
    assert got == want
    assert type(got) is list


@pytest.mark.parametrize(
    "bad",
    ["", "2026", "2026-2027", "26-27", "2026_27", " 2026-27", "abcd-ef", "2026/27", "2026-27x"],
)
def test_criterion_5_malformed_season_raises_naming_it(bad: str) -> None:
    with pytest.raises(ValueError) as exc:
        previous_seasons(bad, 1)
    assert repr(bad) in str(exc.value) or bad in str(exc.value)
    assert str(exc.value) != ""


@pytest.mark.parametrize("bad", ["2026-28", "2026-26", "1999-01"])
def test_criterion_6_well_shaped_but_invalid_season_raises_naming_it(bad: str) -> None:
    with pytest.raises(ValueError) as exc:
        previous_seasons(bad, 1)
    assert bad in str(exc.value)


def test_criterion_6_century_wrap_is_accepted() -> None:
    assert previous_seasons("1999-00", 1) == ["1998-99"]


def test_criterion_7_negative_count_raises() -> None:
    with pytest.raises(ValueError):
        previous_seasons("2026-27", -1)


def test_criterion_7_season_checked_even_when_count_is_zero() -> None:
    with pytest.raises(ValueError) as exc:
        previous_seasons("2026-28", 0)
    assert "2026-28" in str(exc.value)


# ---------------------------------------------------------------- criterion 8 to 13


def test_criterion_8_rows_and_read_back(store: SqliteStore) -> None:
    store.upsert_player_positions(
        [
            PlayerPosition(203999, "C", (C,), "2026-27"),
            PlayerPosition(1628369, "F-G", (F, G), "2026-27"),
        ],
        AT,
    )
    assert _raw_positions(store) == [
        (203999, "C", "C", "2026-27", AT_TEXT),
        (1628369, "F-G", "F,G", "2026-27", AT_TEXT),
    ]
    got = store.player_positions()
    assert got == {
        203999: PlayerPosition(203999, "C", (PositionGroup.CENTER,), "2026-27"),
        1628369: PlayerPosition(
            1628369, "F-G", (PositionGroup.FORWARD, PositionGroup.GUARD), "2026-27"
        ),
    }
    assert type(got[1628369].groups) is tuple
    assert all(type(g) is PositionGroup for g in got[1628369].groups)
    assert [g.value for g in got[1628369].groups] == ["F", "G"]  # stored order, not sorted


def test_criterion_8_groups_keep_stored_order_when_not_alphabetical(store: SqliteStore) -> None:
    position = PlayerPosition(9, "G-F-C", (G, F, C), "2026-27")
    store.upsert_player_positions([position], AT)
    assert _raw_positions(store) == [(9, "G-F-C", "G,F,C", "2026-27", AT_TEXT)]
    assert store.player_positions() == {9: position}
    assert store.player_positions()[9].groups == (G, F, C)


def test_criterion_8_updated_at_is_converted_to_utc(store: SqliteStore) -> None:
    at = datetime(2026, 12, 7, 10, 0, tzinfo=timezone(timedelta(hours=-5)))
    store.upsert_player_positions([PlayerPosition(7, "G", (G,), "2026-27")], at)
    assert _raw_positions(store) == [(7, "G", "G", "2026-27", AT_TEXT)]


def test_criterion_9_older_season_does_not_replace_same_or_newer_does(
    store: SqliteStore,
) -> None:
    t1 = datetime(2026, 12, 1, 1, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 3, 3, 0, tzinfo=UTC)
    t4 = datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
    store.upsert_player_positions([PlayerPosition(1, "G", (G,), "2025-26")], t1)

    store.upsert_player_positions([PlayerPosition(1, "F", (F,), "2023-24")], t2)
    assert store.player_positions()[1] == PlayerPosition(1, "G", (G,), "2025-26")
    assert _raw_positions(store) == [(1, "G", "G", "2025-26", "2026-12-01T01:00:00+00:00")]

    store.upsert_player_positions([PlayerPosition(1, "F", (F,), "2025-26")], t3)
    assert store.player_positions()[1] == PlayerPosition(1, "F", (F,), "2025-26")
    assert _raw_positions(store) == [(1, "F", "F", "2025-26", "2026-12-03T03:00:00+00:00")]

    store.upsert_player_positions([PlayerPosition(1, "C", (C,), "2026-27")], t4)
    assert store.player_positions()[1] == PlayerPosition(1, "C", (C,), "2026-27")
    assert _raw_positions(store) == [(1, "C", "C", "2026-27", "2026-12-04T04:00:00+00:00")]


@pytest.mark.parametrize("oldest_first", [True, False])
def test_criterion_10_order_within_one_call_does_not_matter(oldest_first: bool) -> None:
    old = PlayerPosition(5, "G", (G,), "2023-24")
    new = PlayerPosition(5, "C", (C,), "2026-27")
    s = SqliteStore(":memory:")
    s.upsert_player_positions([old, new] if oldest_first else [new, old], AT)
    assert s.player_positions() == {5: new}
    s.close()


def test_criterion_11_empty_groups_raises_and_writes_nothing(store: SqliteStore) -> None:
    with pytest.raises(ValueError):
        store.upsert_player_positions(
            [PlayerPosition(1, "C", (C,), "2026-27"), PlayerPosition(2, "", (), "2026-27")], AT
        )
    assert _raw_positions(store) == []
    assert store.player_positions() == {}


def test_criterion_11_naive_at_raises_naming_at_and_writes_nothing(store: SqliteStore) -> None:
    with pytest.raises(ValueError, match=r"\bat\b"):
        store.upsert_player_positions(
            [PlayerPosition(1, "C", (C,), "2026-27")], datetime(2026, 12, 7, 15, 0)
        )
    assert _raw_positions(store) == []


def test_criterion_12_not_null_failure_is_store_error_and_rolls_back(store: SqliteStore) -> None:
    positions = [
        PlayerPosition(1, "C", (C,), "2026-27"),
        PlayerPosition(2, "G", (G,), "2026-27"),
        PlayerPosition(3, None, (F,), "2026-27"),  # type: ignore[arg-type]
    ]
    with pytest.raises(StoreError) as exc:
        store.upsert_player_positions(positions, AT)
    assert type(exc.value) is StoreError
    assert isinstance(exc.value.__cause__, sqlite3.Error)
    assert not isinstance(exc.value, sqlite3.IntegrityError)
    assert store.player_positions() == {}
    assert _raw_positions(store) == []


def test_criterion_13_empty_store_returns_empty_dict(store: SqliteStore) -> None:
    got = store.player_positions()
    assert got == {}
    assert type(got) is dict


# ---------------------------------------------------------------- criteria 14 to 16

GAME_A = "0022600015"  # 2026-11-18; larger id than B on purpose (date must sort first)
GAME_B = "0022600011"  # 2026-11-19
GAME_C = "0022600012"  # 2026-11-19, same date as B, team 10 plays in both
GAME_D = "0022600013"  # 2026-11-20 (the cutoff date, excluded)
GAME_E = "0022600014"  # 2026-11-21
GAME_OLD = "0022500099"  # season 2025-26


def _log(
    n: int,
    game_id: str,
    player_id: int,
    team_id: int,
    opp: int,
    season: str,
    day: date,
    minutes: float = 20.0,
) -> PlayerGameLog:
    """A log whose numeric fields all differ from each other (n is a multiple of 100)."""
    return PlayerGameLog(
        game_id, player_id, team_id, opp, season, day, n % 200 == 0, minutes,
        n + 1, n + 2, n + 3, n + 4, n + 5, n + 6, n + 7, n + 8, n + 9, n + 10, n + 11,
        n + 12, n + 13, n + 14, n + 15, n + 16,
    )  # fmt: skip


def _league() -> dict[tuple[str, int], PlayerGameLog]:
    s = "2026-27"
    d18, d19, d20, d21 = (date(2026, 11, d) for d in (18, 19, 20, 21))
    logs = [
        _log(100, GAME_A, 3, 10, 20, s, d18, minutes=0.0),
        _log(200, GAME_A, 5, 10, 20, s, d18),
        _log(300, GAME_A, 4, 20, 10, s, d18),
        _log(400, GAME_B, 3, 10, 20, s, d19),
        _log(500, GAME_B, 5, 10, 20, s, d19),
        _log(600, GAME_B, 1, 20, 10, s, d19),
        _log(700, GAME_C, 2, 10, 40, s, d19),
        _log(800, GAME_C, 21, 40, 10, s, d19),
        _log(900, GAME_D, 3, 10, 20, s, d20),
        _log(1000, GAME_D, 8, 20, 10, s, d20),
        _log(1100, GAME_E, 5, 10, 20, s, d21),
        _log(1200, GAME_OLD, 3, 10, 20, "2025-26", date(2026, 11, 10)),
    ]
    return {(g.game_id, g.player_id): g for g in logs}


@pytest.fixture
def league(store: SqliteStore) -> dict[tuple[str, int], PlayerGameLog]:
    logs = _league()
    store.upsert_player_game_logs(list(reversed(list(logs.values()))))  # scrambled insert order
    return logs


def _keys(logs: Sequence[PlayerGameLog]) -> list[tuple[str, int]]:
    return [(g.game_id, g.player_id) for g in logs]


def test_criterion_14_league_logs_before_exact_rows_and_order(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.league_logs_before("2026-27", date(2026, 11, 20))
    want = [
        (GAME_A, 3),  # minutes == 0.0, still returned
        (GAME_A, 4),
        (GAME_A, 5),
        (GAME_B, 1),
        (GAME_B, 3),
        (GAME_B, 5),
        (GAME_C, 2),
        (GAME_C, 21),
    ]
    assert _keys(got) == want
    assert got == [league[k] for k in want]  # whole rows, not just keys
    assert got[0].minutes == 0.0
    assert type(got) is list


def test_criterion_14_date_max_returns_every_season_log(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.league_logs_before("2026-27", date.max)
    assert _keys(got) == [
        (GAME_A, 3),
        (GAME_A, 4),
        (GAME_A, 5),
        (GAME_B, 1),
        (GAME_B, 3),
        (GAME_B, 5),
        (GAME_C, 2),
        (GAME_C, 21),
        (GAME_D, 3),
        (GAME_D, 8),
        (GAME_E, 5),
    ]


def test_criterion_14_other_season_is_returned_only_for_that_season(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.league_logs_before("2025-26", date.max)
    assert got == [league[(GAME_OLD, 3)]]


def test_criterion_15_team_logs_before_exact_rows_and_order(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.team_logs_before(10, "2026-27", date(2026, 11, 20))
    want = [(GAME_C, 2), (GAME_B, 3), (GAME_B, 5), (GAME_A, 3), (GAME_A, 5)]
    assert _keys(got) == want
    assert got == [league[k] for k in want]
    assert all(g.team_id == 10 for g in got)


def test_criterion_15_other_team_gets_only_its_own_logs(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    assert store.team_logs_before(20, "2026-27", date(2026, 11, 20)) == [
        league[(GAME_B, 1)],
        league[(GAME_A, 4)],
    ]
    assert store.team_logs_before(40, "2026-27", date(2026, 11, 20)) == [league[(GAME_C, 21)]]
    assert store.team_logs_before(99, "2026-27", date(2026, 11, 20)) == []


def test_criterion_16_game_logs_both_teams_ordered_by_team_then_player(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.game_logs(GAME_B)
    want = [(GAME_B, 3), (GAME_B, 5), (GAME_B, 1)]  # team 10 players 3, 5; then team 20 player 1
    assert _keys(got) == want
    assert got == [league[k] for k in want]
    assert _keys(store.game_logs(GAME_A)) == [(GAME_A, 3), (GAME_A, 5), (GAME_A, 4)]


def test_criterion_16_unknown_game_returns_empty_list(
    store: SqliteStore, league: dict[tuple[str, int], PlayerGameLog]
) -> None:
    got = store.game_logs("0029999999")
    assert got == []
    assert type(got) is list


# ---------------------------------------------------------------- criterion 17


def test_criterion_17_closed_store_raises_store_error_from_sqlite_error(tmp_path: Path) -> None:
    s = SqliteStore(tmp_path / "x.db")
    s._conn.close()
    calls: dict[str, Callable[[], object]] = {
        "upsert_player_positions": lambda: s.upsert_player_positions(
            [PlayerPosition(1, "C", (C,), "2026-27")], AT
        ),
        "player_positions": lambda: s.player_positions(),
        "league_logs_before": lambda: s.league_logs_before("2026-27", date(2026, 11, 20)),
        "team_logs_before": lambda: s.team_logs_before(10, "2026-27", date(2026, 11, 20)),
        "game_logs": lambda: s.game_logs(GAME_A),
    }
    for name, call in calls.items():
        with pytest.raises(StoreError) as exc:
            call()
        assert isinstance(exc.value.__cause__, sqlite3.Error), name


# ---------------------------------------------------------------- criterion 18


def test_criterion_18_store_errors_test_has_entries_for_the_five_new_methods() -> None:
    path = FUNCTIONAL / "test_cleanup_store_errors_criteria.py"
    tree = ast.parse(path.read_text())
    fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef)
        and n.name == "test_criterion_12_every_public_method_wraps_sqlite_errors"
    )
    calls_dicts = [
        n.value
        for n in ast.walk(fn)
        if isinstance(n, ast.AnnAssign)
        and isinstance(n.target, ast.Name)
        and n.target.id == "calls"
        and isinstance(n.value, ast.Dict)
    ]
    assert len(calls_dicts) == 1
    keys = [k.value for k in calls_dicts[0].keys if isinstance(k, ast.Constant)]
    for name in (
        "upsert_player_positions",
        "player_positions",
        "league_logs_before",
        "team_logs_before",
        "game_logs",
    ):
        assert keys.count(name) == 1, name
    # The every-public-method check stays an exact "no method left out" assertion.
    source = ast.get_source_segment(path.read_text(), fn)
    assert source is not None
    assert 'protocol <= set(calls) | {"close"}' in source


# ---------------------------------------------------------------- criterion 19

FIVE: dict[str, tuple[dict[str, object], object]] = {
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


@pytest.mark.parametrize("cls", [Store, SqliteStore])
def test_criterion_19_new_method_signatures_equal_design_4_4(cls: type) -> None:
    # Design 4.4 "Store additions", feature 4 block, written out literally.
    for name, (params, ret) in FIVE.items():
        method = getattr(cls, name)
        assert list(inspect.signature(method).parameters) == ["self", *params], (cls, name)
        assert typing.get_type_hints(method) == {**params, "return": ret}, (cls, name)


def test_criterion_19_sqlite_store_assignable_to_store_under_mypy_strict(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "from nba_bot.storage.base import Store\n"
        "from nba_bot.storage.sqlite_store import SqliteStore\n"
        "s: Store = SqliteStore(':memory:')\n"
        "s.game_logs('x')\n"
    )
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", str(probe)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr


# ---------------------------------------------------------------- criterion 20

ALL_34 = {
    "upsert_teams", "get_team", "upsert_players", "get_player", "upsert_games", "get_game",
    "games_tipping_between", "games_on", "team_played_on", "upsert_player_game_logs",
    "player_logs_before", "get_game_log", "save_team_stats", "team_stats_as_of",
    "last_fetched", "mark_fetched", "record_status", "save_projection", "get_projection",
    "projections_missing_results", "save_result", "season_results", "get_post", "claim_post",
    "claimed_posts", "abandon_stale_claims", "mark_sent", "mark_failed",
    "sent_pregame_posts_on", "upsert_player_positions", "player_positions",
    "league_logs_before", "team_logs_before", "game_logs",
}  # fmt: skip

TWO_FILES = [
    FUNCTIONAL / "test_store_results_queries_criteria.py",
    ROOT / "tests" / "unit" / "test_sqlite_store_results_queries.py",
]


def test_criterion_20_all_34_methods_is_a_known_count() -> None:
    assert len(ALL_34) == 34


@pytest.mark.parametrize("path", TWO_FILES, ids=lambda p: p.parent.name)
def test_criterion_20_no_design_reading_no_eval_and_a_literal_34_method_table(
    path: Path,
) -> None:
    tree = ast.parse(path.read_text())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "eval" not in names | attrs
    assert "exec" not in names | attrs
    strings = [
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert not [s for s in strings if "nba-projection-bot" in s or s == "design"]
    assert "DESIGN" not in names
    tables = [
        {k.value for k in n.keys if isinstance(k, ast.Constant)}
        for n in ast.walk(tree)
        if isinstance(n, ast.Dict)
    ]
    assert any(ALL_34 <= t for t in tables), path


def _load(path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("criterion_11_module_under_check", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_criterion_20_changed_annotation_in_a_copy_of_store_fails_criterion_11_check() -> None:
    mod = _load(FUNCTIONAL / "test_store_results_queries_criteria.py")

    def league_logs_before(self: object, season: str, before: str) -> list[PlayerGameLog]:
        raise NotImplementedError

    members = {n: v for n, v in vars(Store).items() if not n.startswith("_") and callable(v)}
    unchanged = type("StoreCopy", (), dict(members))
    mod._check_store_signatures(unchanged)  # the untouched copy passes
    members["league_logs_before"] = league_logs_before
    changed = type("StoreCopyChanged", (), members)
    with pytest.raises(AssertionError, match="league_logs_before"):
        mod._check_store_signatures(changed)
