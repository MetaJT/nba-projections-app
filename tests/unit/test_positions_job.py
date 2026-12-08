"""Unit tests for refresh_positions (hand-made data, no network)."""

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from backfill_support import FakePositions
from ingest_support import ROOT, config

from nba_bot.clock import FixedClock
from nba_bot.jobs.ingest import DEFAULT_MAX_AGE
from nba_bot.jobs.positions import refresh_positions
from nba_bot.providers.base import ProviderError
from nba_bot.storage.sqlite_store import SqliteStore

NOW = datetime.fromisoformat("2026-12-07T15:00:00+00:00")


def setup(tmp_path: Path) -> tuple[SqliteStore, FixedClock]:
    return SqliteStore(tmp_path / "db.sqlite3"), FixedClock(NOW)


def call(store: SqliteStore, pos: FakePositions, clk: FixedClock, max_age: timedelta | None) -> int:
    return refresh_positions(store, pos, clk, config(), max_age)


def test_first_run_fetches_stores_and_marks(tmp_path: Path) -> None:
    store, clk = setup(tmp_path)
    pos = FakePositions()
    assert call(store, pos, clk, DEFAULT_MAX_AGE) == 3
    assert pos.calls == ["2026-27"]
    assert set(store.player_positions()) == {1, 2, 3}
    assert store.last_fetched("positions:2026-27") == NOW


def test_fresh_skips_and_stale_or_forced_fetches(tmp_path: Path) -> None:
    store, clk = setup(tmp_path)
    call(store, FakePositions(), clk, DEFAULT_MAX_AGE)
    clk.advance(timedelta(hours=23))
    pos = FakePositions()
    assert call(store, pos, clk, DEFAULT_MAX_AGE) == 0 and pos.calls == []
    clk.advance(timedelta(hours=1))
    assert call(store, pos, clk, DEFAULT_MAX_AGE) == 3 and pos.calls == ["2026-27"]
    clk.advance(timedelta(minutes=1))
    assert call(store, pos, clk, None) == 3 and len(pos.calls) == 2


def test_provider_error_propagates_without_marking(tmp_path: Path) -> None:
    store, clk = setup(tmp_path)
    err = ProviderError("down")
    with pytest.raises(ProviderError) as exc:
        call(store, FakePositions(errors={"2026-27": err}), clk, None)
    assert exc.value is err
    assert store.last_fetched("positions:2026-27") is None
    assert store.player_positions() == {}


def test_imports_are_protocol_only() -> None:
    tree = ast.parse((ROOT / "nba_bot" / "jobs" / "positions.py").read_text(encoding="utf-8"))
    mods: list[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.append(n.module)
    banned = ("nba_api", "requests", "sqlite3", "nba_bot.providers.nba_api_provider")
    assert not [m for m in mods if m.startswith(banned)]
