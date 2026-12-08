"""Validator tests for data-providers ticket 01 (R15 to R18): StoreError, aware datetimes,
guarded ROLLBACK, OSError from ZoneInfo. Each test names the acceptance criterion it checks.
All tests run on real SQLite files in tmp_path; nothing touches the network.
"""

from __future__ import annotations

import ast
import inspect
import re
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from nba_bot import config as config_module
from nba_bot.config import ConfigError, load_config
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
    StatusLevel,
    Team,
    TeamSeasonStats,
)
from nba_bot.storage import base, migrations
from nba_bot.storage.base import (
    PostRecord,
    ProjectionResult,
    StoreConflictError,
    StoreError,
)
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
BOT_TOML = ROOT / "config" / "bot.toml"
AT = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
NAIVE = datetime(2026, 11, 28, 12, 0)
GID = "0022600301"
PROJ = Projection(203999, GID, "baseline", "1.0.0", StatLine(27.4, 12.1, 9.3), 35.2, {"a": 1})
PROJ2 = replace(PROJ, model_name="other")


def _game(game_id: str = GID, tipoff: datetime | None = None) -> ScheduledGame:
    return ScheduledGame(
        game_id=game_id,
        season="2026-27",
        game_date=date(2026, 11, 27),
        tipoff_utc=tipoff or datetime(2026, 11, 28, 0, 30, tzinfo=UTC),
        home_team_id=1,
        away_team_id=2,
        status=GameStatus.SCHEDULED,
    )


def _log(game_id: str = GID) -> PlayerGameLog:
    return PlayerGameLog(
        game_id=game_id,
        player_id=203999,
        team_id=1,
        opponent_team_id=2,
        season="2026-27",
        game_date=date(2026, 11, 27),
        is_home=True,
        minutes=34.5,
        pts=25,
        reb=11,
        ast=9,
        oreb=2,
        dreb=9,
        fgm=9,
        fga=18,
        fg3m=2,
        fg3a=5,
        ftm=5,
        fta=6,
        stl=1,
        blk=1,
        tov=3,
        pf=2,
        plus_minus=7,
    )


def _stats(team_id: int) -> TeamSeasonStats:
    return TeamSeasonStats(team_id, "2026-27", 20, 99.5, 112.3, 110.1, 44.2, 25.3)


def _post(key: str = "pregame:g1:1", run_id: str = "r1", claimed_at: datetime = AT) -> PostRecord:
    return PostRecord(
        post_key=key,
        kind=PostKind.PREGAME,
        content="c",
        status=PostStatus.CLAIMED,
        run_id=run_id,
        claimed_at=claimed_at,
    )


def _result(pid: int, **kw: object) -> ProjectionResult:
    fields: dict[str, Any] = {
        "projection_id": pid,
        "did_play": True,
        "actual": StatLine(31, 10, 8),
        "actual_minutes": 36.5,
        "error": StatLine(3.6, -2.1, -1.3),
        "evaluated_at": AT,
    }
    fields.update(kw)
    return ProjectionResult(**fields)


