"""SQLite implementation of the Store protocol."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from nba_bot.domain import PlayerInfo, Team
from nba_bot.storage.migrations import apply_migrations


def _to_text(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _from_text(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


class SqliteStore:
    def __init__(self, path: Path | str) -> None:
        self._conn = sqlite3.connect(str(path), isolation_level=None)
        try:
            apply_migrations(self._conn)
        except BaseException:
            if self._conn.in_transaction:
                self._conn.rollback()
            self._conn.close()
            raise

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def close(self) -> None:
        self._conn.close()

    def upsert_teams(self, teams: Sequence[Team]) -> None:
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO teams (team_id, abbr, name) VALUES (?, ?, ?) "
                "ON CONFLICT(team_id) DO UPDATE SET abbr = excluded.abbr, name = excluded.name",
                [(t.team_id, t.abbr, t.name) for t in teams],
            )

    def get_team(self, team_id: int) -> Team | None:
        row = self._conn.execute(
            "SELECT team_id, abbr, name FROM teams WHERE team_id = ?", (team_id,)
        ).fetchone()
        return None if row is None else Team(row[0], row[1], row[2])

    def upsert_players(self, players: Sequence[PlayerInfo], at: datetime) -> None:
        stamp = _to_text(at)
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO players (player_id, full_name, team_id, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(player_id) DO UPDATE SET "
                "full_name = excluded.full_name, team_id = excluded.team_id, "
                "updated_at = excluded.updated_at",
                [(p.player_id, p.full_name, p.team_id, stamp) for p in players],
            )

    def get_player(self, player_id: int) -> PlayerInfo | None:
        row = self._conn.execute(
            "SELECT player_id, full_name, team_id FROM players WHERE player_id = ?",
            (player_id,),
        ).fetchone()
        return None if row is None else PlayerInfo(row[0], row[1], row[2])

    def last_fetched(self, resource: str) -> datetime | None:
        row = self._conn.execute(
            "SELECT fetched_at FROM fetch_log WHERE resource = ?", (resource,)
        ).fetchone()
        return None if row is None else _from_text(row[0])

    def mark_fetched(self, resource: str, at: datetime) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO fetch_log (resource, fetched_at) VALUES (?, ?) "
                "ON CONFLICT(resource) DO UPDATE SET fetched_at = excluded.fetched_at",
                (resource, _to_text(at)),
            )
