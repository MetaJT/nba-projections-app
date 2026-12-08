"""SQLite implementation of the Store protocol."""

import functools
import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Concatenate, cast

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PlayerStatus,
    PositionGroup,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
    Team,
    TeamSeasonStats,
)
from nba_bot.storage.base import (
    PostRecord,
    ProjectionResult,
    StoreConflictError,
    StoredProjection,
    StoreError,
)
from nba_bot.storage.migrations import apply_migrations


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _to_text(at: datetime, name: str) -> str:
    """Return `at` as UTC ISO text (`+00:00`); every write and compare goes through here."""
    _require_aware(at, name)
    return at.astimezone(UTC).isoformat()


def _from_text(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


_GAME_COLUMNS = "game_id, season, game_date, tipoff_utc, home_team_id, away_team_id, status"
_LOG_FIELDS = (
    "game_id player_id team_id opponent_team_id season game_date is_home minutes "
    "pts reb ast oreb dreb fgm fga fg3m fg3a ftm fta stl blk tov pf plus_minus"
).split()
_LOG_COLUMNS = ", ".join(_LOG_FIELDS)


def _int(value: object) -> int:
    """Convert one INTEGER column to `int` (sqlite3 returns an int; `int()` makes it explicit)."""
    return int(cast(int, value))


def _float(value: object) -> float:
    """Convert one REAL column to `float`."""
    return float(cast(float, value))


def _game_from_row(row: tuple[object, ...]) -> ScheduledGame:
    return ScheduledGame(
        game_id=str(row[0]),
        season=str(row[1]),
        game_date=date.fromisoformat(str(row[2])),
        tipoff_utc=_from_text(str(row[3])),
        home_team_id=_int(row[4]),
        away_team_id=_int(row[5]),
        status=GameStatus(str(row[6])),
    )


_STATS_FIELDS = (
    "season team_id as_of_date games_played pace def_rating "
    "opp_pts_per100 opp_reb_per100 opp_ast_per100 saved_at"
).split()


def _team_stats_from_row(row: tuple[object, ...]) -> TeamSeasonStats:
    """Build a `TeamSeasonStats` from the `team_stats_as_of` SELECT column order."""
    return TeamSeasonStats(
        team_id=_int(row[0]),
        season=str(row[1]),
        games_played=_int(row[2]),
        pace=_float(row[3]),
        def_rating=_float(row[4]),
        opp_pts_per100=_float(row[5]),
        opp_reb_per100=_float(row[6]),
        opp_ast_per100=_float(row[7]),
    )


def _log_from_row(row: tuple[object, ...]) -> PlayerGameLog:
    v: dict[str, object] = dict(zip(_LOG_FIELDS, row, strict=True))
    return PlayerGameLog(
        game_id=str(v["game_id"]),
        player_id=_int(v["player_id"]),
        team_id=_int(v["team_id"]),
        opponent_team_id=_int(v["opponent_team_id"]),
        season=str(v["season"]),
        game_date=date.fromisoformat(str(v["game_date"])),
        is_home=bool(v["is_home"]),
        minutes=_float(v["minutes"]),
        pts=_int(v["pts"]),
        reb=_int(v["reb"]),
        ast=_int(v["ast"]),
        oreb=_int(v["oreb"]),
        dreb=_int(v["dreb"]),
        fgm=_int(v["fgm"]),
        fga=_int(v["fga"]),
        fg3m=_int(v["fg3m"]),
        fg3a=_int(v["fg3a"]),
        ftm=_int(v["ftm"]),
        fta=_int(v["fta"]),
        stl=_int(v["stl"]),
        blk=_int(v["blk"]),
        tov=_int(v["tov"]),
        pf=_int(v["pf"]),
        plus_minus=_int(v["plus_minus"]),
    )


_PROJECTION_FIELDS = (
    "projection_id game_id player_id model_name model_version pts reb ast "
    "expected_minutes details_json created_at"
).split()
_PROJECTION_COLUMNS = ", ".join(_PROJECTION_FIELDS)


def _projection_from_row(row: tuple[object, ...]) -> StoredProjection:
    v: dict[str, object] = dict(zip(_PROJECTION_FIELDS, row, strict=True))
    return StoredProjection(
        projection_id=_int(v["projection_id"]),
        projection=Projection(
            player_id=_int(v["player_id"]),
            game_id=str(v["game_id"]),
            model_name=str(v["model_name"]),
            model_version=str(v["model_version"]),
            stats=StatLine(_float(v["pts"]), _float(v["reb"]), _float(v["ast"])),
            expected_minutes=_float(v["expected_minutes"]),
            details=json.loads(str(v["details_json"])),
        ),
        created_at=_from_text(str(v["created_at"])),
    )


_RESULT_FIELDS = (
    "projection_id did_play actual_minutes actual_pts actual_reb actual_ast "
    "err_pts err_reb err_ast evaluated_at"
).split()
_PUBLISHED = (
    "EXISTS (SELECT 1 FROM posts po WHERE po.projection_id = p.projection_id "
    "AND po.kind = ? AND po.status = ?)"
)


def _result_from_row(row: tuple[object, ...]) -> ProjectionResult:
    v: dict[str, object] = dict(zip(_RESULT_FIELDS, row, strict=True))

    def line(prefix: str) -> StatLine | None:
        if v[f"{prefix}_pts"] is None:
            return None
        return StatLine(
            _float(v[f"{prefix}_pts"]),
            _float(v[f"{prefix}_reb"]),
            _float(v[f"{prefix}_ast"]),
        )

    minutes = v["actual_minutes"]
    return ProjectionResult(
        projection_id=_int(v["projection_id"]),
        did_play=bool(v["did_play"]),
        actual=line("actual"),
        actual_minutes=None if minutes is None else _float(minutes),
        error=line("err"),
        evaluated_at=_from_text(str(v["evaluated_at"])),
    )


_POST_FIELDS = (
    "post_key kind game_id player_id eval_date projection_id content status run_id "
    "claimed_at sent_at failed_at discord_message_id error"
).split()
_POST_COLUMNS = ", ".join(_POST_FIELDS)
_POST_COLUMNS_P = ", ".join(f"p.{f}" for f in _POST_FIELDS)


def _opt_text(value: object) -> str | None:
    return None if value is None else str(value)


def _opt_int(value: object) -> int | None:
    return None if value is None else _int(value)


def _opt_time(value: object) -> datetime | None:
    return None if value is None else _from_text(str(value))


def _post_from_row(row: tuple[object, ...]) -> PostRecord:
    v: dict[str, object] = dict(zip(_POST_FIELDS, row, strict=True))
    return PostRecord(
        post_key=str(v["post_key"]),
        kind=PostKind(str(v["kind"])),
        content=str(v["content"]),
        status=PostStatus(str(v["status"])),
        run_id=str(v["run_id"]),
        claimed_at=_from_text(str(v["claimed_at"])),
        game_id=_opt_text(v["game_id"]),
        player_id=_opt_int(v["player_id"]),
        eval_date=None if v["eval_date"] is None else date.fromisoformat(str(v["eval_date"])),
        projection_id=_opt_int(v["projection_id"]),
        sent_at=_opt_time(v["sent_at"]),
        failed_at=_opt_time(v["failed_at"]),
        discord_message_id=_opt_text(v["discord_message_id"]),
        error=_opt_text(v["error"]),
    )


def _store_errors[**P, R](
    method: Callable[Concatenate["SqliteStore", P], R],
) -> Callable[Concatenate["SqliteStore", P], R]:
    """Turn any sqlite3.Error leaving a Store method into StoreError, keeping the cause."""

    @functools.wraps(method)
    def wrapper(self: "SqliteStore", *args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return method(self, *args, **kwargs)
        except sqlite3.Error as exc:
            raise StoreError(f"{method.__name__}: {exc}") from exc

    return cast(Callable[Concatenate["SqliteStore", P], R], wrapper)


class SqliteStore:
    def __init__(self, path: Path | str) -> None:
        try:
            # A write waits up to 5 seconds for a lock before failing.
            self._conn = sqlite3.connect(str(path), isolation_level=None, timeout=5.0)
        except sqlite3.Error as exc:
            raise StoreError(f"SqliteStore: {exc}") from exc
        try:
            apply_migrations(self._conn)
        except BaseException as exc:
            if self._conn.in_transaction:
                self._conn.rollback()
            self._conn.close()
            if isinstance(exc, sqlite3.Error):
                raise StoreError(f"SqliteStore: {exc}") from exc
            raise

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._conn.execute("BEGIN")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            # The transaction may already be over (for example a failed COMMIT); a second
            # ROLLBACK would then replace the original error.
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    @_store_errors
    def close(self) -> None:
        self._conn.close()

    @_store_errors
    def upsert_teams(self, teams: Sequence[Team]) -> None:
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO teams (team_id, abbr, name) VALUES (?, ?, ?) "
                "ON CONFLICT(team_id) DO UPDATE SET abbr = excluded.abbr, name = excluded.name",
                [(t.team_id, t.abbr, t.name) for t in teams],
            )

    @_store_errors
    def get_team(self, team_id: int) -> Team | None:
        row = self._conn.execute(
            "SELECT team_id, abbr, name FROM teams WHERE team_id = ?", (team_id,)
        ).fetchone()
        return None if row is None else Team(row[0], row[1], row[2])

    @_store_errors
    def upsert_players(self, players: Sequence[PlayerInfo], at: datetime) -> None:
        stamp = _to_text(at, "at")
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO players (player_id, full_name, team_id, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(player_id) DO UPDATE SET "
                "full_name = excluded.full_name, team_id = excluded.team_id, "
                "updated_at = excluded.updated_at",
                [(p.player_id, p.full_name, p.team_id, stamp) for p in players],
            )

    @_store_errors
    def get_player(self, player_id: int) -> PlayerInfo | None:
        row = self._conn.execute(
            "SELECT player_id, full_name, team_id FROM players WHERE player_id = ?",
            (player_id,),
        ).fetchone()
        return None if row is None else PlayerInfo(row[0], row[1], row[2])

    @_store_errors
    def last_fetched(self, resource: str) -> datetime | None:
        row = self._conn.execute(
            "SELECT fetched_at FROM fetch_log WHERE resource = ?", (resource,)
        ).fetchone()
        return None if row is None else _from_text(row[0])

    @_store_errors
    def mark_fetched(self, resource: str, at: datetime) -> None:
        with self._transaction():
            self._conn.execute(
                "INSERT INTO fetch_log (resource, fetched_at) VALUES (?, ?) "
                "ON CONFLICT(resource) DO UPDATE SET fetched_at = excluded.fetched_at",
                (resource, _to_text(at, "at")),
            )

    @_store_errors
    def upsert_games(self, games: Sequence[ScheduledGame], at: datetime) -> None:
        stamp = _to_text(at, "at")
        rows = [
            (
                g.game_id,
                g.season,
                g.game_date.isoformat(),
                _to_text(g.tipoff_utc, "tipoff_utc"),
                g.home_team_id,
                g.away_team_id,
                g.status.value,
                stamp,
            )
            for g in games
        ]
        with self._transaction():
            self._conn.executemany(
                f"INSERT INTO games ({_GAME_COLUMNS}, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(game_id) DO UPDATE SET "
                "season = excluded.season, game_date = excluded.game_date, "
                "tipoff_utc = excluded.tipoff_utc, home_team_id = excluded.home_team_id, "
                "away_team_id = excluded.away_team_id, status = excluded.status, "
                "updated_at = excluded.updated_at",
                rows,
            )

    @_store_errors
    def get_game(self, game_id: str) -> ScheduledGame | None:
        row = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE game_id = ?", (game_id,)
        ).fetchone()
        return None if row is None else _game_from_row(row)

    @_store_errors
    def games_on(self, game_date: date) -> list[ScheduledGame]:
        rows = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE game_date = ? ORDER BY tipoff_utc, game_id",
            (game_date.isoformat(),),
        ).fetchall()
        return [_game_from_row(r) for r in rows]

    @_store_errors
    def games_tipping_between(self, start_utc: datetime, end_utc: datetime) -> list[ScheduledGame]:
        start, end = _to_text(start_utc, "start_utc"), _to_text(end_utc, "end_utc")
        # ISO-text comparison is correct only because every write goes through _to_text.
        rows = self._conn.execute(
            f"SELECT {_GAME_COLUMNS} FROM games WHERE tipoff_utc >= ? AND tipoff_utc < ? "
            "ORDER BY tipoff_utc, game_id",
            (start, end),
        ).fetchall()
        return [_game_from_row(r) for r in rows]

    @_store_errors
    def team_played_on(self, team_id: int, game_date: date) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM games WHERE game_date = ? AND status != ? "
            "AND (home_team_id = ? OR away_team_id = ?) LIMIT 1",
            (game_date.isoformat(), GameStatus.POSTPONED.value, team_id, team_id),
        ).fetchone()
        return row is not None

    @_store_errors
    def save_team_stats(self, stats: Sequence[TeamSeasonStats], as_of: date, at: datetime) -> None:
        stamp = _to_text(at, "at")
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

    @_store_errors
    def team_stats_as_of(self, season: str, on_or_before: date) -> dict[int, TeamSeasonStats]:
        rows = self._conn.execute(
            "SELECT t.team_id, t.season, t.games_played, t.pace, t.def_rating, "
            "t.opp_pts_per100, t.opp_reb_per100, t.opp_ast_per100 FROM team_stats t "
            "JOIN (SELECT team_id, MAX(as_of_date) AS d FROM team_stats "
            "WHERE season = ? AND as_of_date <= ? GROUP BY team_id) m "
            "ON t.team_id = m.team_id AND t.as_of_date = m.d WHERE t.season = ?",
            (season, on_or_before.isoformat(), season),
        ).fetchall()
        return {r[0]: _team_stats_from_row(r) for r in rows}

    @_store_errors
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

    @_store_errors
    def player_logs_before(self, player_id: int, season: str, before: date) -> list[PlayerGameLog]:
        rows = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs "
            "WHERE player_id = ? AND season = ? AND game_date < ? "
            "ORDER BY game_date DESC, game_id DESC",
            (player_id, season, before.isoformat()),
        ).fetchall()
        return [_log_from_row(r) for r in rows]

    @_store_errors
    def get_game_log(self, game_id: str, player_id: int) -> PlayerGameLog | None:
        row = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs WHERE game_id = ? AND player_id = ?",
            (game_id, player_id),
        ).fetchone()
        return None if row is None else _log_from_row(row)

    @_store_errors
    def record_status(self, game_id: str, status: PlayerStatus) -> None:
        fetched_at = _to_text(status.fetched_at, "fetched_at")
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
                    fetched_at,
                ),
            )

    @_store_errors
    def save_projection(self, projection: Projection, at: datetime) -> int:
        created = _to_text(at, "at")
        with self._transaction():
            dup = self._conn.execute(
                "SELECT 1 FROM projections WHERE game_id = ? AND player_id = ? AND model_name = ?",
                (projection.game_id, projection.player_id, projection.model_name),
            ).fetchone()
            if dup is not None:
                raise StoreConflictError(
                    f"projection already exists for game {projection.game_id}, "
                    f"player {projection.player_id}, model {projection.model_name}"
                )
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
                    created,
                ),
            )
            projection_id = cur.lastrowid
        assert projection_id is not None
        return projection_id

    @_store_errors
    def get_projection(self, projection_id: int) -> StoredProjection | None:
        row = self._conn.execute(
            f"SELECT {_PROJECTION_COLUMNS} FROM projections WHERE projection_id = ?",
            (projection_id,),
        ).fetchone()
        return None if row is None else _projection_from_row(row)

    @_store_errors
    def projections_missing_results(self, model_name: str) -> list[StoredProjection]:
        cols = ", ".join(f"p.{f}" for f in _PROJECTION_FIELDS)
        rows = self._conn.execute(
            f"SELECT {cols} FROM projections p JOIN games g ON g.game_id = p.game_id "
            f"WHERE p.model_name = ? AND g.status = ? AND {_PUBLISHED} "
            "AND NOT EXISTS (SELECT 1 FROM projection_results r "
            "WHERE r.projection_id = p.projection_id) "
            "ORDER BY g.tipoff_utc, p.projection_id",
            (model_name, GameStatus.FINAL.value, PostKind.PREGAME.value, PostStatus.SENT.value),
        ).fetchall()
        return [_projection_from_row(r) for r in rows]

    @_store_errors
    def season_results(
        self, season: str, model_name: str, player_id: int, through: date
    ) -> list[ProjectionResult]:
        cols = ", ".join(f"r.{f}" for f in _RESULT_FIELDS)
        rows = self._conn.execute(
            f"SELECT {cols} FROM projection_results r "
            "JOIN projections p ON p.projection_id = r.projection_id "
            "JOIN games g ON g.game_id = p.game_id "
            "WHERE p.model_name = ? AND p.player_id = ? AND g.season = ? "
            f"AND g.game_date <= ? AND {_PUBLISHED} "
            "ORDER BY g.game_date, p.projection_id",
            (
                model_name,
                player_id,
                season,
                through.isoformat(),
                PostKind.PREGAME.value,
                PostStatus.SENT.value,
            ),
        ).fetchall()
        return [_result_from_row(r) for r in rows]

    @_store_errors
    def save_result(self, result: ProjectionResult) -> None:
        evaluated = _to_text(result.evaluated_at, "evaluated_at")
        actual, error = result.actual, result.error
        with self._transaction():
            exists = self._conn.execute(
                "SELECT 1 FROM projections WHERE projection_id = ?",
                (result.projection_id,),
            ).fetchone()
            if exists is None:
                raise StoreConflictError(f"no projection {result.projection_id}")
            saved = self._conn.execute(
                "SELECT 1 FROM projection_results WHERE projection_id = ?",
                (result.projection_id,),
            ).fetchone()
            if saved is not None:
                raise StoreConflictError(
                    f"result already exists for projection {result.projection_id}"
                )
            self._conn.execute(
                "INSERT INTO projection_results (projection_id, did_play, actual_minutes, "
                "actual_pts, actual_reb, actual_ast, err_pts, err_reb, err_ast, "
                "evaluated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    result.projection_id,
                    result.did_play,
                    result.actual_minutes,
                    None if actual is None else actual.pts,
                    None if actual is None else actual.reb,
                    None if actual is None else actual.ast,
                    None if error is None else error.pts,
                    None if error is None else error.reb,
                    None if error is None else error.ast,
                    evaluated,
                ),
            )

    @_store_errors
    def get_post(self, post_key: str) -> PostRecord | None:
        row = self._conn.execute(
            f"SELECT {_POST_COLUMNS} FROM posts WHERE post_key = ?", (post_key,)
        ).fetchone()
        return None if row is None else _post_from_row(row)

    @_store_errors
    def claim_post(self, post: PostRecord) -> bool:
        if post.status is not PostStatus.CLAIMED:
            raise ValueError("a post can only be claimed with status 'claimed'")
        if (
            post.sent_at is not None
            or post.failed_at is not None
            or post.discord_message_id is not None
            or post.error is not None
        ):
            raise ValueError(
                "a claimed post must not have sent_at, failed_at, message id, or error"
            )
        claimed = _to_text(post.claimed_at, "claimed_at")
        placeholders = ", ".join("?" for _ in _POST_FIELDS)
        with self._transaction():
            cur = self._conn.execute(
                f"INSERT INTO posts ({_POST_COLUMNS}) VALUES ({placeholders}) "
                "ON CONFLICT(post_key) DO NOTHING",
                (
                    post.post_key,
                    post.kind.value,
                    post.game_id,
                    post.player_id,
                    None if post.eval_date is None else post.eval_date.isoformat(),
                    post.projection_id,
                    post.content,
                    post.status.value,
                    post.run_id,
                    claimed,
                    None,
                    None,
                    None,
                    None,
                ),
            )
            return cur.rowcount == 1

    @_store_errors
    def claimed_posts(self, run_id: str) -> list[PostRecord]:
        rows = self._conn.execute(
            f"SELECT {_POST_COLUMNS} FROM posts WHERE status = ? AND run_id = ? "
            "ORDER BY claimed_at, post_key",
            (PostStatus.CLAIMED.value, run_id),
        ).fetchall()
        return [_post_from_row(r) for r in rows]

    @_store_errors
    def abandon_stale_claims(self, current_run_id: str) -> int:
        with self._transaction():
            cur = self._conn.execute(
                "UPDATE posts SET status = ? WHERE status = ? AND run_id != ?",
                (PostStatus.ABANDONED.value, PostStatus.CLAIMED.value, current_run_id),
            )
            return cur.rowcount

    def _finish_post(self, assignments: str, values: tuple[str, ...], post_key: str) -> None:
        # `assignments` is a fixed SQL fragment from this module, never caller input.
        with self._transaction():
            cur = self._conn.execute(
                f"UPDATE posts SET {assignments} WHERE post_key = ? AND status = ?",
                (*values, post_key, PostStatus.CLAIMED.value),
            )
            if cur.rowcount != 1:
                raise StoreConflictError(f"post {post_key} does not exist or is not claimed")

    @_store_errors
    def mark_sent(self, post_key: str, message_id: str, at: datetime) -> None:
        self._finish_post(
            "status = ?, discord_message_id = ?, sent_at = ?",
            (PostStatus.SENT.value, message_id, _to_text(at, "at")),
            post_key,
        )

    @_store_errors
    def mark_failed(self, post_key: str, error: str, at: datetime) -> None:
        self._finish_post(
            "status = ?, error = ?, failed_at = ?",
            (PostStatus.FAILED.value, error, _to_text(at, "at")),
            post_key,
        )

    @_store_errors
    def sent_pregame_posts_on(self, game_date: date) -> list[PostRecord]:
        rows = self._conn.execute(
            f"SELECT {_POST_COLUMNS_P} FROM posts p JOIN games g ON g.game_id = p.game_id "
            "WHERE p.kind = ? AND p.status = ? AND g.game_date = ? "
            "ORDER BY g.tipoff_utc, p.post_key",
            (PostKind.PREGAME.value, PostStatus.SENT.value, game_date.isoformat()),
        ).fetchall()
        return [_post_from_row(r) for r in rows]

    @_store_errors
    def upsert_player_positions(self, positions: Sequence[PlayerPosition], at: datetime) -> None:
        for position in positions:
            if not position.groups:
                raise ValueError(f"player {position.player_id} has no position groups")
        stamp = _to_text(at, "at")
        rows = [
            (p.player_id, p.position_raw, ",".join(g.value for g in p.groups), p.season, stamp)
            for p in positions
        ]
        with self._transaction():
            self._conn.executemany(
                "INSERT INTO player_positions (player_id, position_raw, groups, season, "
                "updated_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT(player_id) DO UPDATE SET "
                "position_raw = excluded.position_raw, groups = excluded.groups, "
                "season = excluded.season, updated_at = excluded.updated_at "
                "WHERE excluded.season >= player_positions.season",
                rows,
            )

    @_store_errors
    def player_positions(self) -> dict[int, PlayerPosition]:
        rows = self._conn.execute(
            "SELECT player_id, position_raw, groups, season FROM player_positions"
        ).fetchall()
        return {
            _int(r[0]): PlayerPosition(
                _int(r[0]),
                str(r[1]),
                tuple(PositionGroup(g) for g in str(r[2]).split(",")),
                str(r[3]),
            )
            for r in rows
        }

    @_store_errors
    def league_logs_before(self, season: str, before: date) -> list[PlayerGameLog]:
        rows = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs WHERE season = ? AND game_date < ? "
            "ORDER BY game_date, game_id, player_id",
            (season, before.isoformat()),
        ).fetchall()
        return [_log_from_row(r) for r in rows]

    @_store_errors
    def team_logs_before(self, team_id: int, season: str, before: date) -> list[PlayerGameLog]:
        rows = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs "
            "WHERE team_id = ? AND season = ? AND game_date < ? "
            "ORDER BY game_date DESC, game_id DESC, player_id",
            (team_id, season, before.isoformat()),
        ).fetchall()
        return [_log_from_row(r) for r in rows]

    @_store_errors
    def game_logs(self, game_id: str) -> list[PlayerGameLog]:
        rows = self._conn.execute(
            f"SELECT {_LOG_COLUMNS} FROM player_game_logs WHERE game_id = ? "
            "ORDER BY team_id, player_id",
            (game_id,),
        ).fetchall()
        return [_log_from_row(r) for r in rows]
