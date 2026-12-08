"""Validator tests for ticket data-providers/07 (run_ingest, ingest command, Deps/build_deps).

Each test names the acceptance criterion it checks (C<n>). Fake providers are built from the
saved fixtures in tests/fixtures/nba_api; stores are real SqliteStore files in tmp_path.
Nothing touches the network or Discord.
"""

from __future__ import annotations

import ast
import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import nba_bot.cli as cli_mod
from nba_bot.cli import Deps, build_deps, main
from nba_bot.clock import FixedClock, SystemClock
from nba_bot.config import BotConfig, TrackedPlayer, load_config
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.jobs import ingest as ingest_mod
from nba_bot.jobs.ingest import DEFAULT_MAX_AGE, IngestSummary, run_ingest
from nba_bot.providers.base import ProviderError, StatsProvider
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_players,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)
from nba_bot.seasons import nba_date, season_for
from nba_bot.storage.base import Store, StoreConflictError, StoreError
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
CONFIG_PATH = ROOT / "config" / "bot.toml"
SEASON = "2026-27"
T0 = datetime(2026, 11, 28, 15, 0, tzinfo=UTC)
ORDER = [
    "get_teams",
    "get_season_schedule",
    "get_players",
    "get_player_game_logs",
    "get_team_stats",
]
RES = [f"{n}:{SEASON}" for n in ("schedule", "players", "game_logs", "team_stats")]


def _fx(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    return body


def _cfg() -> BotConfig:
    return load_config(CONFIG_PATH, {})


class Fake:
    """Fixture-backed StatsProvider that records calls and can fail chosen methods."""

    def __init__(self, errors: dict[str, Exception] | None = None, empty: bool = False) -> None:
        self.errors = errors or {}
        self.empty = empty
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.teams = parse_teams(NbaApiStatsProvider().fetch_teams())
        abbr = {t.abbr: t.team_id for t in self.teams}
        self.games = parse_schedule(_fx("schedule_league_v2.json"), SEASON)
        self.players = parse_players(_fx("common_all_players.json"))
        self.logs = parse_player_game_logs(_fx("league_game_log_players.json"), SEASON, abbr)
        self.stats = parse_team_stats(
            _fx("league_dash_team_stats_advanced.json"),
            _fx("league_dash_team_stats_opponent_per100.json"),
            SEASON,
        )

    def _go(self, name: str, args: tuple[object, ...]) -> None:
        self.calls.append((name, args))
        if name in self.errors:
            raise self.errors[name]

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]

    def get_teams(self) -> list[Team]:
        self._go("get_teams", ())
        return list(self.teams)

    def get_season_schedule(self, season: str) -> list[ScheduledGame]:
        self._go("get_season_schedule", (season,))
        return list(self.games)

    def get_players(self, season: str) -> list[PlayerInfo]:
        self._go("get_players", (season,))
        return list(self.players)

    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]:
        self._go("get_player_game_logs", (season, season_type))
        return [] if self.empty else list(self.logs)

    def get_team_stats(self, season: str, season_type: str) -> list[TeamSeasonStats]:
        self._go("get_team_stats", (season, season_type))
        return [] if self.empty else list(self.stats)


class RecordingStore:
    """Delegates to a real SqliteStore; can fail one method; records marks and close."""

    def __init__(self, inner: SqliteStore, fail: dict[str, Exception] | None = None) -> None:
        self._inner = inner
        self._fail = fail or {}
        self.marks: list[str] = []
        self.closed = False

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        if name in self._fail:
            exc = self._fail[name]

            def boom(*a: object, **k: object) -> None:
                raise exc

            return boom
        return getattr(self._inner, name)

    def mark_fetched(self, resource: str, at: datetime) -> None:
        self.marks.append(resource)
        self._inner.mark_fetched(resource, at)

    def close(self) -> None:
        self.closed = True
        self._inner.close()


class _NoStatus:
    def get_statuses(
        self, players: Sequence[TrackedPlayer], game_date: date
    ) -> dict[int, PlayerStatus]:
        raise AssertionError("status provider must not be used by ingest")


def _store(tmp_path: Path, name: str = "db.sqlite3") -> SqliteStore:
    return SqliteStore(tmp_path / name)


