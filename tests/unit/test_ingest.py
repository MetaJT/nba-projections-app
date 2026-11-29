"""Unit tests for run_ingest (fake provider, real SqliteStore on tmp_path)."""

import ast
import logging
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from ingest_support import ROOT, SEASON, T0, FakeProvider, clock, config

from nba_bot.clock import FixedClock
from nba_bot.domain import ScheduledGame, Team
from nba_bot.jobs import ingest as ingest_mod
from nba_bot.jobs.ingest import DEFAULT_MAX_AGE, IngestSummary, run_ingest
from nba_bot.providers.base import ProviderError
from nba_bot.storage.base import StoreError
from nba_bot.storage.sqlite_store import SqliteStore

DAY = timedelta(hours=24)
RES = [f"{n}:{SEASON}" for n in ("schedule", "players", "game_logs", "team_stats")]


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(tmp_path / "db.sqlite3")


def test_default_max_age() -> None:
    assert DEFAULT_MAX_AGE == DAY


def test_first_ingest_fills_store(store: SqliteStore) -> None:
    p = FakeProvider()
    s = run_ingest(store, p, clock(), config(), None)
    assert s == IngestSummary(False, len(p.games), len(p.players), len(p.logs), len(p.stats))
    assert p.calls[1] == ("get_season_schedule", (SEASON,))
    assert p.calls[3] == ("get_player_game_logs", (SEASON, config().season_type))
    assert all(store.get_team(t.team_id) == t for t in p.teams)
    assert all(store.get_game(g.game_id) == g for g in p.games)
    assert all(store.get_player(x.player_id) for x in p.players)
    assert all(store.get_game_log(x.game_id, x.player_id) == x for x in p.logs)
    assert set(store.team_stats_as_of(SEASON, date(2026, 11, 28))) == {t.team_id for t in p.stats}
    assert [store.last_fetched(r) for r in RES] == [T0] * 4


def test_fresh_skips_and_stale_refreshes(store: SqliteStore) -> None:
    c = clock()
    run_ingest(store, FakeProvider(), c, config(), None)
    c.advance(timedelta(hours=1))
    p = FakeProvider()
    assert run_ingest(store, p, c, config(), DAY) == IngestSummary(True, 0, 0, 0, 0)
    assert p.calls == []
    c.advance(timedelta(hours=24))  # 25 hours old
    assert not run_ingest(store, p, c, config(), DAY).skipped


def test_missing_resource_not_skipped(store: SqliteStore) -> None:
    for r in RES[:1] + RES[1:2] + RES[3:]:
        store.mark_fetched(r, T0)
    assert not run_ingest(store, FakeProvider(), clock(), config(), DAY).skipped


def test_exact_max_age_is_stale(store: SqliteStore) -> None:
    for r in RES:
        store.mark_fetched(r, T0)
    c = clock(T0 + DAY)
    assert not run_ingest(store, FakeProvider(), c, config(), DAY).skipped


def test_refreshes_all_in_fixed_order(store: SqliteStore) -> None:
    for r in RES:
        store.mark_fetched(r, T0 - timedelta(hours=1))
    store.mark_fetched(RES[2], T0 - timedelta(hours=30))
    p = FakeProvider()
    run_ingest(store, p, clock(), config(), DAY)
    assert p.names() == [
        "get_teams",
        "get_season_schedule",
        "get_players",
        "get_player_game_logs",
        "get_team_stats",
    ]
    assert [store.last_fetched(r) for r in RES] == [T0] * 4


def test_provider_error_keeps_old_data(store: SqliteStore) -> None:
    run_ingest(store, FakeProvider(), clock(), config(), None)
    err = ProviderError("logs down")
    p = FakeProvider({"get_player_game_logs": err})
    later = clock(T0 + timedelta(days=2))
    with pytest.raises(ProviderError) as info:
        run_ingest(store, p, later, config(), None)
    assert info.value is err
    assert p.names()[-1] == "get_team_stats"
    assert store.last_fetched(RES[2]) == T0
    assert [store.last_fetched(r) for r in (RES[0], RES[1], RES[3])] == [later.now()] * 3
    assert store.get_game_log(p.logs[0].game_id, p.logs[0].player_id) == p.logs[0]


def test_two_errors_first_raised_and_logged(
    store: SqliteStore, caplog: pytest.LogCaptureFixture
) -> None:
    e1, e2 = ProviderError("players down"), ProviderError("stats down")
    p = FakeProvider({"get_players": e1, "get_team_stats": e2})
    with caplog.at_level(logging.ERROR), pytest.raises(ProviderError) as info:
        run_ingest(store, p, clock(), config(), None)
    assert info.value is e1
    assert store.last_fetched(RES[0]) == T0 and store.last_fetched(RES[2]) == T0
    assert store.last_fetched(RES[1]) is None and store.last_fetched(RES[3]) is None
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2
    assert RES[1] in errors[0] and RES[3] in errors[1]


def test_as_of_uses_league_date(store: SqliteStore) -> None:
    p = FakeProvider()
    run_ingest(store, p, clock(datetime.fromisoformat("2026-11-29T03:30:00+00:00")), config(), None)
    assert store.team_stats_as_of(SEASON, date(2026, 11, 28))


def test_second_same_day_counts_every_item(store: SqliteStore) -> None:
    p = FakeProvider()
    c = clock()
    run_ingest(store, p, c, config(), None)
    c.advance(timedelta(hours=1))
    s = run_ingest(store, p, c, config(), None)
    assert s == IngestSummary(False, len(p.games), len(p.players), len(p.logs), len(p.stats))


def test_season_follows_date_and_empty_is_valid(store: SqliteStore) -> None:
    p = FakeProvider()
    run_ingest(store, p, clock(datetime.fromisoformat("2027-08-15T15:00:00+00:00")), config(), None)
    assert {c[1][0] for c in p.calls if c[1]} == {"2026-27"}
    p2 = FakeProvider(empty=True)
    c = clock(datetime.fromisoformat("2027-10-05T15:00:00+00:00"))
    s = run_ingest(store, p2, c, config(), None)
    assert {c_[1][0] for c_ in p2.calls if c_[1]} == {"2027-28"}
    assert not s.skipped and s.logs == 0 and s.team_stats == 0


class _BrokenStore:
    def __init__(self) -> None:
        self.marked: list[str] = []

    def upsert_teams(self, teams: Sequence[Team]) -> None:
        return None

    def upsert_games(self, games: Sequence[ScheduledGame], at: datetime) -> None:
        raise StoreError("upsert_games: locked")

    def last_fetched(self, resource: str) -> None:
        return None

    def mark_fetched(self, resource: str, at: datetime) -> None:
        self.marked.append(resource)


def test_store_error_stops_ingest() -> None:
    st = _BrokenStore()
    p = FakeProvider()
    with pytest.raises(StoreError):
        run_ingest(st, p, clock(), config(), None)  # type: ignore[arg-type]
    assert p.names() == ["get_teams", "get_season_schedule"]
    assert st.marked == []


def test_imports_are_protocol_only() -> None:
    tree = ast.parse((ROOT / "nba_bot" / "jobs" / "ingest.py").read_text(encoding="utf-8"))
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.append(n.module)
    banned = ("nba_api", "requests", "sqlite3", "nba_bot.providers.nba_api_provider")
    assert not [m for m in mods if m.startswith(banned) or "espn" in m]
    assert ingest_mod.DEFAULT_MAX_AGE == DAY


def test_fixed_clock_type() -> None:
    assert isinstance(clock(), FixedClock)
