"""Validator functional tests for ticket projection-data/07 (criteria 6, 8, 14 to 20).

Each test names the criterion it checks. CLI tests call `main` with injected Deps (fixture-backed
fakes, a temp-file SqliteStore, a FixedClock); the one test without Deps patches the provider's
fetch methods to saved fixtures and blocks sockets. Nothing touches the network or Discord.
"""

from __future__ import annotations

import ast
import logging
import re
import socket
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from backfill_validation_support import (
    ALL_RESOURCES,
    CURRENT,
    PAST,
    ROOT,
    FakePositions,
    FakeStats,
    backfill,
    clock,
    config,
    hand_log,
    hand_position,
    load,
)

import nba_bot.cli as cli_mod
from nba_bot.cli import Deps, build_deps, main
from nba_bot.config import load_config
from nba_bot.domain import PlayerGameLog, PlayerPosition, PositionGroup
from nba_bot.jobs.backfill import BackfillSummary, run_backfill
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


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(tmp_path / "db.sqlite3")
    yield s
    s.close()


def make_deps(
    store: object,
    stats: FakeStats | None = None,
    pos: FakePositions | None = None,
    with_positions: bool = True,
) -> Deps:
    return Deps(
        config(),
        store,  # type: ignore[arg-type]
        stats if stats is not None else FakeStats(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        clock(),
        (pos if pos is not None else FakePositions()) if with_positions else None,
    )


def info_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.INFO]


def ints_outside_tuples(text: str) -> list[int]:
    """Integers in a log message once tuples and season names are removed."""
    stripped = re.sub(r"\([^)]*\)", "", text).replace(CURRENT, "")
    return [int(x) for x in re.findall(r"\d+", stripped)]


# Criterion 6 -------------------------------------------------------------------------------


class _FailingLogStore(SqliteStore):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.marked: list[str] = []

    def upsert_player_game_logs(self, logs: Sequence[PlayerGameLog]) -> None:
        raise StoreError("upsert_player_game_logs: disk full")

    def mark_fetched(self, resource: str, at: datetime) -> None:
        self.marked.append(resource)
        super().mark_fetched(resource, at)


def test_criterion_6_store_error_stops_at_once_with_nothing_marked(tmp_path: Path) -> None:
    failing = _FailingLogStore(tmp_path / "f.sqlite3")
    try:
        stats, pos = FakeStats(), FakePositions()
        with pytest.raises(StoreError, match="disk full"):
            backfill(failing, stats, pos, clock(), config(), force=False)
        assert stats.calls == [("2023-24", "Regular Season")]
        assert pos.calls == []
        assert failing.marked == []
        for resource in ALL_RESOURCES:
            assert failing.last_fetched(resource) is None
    finally:
        failing.close()


# Criterion 8 -------------------------------------------------------------------------------


def _minutes_case() -> dict[str, list[PlayerGameLog]]:
    # HAND-MADE: players 1, 2, 3 play, player 4 only has a 0-minute row, spread over seasons.
    return {
        "2023-24": [hand_log("2023-24", "HM-A1", 1), hand_log("2023-24", "HM-A4", 4, 0.0)],
        "2024-25": [hand_log("2024-25", "HM-B2", 2)],
        "2025-26": [hand_log("2025-26", "HM-C3", 3)],
    }


