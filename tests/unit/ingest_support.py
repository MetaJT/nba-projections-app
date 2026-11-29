"""Shared fakes for the ingest unit tests (saved fixtures, no network)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from nba_bot.clock import FixedClock
from nba_bot.config import BotConfig, load_config
from nba_bot.domain import (
    PlayerGameLog,
    PlayerInfo,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_players,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
T0 = datetime.fromisoformat("2026-11-28T15:00:00+00:00")


def load(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    return body


def config() -> BotConfig:
    return load_config(ROOT / "config" / "bot.toml", {})


def clock(at: datetime = T0) -> FixedClock:
    return FixedClock(at)


class FakeProvider:
    """Returns parsed fixtures, records calls, and can fail chosen methods."""

    def __init__(self, errors: dict[str, Exception] | None = None, empty: bool = False) -> None:
        self.errors = errors or {}
        self.empty = empty
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.teams = parse_teams(NbaApiStatsProvider().fetch_teams())
        by_abbr = {t.abbr: t.team_id for t in self.teams}
        self.games = parse_schedule(load("schedule_league_v2.json"), SEASON)
        self.players = parse_players(load("common_all_players.json"))
        self.logs = parse_player_game_logs(load("league_game_log_players.json"), SEASON, by_abbr)
        self.stats = parse_team_stats(
            load("league_dash_team_stats_advanced.json"),
            load("league_dash_team_stats_opponent_per100.json"),
            SEASON,
        )

    def _go(self, name: str, args: tuple[object, ...]) -> None:
        self.calls.append((name, args))
        if name in self.errors:
            raise self.errors[name]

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

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]
