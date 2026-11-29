"""Validator tests for ticket core/05 (store migrations, SqliteStore, reference data).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; stored text is read through a separate sqlite3 connection.
"""

from __future__ import annotations

import inspect
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from nba_bot.domain import PlayerInfo, Team
from nba_bot.storage import migrations
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
DEN = Team(1610612743, "DEN", "Denver Nuggets")
AT = datetime(2026, 11, 28, 0, 30, tzinfo=UTC)

# (name, type, notnull, pk) per section 3.2
EXPECTED_COLUMNS: dict[str, list[tuple[str, str, int, int]]] = {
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


def _query(path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _tables(path: Path) -> set[str]:
    rows = _query(path, "SELECT name FROM sqlite_master WHERE type='table'")
    return {r[0] for r in rows if not r[0].startswith("sqlite_")}


def _user_version(path: Path) -> int:
    return int(_query(path, "PRAGMA user_version")[0][0])


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "bot.db"


def test_criterion_1_tables_and_columns_match_design(db: Path) -> None:
    SqliteStore(db).close()
    assert {"teams", "players", "fetch_log"} <= _tables(db)
    for table, expected in EXPECTED_COLUMNS.items():
        rows = _query(db, f"PRAGMA table_info({table})")
        actual = [(r[1], r[2].upper(), r[3], r[5]) for r in rows]
        # INTEGER PRIMARY KEY / TEXT PRIMARY KEY: notnull flag for the pk is not asserted
        norm_actual = [(n, t, nn if pk == 0 else 0, pk) for n, t, nn, pk in actual]
        assert norm_actual == expected, table


def test_criterion_1_memory_store_has_tables() -> None:
    store = SqliteStore(":memory:")
    store.upsert_teams([DEN])
    assert store.get_team(DEN.team_id) == DEN
    store.close()


def test_criterion_2_user_version_equals_migration_count(db: Path) -> None:
    SqliteStore(db).close()
    assert _user_version(db) == len(MIGRATIONS)
    assert len(MIGRATIONS) >= 1


def test_criterion_3_reopen_is_idempotent(db: Path) -> None:
    first = SqliteStore(db)
    first.upsert_teams([DEN])
    first.close()
    before = _user_version(db)

    second = SqliteStore(db)  # would raise "table already exists" if migrations re-ran
    try:
        assert second.get_team(DEN.team_id) == DEN
    finally:
        second.close()
    assert _user_version(db) == before == len(MIGRATIONS)
    # a third open still works and keeps data
    third = SqliteStore(db)
    assert third.get_team(DEN.team_id) == DEN
    third.close()


def test_criterion_4_fresh_file_at_version_zero_gets_migrated(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 0")
    conn.commit()
    conn.close()
    assert _tables(db) == set()
    assert _user_version(db) == 0

    SqliteStore(db).close()
    assert {"teams", "players", "fetch_log"} <= _tables(db)
    assert _user_version(db) == len(MIGRATIONS)


def test_criterion_4_only_pending_migrations_apply_in_order(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    SqliteStore(db).close()
    extended = [
        *MIGRATIONS,
        "CREATE TABLE extra_a (x INTEGER);",
        "CREATE TABLE extra_b (y INTEGER);",
    ]
    monkeypatch.setattr(migrations, "MIGRATIONS", extended)
    SqliteStore(db).close()
    assert {"extra_a", "extra_b"} <= _tables(db)
    assert _user_version(db) == len(extended)
    SqliteStore(db).close()  # reopening with the extended list changes nothing
    assert _user_version(db) == len(extended)


def test_criterion_4_failed_migration_leaves_schema_unchanged(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    SqliteStore(db).close()
    tables_before = _tables(db)
    version_before = _user_version(db)
    bad = [
        *MIGRATIONS,
        "CREATE TABLE half_done (x INTEGER); INSERT INTO no_such_table VALUES (1);",
    ]
    monkeypatch.setattr(migrations, "MIGRATIONS", bad)
    with pytest.raises(StoreError) as exc:
        SqliteStore(db)
    assert isinstance(exc.value.__cause__, sqlite3.Error)
    assert _tables(db) == tables_before
    assert "half_done" not in _tables(db)
    assert _user_version(db) == version_before


def test_criterion_4_failed_first_migration_leaves_empty_db(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        migrations,
        "MIGRATIONS",
        ["CREATE TABLE half_done (x INTEGER); SELECT * FROM missing;"],
    )
    with pytest.raises(StoreError) as exc:
        SqliteStore(db)
    assert isinstance(exc.value.__cause__, sqlite3.Error)
    assert _tables(db) == set()
    assert _user_version(db) == 0


def test_criterion_5_team_roundtrip_and_missing(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_teams([DEN])
    assert store.get_team(1610612743) == DEN
    assert store.get_team(1) is None
    store.close()
    reopened = SqliteStore(db)
    assert reopened.get_team(1610612743) == DEN
    reopened.close()


def test_criterion_6_team_upsert_updates_in_place(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_teams([DEN])
    store.upsert_teams([Team(DEN.team_id, "DEN", "Denver Nuggets Renamed")])
    assert store.get_team(DEN.team_id) == Team(DEN.team_id, "DEN", "Denver Nuggets Renamed")
    store.close()
    rows = _query(db, "SELECT name FROM teams WHERE team_id = ?", (DEN.team_id,))
    assert rows == [("Denver Nuggets Renamed",)]
    assert _query(db, "SELECT COUNT(*) FROM teams") == [(1,)]


def test_criterion_6_upsert_batch_mixes_new_and_existing(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_teams([DEN])
    store.upsert_teams([Team(DEN.team_id, "DEN", "New"), Team(2, "BOS", "Boston Celtics")])
    assert store.get_team(DEN.team_id) == Team(DEN.team_id, "DEN", "New")
    assert store.get_team(2) == Team(2, "BOS", "Boston Celtics")
    store.close()
    assert _query(db, "SELECT COUNT(*) FROM teams") == [(2,)]


def test_criterion_7_players_roundtrip_and_updated_at_text(db: Path) -> None:
    jokic = PlayerInfo(203999, "Nikola Jokić", 1610612743)
    free = PlayerInfo(1, "Free Agent", None)
    store = SqliteStore(db)
    store.upsert_players([jokic, free], AT)
    assert store.get_player(203999) == jokic
    assert store.get_player(203999) is not None
    got = store.get_player(1)
    assert got == free
    assert got is not None and got.team_id is None
    assert store.get_player(2) is None
    store.close()
    rows = _query(db, "SELECT player_id, updated_at FROM players ORDER BY player_id")
    assert rows == [(1, "2026-11-28T00:30:00+00:00"), (203999, "2026-11-28T00:30:00+00:00")]
    assert _query(db, "SELECT full_name FROM players WHERE player_id = 203999") == [
        ("Nikola Jokić",)
    ]


def test_criterion_7_player_at_in_other_zone_stored_as_utc(db: Path) -> None:
    store = SqliteStore(db)
    local = datetime(2026, 11, 27, 19, 30, tzinfo=ZoneInfo("America/New_York"))
    store.upsert_players([PlayerInfo(5, "A B", None)], local)
    store.close()
    assert _query(db, "SELECT updated_at FROM players") == [("2026-11-28T00:30:00+00:00",)]


def test_criterion_8_player_upsert_updates_team_and_time(db: Path) -> None:
    later = datetime(2026, 11, 29, 0, 30, tzinfo=UTC)
    store = SqliteStore(db)
    store.upsert_players([PlayerInfo(203999, "Nikola Jokić", 1610612743)], AT)
    store.upsert_players([PlayerInfo(203999, "Nikola Jokić", 7)], later)
    assert store.get_player(203999) == PlayerInfo(203999, "Nikola Jokić", 7)
    store.upsert_players([PlayerInfo(203999, "Nikola Jokić", None)], later)
    assert store.get_player(203999) == PlayerInfo(203999, "Nikola Jokić", None)
    store.close()
    assert _query(db, "SELECT updated_at FROM players WHERE player_id = 203999") == [
        ("2026-11-29T00:30:00+00:00",)
    ]
    assert _query(db, "SELECT COUNT(*) FROM players") == [(1,)]


def test_criterion_9_last_fetched_empty_is_none(db: Path) -> None:
    store = SqliteStore(db)
    assert store.last_fetched("schedule:2026-27") is None
    store.close()


def test_criterion_10_mark_fetched_roundtrip_and_overwrite(db: Path) -> None:
    key = "schedule:2026-27"
    t1 = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
    t2 = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)
    store = SqliteStore(db)
    store.mark_fetched(key, t1)
    got = store.last_fetched(key)
    assert got == t1
    assert got is not None and got.utcoffset() == timedelta(0)
    assert store.last_fetched("game_logs:2026-27") is None
    store.mark_fetched(key, t2)
    got2 = store.last_fetched(key)
    assert got2 == t2
    assert got2 is not None and got2.utcoffset() == timedelta(0)
    store.close()
    assert _query(db, "SELECT COUNT(*) FROM fetch_log") == [(1,)]
    reopened = SqliteStore(db)
    assert reopened.last_fetched(key) == t2
    reopened.close()


def test_criterion_11_fetched_at_text_is_utc(db: Path) -> None:
    store = SqliteStore(db)
    store.mark_fetched(
        "players:2026-27", datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    )
    store.close()
    assert _query(db, "SELECT fetched_at FROM fetch_log WHERE resource = 'players:2026-27'") == [
        ("2026-11-28T14:00:00+00:00",)
    ]


def test_criterion_12_store_protocol_signatures_and_conformance() -> None:
    expected = {
        "upsert_teams": ["self", "teams"],
        "get_team": ["self", "team_id"],
        "upsert_players": ["self", "players", "at"],
        "get_player": ["self", "player_id"],
        "last_fetched": ["self", "resource"],
        "mark_fetched": ["self", "resource", "at"],
    }
    public = {n for n, _ in inspect.getmembers(Store, inspect.isfunction) if not n.startswith("_")}
    assert set(expected) <= public  # later tickets add methods
    for name, params in expected.items():
        sig = inspect.signature(getattr(Store, name))
        assert list(sig.parameters) == params, name
    ann = {n: inspect.signature(getattr(Store, n)) for n in expected}
    assert "datetime" in str(ann["upsert_players"].parameters["at"].annotation)
    assert "datetime" in str(ann["mark_fetched"].parameters["at"].annotation)
    assert "None" in str(ann["get_team"].return_annotation)
    assert "None" in str(ann["get_player"].return_annotation)
    assert "None" in str(ann["last_fetched"].return_annotation)

    store: Store = SqliteStore(":memory:")  # checked by mypy strict in CI (criterion 12/14)
    store.upsert_teams([DEN])
    assert store.get_team(DEN.team_id) == DEN


def test_criterion_13_no_sqlite3_outside_storage() -> None:
    pattern = re.compile(r"^\s*(import sqlite3|from sqlite3)", re.MULTILINE)
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "nba_bot").rglob("*.py")
        if "storage" not in p.relative_to(ROOT / "nba_bot").parts[:1]
        and pattern.search(p.read_text())
    ]
    assert offenders == []


def test_criterion_14_gates_pass() -> None:
    """Lint, format, mypy, and pytest-with-coverage gates (run as CI does, minus pytest itself)."""
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert result.returncode == 0, f"{cmd}\n{result.stdout}\n{result.stderr}"


def test_pyproject_packages_find_covers_every_package_dir() -> None:
    """Guarantee: every package dir under nba_bot/ ends up in an installed wheel.

    Static and network-free: setuptools is the build backend, not a dev dependency. The
    tool.setuptools.packages.find include patterns must match every dotted package that has
    an __init__.py on disk (setuptools find uses fnmatch on dotted names), there must be no
    exclude, and no hand-kept packages list. A real non-editable install was checked by hand
    in a fresh venv (see the pull request comment).
    """
    import fnmatch
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    setuptools_cfg = config["tool"]["setuptools"]
    assert "packages" not in setuptools_cfg or isinstance(setuptools_cfg["packages"], dict)
    find = setuptools_cfg["packages"]["find"]
    assert not find.get("exclude")
    include = find["include"]
    on_disk = {
        ".".join(p.parent.relative_to(ROOT).parts) for p in (ROOT / "nba_bot").rglob("__init__.py")
    }
    assert {"nba_bot", "nba_bot.storage", "nba_bot.providers"} <= on_disk
    missed = {pkg for pkg in on_disk if not any(fnmatch.fnmatchcase(pkg, pat) for pat in include)}
    assert not missed, missed
    # every directory under nba_bot/ that holds python files must be a real package
    for d in (ROOT / "nba_bot").rglob("*"):
        if d.is_dir() and d.name != "__pycache__" and any(d.glob("*.py")):
            assert (d / "__init__.py").exists(), f"{d} has modules but no __init__.py"


# ---- design 4.4: one Store call is one transaction ----


def _bad_team(team_id: int) -> Team:
    bad: Any = None  # violates teams.abbr NOT NULL
    return Team(team_id, bad, "Bad")


def _bad_player(player_id: int) -> PlayerInfo:
    bad: Any = None  # violates players.full_name NOT NULL
    return PlayerInfo(player_id, bad, None)


def test_design_4_4_team_batch_with_bad_later_row_is_atomic(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_teams([DEN])
    with pytest.raises(StoreError):
        store.upsert_teams([Team(2, "BOS", "Boston Celtics"), _bad_team(3)])
    with pytest.raises(StoreError):
        store.upsert_teams([Team(DEN.team_id, "DEN", "Changed"), _bad_team(4)])
    assert _query(db, "SELECT team_id, name FROM teams ORDER BY team_id") == [
        (DEN.team_id, "Denver Nuggets")
    ]
    # store remains usable after the failure
    store.upsert_teams([Team(2, "BOS", "Boston Celtics")])
    assert store.get_team(2) == Team(2, "BOS", "Boston Celtics")
    store.close()


def test_design_4_4_player_batch_with_bad_later_row_is_atomic(db: Path) -> None:
    store = SqliteStore(db)
    store.upsert_players([PlayerInfo(10, "Old Name", 1)], AT)
    later = datetime(2026, 11, 29, tzinfo=UTC)
    with pytest.raises(StoreError):
        store.upsert_players([PlayerInfo(11, "New Guy", 2), _bad_player(12)], later)
    with pytest.raises(StoreError):
        store.upsert_players([PlayerInfo(10, "Changed", 9), _bad_player(13)], later)
    assert _query(db, "SELECT player_id, full_name, team_id, updated_at FROM players") == [
        (10, "Old Name", 1, "2026-11-28T00:30:00+00:00")
    ]
    store.close()


def test_design_4_4_failed_write_leaves_no_open_transaction(db: Path) -> None:
    store = SqliteStore(db)
    with pytest.raises(StoreError):
        store.upsert_teams([DEN, _bad_team(3)])
    other = sqlite3.connect(db, timeout=0.2)
    try:
        other.execute("INSERT INTO fetch_log VALUES ('x', 'y')")  # needs the write lock
        other.commit()
    finally:
        other.close()
    store.close()


def test_design_4_4_failed_migration_raises_and_releases_file(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    SqliteStore(db).close()
    bad = [*MIGRATIONS, "CREATE TABLE half_done (x INTEGER); INSERT INTO nope VALUES (1);"]
    monkeypatch.setattr(migrations, "MIGRATIONS", bad)
    with pytest.raises(StoreError) as exc:
        SqliteStore(db)
    assert isinstance(exc.value.__cause__, sqlite3.Error)
    other = sqlite3.connect(db, timeout=0.2)
    try:
        other.execute("INSERT INTO fetch_log VALUES ('x', 'y')")
        other.commit()
    finally:
        other.close()
    assert "half_done" not in _tables(db)
    assert _user_version(db) == len(MIGRATIONS)