def _deps(store: Store, provider: StatsProvider, clock: FixedClock) -> Deps:
    return Deps(_cfg(), store, provider, _NoStatus(), clock)


def _ingest(
    store: Store, provider: StatsProvider, clock: FixedClock, max_age: timedelta | None
) -> IngestSummary:
    return run_ingest(store, provider, clock, _cfg(), max_age)


# ---------------------------------------------------------------- run_ingest


def test_c1_empty_store_forced_ingest_writes_everything(tmp_path: Path) -> None:
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    cfg = _cfg()
    summary = _ingest(store, fake, clock, None)
    assert summary.skipped is False
    for name, args in fake.calls:
        if name == "get_players" or name == "get_season_schedule":
            assert args == (SEASON,)
        if name in ("get_player_game_logs", "get_team_stats"):
            assert args == (SEASON, cfg.season_type)
    assert fake.teams and fake.games and fake.players and fake.logs and fake.stats
    for t in fake.teams:
        assert store.get_team(t.team_id) == t
    for g in fake.games:
        assert store.get_game(g.game_id) is not None
    for p in fake.players:
        assert store.get_player(p.player_id) is not None
    for lg in fake.logs:
        assert store.get_game_log(lg.game_id, lg.player_id) is not None
    got = store.team_stats_as_of(SEASON, date(2026, 11, 28))
    assert {s.team_id for s in fake.stats} == set(got)
    for r in RES:
        assert store.last_fetched(r) == T0


def test_c2_fresh_store_skips_without_provider_calls(tmp_path: Path) -> None:
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    _ingest(store, fake, clock, None)
    fake.calls.clear()
    clock.advance(timedelta(hours=1))
    assert _ingest(store, fake, clock, timedelta(hours=24)) == IngestSummary(True, 0, 0, 0, 0)
    assert fake.calls == []


def test_c3_missing_or_old_game_logs_resource_is_not_skipped(tmp_path: Path) -> None:
    # missing: fresh store, other three marked by hand
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    for r in (RES[0], RES[1], RES[3]):
        store.mark_fetched(r, T0)
    assert _ingest(store, fake, clock, timedelta(hours=24)).skipped is False
    assert fake.calls
    # 25 hours old
    store2, fake2, clock2 = _store(tmp_path, "b.sqlite3"), Fake(), FixedClock(T0)
    _ingest(store2, fake2, clock2, None)
    store2.mark_fetched(RES[2], T0 - timedelta(hours=25))
    fake2.calls.clear()
    assert _ingest(store2, fake2, clock2, timedelta(hours=24)).skipped is False
    assert fake2.calls


def test_c4_failed_logs_keeps_old_logs_and_marks_others(tmp_path: Path) -> None:
    store, clock = _store(tmp_path), FixedClock(T0)
    ok = Fake()
    _ingest(store, ok, clock, None)
    err = ProviderError("logs down")
    bad = Fake(errors={"get_player_game_logs": err})
    clock.advance(timedelta(days=2))
    with pytest.raises(ProviderError) as ei:
        _ingest(store, bad, clock, None)
    assert ei.value is err
    new = T0 + timedelta(days=2)
    assert store.last_fetched(RES[0]) == new
    assert store.last_fetched(RES[1]) == new
    assert store.last_fetched(RES[3]) == new
    assert store.last_fetched(RES[2]) == T0
    assert "get_team_stats" in bad.names()
    for lg in ok.logs:
        assert store.get_game_log(lg.game_id, lg.player_id) is not None


def test_c5_team_stats_use_new_york_date(tmp_path: Path) -> None:
    store, fake = _store(tmp_path), Fake()
    clock = FixedClock(datetime(2026, 11, 29, 3, 30, tzinfo=UTC))
    _ingest(store, fake, clock, None)
    assert store.team_stats_as_of(SEASON, date(2026, 11, 28))
    assert store.team_stats_as_of(SEASON, date(2026, 11, 27)) == {}


