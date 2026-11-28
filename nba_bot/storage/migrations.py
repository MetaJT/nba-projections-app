"""Ordered schema migrations, tracked with PRAGMA user_version.

Later tickets append to MIGRATIONS. Existing migrations are never edited.
"""

import sqlite3

MIGRATIONS: list[str] = [
    # 1: reference data and fetch log
    """
    CREATE TABLE teams (
        team_id INTEGER PRIMARY KEY,
        abbr TEXT NOT NULL,
        name TEXT NOT NULL
    );
    CREATE TABLE players (
        player_id INTEGER PRIMARY KEY,
        full_name TEXT NOT NULL,
        team_id INTEGER NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE fetch_log (
        resource TEXT PRIMARY KEY,
        fetched_at TEXT NOT NULL
    );
    """,
]


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply, in order, every migration above the database's user_version."""
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    for index in range(current, len(MIGRATIONS)):
        conn.executescript(
            f"BEGIN;\n{MIGRATIONS[index]}\nPRAGMA user_version = {index + 1};\nCOMMIT;"
        )
