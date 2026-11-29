"""Validator tests for ticket core/08 (status snapshots, projections, results).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; stored text is read through a separate sqlite3 connection.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_type_hints
from zoneinfo import ZoneInfo

import pytest

from nba_bot import domain
from nba_bot.domain import PlayerStatus, Projection, StatLine, StatusLevel, Team, TeamSeasonStats
from nba_bot.storage import base
from nba_bot.storage.base import (
    ProjectionResult,
    Store,
    StoreConflictError,
    StoredProjection,
)
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
AT = datetime(2026, 11, 28, 23, 35, tzinfo=UTC)
GID = "0022600301"
PID_PLAYER = 203999

P = Projection(
    PID_PLAYER,
    GID,
    "baseline",
    "1.0.0",
    StatLine(27.4, 12.1, 9.3),
    35.2,
    {"rate_pts": 0.78, "b2b_factor": 1.0},
)

# (name, type, notnull, pk) per section 3.2
COLUMNS: dict[str, list[tuple[str, str, int, int]]] = {
    "player_status_snapshots": [
        ("id", "INTEGER", 0, 1),
        ("player_id", "INTEGER", 1, 0),
        ("game_id", "TEXT", 1, 0),
        ("level", "TEXT", 1, 0),
        ("detail", "TEXT", 0, 0),
        ("source", "TEXT", 1, 0),
        ("fetched_at", "TEXT", 1, 0),
    ],
    "projections": [
        ("projection_id", "INTEGER", 0, 1),
        ("game_id", "TEXT", 1, 0),
        ("player_id", "INTEGER", 1, 0),
        ("model_name", "TEXT", 1, 0),
        ("model_version", "TEXT", 1, 0),
        ("pts", "REAL", 1, 0),
        ("reb", "REAL", 1, 0),
        ("ast", "REAL", 1, 0),
        ("expected_minutes", "REAL", 1, 0),
        ("details_json", "TEXT", 1, 0),
        ("created_at", "TEXT", 1, 0),
    ],
    "projection_results": [
        ("projection_id", "INTEGER", 0, 1),
        ("did_play", "INTEGER", 1, 0),
        ("actual_minutes", "REAL", 0, 0),
        ("actual_pts", "INTEGER", 0, 0),
        ("actual_reb", "INTEGER", 0, 0),
        ("actual_ast", "INTEGER", 0, 0),
        ("err_pts", "REAL", 0, 0),
        ("err_reb", "REAL", 0, 0),
        ("err_ast", "REAL", 0, 0),
        ("evaluated_at", "TEXT", 1, 0),
    ],
}


def _query(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "bot.db"


@pytest.fixture
def store(db: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(db)
    yield s
    s.close()


def _result(pid: int) -> ProjectionResult:
    return ProjectionResult(
        pid,
        True,
        StatLine(31, 10, 8),
        36.5,
        StatLine(3.6, -2.1, -1.3),
        datetime(2026, 11, 29, 14, 0, tzinfo=UTC),
    )


RESULT_SQL = (
    "SELECT did_play, actual_minutes, actual_pts, actual_reb, actual_ast, "
    "err_pts, err_reb, err_ast, evaluated_at FROM projection_results WHERE projection_id = ?"
)


# ---- criterion 1 ----


def test_criterion_1_projection_fields_and_frozen() -> None:
    assert [f.name for f in dataclasses.fields(domain.Projection)] == [
        "player_id",
        "game_id",
        "model_name",
        "model_version",
        "stats",
        "expected_minutes",
        "details",
    ]
    with pytest.raises(dataclasses.FrozenInstanceError):
        P.player_id = 1  # type: ignore[misc]


# ---- criterion 2 ----


def test_criterion_2_tables_columns_indexes_foreign_keys(db: Path) -> None:
    SqliteStore(db).close()
    conn = sqlite3.connect(db)
    for table, expected in COLUMNS.items():
        info = conn.execute(f"PRAGMA table_info({table})").fetchall()
        assert [(r[1], r[2], r[3], r[5]) for r in info] == expected, table
    for table in ("player_status_snapshots", "projections"):
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        assert re.search(r"INTEGER PRIMARY KEY AUTOINCREMENT", ddl, re.I), table
    unique = [
        [c[2] for c in conn.execute(f"PRAGMA index_info({i[1]})").fetchall()]
        for i in conn.execute("PRAGMA index_list(projections)").fetchall()
        if i[2] == 1
    ]
    assert ["game_id", "player_id", "model_name"] in unique
    fks = conn.execute("PRAGMA foreign_key_list(projection_results)").fetchall()
    assert [(f[2], f[3], f[4]) for f in fks] == [("projections", "projection_id", "projection_id")]
    conn.close()


def test_criterion_2_in_memory_store_has_the_tables() -> None:
    s = SqliteStore(":memory:")
    names = {r[0] for r in s._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(COLUMNS) <= names
    s.close()


# ---- criterion 3 ----


def test_criterion_3_migration_4_applies_on_version_3_db(db: Path) -> None:
    assert len(MIGRATIONS) >= 4
    conn = sqlite3.connect(db)
    for migration in MIGRATIONS[:3]:
        conn.executescript(migration)
    conn.execute("PRAGMA user_version = 3")
    conn.execute(
        "INSERT INTO teams VALUES (?, 'DEN', 'Denver Nuggets')",
        (1610612743,),
    )
    conn.commit()
    conn.close()
    s = SqliteStore(db)
    s.save_team_stats(
        [TeamSeasonStats(1610612743, "2026-27", 10, 100.0, 110.0, 110.0, 40.0, 25.0)]
        if False
        else [],
        AT.date(),
        AT,
    )
    s.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    names = {r[0] for r in _query(db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(COLUMNS) <= names
    assert _query(db, "SELECT count(*) FROM teams") == [(1,)]


def test_criterion_3_team_snapshot_survives_migration_4(db: Path) -> None:
    # Build a v3 file from MIGRATIONS[:3] on a fresh file, holding one team snapshot whose
    # row was written by the real store into a scratch file.
    scratch = db.with_name("scratch.db")
    first = SqliteStore(scratch)
    stats = _team_stats()
    first.save_team_stats([stats], AT.date(), AT)
    first.close()
    rows = _query(scratch, "SELECT * FROM team_stats")
    assert len(rows) == 1
    conn = sqlite3.connect(db)
    for migration in MIGRATIONS[:3]:
        conn.executescript(migration)
    conn.execute("PRAGMA user_version = 3")
    conn.execute(f"INSERT INTO team_stats VALUES ({', '.join('?' for _ in rows[0])})", rows[0])
    conn.commit()
    conn.close()
    again = SqliteStore(db)
    assert again.team_stats_as_of("2026-27", AT.date()) == {stats.team_id: stats}
    again.close()
    assert _query(db, "PRAGMA user_version") == [(len(MIGRATIONS),)]
    names = {r[0] for r in _query(db, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(COLUMNS) <= names


def _team_stats() -> TeamSeasonStats:
    fields = [f.name for f in dataclasses.fields(TeamSeasonStats)]
    values: dict[str, Any] = {}
    for name in fields:
        values[name] = {"team_id": 1610612743, "season": "2026-27", "games_played": 12}.get(
            name, 100.5
        )
    return TeamSeasonStats(**values)


# ---- criterion 4 ----


def test_criterion_4_record_status_twice_appends_two_rows(store: SqliteStore, db: Path) -> None:
    status = PlayerStatus(
        PID_PLAYER,
        StatusLevel.QUESTIONABLE,
        None,
        "espn",
        datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York")),
    )
    store.record_status(GID, status)
    store.record_status(GID, status)
    rows = _query(
        db,
        "SELECT player_id, game_id, level, detail, source, fetched_at FROM player_status_snapshots",
    )
    expected = (PID_PLAYER, GID, "questionable", None, "espn", "2026-11-28T14:00:00+00:00")
    assert rows == [expected, expected]


def test_criterion_4_detail_text_is_stored(store: SqliteStore, db: Path) -> None:
    store.record_status(GID, PlayerStatus(1, StatusLevel.OUT, "knee", "nba", AT))
    assert _query(db, "SELECT level, detail FROM player_status_snapshots") == [("out", "knee")]


# ---- criterion 5 ----


def test_criterion_5_save_and_get_projection_round_trip(store: SqliteStore, db: Path) -> None:
    pid = store.save_projection(P, AT)
    got = store.get_projection(pid)
    assert got == StoredProjection(pid, P, AT)
    assert got is not None
    assert got.created_at.utcoffset() == timedelta(0)
    rows = _query(
        db,
        "SELECT details_json, created_at, pts, reb, ast, expected_minutes, model_version "
        "FROM projections WHERE projection_id = ?",
        (pid,),
    )
    assert rows == [
        (
            json.dumps(P.details, sort_keys=True),
            "2026-11-28T23:35:00+00:00",
            27.4,
            12.1,
            9.3,
            35.2,
            "1.0.0",
        )
    ]


def test_criterion_5_non_utc_created_at_is_normalised(store: SqliteStore, db: Path) -> None:
    local = datetime(2026, 11, 28, 18, 35, tzinfo=ZoneInfo("America/New_York"))
    pid = store.save_projection(P, local)
    assert _query(db, "SELECT created_at FROM projections") == [("2026-11-28T23:35:00+00:00",)]
    got = store.get_projection(pid)
    assert got is not None and got.created_at == AT
    assert got.created_at.utcoffset() == timedelta(0)


def test_criterion_5_persists_across_reopen(db: Path) -> None:
    s = SqliteStore(db)
    pid = s.save_projection(P, AT)
    s.close()
    s2 = SqliteStore(db)
    assert s2.get_projection(pid) == StoredProjection(pid, P, AT)
    s2.close()


# ---- criterion 6 ----


def test_criterion_6_duplicate_key_conflicts_and_keeps_original(
    store: SqliteStore, db: Path
) -> None:
    pid = store.save_projection(P, AT)
    other = dataclasses.replace(P, model_version="1.0.1", stats=StatLine(1.0, 2.0, 3.0))
    with pytest.raises(StoreConflictError) as exc:
        store.save_projection(other, AT + timedelta(hours=1))
    assert not isinstance(exc.value, sqlite3.Error)
    assert _query(
        db,
        "SELECT count(*) FROM projections WHERE game_id=? AND player_id=? AND model_name=?",
        (GID, PID_PLAYER, "baseline"),
    ) == [(1,)]
    assert store.get_projection(pid) == StoredProjection(pid, P, AT)
    assert issubclass(StoreConflictError, Exception)
    assert not issubclass(StoreConflictError, sqlite3.Error)


def test_criterion_6_store_usable_after_conflict(store: SqliteStore) -> None:
    store.save_projection(P, AT)
    with pytest.raises(StoreConflictError):
        store.save_projection(P, AT)
    pid2 = store.save_projection(dataclasses.replace(P, model_name="ml_v1"), AT)
    assert store.get_projection(pid2) is not None


# ---- criterion 7 ----


def test_criterion_7_other_model_same_game_player_is_allowed(store: SqliteStore) -> None:
    pid = store.save_projection(P, AT)
    p2 = dataclasses.replace(P, model_name="ml_v1", stats=StatLine(20.0, 5.0, 4.0))
    pid2 = store.save_projection(p2, AT)
    assert pid2 != pid
    assert store.get_projection(pid) == StoredProjection(pid, P, AT)
    assert store.get_projection(pid2) == StoredProjection(pid2, p2, AT)


# ---- criterion 8 ----


def test_criterion_8_get_projection_on_empty_store_is_none(store: SqliteStore) -> None:
    assert store.get_projection(1) is None


# ---- criterion 9 ----


def test_criterion_9_save_result_full_row(store: SqliteStore, db: Path) -> None:
    pid = store.save_projection(P, AT)
    store.save_result(_result(pid))
    assert _query(db, RESULT_SQL, (pid,)) == [
        (1, 36.5, 31, 10, 8, 3.6, -2.1, -1.3, "2026-11-29T14:00:00+00:00")
    ]
    assert _query(db, "SELECT count(*) FROM projection_results") == [(1,)]


# ---- criterion 10 ----


def test_criterion_10_did_not_play_stores_nulls(store: SqliteStore, db: Path) -> None:
    store.save_projection(P, AT)
    pid2 = store.save_projection(dataclasses.replace(P, model_name="ml_v1"), AT)
    store.save_result(ProjectionResult(pid2, False, None, None, None, AT))
    assert _query(db, RESULT_SQL, (pid2,)) == [
        (0, None, None, None, None, None, None, None, "2026-11-28T23:35:00+00:00")
    ]


# ---- criterion 11 ----


def test_criterion_11_second_result_conflicts_and_keeps_first(store: SqliteStore, db: Path) -> None:
    pid = store.save_projection(P, AT)
    store.save_result(_result(pid))
    second = ProjectionResult(pid, False, None, None, None, AT)
    with pytest.raises(StoreConflictError) as exc:
        store.save_result(second)
    assert not isinstance(exc.value, sqlite3.Error)
    assert _query(db, RESULT_SQL, (pid,)) == [
        (1, 36.5, 31, 10, 8, 3.6, -2.1, -1.3, "2026-11-29T14:00:00+00:00")
    ]
    assert _query(db, "SELECT count(*) FROM projection_results") == [(1,)]


# ---- criterion 12 ----


def test_criterion_12_unknown_projection_conflicts_and_writes_nothing(
    store: SqliteStore, db: Path
) -> None:
    with pytest.raises(StoreConflictError) as exc:
        store.save_result(_result(999))
    assert not isinstance(exc.value, sqlite3.Error)
    assert _query(db, "SELECT count(*) FROM projection_results WHERE projection_id = 999") == [(0,)]
    assert _query(db, "SELECT count(*) FROM projection_results") == [(0,)]


def test_criterion_12_unknown_id_with_other_projection_present(
    store: SqliteStore, db: Path
) -> None:
    pid = store.save_projection(P, AT)
    with pytest.raises(StoreConflictError):
        store.save_result(_result(pid + 1))
    assert _query(db, "SELECT count(*) FROM projection_results") == [(0,)]
    store.save_result(_result(pid))  # still usable


# ---- criterion 13 ----


def test_criterion_13_base_types() -> None:
    assert issubclass(base.StoreConflictError, Exception)
    assert [f.name for f in dataclasses.fields(StoredProjection)] == [
        "projection_id",
        "projection",
        "created_at",
    ]
    assert [f.name for f in dataclasses.fields(ProjectionResult)] == [
        "projection_id",
        "did_play",
        "actual",
        "actual_minutes",
        "error",
        "evaluated_at",
    ]
    sp = StoredProjection(1, P, AT)
    pr = _result(1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        sp.projection_id = 2  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        pr.did_play = False  # type: ignore[misc]


# ---- criterion 14 ----


def test_criterion_14_storage_does_not_import_projection_package() -> None:
    files = list((ROOT / "nba_bot" / "storage").rglob("*.py"))
    assert files
    pattern = re.compile(r"nba_bot\.projection|from\s+\.\.projection|from\s+\.projection")
    for f in files:
        assert not pattern.search(f.read_text()), f


# ---- criterion 15 ----


def test_criterion_15_store_declares_four_methods_with_design_signatures() -> None:
    def sig(method: str) -> tuple[list[str], dict[str, object]]:
        fn = getattr(Store, method)
        params = [p for p in inspect.signature(fn).parameters if p != "self"]
        return params, get_type_hints(fn)

    assert sig("record_status") == (
        ["game_id", "status"],
        {"game_id": str, "status": PlayerStatus, "return": type(None)},
    )
    assert sig("save_projection") == (
        ["projection", "at"],
        {"projection": Projection, "at": datetime, "return": int},
    )
    assert sig("get_projection") == (
        ["projection_id"],
        {"projection_id": int, "return": StoredProjection | None},
    )
    assert sig("save_result") == (
        ["result"],
        {"result": ProjectionResult, "return": type(None)},
    )
    public = {n for n in vars(Store) if not n.startswith("_")}
    assert {"record_status", "save_projection", "get_projection", "save_result"} <= public
    s: Store = SqliteStore(":memory:")  # mypy strict checks conformance in CI
    assert s.get_projection(1) is None
    s.close()  # type: ignore[attr-defined]


# ---- criterion 16 ----


def test_criterion_16_lint_format_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}\n{result.stderr}"


# ---- design 3.1 / 4.4: naive datetimes rejected, each write atomic ----


def test_design_3_1_naive_datetimes_rejected_and_nothing_written(
    store: SqliteStore, db: Path
) -> None:
    naive = datetime(2026, 11, 28, 23, 35)
    with pytest.raises(ValueError):
        store.save_projection(P, naive)
    assert _query(db, "SELECT count(*) FROM projections") == [(0,)]

    pid = store.save_projection(P, AT)
    with pytest.raises(ValueError):
        store.save_result(dataclasses.replace(_result(pid), evaluated_at=naive))
    assert _query(db, "SELECT count(*) FROM projection_results") == [(0,)]
    store.save_result(_result(pid))  # still usable


def test_design_4_4_failed_save_projection_leaves_no_row(store: SqliteStore, db: Path) -> None:
    bad: Any = dataclasses.replace(P, stats=StatLine(None, 1.0, 1.0))  # type: ignore[arg-type]
    with pytest.raises((sqlite3.Error, StoreConflictError, TypeError, ValueError, AttributeError)):
        store.save_projection(bad, AT)
    assert _query(db, "SELECT count(*) FROM projections") == [(0,)]
    unserialisable: Any = dataclasses.replace(P, details={"x": object()})  # type: ignore[dict-item]
    with pytest.raises((sqlite3.Error, StoreConflictError, TypeError, ValueError, AttributeError)):
        store.save_projection(unserialisable, AT)
    assert _query(db, "SELECT count(*) FROM projections") == [(0,)]
    pid = store.save_projection(P, AT)  # still usable, ids not corrupted
    assert store.get_projection(pid) == StoredProjection(pid, P, AT)


def test_design_4_4_failed_record_status_and_result_leave_no_row(
    store: SqliteStore, db: Path
) -> None:
    bad_status: Any = PlayerStatus(1, StatusLevel.OUT, None, None, AT)  # type: ignore[arg-type]
    with pytest.raises((sqlite3.Error, StoreConflictError, TypeError, ValueError, AttributeError)):
        store.record_status(GID, bad_status)
    assert _query(db, "SELECT count(*) FROM player_status_snapshots") == [(0,)]

    pid = store.save_projection(P, AT)
    bad_result: Any = dataclasses.replace(_result(pid), evaluated_at=None)  # type: ignore[arg-type]
    with pytest.raises((sqlite3.Error, StoreConflictError, TypeError, ValueError, AttributeError)):
        store.save_result(bad_result)
    assert _query(db, "SELECT count(*) FROM projection_results") == [(0,)]
    store.save_result(_result(pid))
    assert _query(db, "SELECT count(*) FROM projection_results") == [(1,)]


def test_design_4_4_unused_team_import_guard() -> None:
    assert Team is domain.Team
