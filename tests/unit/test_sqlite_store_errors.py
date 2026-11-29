"""Unit tests for StoreError wrapping, aware datetimes and the guarded ROLLBACK."""

import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from nba_bot.domain import (
    GameStatus,
    PlayerInfo,
    PlayerStatus,
    Projection,
    ScheduledGame,
    StatLine,
    StatusLevel,
    Team,
    TeamSeasonStats,
)
from nba_bot.storage.base import (
    ProjectionResult,
    StoreConflictError,
    StoreError,
)
from nba_bot.storage.sqlite_store import SqliteStore

AT = datetime(2026, 11, 28, 23, 35, tzinfo=UTC)
NAIVE = datetime(2026, 11, 28, 12, 0)
GAME = ScheduledGame("g1", "2026-27", date(2026, 11, 28), AT, 1, 2, GameStatus.SCHEDULED)
PROJ = Projection(7, "g1", "baseline", "1", StatLine(1.0, 2.0, 3.0), 30.0, {})


def _store() -> SqliteStore:
    store = SqliteStore(":memory:")
    store.upsert_teams([Team(1, "AAA", "A"), Team(2, "BBB", "B")])
    store.upsert_games([GAME], AT)
    return store


def test_error_hierarchy() -> None:
    assert issubclass(StoreError, Exception)
    assert not issubclass(StoreError, sqlite3.Error)
    assert issubclass(StoreConflictError, StoreError)


def test_not_null_failure_is_store_error_not_conflict() -> None:
    store = _store()
    bad = Projection(7, "g1", "baseline", "1", StatLine(None, 1.0, 1.0), 30.0, {})  # type: ignore[arg-type]
    with pytest.raises(StoreError) as ei:
        store.save_projection(bad, AT)
    assert not isinstance(ei.value, StoreConflictError)
    assert isinstance(ei.value.__cause__, sqlite3.IntegrityError)
    assert str(ei.value).startswith("save_projection: ")
    assert store._conn.execute("SELECT COUNT(*) FROM projections").fetchone()[0] == 0


def test_duplicate_projection_is_conflict() -> None:
    store = _store()
    pid = store.save_projection(PROJ, AT)
    with pytest.raises(StoreConflictError):
        store.save_projection(PROJ, AT)
    stored = store.get_projection(pid)
    assert stored is not None and stored.projection == PROJ


def test_save_result_conflicts_and_bad_input() -> None:
    store = _store()
    pid = store.save_projection(PROJ, AT)
    bad = ProjectionResult(pid, None, None, None, None, AT)  # type: ignore[arg-type]
    with pytest.raises(StoreError) as ei:
        store.save_result(bad)
    assert not isinstance(ei.value, StoreConflictError)
    assert store._conn.execute("SELECT COUNT(*) FROM projection_results").fetchone()[0] == 0
    good = ProjectionResult(pid, False, None, None, None, AT)
    store.save_result(good)
    with pytest.raises(StoreConflictError):
        store.save_result(good)
    with pytest.raises(StoreConflictError):
        store.save_result(ProjectionResult(999, False, None, None, None, AT))


def test_record_status_bad_input_is_store_error() -> None:
    store = _store()
    status = PlayerStatus(7, StatusLevel.AVAILABLE, None, None, AT)  # type: ignore[arg-type]
    with pytest.raises(StoreError) as ei:
        store.record_status("g1", status)
    assert str(ei.value).startswith("record_status: ")
    assert isinstance(ei.value.__cause__, sqlite3.IntegrityError)


def test_read_error_is_store_error() -> None:
    store = SqliteStore(":memory:")
    store._conn.execute("DROP TABLE teams")
    with pytest.raises(StoreError) as ei:
        store.get_team(1)
    assert str(ei.value).startswith("get_team: ")
    assert isinstance(ei.value.__cause__, sqlite3.OperationalError)


def test_init_missing_directory_is_store_error(tmp_path: Path) -> None:
    with pytest.raises(StoreError) as ei:
        SqliteStore(tmp_path / "nope" / "s.sqlite3")
    assert isinstance(ei.value.__cause__, sqlite3.Error)


def test_init_non_database_file_is_store_error(tmp_path: Path) -> None:
    path = tmp_path / "s.sqlite3"
    path.write_text("not a database " * 300, encoding="utf-8")
    with pytest.raises(StoreError) as ei:
        SqliteStore(path)
    assert isinstance(ei.value.__cause__, sqlite3.DatabaseError)


def test_naive_datetimes_rejected_before_any_write() -> None:
    store = _store()
    tables = ["teams", "players", "games", "fetch_log", "team_stats", "projections", "posts"]

    def counts() -> list[int]:
        return [store._conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables]

    stats = TeamSeasonStats(1, "2026-27", 10, 99.0, 110.0, 100.0, 40.0, 25.0)
    calls: dict[str, Callable[[], object]] = {
        "at": lambda: store.upsert_players([PlayerInfo(7, "P", 1)], NAIVE),
        "at ": lambda: store.upsert_games([GAME], NAIVE),
        "at  ": lambda: store.mark_fetched("r", NAIVE),
        "at   ": lambda: store.save_team_stats([stats], date(2026, 11, 28), NAIVE),
        "at    ": lambda: store.save_projection(PROJ, NAIVE),
        "fetched_at": lambda: store.record_status(
            "g1", PlayerStatus(7, StatusLevel.AVAILABLE, None, "src", NAIVE)
        ),
        "start_utc": lambda: store.games_tipping_between(NAIVE, AT),
        "end_utc": lambda: store.games_tipping_between(AT, NAIVE),
    }
    before = counts()
    for name, call in calls.items():
        with pytest.raises(ValueError, match=name.strip()):
            call()
    assert counts() == before


def test_naive_tipoff_in_batch_writes_nothing() -> None:
    store = SqliteStore(":memory:")
    store.upsert_teams([Team(1, "AAA", "A"), Team(2, "BBB", "B")])
    g2 = ScheduledGame("g2", "2026-27", date(2026, 11, 28), NAIVE, 1, 2, GameStatus.SCHEDULED)
    with pytest.raises(ValueError, match="tipoff_utc"):
        store.upsert_games([GAME, g2], AT)
    assert store.get_game("g1") is None and store.get_game("g2") is None


def test_transaction_keeps_original_error_after_rollback() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(RuntimeError, match="original"):
        with store._transaction():
            store._conn.execute("ROLLBACK")
            raise RuntimeError("original")
    assert store._conn.in_transaction is False
