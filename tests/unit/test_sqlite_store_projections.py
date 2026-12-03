"""Unit tests for status snapshots, projections, and results in SqliteStore."""

import inspect
import json
import sqlite3
from dataclasses import FrozenInstanceError, fields, is_dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nba_bot.domain import PlayerStatus, Projection, StatLine, StatusLevel, TeamSeasonStats
from nba_bot.storage.base import ProjectionResult, Store, StoreConflictError, StoredProjection
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

AT = datetime(2026, 11, 28, 23, 35, tzinfo=UTC)
P = Projection(
    203999,
    "0022600301",
    "baseline",
    "1.0.0",
    StatLine(27.4, 12.1, 9.3),
    35.2,
    {"rate_pts": 0.78, "b2b_factor": 1.0},
)


def _rows(store: SqliteStore, sql: str) -> list[tuple[object, ...]]:
    return store._conn.execute(sql).fetchall()


def test_schema() -> None:
    store = SqliteStore(":memory:")
    conn = store._conn
    cols = {
        t: [(r[1], r[2], r[3], r[5]) for r in conn.execute(f"PRAGMA table_info({t})")]
        for t in ("player_status_snapshots", "projections", "projection_results")
    }
    assert cols["player_status_snapshots"] == [
        ("id", "INTEGER", 0, 1),
        ("player_id", "INTEGER", 1, 0),
        ("game_id", "TEXT", 1, 0),
        ("level", "TEXT", 1, 0),
        ("detail", "TEXT", 0, 0),
        ("source", "TEXT", 1, 0),
        ("fetched_at", "TEXT", 1, 0),
    ]
    assert cols["projections"][0] == ("projection_id", "INTEGER", 0, 1)
    assert [c[0] for c in cols["projections"]] == [
        "projection_id", "game_id", "player_id", "model_name", "model_version",
        "pts", "reb", "ast", "expected_minutes", "details_json", "created_at",
    ]  # fmt: skip
    assert all(c[2] == 1 for c in cols["projections"][1:])
    assert cols["projection_results"][0] == ("projection_id", "INTEGER", 0, 1)
    assert [(c[0], c[2]) for c in cols["projection_results"][1:]] == [
        ("did_play", 1), ("actual_minutes", 0), ("actual_pts", 0), ("actual_reb", 0),
        ("actual_ast", 0), ("err_pts", 0), ("err_reb", 0), ("err_ast", 0),
        ("evaluated_at", 1),
    ]  # fmt: skip
    sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'projections'").fetchone()[0]
    assert "AUTOINCREMENT" in sql
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'player_status_snapshots'"
    ).fetchone()[0]
    assert "AUTOINCREMENT" in sql
    uniques = [
        [c[2] for c in conn.execute(f"PRAGMA index_info({i[1]})")]
        for i in conn.execute("PRAGMA index_list(projections)")
        if i[2] == 1
    ]
    assert uniques == [["game_id", "player_id", "model_name"]]
    fk = conn.execute("PRAGMA foreign_key_list(projection_results)").fetchall()
    assert [(r[2], r[3], r[4]) for r in fk] == [("projections", "projection_id", "projection_id")]