def test_c6_two_failures_logged_first_reraised(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store, clock = _store(tmp_path), FixedClock(T0)
    e1, e2 = ProviderError("players down"), ProviderError("stats down")
    fake = Fake(errors={"get_players": e1, "get_team_stats": e2})
    with caplog.at_level(logging.INFO), pytest.raises(ProviderError) as ei:
        _ingest(store, fake, clock, None)
    assert ei.value is e1
    assert store.last_fetched(RES[0]) == T0
    assert store.last_fetched(RES[2]) == T0
    assert store.last_fetched(RES[1]) is None
    assert store.last_fetched(RES[3]) is None
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 2
    assert "players" in errors[0].getMessage()
    assert "team_stats" in errors[1].getMessage()


def test_c7_stale_resource_refreshes_all_in_fixed_order(tmp_path: Path) -> None:
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    hour_ago = T0 - timedelta(hours=1)
    for r in (RES[0], RES[1], RES[3]):
        store.mark_fetched(r, hour_ago)
    store.mark_fetched(RES[2], T0 - timedelta(hours=30))
    _ingest(store, fake, clock, timedelta(hours=24))
    assert fake.names() == ORDER
    for r in RES:
        assert store.last_fetched(r) == T0


def test_c7b_forced_order_and_one_mark_per_successful_resource(tmp_path: Path) -> None:
    store = RecordingStore(_store(tmp_path))
    fake = Fake(errors={"get_players": ProviderError("x")})
    with pytest.raises(ProviderError):
        _ingest(store, fake, FixedClock(T0), None)
    assert fake.names() == ORDER
    assert sorted(store.marks) == sorted([RES[0], RES[2], RES[3]])


def test_c8_counts_are_provider_items_even_when_rows_dropped(tmp_path: Path) -> None:
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    _ingest(store, fake, clock, None)
    clock.advance(timedelta(hours=2))  # same New York date
    s = _ingest(store, fake, clock, None)
    assert s == IngestSummary(
        False, len(fake.games), len(fake.players), len(fake.logs), len(fake.stats)
    )
    assert s.team_stats > 0


def test_summary_is_frozen() -> None:
    s = IngestSummary(True, 0, 0, 0, 0)
    with pytest.raises(AttributeError):
        s.games = 1  # type: ignore[misc]


def test_c9_season_selection_august_and_october(tmp_path: Path) -> None:
    store, fake = _store(tmp_path), Fake()
    _ingest(store, fake, FixedClock(datetime(2027, 8, 15, 15, 0, tzinfo=UTC)), None)
    assert [c[1][0] for c in fake.calls if c[1]] == [SEASON] * 4
    store2, fake2 = _store(tmp_path, "b.sqlite3"), Fake(empty=True)
    s = _ingest(store2, fake2, FixedClock(datetime(2027, 10, 5, 15, 0, tzinfo=UTC)), None)
    assert [c[1][0] for c in fake2.calls if c[1]] == ["2027-28"] * 4
    assert s.skipped is False and s.logs == 0 and s.team_stats == 0


def test_c10_store_error_stops_ingest_at_once(tmp_path: Path) -> None:
    err = StoreError("upsert_games: locked")
    store = RecordingStore(_store(tmp_path), fail={"upsert_games": err})
    fake = Fake()
    with pytest.raises(StoreError) as ei:
        _ingest(store, fake, FixedClock(T0), None)
    assert ei.value is err
    assert fake.names() == ["get_teams", "get_season_schedule"]
    assert store.marks == []


def test_c11_default_max_age() -> None:
    assert DEFAULT_MAX_AGE == timedelta(hours=24)


# ----------------------------------------------------------------------- CLI


def test_c12_injected_deps_no_config_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*a: object, **k: object) -> None:
        raise AssertionError("load_config must not be called")

    monkeypatch.setattr(cli_mod, "load_config", fail)
    monkeypatch.setattr(cli_mod, "build_deps", fail)
    store, fake = _store(tmp_path), Fake()
    assert main(["ingest", "--force"], _deps(store, fake, FixedClock(T0))) == 0
    assert store.get_game(fake.games[0].game_id) is not None


