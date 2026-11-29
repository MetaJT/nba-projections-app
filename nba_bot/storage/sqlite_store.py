"""SQLite implementation of the Store protocol."""

import json
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    Projection,
    ScheduledGame,
    StatLine,
    Team,
    TeamSeasonStats,
)
from nba_bot.storage.base import ProjectionResult, StoreConflictError, StoredProjection
from nba_bot.storage.migrations import apply_migrations


def _to_text(at: datetime) -> str:
    return at.astimezone(UTC).isoformat()


def _from_text(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


_GAME_COLUMNS = "game_id, season, game_date, tipoff_utc, home_team_id, away_team_id, status"
_LOG_FIELDS = (
    "game_id player_id team_id opponent_team_id season game_date is_home minutes "
    "pts reb ast oreb dreb fgm fga fg3m fg3a ftm fta stl blk tov pf plus_minus"
).split()
_LOG_COLUMNS = ", ".join(_LOG_FIELDS)


def _game_from_row(row: tuple[object, ...]) -> ScheduledGame:
    return ScheduledGame(
        game_id=str(row[0]),
        season=str(row[1]),
        game_date=date.fromisoformat(str(row[2])),
        tipoff_utc=_from_text(str(row[3])),
        home_team_id=int(str(row[4])),
        away_team_id=int(str(row[5])),
        status=GameStatus(str(row[6])),
    )


_STATS_FIELDS = (
    "season team_id as_of_date games_played pace def_rating "
    "opp_pts_per100 opp_reb_per100 opp_ast_per100 saved_at"
).split()


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _log_from_row(row: tuple[object, ...]) -> PlayerGameLog:
    values: dict[str, object] = dict(zip(_LOG_FIELDS, row, strict=True))
    values["game_date"] = date.fromisoformat(str(values["game_date"]))
    values["is_home"] = bool(values["is_home"])
    values["minutes"] = float(str(values["minutes"]))
    return PlayerGameLog(**values)  # type: ignore[arg-type]


_PROJECTION_FIELDS = (
    "projection_id game_id player_id model_name model_version pts reb ast "
    "expected_minutes details_json created_at"
).split()
_PROJECTION_COLUMNS = ", ".join(_PROJECTION_FIELDS)


def _projection_from_row(row: tuple[object, ...]) -> StoredProjection:
    v: dict[str, object] = dict(zip(_PROJECTION_FIELDS, row, strict=True))
    return StoredProjection(
        projection_id=int(str(v["projection_id"])),
        projection=Projection(
            player_id=int(str(v["player_id"])),
            game_id=str(v["game_id"]),
            model_name=str(v["model_name"]),
            model_version=str(v["model_version"]),
            stats=StatLine(float(str(v["pts"])), float(str(v["reb"])), float(str(v["ast"]))),
            expected_minutes=float(str(v["expected_minutes"])),
            details=json.loads(str(v["details_json"])),
        ),
        created_at=_from_text(str(v["created_at"])),
    )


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

    def upsert_games(self, games: Sequence[ScheduledGame], at: datetime) -> None:
        stamp = _to_text(at)
        with self._transaction():
            self._conn.executemany(
                f"INSERT INTO games ({_GAME_COLUMNS}, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(game_id) DO UPDATE SET "
                "season = excluded.season, game_date = excluded.game_date, "
                "tipoff_utc = excluded.tipoff_utc, home_team_id = excluded.home_team_id, "
                "away_team_id = excluded.away_team_id, status = excluded.status, "
                "updated_at = excluded.updated_at",
                [
                    (
                        g.game_id,
                        g.season,
                        g.game_date.isoformat(),
                        _to_text(g.tipoff_utc),
                        g.home_team_id,
                        g.away_team_id,
                        g.status.value,
                        stamp,
                    )
                    for g in games
                ],
            )

    def get_game(self, game_id: str) -> ScheduledGame | None:
        row = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE game_id = ?", (game_id,)
        ).fetchone()
        return None if row is None else _game_from_row(row)

    def games_on(self, game_date: date) -> list[ScheduledGame]:
        rows = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE game_date = ? ORDER BY tipoff_utc, game_id",
            (game_date.isoformat(),),
        ).fetchall()
        return [_game_from_row(r) for r in rows]

    def games_tipping_between(self, start_utc: datetime, end_utc: datetime) -> list[ScheduledGame]:
        _require_aware(start_utc, "start_utc")
        _require_aware(end_utc, "end_utc")
        rows = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE tipoff_utc >= ? AND tipoff_utc < ? "
            "ORDER BY tipoff_utc, game_id",
            (_to_text(start_utc), _to_text(end_utc)),
        ).fetchall()
        return [_game_from_row(r) for r in rows]

    def team_played_on(self, team_id: int, game_date: date) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM games WHERE game_date = ? AND status != ? "
            "AND (home_team_id = ? OR away_team_id = ?) LIMIT 1",
            (game_date.isoformat(), GameStatus.POSTPONED.value, team_id, team_id),
        ).fetchone()
        return row is not None

    def save_team_stats(self, stats: Sequence[TeamSeasonStats], as_of: date, at: datetime) -> None:
        stamp = _to_text(at)
        placeholders = ", ".join("?" for _ in _STATS_FIELDS)
        rows = [
            (
                s.season,
                s.team_id,
                as_of.isoformat(),
                s.games_played,
                s.pace,
                s.def_rating,
                s.opp_pts_per100,
                s.opp_reb_per100,
                s.opp_ast_per100,
                stamp,
            )
            for s in stats
        ]
        with self._transaction():
            self._conn.executemany(
                f"INSERT INTO team_stats ({', '.join(_STATS_FIELDS)}) VALUES ({placeholders}) "
                "ON CONFLICT(season, team_id, as_of_date) DO NOTHING",
                rows,
            )

    def team_stats_as_of(self, season: str, on_or_before: date) -> dict[int, TeamSeasonStats]:
        rows = self._conn.execute(
            "SELECT t.team_id, t.season, t.games_played, t.pace, t.def_rating, "
            "t.opp_pts_per100, t.opp_reb_per100, t.opp_ast_per100 FROM team_stats t "
            "JOIN (SELECT team_id, MAX(as_of_date) AS d FROM team_stats "
            "WHERE season = ? AND as_of_date <= ? GROUP BY team_id) m "
            "ON t.team_id = m.team_id AND t.as_of_date = m.d WHERE t.season = ?",
            (season, on_or_before.isoformat(), season),
        ).fetchall()
        return {r[0]: TeamSeasonStats(*r) for r in rows}

    def upsert_player_game_logs(self, logs: Sequence[PlayerGameLog]) -> None:
        placeholders = ", ".join("?" for _ in _LOG_FIELDS)
        updates = ", ".join(
            f"{c} = excluded.{c}" for c in _LOG_FIELDS if c not in ("game_id", "player_id")
        )
        rows = []
        for log in logs:
            row = [getattr(log, f) for f in _LOG_FIELDS]
            row[_LOG_FIELDS.index("game_date")] = log.game_date.isoformat()
            row[_LOG_FIELDS.index("is_home")] = 1 if log.is_home else 0
            rows.append(tuple(row))
        with self._transaction():
            self._conn.executemany(
                f"INSERT INTO player_game_logs ({_LOG_COLUMNS}) VALUES ({placeholders}) "
                f"ON CONFLICT(game_id, player_id) DO UPDATE SET {updates}",
                rows,
            )

    def player_logs_before(self, player_id: int, season: str, before: date) -> list[PlayerGameLog]:
        rows = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs "
            "WHERE player_id = ? AND season = ? AND game_date < ? "
            "ORDER BY game_date DESC, game_id DESC",
            (player_id, season, before.isoformat()),
        ).fetchall()
        return [_log_from_row(r) for r in rows]

    def get_game_log(self, game_id: str, player_id: int) -> PlayerGameLog | None:
        row = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs WHERE game_id = ? AND player_id = ?",
            (game_id, player_id),
        ).fetchone()
        return None if row is None else _log_from_row(row)

    def record_status(self, game_id: str, status: PlayerStatus) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO player_status_snapshots "
                "(player_id, game_id, level, detail, source, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    status.player_id,
                    game_id,
                    status.level.value,
                    status.detail,
                    status.source,
                    _to_text(status.fetched_at),
                ),
            )

    def save_projection(self, projection: Projection, at: datetime) -> int:
        _require_aware(at, "at")
        try:
            with self._transaction():
                cur = self._conn.execute(
                    "INSERT INTO projections (game_id, player_id, model_name, model_version, "
                    "pts, reb, ast, expected_minutes, details_json, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        projection.game_id,
                        projection.player_id,
                        projection.model_name,
                        projection.model_version,
                        projection.stats.pts,
                        projection.stats.reb,
                        projection.stats.ast,
                        projection.expected_minutes,
                        json.dumps(projection.details, sort_keys=True),
                        _to_text(at),
                    ),
                )
                projection_id = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise StoreConflictError(
                f"projection already exists for game {projection.game_id}, "
                f"player {projection.player_id}, model {projection.model_name}"
            ) from exc
        assert projection_id is not None
        return projection_id

    def get_projection(self, projection_id: int) -> StoredProjection | None:
        row = self._conn.execute(
            f"SELECT {_PROJECTION_COLUMNS} FROM projections WHERE projection_id = ?",
            (projection_id,),
        ).fetchone()
        return None if row is None else _projection_from_row(row)

    def save_result(self, result: ProjectionResult) -> None:
        _require_aware(result.evaluated_at, "evaluated_at")
        actual, error = result.actual, result.error
        try:
            with self._transaction():
                exists = self._conn.execute(
                    "SELECT 1 FROM projections WHERE projection_id = ?",
                    (result.projection_id,),
                ).fetchone()
                if exists is None:
                    raise StoreConflictError(f"no projection {result.projection_id}")
                self._conn.execute(
                    "INSERT INTO projection_results (projection_id, did_play, actual_minutes, "
                    "actual_pts, actual_reb, actual_ast, err_pts, err_reb, err_ast, "
                    "evaluated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        result.projection_id,
                        1 if result.did_play else 0,
                        result.actual_minutes,
                        None if actual is None else actual.pts,
                        None if actual is None else actual.reb,
                        None if actual is None else actual.ast,
                        None if error is None else error.pts,
                        None if error is None else error.reb,
                        None if error is None else error.ast,
                        _to_text(result.evaluated_at),
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise StoreConflictError(
                f"result already exists for projection {result.projection_id}"
            ) from exc