def test_upgrade_from_version_3(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("BEGIN;" + "".join(MIGRATIONS[:3]) + "PRAGMA user_version = 3;COMMIT;")
    conn.commit()
    conn.close()
    first = SqliteStore(path)
    first.save_team_stats(
        [TeamSeasonStats(1, "2026-27", 5, 99.0, 110.0, 1.0, 2.0, 3.0)], date(2026, 11, 1), AT
    )
    first.close()
    store = SqliteStore(path)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert 1 in store.team_stats_as_of("2026-27", date(2026, 11, 2))
    assert _rows(store, "SELECT name FROM sqlite_master WHERE name = 'projections'")


def test_record_status_appends_utc() -> None:
    store = SqliteStore(":memory:")
    ny = datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    status = PlayerStatus(203999, StatusLevel.QUESTIONABLE, None, "espn", ny)
    store.record_status("0022600301", status)
    store.record_status("0022600301", status)
    rows = _rows(
        store,
        "SELECT player_id, game_id, level, detail, source, fetched_at FROM player_status_snapshots",
    )
    assert (
        rows
        == [(203999, "0022600301", "questionable", None, "espn", "2026-11-28T14:00:00+00:00")] * 2
    )


def test_record_status_detail_kept() -> None:
    store = SqliteStore(":memory:")
    store.record_status("g", PlayerStatus(1, StatusLevel.OUT, "Left ankle", "espn", AT))
    assert _rows(store, "SELECT detail FROM player_status_snapshots") == [("Left ankle",)]


def test_save_and_get_projection() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    got = store.get_projection(pid)
    assert got == StoredProjection(pid, P, AT)
    assert got is not None and got.created_at.utcoffset() == timedelta(0)
    row = _rows(store, "SELECT details_json, created_at FROM projections")[0]
    assert row == (json.dumps(P.details, sort_keys=True), "2026-11-28T23:35:00+00:00")


def test_get_projection_missing() -> None:
    assert SqliteStore(":memory:").get_projection(1) is None


def test_save_projection_duplicate_conflicts() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    other = Projection(
        P.player_id, P.game_id, P.model_name, "1.0.1", StatLine(1.0, 2.0, 3.0), 20.0, {}
    )
    with pytest.raises(StoreConflictError) as info:
        store.save_projection(other, AT)
    assert not isinstance(info.value, sqlite3.Error)
    assert _rows(store, "SELECT COUNT(*) FROM projections") == [(1,)]
    assert store.get_projection(pid) == StoredProjection(pid, P, AT)


def test_save_projection_other_model_ok() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    ml = Projection(P.player_id, P.game_id, "ml_v1", "1", StatLine(1.0, 2.0, 3.0), 20.0, {"x": 1.0})
    pid2 = store.save_projection(ml, AT)
    assert pid2 != pid
    assert store.get_projection(pid) is not None and store.get_projection(pid2) is not None


def test_save_projection_naive_rejected() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(ValueError):
        store.save_projection(P, datetime(2026, 11, 28, 23, 35))
    assert _rows(store, "SELECT COUNT(*) FROM projections") == [(0,)]


def test_save_projection_unserializable_details_writes_nothing() -> None:
    store = SqliteStore(":memory:")
    bad = Projection(1, "g", "m", "1", StatLine(1.0, 1.0, 1.0), 1.0, {"a": object()})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        store.save_projection(bad, AT)
    assert _rows(store, "SELECT COUNT(*) FROM projections") == [(0,)]
    assert not store._conn.in_transaction


def test_save_result_full_and_did_not_play() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    other = Projection(5, "g2", "baseline", "1", StatLine(1.0, 1.0, 1.0), 10.0, {})
    pid2 = store.save_projection(other, AT)
    ev = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)
    store.save_result(
        ProjectionResult(pid, True, StatLine(31, 10, 8), 36.5, StatLine(3.6, -2.1, -1.3), ev)
    )
    store.save_result(ProjectionResult(pid2, False, None, None, None, AT))
    sql = (
        "SELECT did_play, actual_minutes, actual_pts, actual_reb, actual_ast, "
        "err_pts, err_reb, err_ast, evaluated_at FROM projection_results WHERE projection_id = "
    )
    assert _rows(store, sql + str(pid)) == [
        (1, 36.5, 31, 10, 8, 3.6, -2.1, -1.3, "2026-11-29T14:00:00+00:00")
    ]
    assert _rows(store, sql + str(pid2)) == [
        (0, None, None, None, None, None, None, None, "2026-11-28T23:35:00+00:00")
    ]


def test_save_result_duplicate_conflicts() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    first = ProjectionResult(pid, True, StatLine(31, 10, 8), 36.5, StatLine(3.6, -2.1, -1.3), AT)
    store.save_result(first)
    with pytest.raises(StoreConflictError) as info:
        store.save_result(ProjectionResult(pid, False, None, None, None, AT))
    assert not isinstance(info.value, sqlite3.Error)
    assert _rows(store, "SELECT did_play, actual_pts FROM projection_results") == [(1, 31)]


def test_save_result_unknown_projection_conflicts() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(StoreConflictError):
        store.save_result(ProjectionResult(999, False, None, None, None, AT))
    assert _rows(store, "SELECT COUNT(*) FROM projection_results") == [(0,)]
    assert not store._conn.in_transaction


def test_save_result_naive_rejected() -> None:
    store = SqliteStore(":memory:")
    pid = store.save_projection(P, AT)
    with pytest.raises(ValueError):
        store.save_result(ProjectionResult(pid, False, None, None, None, datetime(2026, 1, 1)))
    assert _rows(store, "SELECT COUNT(*) FROM projection_results") == [(0,)]


def test_base_types() -> None:
    assert issubclass(StoreConflictError, Exception)
    assert is_dataclass(StoredProjection) and is_dataclass(ProjectionResult)
    assert [f.name for f in fields(StoredProjection)] == [
        "projection_id", "projection", "created_at",
    ]  # fmt: skip
    assert [f.name for f in fields(ProjectionResult)] == [
        "projection_id", "did_play", "actual", "actual_minutes", "error", "evaluated_at",
    ]  # fmt: skip
    sr = StoredProjection(1, P, AT)
    with pytest.raises(FrozenInstanceError):
        sr.projection_id = 2  # type: ignore[misc]


def test_store_protocol_new_methods() -> None:
    _store: Store = SqliteStore(":memory:")
    # mypy checks that SqliteStore conforms to Store; nothing to assert at runtime.
    expected = {
        "record_status": ["game_id", "status"],
        "save_projection": ["projection", "at"],
        "get_projection": ["projection_id"],
        "save_result": ["result"],
    }
    for name, params in expected.items():
        assert list(inspect.signature(getattr(Store, name)).parameters)[1:] == params


def test_storage_does_not_import_projection() -> None:
    storage = Path(__file__).resolve().parents[2] / "nba_bot" / "storage"
    paths = list(storage.glob("*.py"))
    assert paths, f"no .py files found in {storage}"
    for path in paths:
        text = path.read_text()
        assert "nba_bot.projection" not in text
        assert "from .projection" not in text and "from ..projection" not in text
