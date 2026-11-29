"""Validator tests for ticket data-providers/02 (provider protocols, ProviderError, retry).

Each test names the acceptance criterion it checks. No network and no real sleeping.
"""

from __future__ import annotations

import ast
import dataclasses
import subprocess
import sys
import textwrap
import tomllib
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import get_type_hints

import pytest

from nba_bot.config import TrackedPlayer
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.base import ProviderError, StatsProvider, StatusProvider
from nba_bot.providers.retry import RetryPolicy, with_retries

ROOT = Path(__file__).resolve().parents[2]
NBA = ROOT / "nba_bot"


def _public(cls: type) -> set[str]:
    return {n for n in vars(cls) if not n.startswith("_")}


def _hints(cls: type, name: str) -> dict[str, object]:
    return get_type_hints(getattr(cls, name))


class Recorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.sleeps.append(seconds)


class Flaky:
    """Callable raising TimeoutError("t<n>") on the first `fail_times` calls, then value."""

    def __init__(self, fail_times: int | None, value: object = "ok") -> None:
        self.fail_times = fail_times
        self.value = value
        self.calls = 0

    def __call__(self) -> object:
        self.calls += 1
        if self.fail_times is None or self.calls <= self.fail_times:
            raise TimeoutError(f"t{self.calls}")
        return self.value


# ---- criterion 1 ----


def test_criterion_1_provider_error_subclasses_exception() -> None:
    assert issubclass(ProviderError, Exception)


# ---- criterion 2 ----


def test_criterion_2_stats_provider_methods_and_hints_match_design_4_3() -> None:
    assert _public(StatsProvider) == {
        "get_season_schedule",
        "get_teams",
        "get_players",
        "get_player_game_logs",
        "get_team_stats",
    }
    assert _hints(StatsProvider, "get_season_schedule") == {
        "season": str,
        "return": list[ScheduledGame],
    }
    assert _hints(StatsProvider, "get_teams") == {"return": list[Team]}
    assert _hints(StatsProvider, "get_players") == {"season": str, "return": list[PlayerInfo]}
    assert _hints(StatsProvider, "get_player_game_logs") == {
        "season": str,
        "season_type": str,
        "return": list[PlayerGameLog],
    }
    assert _hints(StatsProvider, "get_team_stats") == {
        "season": str,
        "season_type": str,
        "return": list[TeamSeasonStats],
    }


# ---- criterion 3 ----


def test_criterion_3_status_provider_method_and_hints() -> None:
    assert _public(StatusProvider) == {"get_statuses"}
    assert _hints(StatusProvider, "get_statuses") == {
        "players": Sequence[TrackedPlayer],
        "game_date": date,
        "return": dict[int, PlayerStatus],
    }


# ---- criterion 4 ----

FAKES_SOURCE = textwrap.dedent(
    """
    from collections.abc import Sequence
    from datetime import date

    from nba_bot.config import TrackedPlayer
    from nba_bot.domain import (
        PlayerGameLog, PlayerInfo, PlayerStatus, ScheduledGame, Team, TeamSeasonStats,
    )
    from nba_bot.providers.base import StatsProvider, StatusProvider


    class FakeStats:
        def get_season_schedule(self, season: str) -> list[ScheduledGame]:
            return []

        def get_teams(self) -> list[Team]:
            return []

        def get_players(self, season: str) -> list[PlayerInfo]:
            return []

        def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]:
            return []

        def get_team_stats(self, season: str, season_type: str) -> list[TeamSeasonStats]:
            return []


    class FakeStatus:
        def get_statuses(
            self, players: Sequence[TrackedPlayer], game_date: date
        ) -> dict[int, PlayerStatus]:
            return {}


    stats: StatsProvider = FakeStats()
    status: StatusProvider = FakeStatus()
    """
)


def _mypy_strict(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    mod = tmp_path / "fakes_under_test.py"
    mod.write_text(source)
    return subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "--config-file=", str(mod)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )


def test_criterion_4_fakes_satisfy_protocols_under_mypy_strict(tmp_path: Path) -> None:
    result = _mypy_strict(tmp_path, FAKES_SOURCE)
    assert result.returncode == 0, result.stdout + result.stderr


def test_criterion_4_mypy_check_detects_a_nonconforming_fake(tmp_path: Path) -> None:
    broken = FAKES_SOURCE.replace(
        "def get_teams(self) -> list[Team]:", "def get_teamz(self) -> list[Team]:"
    )
    result = _mypy_strict(tmp_path, broken)
    assert result.returncode != 0
    assert "StatsProvider" in result.stdout


# ---- criterion 5 ----


