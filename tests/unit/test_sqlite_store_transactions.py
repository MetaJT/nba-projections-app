"""Unit tests for SqliteStore._transaction: COMMIT failure rolls back, busy timeout."""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from nba_bot.domain import PostKind, PostStatus, Team
from nba_bot.storage.base import PostRecord, StoreError
from nba_bot.storage.sqlite_store import SqliteStore

T = datetime(2026, 11, 27, 23, 35, tzinfo=UTC)


def _post() -> PostRecord:
    return PostRecord(
        post_key="k1",
        kind=PostKind.PREGAME,
        content="text",
        status=PostStatus.CLAIMED,
        run_id="100-1",
        claimed_at=T,
    )


@pytest.fixture
def locked(tmp_path: Path) -> Iterator[tuple[SqliteStore, sqlite3.Connection]]:
    db = tmp_path / "s.sqlite3"
    store = SqliteStore(db)
    store._conn.execute("PRAGMA busy_timeout = 0")
    other = sqlite3.connect(str(db), isolation_level=None)
    other.execute("BEGIN")
    other.execute("SELECT * FROM posts").fetchall()
    yield store, other
    other.close()
    store.close()


def test_busy_timeout_is_five_seconds(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "s.sqlite3")
    try:
        assert store._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        store.close()


def test_claim_post_commit_failure_rolls_back(
    locked: tuple[SqliteStore, sqlite3.Connection],
) -> None:
    store, _ = locked
    with pytest.raises(StoreError) as ei:
        store.claim_post(_post())
    assert isinstance(ei.value.__cause__, sqlite3.OperationalError)
    assert str(ei.value).startswith("claim_post: ")
    assert store._conn.in_transaction is False
    assert store.get_post("k1") is None


def test_upsert_teams_commit_failure_rolls_back(
    locked: tuple[SqliteStore, sqlite3.Connection],
) -> None:
    store, _ = locked
    with pytest.raises(StoreError):
        store.upsert_teams([Team(1, "AAA", "A")])
    assert store._conn.in_transaction is False
    assert store.get_team(1) is None


def test_claim_post_succeeds_after_lock_released(
    locked: tuple[SqliteStore, sqlite3.Connection], tmp_path: Path
) -> None:
    store, other = locked
    with pytest.raises(StoreError):
        store.claim_post(_post())
    other.execute("ROLLBACK")
    assert store.claim_post(_post()) is True
    fresh = sqlite3.connect(str(tmp_path / "s.sqlite3"))
    try:
        assert fresh.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 1
    finally:
        fresh.close()


def test_body_failure_still_rolls_back(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "s.sqlite3")
    try:
        with pytest.raises(StoreError):
            store.upsert_teams([Team(1, "AAA", "A"), Team(2, None, "B")])  # type: ignore[arg-type]
        assert store._conn.in_transaction is False
        assert store.get_team(1) is None
    finally:
        store.close()
