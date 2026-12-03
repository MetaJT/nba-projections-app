"""Unit tests for the ingest command, Deps and build_deps."""

import logging
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from ingest_support import ROOT, FakeProvider, clock, config

from nba_bot import cli
from nba_bot.cli import Deps, build_deps, main
from nba_bot.clock import FixedClock, SystemClock
from nba_bot.config import load_config
from nba_bot.domain import Team
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import NbaApiStatsProvider
from nba_bot.storage.base import StoreConflictError, StoreError
from nba_bot.storage.sqlite_store import SqliteStore


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(ROOT)


def make_deps(tmp_path: Path, provider: FakeProvider, store: object = None) -> Deps:
    return Deps(
        config=config(),
        store=store or SqliteStore(tmp_path / "db.sqlite3"),  # type: ignore[arg-type]
        stats_provider=provider,
        status_provider=None,  # type: ignore[arg-type]
        clock=clock(),
    )


def test_force_with_injected_deps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    def boom(*a: object) -> None:
        raise AssertionError("load_config called")

    monkeypatch.setattr(cli, "load_config", boom)
    p = FakeProvider()
    deps = make_deps(tmp_path, p)
    assert main(["ingest", "--force"], deps) == 0
    assert deps.store.get_game(p.games[0].game_id) == p.games[0]
    out = caplog.text
    for value in (False, len(p.games), len(p.players), len(p.logs), len(p.stats)):
        assert str(value) in out


def test_default_uses_max_age(tmp_path: Path) -> None:
    deps = make_deps(tmp_path, FakeProvider())
    assert main(["ingest"], deps) == 0
    fc = deps.clock
    assert isinstance(fc, FixedClock)
    fc.advance(timedelta(hours=23))
    p2 = FakeProvider()
    deps.stats_provider = p2
    assert main(["ingest"], deps) == 0
    assert p2.calls == []
    fc.advance(timedelta(hours=1))
    assert main(["ingest"], deps) == 0
    assert p2.calls


class _LockedStore:
    def __init__(self, exc: StoreError) -> None:
        self.exc = exc

    def upsert_teams(self, teams: Sequence[Team]) -> None:
        raise self.exc

    def last_fetched(self, resource: str) -> None:
        return None


@pytest.mark.parametrize("exc_type", [StoreError, StoreConflictError])
def test_store_error_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], exc_type: type[StoreError]
) -> None:
    store = _LockedStore(exc_type("upsert_teams: database is locked"))
    assert main(["ingest", "--force"], make_deps(tmp_path, FakeProvider(), store)) == 1
    err = capsys.readouterr().err
    assert err == "store error: upsert_teams: database is locked\n"


def test_provider_error_exit_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = FakeProvider({"get_team_stats": ProviderError("get_team_stats: down\nretry later")})
    assert main(["ingest", "--force"], make_deps(tmp_path, p)) == 1
    err = capsys.readouterr().err
    assert err == "provider error: get_team_stats: down retry later\n"
    assert "Traceback" not in err


def test_missing_config_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_CONFIG_PATH", str(tmp_path / "nope.toml"))
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "db.sqlite3"))
    assert main(["ingest"]) == 2
    assert capsys.readouterr().err.startswith("config error: ")
    assert not (tmp_path / "db.sqlite3").exists()


def test_real_path_with_patched_fetches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fp = FakeProvider()
    for name in (
        "get_teams",
        "get_season_schedule",
        "get_players",
        "get_player_game_logs",
        "get_team_stats",
    ):

        def make(n: str) -> Callable[..., object]:
            return lambda self, *a: getattr(fp, n)(*a)

        monkeypatch.setattr(NbaApiStatsProvider, name, make(name))
    db = tmp_path / "db.sqlite3"
    monkeypatch.setenv("BOT_DB_PATH", str(db))
    assert main(["ingest", "--force"]) == 0
    store = SqliteStore(db)
    assert store.get_game(fp.games[0].game_id) is not None
    assert store.get_player(fp.players[0].player_id) is not None
    store.close()


def test_missing_db_dir_exit_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOT_DB_PATH", str(tmp_path / "missing-dir" / "db.sqlite3"))
    assert main(["ingest", "--force"]) == 1
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1 and lines[0].startswith("store error: ")


def test_build_deps_single_clock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[object] = []

    class CountingClock(SystemClock):
        def __init__(self) -> None:
            made.append(self)

    monkeypatch.setattr(cli, "SystemClock", CountingClock)
    cfg = load_config(Path("config/bot.toml"), {"BOT_DB_PATH": str(tmp_path / "db.sqlite3")})
    deps = build_deps(cfg)
    assert len(made) == 1 and deps.clock is made[0]
    assert isinstance(deps.store, SqliteStore)
    assert isinstance(deps.stats_provider, NbaApiStatsProvider)
    assert isinstance(deps.status_provider, EspnStatusProvider)
    deps.store.close()
