"""Unit tests for the backfill and positions commands (fakes, temp SQLite, no network)."""

import logging
import socket
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_support import FakePositions, FakeStats
from ingest_support import ROOT, clock, config, load

from nba_bot import cli
from nba_bot.cli import Deps, build_deps, main
from nba_bot.clock import FixedClock
from nba_bot.config import load_config
from nba_bot.domain import PlayerPosition
from nba_bot.jobs import backfill as backfill_job
from nba_bot.providers.base import ProviderError
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_player_positions,
    parse_teams,
)
from nba_bot.storage.base import StoreError
from nba_bot.storage.sqlite_store import SqliteStore


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(ROOT)


def make_deps(
    tmp_path: Path,
    stats: FakeStats | None = None,
    pos: FakePositions | None = None,
    store: object = None,
) -> Deps:
    return Deps(
        config=config(),
        store=store or SqliteStore(tmp_path / "db.sqlite3"),  # type: ignore[arg-type]
        stats_provider=stats or FakeStats(),  # type: ignore[arg-type]
        status_provider=None,  # type: ignore[arg-type]
        clock=clock(datetime.fromisoformat("2026-12-07T15:00:00+00:00")),
        position_provider=pos or FakePositions(),
    )


def records(caplog: pytest.LogCaptureFixture, name: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == name and r.levelno == logging.INFO]


def test_backfill_runs_with_injected_deps_and_logs_one_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    def boom(*a: object) -> None:
        raise AssertionError("load_config called")

    monkeypatch.setattr(cli, "load_config", boom)
    forced: list[bool] = []
    real = backfill_job.run_backfill

    def spy(*args: object) -> object:
        forced.append(args[-1])  # type: ignore[arg-type]
        return real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr("nba_bot.cli.run_backfill", spy)
    deps = make_deps(tmp_path)
    assert main(["backfill"], deps) == 0
    assert forced == [False]
    (first,) = records(caplog, "nba_bot.backfill")
    text = first.getMessage()
    for part in ("2023-24", "2025-26", "logs=6", "positions=9", "players_without_position=0"):
        assert part in text
    assert "skipped=()" in text

    caplog.clear()
    assert main(["backfill"], deps) == 0
    (second,) = records(caplog, "nba_bot.backfill")
    assert "game_logs:2023-24" in second.getMessage() and "logs=0" in second.getMessage()

    assert main(["backfill", "--force"], deps) == 0
    assert forced == [False, False, True]


def test_positions_twice_then_force(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    pos = FakePositions()
    deps = make_deps(tmp_path, pos=pos)
    assert main(["positions"], deps) == 0
    assert isinstance(deps.clock, FixedClock)
    deps.clock.advance(timedelta(hours=1))
    assert main(["positions"], deps) == 0
    assert pos.calls == ["2026-27"]
    first, second = records(caplog, "nba_bot.positions")
    assert "2026-27" in first.getMessage() and "items=3" in first.getMessage()
    assert "2026-27" in second.getMessage() and "items=0" in second.getMessage()
    deps.clock.advance(timedelta(hours=1))
    assert main(["positions", "--force"], deps) == 0
    assert pos.calls == ["2026-27", "2026-27"]


class _SpyStore:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"store.{name} called")


@pytest.mark.parametrize("command", ["backfill", "positions"])
def test_no_position_provider_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    stats = FakeStats()
    deps = make_deps(tmp_path, stats=stats, store=_SpyStore())
    deps.position_provider = None
    assert main([command], deps) == 2
    assert capsys.readouterr().err == "config error: no position provider\n"
    assert stats.calls == []


def test_provider_error_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    err = ProviderError("get_player_positions: down\nagain")
    deps = make_deps(tmp_path, pos=FakePositions(errors={"2026-27": err}))
    assert main(["positions", "--force"], deps) == 1
    text = capsys.readouterr().err
    assert text == "provider error: get_player_positions: down again\n"
    assert "Traceback" not in text


class _LockedStore:
    def last_fetched(self, resource: str) -> None:
        return None

    def mark_fetched(self, resource: str, at: datetime) -> None:
        raise StoreError("mark_fetched: database is locked")

    def upsert_player_game_logs(self, logs: Sequence[object]) -> None:
        return None

    def upsert_player_positions(self, items: Sequence[PlayerPosition], at: datetime) -> None:
        return None


def test_store_error_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    deps = make_deps(tmp_path, store=_LockedStore())
    assert main(["backfill"], deps) == 1
    assert capsys.readouterr().err == "store error: mark_fetched: database is locked\n"


def test_build_deps_position_provider_is_stats_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_socket(*a: object, **k: object) -> None:
        raise AssertionError("socket opened")

    monkeypatch.setattr(socket, "socket", no_socket)
    cfg = load_config(Path("config/bot.toml"), {"BOT_DB_PATH": str(tmp_path / "db.sqlite3")})
    deps = build_deps(cfg)
    assert deps.position_provider is not None
    assert deps.position_provider is deps.stats_provider  # type: ignore[comparison-overlap]
    assert isinstance(deps.position_provider, NbaApiStatsProvider)


def test_main_without_deps_stores_past_seasons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("BOT_DB_PATH", str(db))
    raw_logs = load("league_game_log_players_2023-24.json")
    # Hand-made: the same response with no rows, standing in for the two other past seasons.
    empty_logs = {**raw_logs, "resultSets": [{**raw_logs["resultSets"][0], "rowSet": []}]}
    asked: list[str] = []

    def fetch_logs(self: NbaApiStatsProvider, season: str, season_type: str) -> dict[str, Any]:
        return raw_logs if season == "2023-24" else empty_logs

    def fetch_positions(self: NbaApiStatsProvider, season: str) -> dict[str, Any]:
        asked.append(season)
        return load("player_index_2023-24.json" if season == "2023-24" else "player_index.json")

    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_game_logs", fetch_logs)
    monkeypatch.setattr(NbaApiStatsProvider, "fetch_player_positions", fetch_positions)
    closed: list[bool] = []
    real_close = SqliteStore.close

    def spy_close(self: SqliteStore) -> None:
        closed.append(True)
        real_close(self)

    monkeypatch.setattr(SqliteStore, "close", spy_close)
    assert main(["backfill"]) == 0
    assert closed == [True]
    by_abbr = {t.abbr: t.team_id for t in parse_teams(NbaApiStatsProvider().fetch_teams())}
    expected = parse_player_game_logs(raw_logs, "2023-24", by_abbr)
    fresh = SqliteStore(db)
    stored = fresh.league_logs_before("2023-24", date.max)
    assert expected and len(stored) == len(expected)
    assert {x.game_id for x in stored} == {x.game_id for x in expected}
    ids = {p.player_id for p in parse_player_positions(load("player_index.json"), "2026-27")}
    assert ids and ids <= set(fresh.player_positions())
    assert asked == ["2023-24", "2024-25", "2025-26", "2026-27"]
