"""Unit tests for SqliteStore reference data and fetch_log methods."""

import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from nba_bot.domain import PlayerInfo, Team
from nba_bot.storage.base import Store, StoreError
from nba_bot.storage.sqlite_store import SqliteStore

NUGGETS = Team(1610612743, "DEN", "Denver Nuggets")


def _count(store: SqliteStore, table: str) -> int:
    return int(store._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_team_roundtrip_and_missing() -> None:
    store = SqliteStore(":memory:")
    store.upsert_teams([NUGGETS])
    assert store.get_team(1610612743) == NUGGETS
    assert store.get_team(1) is None


def test_team_upsert_updates() -> None:
    store = SqliteStore(":memory:")
    store.upsert_teams([NUGGETS])
    store.upsert_teams([Team(1610612743, "DEN", "Denver Renamed")])
    team = store.get_team(1610612743)
    assert team is not None and team.name == "Denver Renamed"
    assert _count(store, "teams") == 1


def test_players_roundtrip() -> None:
    store = SqliteStore(":memory:")
    at = datetime(2026, 11, 28, 0, 30, tzinfo=UTC)
    jokic = PlayerInfo(203999, "Nikola Jokić", 1610612743)
    free = PlayerInfo(1, "Free Agent", None)
    store.upsert_players([jokic, free], at)
    assert store.get_player(203999) == jokic
    assert store.get_player(1) == free
    assert store.get_player(2) is None
    row = store._conn.execute("SELECT updated_at FROM players WHERE player_id = 1").fetchone()
    assert row[0] == "2026-11-28T00:30:00+00:00"


def test_player_upsert_updates() -> None:
    store = SqliteStore(":memory:")
    store.upsert_players([PlayerInfo(5, "A B", 10)], datetime(2026, 11, 28, tzinfo=UTC))
    later = datetime(2026, 11, 29, 1, tzinfo=UTC)
    store.upsert_players([PlayerInfo(5, "A B", 20)], later)
    player = store.get_player(5)
    assert player is not None and player.team_id == 20
    row = store._conn.execute("SELECT updated_at FROM players WHERE player_id = 5").fetchone()
    assert row[0] == "2026-11-29T01:00:00+00:00"
    assert _count(store, "players") == 1


def test_last_fetched_none_when_empty() -> None:
    assert SqliteStore(":memory:").last_fetched("schedule:2026-27") is None


def test_mark_fetched_roundtrip_and_overwrite() -> None:
    store = SqliteStore(":memory:")
    first = datetime(2026, 11, 28, 14, 0, tzinfo=UTC)
    store.mark_fetched("schedule:2026-27", first)
    got = store.last_fetched("schedule:2026-27")
    assert got == first
    assert got is not None and got.utcoffset() == timedelta(0)
    later = first + timedelta(hours=3)
    store.mark_fetched("schedule:2026-27", later)
    assert store.last_fetched("schedule:2026-27") == later
    assert _count(store, "fetch_log") == 1


def test_mark_fetched_stores_utc_text() -> None:
    store = SqliteStore(":memory:")
    store.mark_fetched("r", datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York")))
    row = store._conn.execute("SELECT fetched_at FROM fetch_log").fetchone()
    assert row[0] == "2026-11-28T14:00:00+00:00"


def test_store_protocol_signatures() -> None:
    _store: Store = SqliteStore(":memory:")
    # mypy checks that SqliteStore conforms to Store; nothing to assert at runtime.
    expected = {
        "upsert_teams": ["teams"],
        "get_team": ["team_id"],
        "upsert_players": ["players", "at"],
        "get_player": ["player_id"],
        "last_fetched": ["resource"],
        "mark_fetched": ["resource", "at"],
    }
    for name, params in expected.items():
        sig = inspect.signature(getattr(Store, name))
        assert list(sig.parameters)[1:] == params


def test_no_sqlite_outside_storage() -> None:
    root = Path(__file__).resolve().parents[2] / "nba_bot"
    for path in root.rglob("*.py"):
        if "storage" in path.relative_to(root).parts:
            continue
        text = path.read_text()
        assert "import sqlite3" not in text and "from sqlite3" not in text, path


def test_upsert_teams_is_atomic() -> None:
    store = SqliteStore(":memory:")
    bad = Team(2, None, "x")  # type: ignore[arg-type]
    with pytest.raises(StoreError):
        store.upsert_teams([Team(1, "A", "a"), bad])
    assert store.get_team(1) is None


def test_upsert_players_is_atomic() -> None:
    store = SqliteStore(":memory:")
    bad = PlayerInfo(2, None, None)  # type: ignore[arg-type]
    with pytest.raises(StoreError):
        store.upsert_players([PlayerInfo(1, "A", None), bad], datetime(2026, 11, 28, tzinfo=UTC))
    assert store.get_player(1) is None