def test_c13_default_max_age_used_without_force(tmp_path: Path) -> None:
    store, fake, clock = _store(tmp_path), Fake(), FixedClock(T0)
    deps = _deps(store, fake, clock)
    assert main(["ingest", "--force"], deps) == 0
    fake.calls.clear()
    clock.advance(timedelta(hours=23))
    assert main(["ingest"], deps) == 0
    assert fake.calls == []
    clock.advance(timedelta(hours=1))  # exactly 24h after the first ingest
    assert main(["ingest"], deps) == 0
    assert fake.names() == ORDER


@pytest.mark.parametrize("exc_type", [StoreError, StoreConflictError])
def test_c14_store_error_exit_1_one_stderr_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], exc_type: type[StoreError]
) -> None:
    store = RecordingStore(
        _store(tmp_path), fail={"upsert_teams": exc_type("upsert_teams: database is locked")}
    )
    assert main(["ingest", "--force"], _deps(store, Fake(), FixedClock(T0))) == 1
    err = capsys.readouterr().err
    assert err == "store error: upsert_teams: database is locked\n"
    assert "Traceback" not in err


def test_c15_provider_error_flattened_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = Fake(errors={"get_team_stats": ProviderError("get_team_stats: down\nretry later")})
    assert main(["ingest", "--force"], _deps(_store(tmp_path), fake, FixedClock(T0))) == 1
    err = capsys.readouterr().err
    assert err == "provider error: get_team_stats: down retry later\n"
    assert "Traceback" not in err


def test_c16_stdout_has_five_summary_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake()
    root = logging.getLogger()
    # pytest installs root handlers, which would make main's basicConfig a no-op; a real run
    # has none, so start from that state.
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", logging.WARNING)
    assert main(["ingest", "--force"], _deps(_store(tmp_path), fake, FixedClock(T0))) == 0
    out = capsys.readouterr().out
    for value in (
        "False",
        str(len(fake.games)),
        str(len(fake.players)),
        str(len(fake.logs)),
        str(len(fake.stats)),
    ):
        assert value in out


def test_c17_missing_config_exit_2_no_store_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "nope.toml"))
    monkeypatch.setenv("BOT_DB_PATH", str(db))
    assert main(["ingest"]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("config error: ")
    assert not db.exists()


def _patch_nba_fetches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        NbaApiStatsProvider, "fetch_schedule", lambda s, season: _fx("schedule_league_v2.json")
    )
    monkeypatch.setattr(
        NbaApiStatsProvider, "fetch_players", lambda s, season: _fx("common_all_players.json")
    )
    monkeypatch.setattr(
        NbaApiStatsProvider,
        "fetch_player_game_logs",
        lambda s, season, st: _fx("league_game_log_players.json"),
    )
    monkeypatch.setattr(
        NbaApiStatsProvider,
        "fetch_team_stats",
        lambda s, season, st: (
            _fx("league_dash_team_stats_advanced.json"),
            _fx("league_dash_team_stats_opponent_per100.json"),
        ),
    )


def _c18_run_and_read_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("BOT_CONFIG_PATH", str(CONFIG_PATH))
    monkeypatch.setenv("BOT_DB_PATH", str(db))
    _patch_nba_fetches(monkeypatch)
    assert main(["ingest", "--force"]) == 0
    fake = Fake()
    cfg = load_config(CONFIG_PATH, {})
    day = nba_date(SystemClock().now(), cfg.league_tz)
    season = season_for(day)
    store = SqliteStore(db)
    try:
        assert store.get_game(fake.games[0].game_id) is not None
        assert store.get_player(fake.players[0].player_id) is not None
        lg = fake.logs[0]
        assert store.get_game_log(lg.game_id, lg.player_id) is not None
        stats = store.team_stats_as_of(season, day)
        assert stats
        fixture_ids = {s.team_id for s in fake.stats}
        assert fixture_ids
        assert set(stats) == fixture_ids
    finally:
        store.close()


def test_c18_real_wiring_with_patched_fetches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _c18_run_and_read_back(tmp_path, monkeypatch)