def test_criterion_8_players_without_position_counted_and_warned(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    pos: dict[str, list[PlayerPosition]] = {s: [] for s in (*PAST, CURRENT)}
    pos["2023-24"] = [hand_position(1, "2023-24", PositionGroup.GUARD)]
    with caplog.at_level(logging.DEBUG):
        summary = backfill(
            store, FakeStats(_minutes_case()), FakePositions(pos), clock(), config(), False
        )
    assert summary.players_without_position == 2
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "2" in warnings[0].getMessage()


def test_criterion_8_all_players_positioned_gives_zero_and_no_warning(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    pos: dict[str, list[PlayerPosition]] = {s: [] for s in (*PAST, CURRENT)}
    pos["2023-24"] = [hand_position(i, "2023-24", PositionGroup.GUARD) for i in (1, 2, 3)]
    with caplog.at_level(logging.DEBUG):
        summary = backfill(
            store, FakeStats(_minutes_case()), FakePositions(pos), clock(), config(), False
        )
    assert summary.players_without_position == 0
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


# Criteria 14 to 17 -------------------------------------------------------------------------


def test_criterion_14_backfill_command_force_flag_config_and_one_info_record(
    store: SqliteStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_load(*a: object, **k: object) -> None:
        raise AssertionError("load_config called")

    monkeypatch.setattr(cli_mod, "load_config", no_load)
    forced: list[object] = []
    results: list[BackfillSummary] = []

    def spy(*args: object) -> BackfillSummary:
        forced.append(args[-1])
        out = run_backfill(*args)  # type: ignore[arg-type]
        results.append(out)
        return out

    monkeypatch.setattr(cli_mod, "run_backfill", spy)
    deps = make_deps(store)
    caplog.set_level(logging.INFO)

    assert main(["backfill"], deps) == 0
    assert forced == [False]
    (first,) = info_records(caplog)
    s = results[0]
    text = first.getMessage()
    assert str(s.seasons) in text and str(s.skipped) in text
    assert ints_outside_tuples(text) == [s.logs, s.positions, s.players_without_position]
    assert s.logs > 0 and s.positions > 0

    caplog.clear()
    assert main(["backfill"], deps) == 0
    (second,) = info_records(caplog)
    s2 = results[1]
    assert s2.skipped == ALL_RESOURCES
    assert str(s2.skipped) in second.getMessage()
    assert "game_logs:2023-24" in second.getMessage()
    assert ints_outside_tuples(second.getMessage()) == [0, 0, s2.players_without_position]

    assert main(["backfill", "--force"], deps) == 0
    assert forced == [False, False, True]


def test_criterion_15_positions_command_skips_within_a_day_and_force_refetches(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    pos = FakePositions()
    deps = make_deps(store, pos=pos)
    count = len(pos.positions[CURRENT])
    caplog.set_level(logging.INFO)

    assert main(["positions"], deps) == 0
    deps.clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]
    assert main(["positions"], deps) == 0
    assert pos.calls == [CURRENT]
    first, second = info_records(caplog)
    assert CURRENT in first.getMessage() and CURRENT in second.getMessage()
    assert ints_outside_tuples(first.getMessage()) == [count]
    assert ints_outside_tuples(second.getMessage()) == [0]

    deps.clock.advance(timedelta(hours=1))  # type: ignore[attr-defined]
    assert main(["positions", "--force"], deps) == 0
    assert pos.calls == [CURRENT, CURRENT]


class _ExplodingStore:
    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"store.{name} touched")


@pytest.mark.parametrize("command", ["backfill", "positions"])
def test_criterion_16_no_position_provider_exits_2_and_touches_nothing(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    stats = FakeStats()
    deps = make_deps(_ExplodingStore(), stats=stats, with_positions=False)
    assert deps.position_provider is None
    assert main([command], deps) == 2
    captured = capsys.readouterr()
    assert captured.err == "config error: no position provider\n"
    assert captured.out == ""
    assert stats.calls == []


def test_criterion_17_positions_provider_error_one_line_exit_1(
    store: SqliteStore, capsys: pytest.CaptureFixture[str]
) -> None:
    err = ProviderError("get_player_positions: down\nagain")
    deps = make_deps(store, pos=FakePositions(errors={CURRENT: err}))
    assert main(["positions", "--force"], deps) == 1
    captured = capsys.readouterr()
    assert captured.err == "provider error: get_player_positions: down again\n"
    assert "Traceback" not in captured.err


class _LockedMarkStore(SqliteStore):
    def mark_fetched(self, resource: str, at: datetime) -> None:
        raise StoreError("mark_fetched: database is locked")


def test_criterion_17_backfill_store_error_one_line_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    locked = _LockedMarkStore(tmp_path / "l.sqlite3")
    try:
        assert main(["backfill"], make_deps(locked)) == 1
    finally:
        locked.close()
    captured = capsys.readouterr()
    assert captured.err == "store error: mark_fetched: database is locked\n"
    assert "Traceback" not in captured.err


# Criteria 18 and 19 ------------------------------------------------------------------------


def _block_sockets(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    opened: list[str] = []

    def blocked(*a: object, **k: object) -> None:
        opened.append("socket")
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    return opened


def test_criterion_18_build_deps_position_provider_is_the_stats_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _block_sockets(monkeypatch)
    cfg = load_config(Path("config/bot.toml"), {"BOT_DB_PATH": str(tmp_path / "db.sqlite3")})
    deps = build_deps(cfg)
    try:
        assert deps.position_provider is deps.stats_provider  # type: ignore[comparison-overlap]
        assert isinstance(deps.position_provider, NbaApiStatsProvider)
    finally:
        deps.store.close()  # type: ignore[attr-defined]
    assert opened == []


def test_criterion_19_main_without_deps_stores_past_logs_and_positions_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _block_sockets(monkeypatch)
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("BOT_DB_PATH", str(db))
    raw_logs = load("league_game_log_players_2023-24.json")
    # HAND-MADE: the same response with no rows, standing in for the two other past seasons.
    empty = {**raw_logs, "resultSets": [{**raw_logs["resultSets"][0], "rowSet": []}]}
    asked: list[str] = []

    def fetch_logs(self: NbaApiStatsProvider, season: str, season_type: str) -> dict[str, Any]:
        return raw_logs if season == "2023-24" else empty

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
    assert opened == []
    assert "2026-27" in asked

    by_abbr = {t.abbr: t.team_id for t in parse_teams(NbaApiStatsProvider().fetch_teams())}
    expected = parse_player_game_logs(raw_logs, "2023-24", by_abbr)
    fresh = SqliteStore(db)
    try:
        stored = fresh.league_logs_before("2023-24", date.max)
        assert expected
        assert {(x.game_id, x.player_id) for x in stored} == {
            (x.game_id, x.player_id) for x in expected
        }
        current_ids = {
            p.player_id for p in parse_player_positions(load("player_index.json"), CURRENT)
        }
        old_ids = {
            p.player_id
            for p in parse_player_positions(load("player_index_2023-24.json"), "2023-24")
        }
        assert current_ids and old_ids
        assert (current_ids | old_ids) <= set(fresh.player_positions())
    finally:
        fresh.close()


# Criterion 20 ------------------------------------------------------------------------------

FORBIDDEN = (
    "nba_api",
    "requests",
    "sqlite3",
    "nba_bot.providers.nba_api_provider",
    "nba_bot.providers.espn_status_provider",
    "nba_bot.storage.sqlite_store",
)


def forbidden_imports(source: str) -> list[str]:
    imported: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            imported.append(base)
            imported += [f"{base}.{a.name}" for a in node.names]
    return [n for n in imported if any(n == b or n.startswith(b + ".") for b in FORBIDDEN)]


@pytest.mark.parametrize("module", ["backfill", "positions"])
def test_criterion_20_job_modules_import_only_protocols(module: str) -> None:
    source = (ROOT / "nba_bot" / "jobs" / f"{module}.py").read_text(encoding="utf-8")
    assert forbidden_imports(source) == []
    assert "from nba_bot.storage.base import Store" in source


@pytest.mark.parametrize(
    "line",
    [
        "import sqlite3",
        "import requests",
        "from nba_api.stats.endpoints import x",
        "from nba_bot.providers.nba_api_provider import NbaApiStatsProvider",
        "from nba_bot.storage.sqlite_store import SqliteStore",
    ],
)
def test_criterion_20_scan_flags_concrete_imports(line: str) -> None:
    assert forbidden_imports(line) != []
