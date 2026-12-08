"""Validator integration tests for ticket projection-data/07 (criteria 1 to 5, 7, 9 to 13).

Fixture-backed fake providers (see tests/backfill_validation_support.py) run against a real
SqliteStore on a temp file. Each test names the criterion it checks. No network, no Discord.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from backfill_validation_support import (
    ALL_RESOURCES,
    CURRENT,
    PAST,
    T0,
    FakePositions,
    FakeStats,
    backfill,
    clock,
    config,
    fixture_logs,
    hand_position,
)

from nba_bot.domain import PositionGroup
from nba_bot.jobs.backfill import BackfillSummary
from nba_bot.jobs.ingest import DEFAULT_MAX_AGE
from nba_bot.jobs.positions import refresh_positions
from nba_bot.providers.base import ProviderError
from nba_bot.storage.sqlite_store import SqliteStore

REG = "Regular Season"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(tmp_path / "db.sqlite3")
    yield s
    s.close()


def total(d: dict[str, list]) -> int:  # type: ignore[type-arg]
    return sum(len(v) for v in d.values())


def test_criterion_1_empty_store_fetches_in_order_and_stores_everything(
    store: SqliteStore,
) -> None:
    stats, pos = FakeStats(), FakePositions()
    summary = backfill(store, stats, pos, clock(), config(), force=False)
    assert stats.calls == [(s, REG) for s in PAST]
    assert pos.calls == [*PAST, CURRENT]
    assert summary.seasons == PAST
    assert summary.skipped == ()
    assert summary.logs == total(stats.logs)
    assert summary.positions == total(pos.positions)
    for season, items in stats.logs.items():
        for game_id in {x.game_id for x in items}:
            stored = {x.player_id for x in store.game_logs(game_id)}
            assert stored == {x.player_id for x in items if x.game_id == game_id}, season
    for resource in ALL_RESOURCES:
        assert store.last_fetched(resource) == T0, resource


def test_criterion_2_rerun_skips_all_seven_and_calls_no_provider(store: SqliteStore) -> None:
    backfill(store, FakeStats(), FakePositions(), clock(), config(), force=False)
    stats, pos = FakeStats(), FakePositions()
    summary = backfill(store, stats, pos, clock(), config(), force=False)
    assert stats.calls == [] and pos.calls == []
    assert summary == BackfillSummary(PAST, ALL_RESOURCES, 0, 0, summary.players_without_position)
    assert summary.seasons == ("2023-24", "2024-25", "2025-26")
    assert summary.skipped == (
        "game_logs:2023-24",
        "game_logs:2024-25",
        "game_logs:2025-26",
        "positions:2023-24",
        "positions:2024-25",
        "positions:2025-26",
        "positions:2026-27",
    )


def test_criterion_3_force_refetches_everything_and_remarks_at_new_time(
    store: SqliteStore,
) -> None:
    c = clock()
    backfill(store, FakeStats(), FakePositions(), c, config(), force=False)
    c.advance(timedelta(days=1))
    stats, pos = FakeStats(), FakePositions()
    summary = backfill(store, stats, pos, c, config(), force=True)
    assert stats.calls == [(s, REG) for s in PAST]
    assert pos.calls == [*PAST, CURRENT]
    assert summary.skipped == ()
    new = T0 + timedelta(days=1)
    for resource in ALL_RESOURCES:
        assert store.last_fetched(resource) == new, resource


def test_criterion_4_only_marked_log_season_is_skipped(store: SqliteStore) -> None:
    store.mark_fetched("game_logs:2024-25", T0 - timedelta(days=3))
    stats, pos = FakeStats(), FakePositions()
    summary = backfill(store, stats, pos, clock(), config(), force=False)
    assert stats.calls == [("2023-24", REG), ("2025-26", REG)]
    assert summary.skipped == ("game_logs:2024-25",)
    assert summary.seasons == ("2023-24", "2024-25", "2025-26")
    assert pos.calls == [*PAST, CURRENT]
    assert store.last_fetched("game_logs:2024-25") == T0 - timedelta(days=3)


def test_criterion_5_provider_errors_are_isolated_first_is_reraised(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    first = ProviderError("get_player_game_logs: down")
    second = ProviderError("get_player_positions: also down")
    stats = FakeStats(errors={"2024-25": first})
    pos = FakePositions(errors={"2025-26": second})
    with caplog.at_level("DEBUG"), pytest.raises(ProviderError) as info:
        backfill(store, stats, pos, clock(), config(), force=False)
    assert info.value is first
    for season in ("2023-24", "2025-26"):
        for item in fixture_logs()[season]:
            assert store.get_game_log(item.game_id, item.player_id) is not None
        assert store.last_fetched(f"game_logs:{season}") == T0
    assert store.last_fetched("game_logs:2024-25") is None
    assert store.last_fetched("positions:2025-26") is None
    for resource in ("positions:2023-24", "positions:2024-25", "positions:2026-27"):
        assert store.last_fetched(resource) == T0, resource
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2
    assert "game_logs:2024-25" in errors[0].getMessage()
    assert "positions:2025-26" in errors[1].getMessage()
    assert "positions:2025-26" not in errors[0].getMessage()
    assert "game_logs:2024-25" not in errors[1].getMessage()


def test_criterion_7_current_season_listing_wins_over_oldest(store: SqliteStore) -> None:
    # HAND-MADE: player 777000 listed F in 2023-24 and C in 2026-27.
    positions = {
        "2023-24": [hand_position(777000, "2023-24", PositionGroup.FORWARD)],
        "2024-25": [],
        "2025-26": [],
        CURRENT: [hand_position(777000, CURRENT, PositionGroup.CENTER)],
    }
    backfill(store, FakeStats(), FakePositions(positions), clock(), config(), force=False)
    row = store.player_positions()[777000]
    assert row.season == CURRENT
    assert row.groups == (PositionGroup.CENTER,)


def test_criterion_7_fixture_positions_current_season_rows_win(store: SqliteStore) -> None:
    pos = FakePositions()
    backfill(store, FakeStats(), pos, clock(), config(), force=False)
    stored = store.player_positions()
    current_ids = {p.player_id for p in pos.positions[CURRENT]}
    assert current_ids
    assert {stored[i].season for i in current_ids} == {CURRENT}


def test_criterion_9_zero_past_seasons_only_current_positions(store: SqliteStore) -> None:
    stats, pos = FakeStats(), FakePositions()
    summary = backfill(store, stats, pos, clock(), config(0), force=False)
    assert stats.calls == []
    assert pos.calls == [CURRENT]
    assert summary.seasons == ()
    assert store.last_fetched("positions:2026-27") == T0


def test_criterion_10_august_clock_still_season_2026_27(store: SqliteStore) -> None:
    stats, pos = FakeStats(), FakePositions()
    c = clock(datetime(2027, 8, 15, 15, 0, tzinfo=UTC))
    summary = backfill(store, stats, pos, c, config(3), force=False)
    assert stats.calls == [("2023-24", REG), ("2024-25", REG), ("2025-26", REG)]
    assert pos.calls[-1] == CURRENT
    assert summary.seasons == PAST


def test_criterion_11_refresh_fetches_current_season_and_marks(store: SqliteStore) -> None:
    pos = FakePositions()
    n = refresh_positions(store, pos, clock(), config(), DEFAULT_MAX_AGE)
    assert pos.calls == [CURRENT]
    assert n == len(pos.positions[CURRENT])
    assert n > 0
    stored = store.player_positions()
    assert {p.player_id for p in pos.positions[CURRENT]} == set(stored)
    assert store.last_fetched("positions:2026-27") == T0


def test_criterion_12_max_age_boundaries(store: SqliteStore) -> None:
    c = clock()
    refresh_positions(store, FakePositions(), c, config(), DEFAULT_MAX_AGE)

    c.advance(timedelta(hours=23))
    pos = FakePositions()
    assert refresh_positions(store, pos, c, config(), DEFAULT_MAX_AGE) == 0
    assert pos.calls == []

    c.advance(timedelta(hours=1))  # exactly 24 hours after the fetch
    pos = FakePositions()
    n = refresh_positions(store, pos, c, config(), DEFAULT_MAX_AGE)
    assert pos.calls == [CURRENT]
    assert n == len(pos.positions[CURRENT])

    c.advance(timedelta(minutes=1))
    pos = FakePositions()
    assert refresh_positions(store, pos, c, config(), None) == len(pos.positions[CURRENT])
    assert pos.calls == [CURRENT]


def test_criterion_13_provider_error_propagates_and_nothing_marked(store: SqliteStore) -> None:
    err = ProviderError("get_player_positions: down")
    pos = FakePositions(errors={CURRENT: err})
    with pytest.raises(ProviderError) as info:
        refresh_positions(store, pos, clock(), config(), DEFAULT_MAX_AGE)
    assert info.value is err
    assert store.last_fetched("positions:2026-27") is None
    assert store.player_positions() == {}