def _query(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _counts(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    """Every table's full contents; equality means nothing was written."""
    conn = sqlite3.connect(path)
    try:
        names = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        return {n: conn.execute(f"SELECT * FROM {n} ORDER BY 1, 2").fetchall() for n in names}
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


@pytest.fixture
def locked_store(db: Path, store: SqliteStore) -> SqliteStore:
    store._conn.execute("PRAGMA busy_timeout = 0")
    return store


def _assert_store_error(err: StoreError, method: str, cause: type[BaseException]) -> None:
    assert isinstance(err.__cause__, cause)
    assert isinstance(err.__cause__, sqlite3.Error)
    assert str(err).startswith(f"{method}: ")
    assert not isinstance(err, sqlite3.Error)  # criterion 12


# ---------------- Criterion 1 ----------------


def test_criterion_1_error_class_hierarchy() -> None:
    assert issubclass(base.StoreError, Exception)
    assert not issubclass(base.StoreError, sqlite3.Error)
    assert issubclass(base.StoreConflictError, base.StoreError)
    assert not issubclass(base.StoreConflictError, sqlite3.Error)


# ---------------- Criteria 2 to 4: lock timeouts ----------------


def test_criterion_2_claim_post_lock_timeout(db: Path, locked_store: SqliteStore) -> None:
    reader = sqlite3.connect(db, isolation_level=None)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM posts").fetchall()
        with pytest.raises(StoreError) as exc:
            locked_store.claim_post(_post())
        _assert_store_error(exc.value, "claim_post", sqlite3.OperationalError)
        assert locked_store._conn.in_transaction is False
        reader.execute("ROLLBACK")
    finally:
        reader.close()
    assert locked_store.get_post("pregame:g1:1") is None


def test_criterion_3_other_writes_lock_timeout(db: Path, locked_store: SqliteStore) -> None:
    assert locked_store.claim_post(_post("k1", "r1")) is True
    assert locked_store.claim_post(_post("k0", "r0")) is True
    reader = sqlite3.connect(db, isolation_level=None)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM posts").fetchall()
        reader.execute("SELECT * FROM teams").fetchall()
        calls: list[tuple[str, Callable[[], object]]] = [
            ("upsert_teams", lambda: locked_store.upsert_teams([Team(7, "AAA", "A")])),
            ("mark_sent", lambda: locked_store.mark_sent("k1", "m", AT)),
            ("mark_failed", lambda: locked_store.mark_failed("k1", "boom", AT)),
            ("abandon_stale_claims", lambda: locked_store.abandon_stale_claims("r1")),
        ]
        for name, call in calls:
            with pytest.raises(StoreError) as exc:
                call()
            assert not isinstance(exc.value, StoreConflictError), name
            _assert_store_error(exc.value, name, sqlite3.OperationalError)
            assert locked_store._conn.in_transaction is False, name
        reader.execute("ROLLBACK")
    finally:
        reader.close()
    for key in ("k1", "k0"):
        post = locked_store.get_post(key)
        assert post is not None and post.status is PostStatus.CLAIMED
    assert locked_store.get_team(7) is None


def test_criterion_4_read_lock_timeout_get_post(db: Path, locked_store: SqliteStore) -> None:
    other = sqlite3.connect(db, isolation_level=None)
    try:
        other.execute("BEGIN EXCLUSIVE")
        with pytest.raises(StoreError) as exc:
            locked_store.get_post("x")
        _assert_store_error(exc.value, "get_post", sqlite3.OperationalError)
        other.execute("ROLLBACK")
    finally:
        other.close()


# ---------------- Criteria 5 to 8: constraint failures vs conflicts ----------------


def test_criterion_5_record_status_not_null(store: SqliteStore, db: Path) -> None:
    bad: Any = PlayerStatus(1, StatusLevel.OUT, None, None, AT)  # type: ignore[arg-type]
    with pytest.raises(StoreError) as exc:
        store.record_status(GID, bad)
    _assert_store_error(exc.value, "record_status", sqlite3.IntegrityError)
    assert _query(db, "SELECT count(*) FROM player_status_snapshots") == [(0,)]


def test_criterion_6_save_projection_not_null_is_not_conflict(store: SqliteStore, db: Path) -> None:
    bad: Any = replace(PROJ, stats=StatLine(None, 1.0, 1.0))  # type: ignore[arg-type]
    with pytest.raises(StoreError) as exc:
        store.save_projection(bad, AT)
    assert not isinstance(exc.value, StoreConflictError)
    _assert_store_error(exc.value, "save_projection", sqlite3.IntegrityError)
    assert _query(db, "SELECT count(*) FROM projections") == [(0,)]


def test_criterion_7_duplicate_projection_is_conflict(store: SqliteStore) -> None:
    pid = store.save_projection(PROJ, AT)
    first = store.get_projection(pid)
    with pytest.raises(StoreConflictError):
        store.save_projection(replace(PROJ, expected_minutes=10.0), AT + timedelta(hours=1))
    assert store.get_projection(pid) == first


def test_criterion_8_save_result_error_split(store: SqliteStore, db: Path) -> None:
    pid = store.save_projection(PROJ, AT)
    bad: Any = _result(pid, did_play=None)
    with pytest.raises(StoreError) as exc:
        store.save_result(bad)
    assert not isinstance(exc.value, StoreConflictError)
    assert isinstance(exc.value.__cause__, sqlite3.IntegrityError)
    assert _query(db, "SELECT count(*) FROM projection_results") == [(0,)]

    store.save_result(_result(pid))
    before = _counts(db)
    with pytest.raises(StoreConflictError):
        store.save_result(_result(pid, actual_minutes=1.0))
    with pytest.raises(StoreConflictError):
        store.save_result(_result(pid + 99))
    assert _counts(db) == before


def test_criterion_8_did_play_booleans_store_as_0_and_1(store: SqliteStore, db: Path) -> None:
    p1 = store.save_projection(PROJ, AT)
    p2 = store.save_projection(PROJ2, AT)
    store.save_result(_result(p1, did_play=True))
    store.save_result(_result(p2, did_play=False, actual=None, actual_minutes=None, error=None))
    rows = _query(
        db,
        "SELECT projection_id, did_play, typeof(did_play) FROM projection_results "
        "ORDER BY projection_id",
    )
    assert rows == [(p1, 1, "integer"), (p2, 0, "integer")]


def test_named_conflicts_on_posts_are_conflict_errors(store: SqliteStore) -> None:
    with pytest.raises(StoreConflictError):
        store.mark_sent("missing", "m", AT)
    with pytest.raises(StoreConflictError):
        store.mark_failed("missing", "e", AT)
    store.claim_post(_post("k"))
    store.mark_sent("k", "m", AT)
    with pytest.raises(StoreConflictError):
        store.mark_sent("k", "m2", AT)
    with pytest.raises(StoreConflictError):
        store.mark_failed("k", "e", AT)


# ---------------- Criterion 9: batch atomicity with StoreError ----------------


def _bad_team() -> Team:
    bad: Any = None
    return Team(2, bad, "B")


def _bad_game() -> ScheduledGame:
    bad: Any = None
    return replace(_game("G2"), season=bad)


def _bad_log() -> PlayerGameLog:
    bad: Any = None
    return replace(_log("G2"), team_id=bad)


@pytest.mark.parametrize(
    ("method", "good_call", "table"),
    [
        (
            "upsert_teams",
            lambda s: s.upsert_teams([Team(1, "AAA", "A"), _bad_team()]),
            "teams",
        ),
        (
            "upsert_games",
            lambda s: s.upsert_games([_game("G1"), _bad_game()], AT),
            "games",
        ),
        (
            "upsert_player_game_logs",
            lambda s: s.upsert_player_game_logs([_log("G1"), _bad_log()]),
            "player_game_logs",
        ),
    ],
)
def test_criterion_9_batch_not_null_is_store_error_and_atomic(
    store: SqliteStore,
    db: Path,
    method: str,
    good_call: Callable[[SqliteStore], None],
    table: str,
) -> None:
    with pytest.raises(StoreError) as exc:
        good_call(store)
    _assert_store_error(exc.value, method, sqlite3.IntegrityError)
    assert store._conn.in_transaction is False
    assert _query(db, f"SELECT count(*) FROM {table}") == [(0,)]


# ---------------- Criteria 10 and 11: constructor failures ----------------


def test_criterion_10_missing_directory(tmp_path: Path) -> None:
    with pytest.raises(StoreError) as exc:
        SqliteStore(tmp_path / "no_such_dir" / "bot.db")
    assert isinstance(exc.value.__cause__, sqlite3.Error)
    assert not isinstance(exc.value, sqlite3.Error)


def test_criterion_11_not_a_database(tmp_path: Path) -> None:
    path = tmp_path / "bot.db"
    path.write_text("this is not a database. " * 200)
    assert path.stat().st_size >= 4096
    with pytest.raises(StoreError) as exc:
        SqliteStore(path)
    assert isinstance(exc.value.__cause__, sqlite3.DatabaseError)
    assert not isinstance(exc.value, sqlite3.Error)


def test_design_4_4_failed_migration_in_constructor_is_store_error(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    SqliteStore(db).close()
    before = _counts(db)
    version = _query(db, "PRAGMA user_version")
    monkeypatch.setattr(
        migrations,
        "MIGRATIONS",
        [*MIGRATIONS, "CREATE TABLE half (x); INSERT INTO nope VALUES (1);"],
    )
    with pytest.raises(StoreError) as exc:
        SqliteStore(db)
    assert isinstance(exc.value.__cause__, sqlite3.OperationalError)
    assert _counts(db) == before
    assert _query(db, "PRAGMA user_version") == version
    # file released: another writer can proceed immediately
    other = sqlite3.connect(db, timeout=0.2)
    try:
        other.execute("INSERT INTO fetch_log VALUES ('x', 'y')")
        other.commit()
    finally:
        other.close()


# ---------------- Criterion 12: no sqlite3 error escapes any public method ----------------


def test_criterion_12_every_public_method_wraps_sqlite_errors(db: Path) -> None:
    s = SqliteStore(db)
    s._conn.close()  # every statement now raises sqlite3.ProgrammingError
    d = date(2026, 11, 27)
    calls: dict[str, Callable[[], object]] = {
        "upsert_teams": lambda: s.upsert_teams([Team(1, "A", "A")]),
        "get_team": lambda: s.get_team(1),
        "upsert_players": lambda: s.upsert_players([PlayerInfo(1, "N", None)], AT),
        "get_player": lambda: s.get_player(1),
        "last_fetched": lambda: s.last_fetched("r"),
        "mark_fetched": lambda: s.mark_fetched("r", AT),
        "upsert_games": lambda: s.upsert_games([_game()], AT),
        "get_game": lambda: s.get_game(GID),
        "games_on": lambda: s.games_on(d),
        "games_tipping_between": lambda: s.games_tipping_between(AT, AT + timedelta(hours=1)),
        "team_played_on": lambda: s.team_played_on(1, d),
        "save_team_stats": lambda: s.save_team_stats([_stats(1)], d, AT),
        "team_stats_as_of": lambda: s.team_stats_as_of("2026-27", d),
        "upsert_player_game_logs": lambda: s.upsert_player_game_logs([_log()]),
        "player_logs_before": lambda: s.player_logs_before(1, "2026-27", d),
        "get_game_log": lambda: s.get_game_log(GID, 1),
        "record_status": lambda: s.record_status(
            GID, PlayerStatus(1, StatusLevel.OUT, None, "src", AT)
        ),
        "save_projection": lambda: s.save_projection(PROJ, AT),
        "get_projection": lambda: s.get_projection(1),
        "projections_missing_results": lambda: s.projections_missing_results("baseline"),
        "season_results": lambda: s.season_results("2026-27", "baseline", 1, d),
        "save_result": lambda: s.save_result(_result(1)),
        "get_post": lambda: s.get_post("k"),
        "claim_post": lambda: s.claim_post(_post()),
        "claimed_posts": lambda: s.claimed_posts("r1"),
        "abandon_stale_claims": lambda: s.abandon_stale_claims("r1"),
        "mark_sent": lambda: s.mark_sent("k", "m", AT),
        "mark_failed": lambda: s.mark_failed("k", "e", AT),
        "sent_pregame_posts_on": lambda: s.sent_pregame_posts_on(d),
        "upsert_player_positions": lambda: s.upsert_player_positions(
            [PlayerPosition(1, "C", (PositionGroup.CENTER,), "2026-27")], AT
        ),
        "player_positions": lambda: s.player_positions(),
        "league_logs_before": lambda: s.league_logs_before("2026-27", d),
        "team_logs_before": lambda: s.team_logs_before(1, "2026-27", d),
        "game_logs": lambda: s.game_logs(GID),
    }
    # Every public Store protocol method must be exercised here.
    protocol = {n for n, _ in inspect.getmembers(base.Store, inspect.isfunction)}
    protocol = {n for n in protocol if not n.startswith("_")}
    assert protocol <= set(calls) | {"close"}, protocol - set(calls)
    for name, call in calls.items():
        try:
            call()
        except StoreError as err:
            assert isinstance(err.__cause__, sqlite3.Error), name
            assert str(err).startswith(f"{name}: "), (name, str(err))
        except sqlite3.Error as err:  # pragma: no cover - failure path
            pytest.fail(f"{name} leaked {type(err).__name__}: {err}")
        except TypeError:
            # A TypeError means the call above passes arguments the method does not accept.
            pytest.fail(f"{name}: test call has the wrong signature")
        else:
            pytest.fail(f"{name} did not raise on a closed connection")


# ---------------- Criteria 13 to 15: aware datetimes ----------------


@pytest.fixture
def seeded(store: SqliteStore) -> SqliteStore:
    store.upsert_teams([Team(1, "AAA", "A")])
    store.upsert_players([PlayerInfo(10, "P", 1)], AT)
    store.mark_fetched("res", AT)
    store.upsert_games([_game()], AT)
    store.save_team_stats([_stats(1)], date(2026, 11, 27), AT)
    store.upsert_player_game_logs([_log()])
    pid1 = store.save_projection(PROJ, AT)
    store.record_status(GID, PlayerStatus(10, StatusLevel.OUT, None, "src", AT))
    pid2 = store.save_projection(PROJ2, AT)
    assert pid2 != pid1
    store.save_result(_result(pid1))
    store.claim_post(_post("keep", "r1"))
    return store


NAIVE_CASES: list[tuple[str, str, Callable[[SqliteStore], object]]] = [
    ("upsert_players", "at", lambda s: s.upsert_players([PlayerInfo(11, "Q", 1)], NAIVE)),
    ("upsert_games", "at", lambda s: s.upsert_games([_game("G9")], NAIVE)),
    ("mark_fetched", "at", lambda s: s.mark_fetched("res2", NAIVE)),
    ("save_team_stats", "at", lambda s: s.save_team_stats([_stats(2)], date(2026, 11, 27), NAIVE)),
    ("save_projection", "at", lambda s: s.save_projection(replace(PROJ, game_id="G9"), NAIVE)),
    ("mark_sent", "at", lambda s: s.mark_sent("keep", "m", NAIVE)),
    ("mark_failed", "at", lambda s: s.mark_failed("keep", "e", NAIVE)),
    (
        "record_status",
        "fetched_at",
        lambda s: s.record_status(GID, PlayerStatus(10, StatusLevel.OUT, None, "src", NAIVE)),
    ),
    (
        "save_result",
        "evaluated_at",
        lambda s: s.save_result(_result(2, evaluated_at=NAIVE)),
    ),
    ("claim_post", "claimed_at", lambda s: s.claim_post(_post("new", "r1", NAIVE))),
    ("games_tipping_between", "start_utc", lambda s: s.games_tipping_between(NAIVE, AT)),
    ("games_tipping_between", "end_utc", lambda s: s.games_tipping_between(AT, NAIVE)),
]


@pytest.mark.parametrize(
    ("method", "name", "call"), NAIVE_CASES, ids=[f"{m}-{n}" for m, n, _ in NAIVE_CASES]
)
def test_criterion_13_naive_datetime_rejected_nothing_written(
    seeded: SqliteStore, db: Path, method: str, name: str, call: Callable[[SqliteStore], object]
) -> None:
    before = _counts(db)
    assert len(before["projection_results"]) == 1
    with pytest.raises(ValueError) as exc:
        call(seeded)
    assert name in str(exc.value)
    assert not isinstance(exc.value, StoreError)
    assert _counts(db) == before
    assert seeded._conn.in_transaction is False
    post = seeded.get_post("keep")
    assert post is not None and post.status is PostStatus.CLAIMED


def test_criterion_14_naive_tipoff_in_batch_writes_nothing(store: SqliteStore) -> None:
    g1 = _game("G1")
    g2 = _game("G2", tipoff=datetime(2026, 11, 28, 0, 30))
    with pytest.raises(ValueError, match="tipoff_utc"):
        store.upsert_games([g1, g2], AT)
    assert store.get_game("G1") is None
    assert store.get_game("G2") is None


def test_criterion_15_aware_non_utc_tipoff_normalised(store: SqliteStore, db: Path) -> None:
    est = timezone(timedelta(hours=-5))
    store.upsert_games([_game(tipoff=datetime(2026, 11, 28, 19, 30, tzinfo=est))], AT)
    got = store.get_game(GID)
    assert got is not None
    assert got.tipoff_utc == datetime(2026, 11, 29, 0, 30, tzinfo=UTC)
    assert _query(db, "SELECT tipoff_utc FROM games") == [("2026-11-29T00:30:00+00:00",)]


# ---------------- Criteria 16 and 17: rollback ----------------


def test_criterion_16_rollback_cannot_mask_original_error(store: SqliteStore) -> None:
    with pytest.raises(RuntimeError, match="original"):
        with store._transaction():
            store._conn.execute("ROLLBACK")
            raise RuntimeError("original")
    assert store._conn.in_transaction is False
    store.upsert_teams([Team(1, "AAA", "A")])  # still usable


def test_criterion_16_body_error_with_live_transaction_still_rolls_back(
    store: SqliteStore,
) -> None:
    with pytest.raises(RuntimeError, match="original"):
        with store._transaction():
            store._conn.execute("INSERT INTO teams VALUES (1, 'A', 'A')")
            raise RuntimeError("original")
    assert store._conn.in_transaction is False
    assert store.get_team(1) is None


def test_criterion_17_committed_write_visible_to_new_connection(
    store: SqliteStore, db: Path
) -> None:
    store.upsert_teams([Team(1, "AAA", "A")])
    assert _query(db, "SELECT team_id FROM teams") == [(1,)]


# ---------------- Criteria 18 and 19: config ----------------


def _toml_with(tmp_path: Path, key: str, value: str) -> Path:
    lines = []
    for line in BOT_TOML.read_text(encoding="utf-8").splitlines(keepends=True):
        lines.append(f'{key} = "{value}"\n' if re.match(rf"\s*{key}\s*=", line) else line)
    path = tmp_path / "bot.toml"
    path.write_text("".join(lines), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("key", "value"), [("league_timezone", "America"), ("display_timezone", "US")]
)
def test_criterion_18_tzdata_directory_name_is_config_error(
    tmp_path: Path, key: str, value: str
) -> None:
    path = _toml_with(tmp_path, key, value)
    with pytest.raises(ConfigError) as exc:
        load_config(path, {})
    msg = str(exc.value)
    assert str(path) in msg and key in msg and value in msg
    assert isinstance(exc.value.__cause__, OSError)


@pytest.mark.parametrize(
    ("key", "value", "cause"),
    [
        ("league_timezone", "America/Nowhere", "ZoneInfoNotFoundError"),
        ("display_timezone", "", "ValueError"),
        ("league_timezone", "../etc", "ValueError"),
    ],
)
def test_criterion_19_earlier_bad_zones_unchanged(
    tmp_path: Path, key: str, value: str, cause: str
) -> None:
    import zoneinfo

    path = _toml_with(tmp_path, key, value)
    with pytest.raises(ConfigError) as exc:
        load_config(path, {})
    assert str(path) in str(exc.value) and key in str(exc.value)
    expected = zoneinfo.ZoneInfoNotFoundError if cause == "ZoneInfoNotFoundError" else ValueError
    assert isinstance(exc.value.__cause__, expected)


def test_criterion_18_good_config_still_loads() -> None:
    cfg = load_config(BOT_TOML, {})
    assert str(cfg.league_tz) == "America/New_York"
    assert config_module.ConfigError is ConfigError


# ---------------- Criteria 20 to 22 ----------------


def test_criterion_20_migrations_comment_and_no_begin_commit() -> None:
    lines = (ROOT / "nba_bot" / "storage" / "migrations.py").read_text().splitlines()
    idx = next(i for i, line in enumerate(lines) if line.startswith("MIGRATIONS"))
    window = [line for line in lines[max(0, idx - 5) : idx] if line.lstrip().startswith("#")]
    text = " ".join(window)
    assert "BEGIN" in text and "COMMIT" in text
    for m in MIGRATIONS:
        assert not re.search(r"\b(begin|commit)\b", m, re.IGNORECASE)


def test_criterion_20_iso_text_comment_on_games_tipping_between() -> None:
    src = (ROOT / "nba_bot" / "storage" / "sqlite_store.py").read_text()
    body = src[src.index("def games_tipping_between") :]
    first = body[: body.index("\n    @") if "\n    @" in body else len(body)]
    assert "_to_text" in first and "#" in first


def test_criterion_21_unit_tests_have_no_vacuous_asserts_or_raw_sqlite_expectations() -> None:
    unit = ROOT / "tests" / "unit"
    store_methods = {n for n, _ in inspect.getmembers(base.Store, inspect.isfunction)}
    store_methods = {n for n in store_methods if not n.startswith("_")}
    for f in unit.glob("*.py"):
        text = f.read_text()
        vacuous = [
            i
            for i, line in enumerate(text.splitlines(), 1)
            if line.strip() == "assert store is not None"
        ]
        assert vacuous == [], (f.name, vacuous)
        if not (f.name.startswith("test_sqlite_store_")):
            continue
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.With):
                continue
            for item in node.items:
                ctx = item.context_expr
                if not (
                    isinstance(ctx, ast.Call)
                    and ast.unparse(ctx.func) == "pytest.raises"
                    and ctx.args
                    and ast.unparse(ctx.args[0]).startswith("sqlite3.")
                ):
                    continue
                for stmt in node.body:
                    for call in ast.walk(stmt):
                        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
                            assert call.func.attr not in store_methods, (
                                f.name,
                                node.lineno,
                                call.func.attr,
                            )


def test_criterion_22_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
        assert r.returncode == 0, f"{cmd}\n{r.stdout}{r.stderr}"
