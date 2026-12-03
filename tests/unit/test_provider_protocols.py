"""Unit tests for provider protocols, ProviderError, packaging and import boundaries."""

import ast
import tomllib
from collections.abc import Sequence
from datetime import date
from fnmatch import fnmatch
from pathlib import Path
from typing import get_type_hints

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

ROOT = Path(__file__).resolve().parents[2]


def _public(cls: type) -> set[str]:
    return {n for n in vars(cls) if not n.startswith("_")}


def test_provider_error_is_exception() -> None:
    assert issubclass(ProviderError, Exception)


def test_stats_provider_hints() -> None:
    assert _public(StatsProvider) == {
        "get_season_schedule",
        "get_teams",
        "get_players",
        "get_player_game_logs",
        "get_team_stats",
    }
    h = {n: get_type_hints(getattr(StatsProvider, n)) for n in _public(StatsProvider)}
    assert h["get_season_schedule"] == {"season": str, "return": list[ScheduledGame]}
    assert h["get_teams"] == {"return": list[Team]}
    assert h["get_players"] == {"season": str, "return": list[PlayerInfo]}
    assert h["get_player_game_logs"] == {
        "season": str,
        "season_type": str,
        "return": list[PlayerGameLog],
    }
    assert h["get_team_stats"] == {
        "season": str,
        "season_type": str,
        "return": list[TeamSeasonStats],
    }


def test_status_provider_hints() -> None:
    assert _public(StatusProvider) == {"get_statuses"}
    assert get_type_hints(StatusProvider.get_statuses) == {
        "players": Sequence[TrackedPlayer],
        "game_date": date,
        "return": dict[int, PlayerStatus],
    }


class _FakeStats:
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


class _FakeStatus:
    def get_statuses(
        self, players: Sequence[TrackedPlayer], game_date: date
    ) -> dict[int, PlayerStatus]:
        return {}


def test_fakes_satisfy_protocols_under_mypy() -> None:
    stats: StatsProvider = _FakeStats()
    status: StatusProvider = _FakeStatus()
    assert stats.get_teams() == []
    assert status.get_statuses([], date(2026, 1, 1)) == {}


def _imported_roots(path: Path) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return roots


def test_import_boundaries() -> None:
    pkg = ROOT / "nba_bot"
    for path in pkg.rglob("*.py"):
        if "providers" not in path.relative_to(pkg).parts:
            assert "nba_api" not in _imported_roots(path), path
    for name in ("base.py", "retry.py"):
        assert not _imported_roots(pkg / "providers" / name) & {"nba_api", "requests"}


def test_pyproject_packages_find_include_is_nba_bot_star() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert data["tool"]["setuptools"]["packages"]["find"]["include"] == ["nba_bot*"]


def test_pyproject_packages_find_include_matches_every_package_dir() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    include = data["tool"]["setuptools"]["packages"]["find"]["include"]
    # setuptools is not a dev dependency, so mirror find_packages(include=...): every
    # directory under nba_bot with an __init__.py is a package, matched by fnmatch on its
    # dotted name.
    found = {
        ".".join(p.parent.relative_to(ROOT).parts) for p in (ROOT / "nba_bot").rglob("__init__.py")
    }
    assert len(found) >= 3
    unmatched = {name for name in found if not any(fnmatch(name, pat) for pat in include)}
    assert unmatched == set()
