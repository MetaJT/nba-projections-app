"""Shared helpers for the validator tests of ticket projection-data/07.

Providers return the saved fixtures parsed by the real parsers. The logs of the two past
seasons without a fixture (2024-25 and 2025-26) are HAND-MADE: small invented lists, not saved
API responses. Hand-made positions for criterion 7 and the minutes cases of criterion 8 are
HAND-MADE too, and say so where they are built.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

from nba_bot.clock import FixedClock
from nba_bot.config import BotConfig, load_config
from nba_bot.domain import PlayerGameLog, PlayerPosition, PositionGroup
from nba_bot.jobs.backfill import BackfillSummary, run_backfill
from nba_bot.providers.base import StatsProvider
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_player_positions,
    parse_teams,
)
from nba_bot.storage.base import Store

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
T0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)
PAST = ("2023-24", "2024-25", "2025-26")
CURRENT = "2026-27"
LOG_RESOURCES = tuple(f"game_logs:{s}" for s in PAST)
POSITION_RESOURCES = tuple(f"positions:{s}" for s in (*PAST, CURRENT))
ALL_RESOURCES = (*LOG_RESOURCES, *POSITION_RESOURCES)


def load(name: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    return body


def config(past: int = 3) -> BotConfig:
    return dataclasses.replace(
        load_config(ROOT / "config" / "bot.toml", {}), backfill_past_seasons=past
    )


def clock(at: datetime = T0) -> FixedClock:
    return FixedClock(at)


def hand_log(season: str, game_id: str, player_id: int, minutes: float = 20.0) -> PlayerGameLog:
    """HAND-MADE log row (invented values), used where no fixture exists for the season."""
    return PlayerGameLog(
        game_id=game_id,
        player_id=player_id,
        team_id=1610612737,
        opponent_team_id=1610612738,
        season=season,
        game_date=date(int(season[:4]), 11, 2),
        is_home=True,
        minutes=minutes,
        pts=8,
        reb=4,
        ast=2,
        oreb=1,
        dreb=3,
        fgm=3,
        fga=8,
        fg3m=1,
        fg3a=2,
        ftm=1,
        fta=2,
        stl=1,
        blk=0,
        tov=1,
        pf=2,
        plus_minus=0,
    )


def fixture_logs() -> dict[str, list[PlayerGameLog]]:
    teams = parse_teams(NbaApiStatsProvider().fetch_teams())
    by_abbr = {t.abbr: t.team_id for t in teams}
    return {
        "2023-24": parse_player_game_logs(
            load("league_game_log_players_2023-24.json"), "2023-24", by_abbr
        ),
        "2024-25": [
            hand_log("2024-25", "HM-2425-1", 900001),
            hand_log("2024-25", "HM-2425-2", 900002),
        ],
        "2025-26": [
            hand_log("2025-26", "HM-2526-1", 900001),
            hand_log("2025-26", "HM-2526-2", 900003),
        ],
    }


def fixture_positions() -> dict[str, list[PlayerPosition]]:
    out: dict[str, list[PlayerPosition]] = {}
    for s in (*PAST, CURRENT):
        name = "player_index_2023-24.json" if s == "2023-24" else "player_index.json"
        out[s] = parse_player_positions(load(name), s)
    return out


def hand_position(player_id: int, season: str, group: PositionGroup) -> PlayerPosition:
    """HAND-MADE position (invented player and listing)."""
    return PlayerPosition(player_id, group.value, (group,), season)


class FakeStats:
    def __init__(
        self,
        logs: dict[str, list[PlayerGameLog]] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.logs = fixture_logs() if logs is None else logs
        self.errors = errors or {}
        self.calls: list[tuple[str, str]] = []

    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]:
        self.calls.append((season, season_type))
        if season in self.errors:
            raise self.errors[season]
        return list(self.logs.get(season, []))


class FakePositions:
    def __init__(
        self,
        positions: dict[str, list[PlayerPosition]] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.positions = fixture_positions() if positions is None else positions
        self.errors = errors or {}
        self.calls: list[str] = []

    def get_player_positions(self, season: str) -> list[PlayerPosition]:
        self.calls.append(season)
        if season in self.errors:
            raise self.errors[season]
        return list(self.positions.get(season, []))


def backfill(
    store: Store,
    stats: FakeStats,
    pos: FakePositions,
    at: FixedClock,
    cfg: BotConfig,
    force: bool,
) -> BackfillSummary:
    """run_backfill with the log-only fake standing in for the full StatsProvider protocol."""
    return run_backfill(store, cast(StatsProvider, stats), pos, at, cfg, force)
