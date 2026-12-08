"""Unit tests for run_backfill (hand-made data, no network)."""

import ast
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta

import pytest
from backfill_support import (
    ALL_RESOURCES,
    SEASONS,
    FakePositions,
    FakeStats,
    default_logs,
    default_positions,
    make_log,
    make_position,
    past_config,
)
from ingest_support import ROOT, clock, config

from nba_bot.domain import PlayerGameLog, PlayerPosition, PositionGroup
from nba_bot.jobs.backfill import BackfillSummary, run_backfill
from nba_bot.providers.base import ProviderError
from nba_bot.storage.base import StoreError
from nba_bot.storage.sqlite_store import SqliteStore

NOW = datetime.fromisoformat("2026-12-07T15:00:00+00:00")


@pytest.fixture
def store(tmp_path: object) -> SqliteStore:
    return SqliteStore(tmp_path / "db.sqlite3")  # type: ignore[operator]


def run(
    store: SqliteStore,
    stats: FakeStats,
    pos: FakePositions,
    force: bool = False,
    at: datetime = NOW,
) -> BackfillSummary:
    return run_backfill(store, stats, pos, clock(at), config(), force)  # type: ignore[arg-type]


def test_empty_store_fetches_everything_in_order(store: SqliteStore) -> None:
    stats, pos = FakeStats(), FakePositions()
    s = run(store, stats, pos)
    assert stats.calls == [(season, "Regular Season") for season in SEASONS]
    assert pos.calls == [*SEASONS, "2026-27"]
    assert s.seasons == SEASONS and s.skipped == ()
    assert s.logs == 6 and s.positions == 9 and s.players_without_position == 0
    for logs in default_logs().values():
        for log in logs:
            assert store.game_logs(log.game_id) == [log]
    assert store.player_positions().keys() == {1, 2, 3}
    for resource in ALL_RESOURCES:
        assert store.last_fetched(resource) == NOW


def test_rerun_skips_all_seven_in_order(store: SqliteStore) -> None:
    run(store, FakeStats(), FakePositions())
    stats, pos = FakeStats(), FakePositions()
    s = run(store, stats, pos)
    assert stats.calls == [] and pos.calls == []
    assert s.seasons == SEASONS
    assert s.skipped == ALL_RESOURCES
    assert s.logs == 0 and s.positions == 0


def test_force_refetches_and_remarks(store: SqliteStore) -> None:
    run(store, FakeStats(), FakePositions())
    later = NOW + timedelta(days=1)
    stats, pos = FakeStats(), FakePositions()
    s = run(store, stats, pos, force=True, at=later)
    assert len(stats.calls) == 3 and len(pos.calls) == 4
    assert s.skipped == ()
    for resource in ALL_RESOURCES:
        assert store.last_fetched(resource) == later


def test_partial_skip_only_marked_resource(store: SqliteStore) -> None:
    store.mark_fetched("game_logs:2024-25", NOW)
    stats = FakeStats()
    s = run(store, stats, FakePositions())
    assert [c[0] for c in stats.calls] == ["2023-24", "2025-26"]
    assert s.skipped == ("game_logs:2024-25",)
    assert s.seasons == SEASONS


