"""Unit tests for storage/migrations.py and schema creation."""

import sqlite3
from pathlib import Path

from nba_bot.domain import Team
from nba_bot.storage.migrations import MIGRATIONS, apply_migrations
from nba_bot.storage.sqlite_store import SqliteStore

EXPECTED = {
    "teams": [
        ("team_id", "INTEGER", 0, 1),
        ("abbr", "TEXT", 1, 0),
        ("name", "TEXT", 1, 0),
    ],
    "players": [
        ("player_id", "INTEGER", 0, 1),
        ("full_name", "TEXT", 1, 0),
        ("team_id", "INTEGER", 0, 0),
        ("updated_at", "TEXT", 1, 0),
    ],
    "fetch_log": [
        ("resource", "TEXT", 0, 1),
        ("fetched_at", "TEXT", 1, 0),
    ],
}


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, int, int]]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [(r[1], r[2], r[3], r[5]) for r in rows]


def test_schema_matches_design() -> None:
    store = SqliteStore(":memory:")
    conn = store._conn
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(EXPECTED) <= names
    for table, cols in EXPECTED.items():
        assert _columns(conn, table) == cols


def test_user_version_equals_migration_count() -> None:
    store = SqliteStore(":memory:")
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)


def test_reopen_does_not_reapply(tmp_path: Path) -> None:
    db = tmp_path / "bot.sqlite3"
    first = SqliteStore(db)
    first.upsert_teams([Team(1610612743, "DEN", "Denver Nuggets")])
    first.close()
    second = SqliteStore(db)
    assert second._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert second.get_team(1610612743) == Team(1610612743, "DEN", "Denver Nuggets")


def test_fresh_file_gets_all_migrations(tmp_path: Path) -> None:
    db = tmp_path / "fresh.sqlite3"
    sqlite3.connect(db).close()
    store = SqliteStore(db)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    for table, cols in EXPECTED.items():
        assert _columns(store._conn, table) == cols


def test_only_migrations_above_user_version_run() -> None:
    conn = sqlite3.connect(":memory:")
    apply_migrations(conn)
    apply_migrations(conn)  # second call would fail on CREATE TABLE if it reapplied
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