def test_c18_real_wiring_does_not_depend_on_system_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ticket test-cleanup/05 criterion 6: system date moved into the next season."""
    moved = datetime(2027, 11, 1, 17, 0, tzinfo=UTC)
    monkeypatch.setattr(SystemClock, "now", lambda self: moved)
    _c18_run_and_read_back(tmp_path, monkeypatch)


def test_c19_missing_db_dir_exit_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_CONFIG_PATH", str(CONFIG_PATH))
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "missing-dir" / "db.sqlite3"))
    assert main(["ingest", "--force"]) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("store error: ")


def test_c20_build_deps_types_and_single_clock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = load_config(CONFIG_PATH, {"BOT_DB_PATH": str(tmp_path / "db.sqlite3")})
    made: list[SystemClock] = []

    class Counting(SystemClock):
        def __init__(self) -> None:
            super().__init__()
            made.append(self)

    monkeypatch.setattr(cli_mod, "SystemClock", Counting)
    deps = build_deps(cfg)
    try:
        assert isinstance(deps.store, SqliteStore)
        assert isinstance(deps.stats_provider, NbaApiStatsProvider)
        assert isinstance(deps.status_provider, EspnStatusProvider)
        assert isinstance(deps.clock, SystemClock)
        assert len(made) == 1 and deps.clock is made[0]
        assert deps.status_provider._clock is deps.clock
        assert deps.config is cfg
    finally:
        deps.store.close()  # type: ignore[attr-defined]


def test_c20b_main_closes_store_it_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    holder: dict[str, RecordingStore] = {}

    def fake_build(config: BotConfig) -> Deps:
        rs = RecordingStore(_store(tmp_path))
        holder["s"] = rs
        return Deps(config, rs, Fake(), _NoStatus(), FixedClock(T0))

    monkeypatch.setenv("BOT_CONFIG_PATH", str(CONFIG_PATH))
    monkeypatch.setattr(cli_mod, "build_deps", fake_build)
    assert main(["ingest", "--force"]) == 0
    assert holder["s"].closed is True
    # also closed when the job fails
    holder.clear()

    def failing_build(config: BotConfig) -> Deps:
        rs = RecordingStore(_store(tmp_path, "b.sqlite3"))
        holder["s"] = rs
        return Deps(
            config,
            rs,
            Fake(errors={"get_teams": ProviderError("x")}),
            _NoStatus(),
            FixedClock(T0),
        )

    monkeypatch.setattr(cli_mod, "build_deps", failing_build)
    assert main(["ingest", "--force"]) == 1
    assert holder["s"].closed is True


def test_probe_never_opens_store_or_builds_deps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*a: object, **k: object) -> None:
        raise AssertionError("probe must not open the store")

    monkeypatch.setenv("BOT_CONFIG_PATH", str(CONFIG_PATH))
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "db.sqlite3"))
    monkeypatch.setattr(cli_mod, "build_deps", forbidden)
    monkeypatch.setattr(cli_mod, "SqliteStore", forbidden)
    _patch_nba_fetches(monkeypatch)
    monkeypatch.setattr(
        NbaApiStatsProvider,
        "fetch_player_positions",
        lambda s, season: _fx(
            "player_index_2023-24.json" if season == "2023-24" else "player_index.json"
        ),
    )
    monkeypatch.setattr(
        EspnStatusProvider,
        "fetch_injuries",
        lambda s: json.loads(
            next((ROOT / "tests" / "fixtures" / "espn").glob("*.json")).read_text()
        ),
    )
    assert main(["probe"]) == 0
    assert not (tmp_path / "db.sqlite3").exists()
    assert "probe failed: " not in capsys.readouterr().err


def test_no_args_still_builds_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*a: object, **k: object) -> None:
        raise AssertionError("must build nothing")

    monkeypatch.setattr(cli_mod, "build_deps", forbidden)
    monkeypatch.setattr(cli_mod, "load_config", forbidden)
    assert main([]) == 2


def test_c21_ingest_module_imports_only_protocols() -> None:
    tree = ast.parse(Path(ingest_mod.__file__).read_text(encoding="utf-8"))
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods.append(node.module or "")
            mods += [f"{node.module}.{a.name}" for a in node.names]
    for m in mods:
        top = m.split(".")[0]
        assert top not in {"nba_api", "requests", "sqlite3"}, m
        assert "nba_api_provider" not in m and "espn_status_provider" not in m, m
        assert "sqlite_store" not in m, m