def test_provider_errors_continue_and_reraise_first(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    first, second = ProviderError("logs down"), ProviderError("positions down")
    stats = FakeStats(errors={"2024-25": first})
    pos = FakePositions(errors={"2025-26": second})
    with caplog.at_level(logging.ERROR), pytest.raises(ProviderError) as exc:
        run(store, stats, pos)
    assert exc.value is first
    assert [c[0] for c in stats.calls] == list(SEASONS)
    assert pos.calls == [*SEASONS, "2026-27"]
    assert store.game_logs("2023-24-g1") and store.game_logs("2025-26-g1")
    assert store.game_logs("2024-25-g1") == []
    for resource in ALL_RESOURCES:
        expected = None if resource in ("game_logs:2024-25", "positions:2025-26") else NOW
        assert store.last_fetched(resource) == expected
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2
    assert "game_logs:2024-25" in errors[0] and "positions:2025-26" in errors[1]


class _BrokenStore:
    def __init__(self) -> None:
        self.marked: list[str] = []

    def last_fetched(self, resource: str) -> None:
        return None

    def mark_fetched(self, resource: str, at: datetime) -> None:
        self.marked.append(resource)

    def upsert_player_game_logs(self, logs: Sequence[PlayerGameLog]) -> None:
        raise StoreError("upsert_player_game_logs: locked")


def test_store_error_stops_at_once() -> None:
    st, stats, pos = _BrokenStore(), FakeStats(), FakePositions()
    with pytest.raises(StoreError):
        run_backfill(st, stats, pos, clock(NOW), config(), False)  # type: ignore[arg-type]
    assert stats.calls == [("2023-24", "Regular Season")]
    assert pos.calls == [] and st.marked == []


def test_newest_listing_wins(store: SqliteStore) -> None:
    positions = default_positions()
    positions["2023-24"] = [make_position("2023-24", 7, PositionGroup.FORWARD)]
    positions["2026-27"] = [make_position("2026-27", 7, PositionGroup.CENTER)]
    run(store, FakeStats(), FakePositions(positions))
    assert store.player_positions()[7] == make_position("2026-27", 7, PositionGroup.CENTER)


def _only(logs: list[PlayerGameLog], pos: list[PlayerPosition]) -> tuple[FakeStats, FakePositions]:
    return (
        FakeStats({"2023-24": logs, "2024-25": [], "2025-26": []}),
        FakePositions({"2023-24": pos, "2024-25": [], "2025-26": [], "2026-27": []}),
    )


def test_players_without_position_counts_distinct_minutes_players(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    logs = [
        make_log("2023-24", "a", 1),
        make_log("2023-24", "b", 2),
        make_log("2023-24", "c", 2),
        make_log("2023-24", "d", 3),
        make_log("2023-24", "e", 4, minutes=0.0),
    ]
    stats, pos = _only(logs, [make_position("2023-24", 1)])
    with caplog.at_level(logging.WARNING):
        s = run(store, stats, pos)
    assert s.players_without_position == 2
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "2" in warnings[0].getMessage()


def test_no_warning_when_every_player_has_a_position(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    logs = [make_log("2023-24", "a", 1), make_log("2023-24", "e", 4, minutes=0.0)]
    stats, pos = _only(logs, [make_position("2023-24", 1)])
    with caplog.at_level(logging.WARNING):
        s = run(store, stats, pos)
    assert s.players_without_position == 0
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_zero_past_seasons(store: SqliteStore) -> None:
    stats, pos = FakeStats(), FakePositions()
    s = run_backfill(store, stats, pos, clock(NOW), past_config(0), False)  # type: ignore[arg-type]
    assert stats.calls == [] and pos.calls == ["2026-27"]
    assert s.seasons == ()


def test_summer_date_is_still_the_same_season(store: SqliteStore) -> None:
    stats, pos = FakeStats(), FakePositions()
    run(store, stats, pos, at=datetime.fromisoformat("2027-08-15T15:00:00+00:00"))
    assert [c[0] for c in stats.calls] == list(SEASONS)
    assert pos.calls[-1] == "2026-27"


def test_current_season_logs_never_requested(store: SqliteStore) -> None:
    stats = FakeStats()
    run(store, stats, FakePositions())
    assert "2026-27" not in [c[0] for c in stats.calls]


def test_imports_are_protocol_only() -> None:
    tree = ast.parse((ROOT / "nba_bot" / "jobs" / "backfill.py").read_text(encoding="utf-8"))
    mods: list[str] = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.append(n.module)
    banned = ("nba_api", "requests", "sqlite3", "nba_bot.providers.nba_api_provider")
    assert not [m for m in mods if m.startswith(banned)]