def test_criterion_5_retry_policy_defaults_and_frozen() -> None:
    policy = RetryPolicy()
    assert (policy.attempts, policy.base_delay_s, policy.max_delay_s) == (4, 2.0, 30.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        policy.attempts = 9  # type: ignore[misc]


# ---- criterion 6 ----


def test_criterion_6_first_call_success_no_sleep() -> None:
    fn, sleep = Flaky(0, "ok"), Recorder()
    assert with_retries(fn, RetryPolicy(), sleep, (TimeoutError,)) == "ok"
    assert fn.calls == 1
    assert sleep.sleeps == []


# ---- criterion 7 ----


def test_criterion_7_succeeds_on_third_call_with_two_sleeps() -> None:
    fn, sleep = Flaky(2, 5), Recorder()
    assert with_retries(fn, RetryPolicy(), sleep, (TimeoutError,)) == 5
    assert fn.calls == 3
    assert sleep.sleeps == [2.0, 4.0]


# ---- criterion 8 ----


def test_criterion_8_exhaustion_raises_provider_error_chained_from_last() -> None:
    fn, sleep = Flaky(None), Recorder()
    with pytest.raises(ProviderError) as info:
        with_retries(fn, RetryPolicy(), sleep, (TimeoutError,))
    assert fn.calls == 4
    assert sleep.sleeps == [2.0, 4.0, 8.0]
    cause = info.value.__cause__
    assert isinstance(cause, TimeoutError)
    assert cause.args == ("t4",)


# ---- criterion 9 ----


def test_criterion_9_delay_is_capped() -> None:
    fn, sleep = Flaky(None), Recorder()
    policy = RetryPolicy(attempts=6, base_delay_s=10.0, max_delay_s=30.0)
    with pytest.raises(ProviderError):
        with_retries(fn, policy, sleep, (TimeoutError,))
    assert fn.calls == 6
    assert sleep.sleeps == [10.0, 20.0, 30.0, 30.0, 30.0]


# ---- criterion 10 ----


def test_criterion_10_single_attempt_never_sleeps() -> None:
    fn, sleep = Flaky(None), Recorder()
    with pytest.raises(ProviderError):
        with_retries(fn, RetryPolicy(attempts=1), sleep, (TimeoutError,))
    assert fn.calls == 1
    assert sleep.sleeps == []


# ---- criterion 11 (and R21: never retry what the policy does not name) ----


def test_criterion_11_unlisted_exception_propagates_unchanged() -> None:
    err = KeyError("x")
    calls = 0
    sleep = Recorder()

    def fn() -> int:
        nonlocal calls
        calls += 1
        raise err

    with pytest.raises(KeyError) as info:
        with_retries(fn, RetryPolicy(), sleep, (TimeoutError,))
    assert info.value is err
    assert calls == 1
    assert sleep.sleeps == []


def test_criterion_11_provider_error_is_never_retried_or_rewrapped() -> None:
    err = ProviderError("parse failed")
    calls = 0
    sleep = Recorder()

    def fn() -> int:
        nonlocal calls
        calls += 1
        raise err

    with pytest.raises(ProviderError) as info:
        with_retries(fn, RetryPolicy(), sleep, (TimeoutError,))
    assert info.value is err
    assert calls == 1
    assert sleep.sleeps == []


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Beyond the ticket text: with retry_on=(Exception,) ProviderError is an instance and "
        "is retried. Lead asked for 'never retries ProviderError itself'; reported to builder."
    ),
)
def test_criterion_11_provider_error_not_retried_even_under_broad_retry_on() -> None:
    """R21: a ProviderError is a final answer; a broad retry_on must not make it retryable."""
    err = ProviderError("parse failed")
    calls = 0
    sleep = Recorder()

    def fn() -> int:
        nonlocal calls
        calls += 1
        raise err

    with pytest.raises(ProviderError) as info:
        with_retries(fn, RetryPolicy(), sleep, (Exception,))
    assert info.value is err
    assert calls == 1
    assert sleep.sleeps == []


def test_retry_only_exception_types_named_in_policy() -> None:
    """Of two network error types, only the named one is retried."""
    sleep = Recorder()
    outcomes: list[BaseException] = [ConnectionError("c"), TimeoutError("t")]

    def fn() -> int:
        raise outcomes.pop(0)

    with pytest.raises(TimeoutError):
        with_retries(fn, RetryPolicy(), sleep, (ConnectionError,))
    assert sleep.sleeps == [2.0]


def test_sleep_is_injected_not_real(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    def boom(_: float) -> None:
        raise AssertionError("real sleep called")

    monkeypatch.setattr(time, "sleep", boom)
    with pytest.raises(ProviderError):
        with_retries(Flaky(None), RetryPolicy(), lambda s: None, (TimeoutError,))


# ---- criterion 12 ----


def _imported_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_criterion_12_only_providers_may_import_nba_api() -> None:
    offenders = [
        str(p.relative_to(ROOT))
        for p in NBA.rglob("*.py")
        if "nba_api" in _imported_roots(p) and (NBA / "providers") not in p.parents
    ]
    assert offenders == []


@pytest.mark.parametrize("name", ["base.py", "retry.py"])
def test_criterion_12_base_and_retry_import_neither_nba_api_nor_requests(name: str) -> None:
    assert _imported_roots(NBA / "providers" / name).isdisjoint({"nba_api", "requests"})


def test_criterion_12_importing_providers_does_not_load_nba_api_or_requests() -> None:
    code = (
        "import sys, nba_bot.providers.base, nba_bot.providers.retry;"
        "bad = [m for m in ('nba_api', 'requests') if m in sys.modules];"
        "sys.exit(1 if bad else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True)
    assert result.returncode == 0, result.stderr


# ---- criterion 13 ----


def test_criterion_13_pyproject_uses_packages_find() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    st = config["tool"]["setuptools"]
    assert st["packages"]["find"]["include"] == ["nba_bot*"]
    assert "packages" in st and set(st["packages"]) == {"find"}


def test_criterion_13_find_packages_returns_known_packages() -> None:
    """setuptools is only the build backend; use it when present, otherwise skip.

    The static equivalent is test_pyproject_packages_find_covers_every_package_dir in
    test_store_reference_criteria.py, and the real install was verified by hand.
    """
    setuptools = pytest.importorskip("setuptools")
    found = setuptools.find_packages(where=str(ROOT), include=["nba_bot*"])
    assert {"nba_bot", "nba_bot.storage", "nba_bot.providers"} <= set(found)


# ---- criterion 14 is the CI gate itself (ruff, mypy, pytest, coverage) ----
