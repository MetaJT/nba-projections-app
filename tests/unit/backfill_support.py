"""Shared fakes for the backfill and positions unit tests.

All data here is hand-made (small invented logs and positions), not saved API responses.
"""

import dataclasses
from datetime import date

from ingest_support import config

from nba_bot.config import BotConfig
from nba_bot.domain import PlayerGameLog, PlayerPosition, PositionGroup

SEASONS = ("2023-24", "2024-25", "2025-26")
ALL_RESOURCES = (
    "game_logs:2023-24",
    "game_logs:2024-25",
    "game_logs:2025-26",
    "positions:2023-24",
    "positions:2024-25",
    "positions:2025-26",
    "positions:2026-27",
)


def make_log(season: str, game_id: str, player_id: int, minutes: float = 30.0) -> PlayerGameLog:
    return PlayerGameLog(
        game_id=game_id,
        player_id=player_id,
        team_id=1610612737,
        opponent_team_id=1610612738,
        season=season,
        game_date=date(int(season[:4]), 11, 1),
        is_home=True,
        minutes=minutes,
        pts=10,
        reb=5,
        ast=3,
        oreb=1,
        dreb=4,
        fgm=4,
        fga=9,
        fg3m=1,
        fg3a=3,
        ftm=1,
        fta=2,
        stl=1,
        blk=0,
        tov=2,
        pf=2,
        plus_minus=1,
    )


def make_position(
    season: str, player_id: int, group: PositionGroup = PositionGroup.FORWARD
) -> PlayerPosition:
    return PlayerPosition(player_id, group.value, (group,), season)


def default_logs() -> dict[str, list[PlayerGameLog]]:
    """Two logs per past season, players 1 and 2 (game ids invented, unique per season)."""
    return {s: [make_log(s, f"{s}-g1", 1), make_log(s, f"{s}-g2", 2)] for s in SEASONS}


def default_positions() -> dict[str, list[PlayerPosition]]:
    """Players 1 and 2 listed in every season, plus one extra for the current one."""
    out = {s: [make_position(s, 1), make_position(s, 2)] for s in (*SEASONS, "2026-27")}
    out["2026-27"].append(make_position("2026-27", 3))
    return out


class FakeStats:
    """Records get_player_game_logs calls; can fail chosen seasons."""

    def __init__(
        self,
        logs: dict[str, list[PlayerGameLog]] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.logs = default_logs() if logs is None else logs
        self.errors = errors or {}
        self.calls: list[tuple[str, str]] = []

    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]:
        self.calls.append((season, season_type))
        if season in self.errors:
            raise self.errors[season]
        return list(self.logs.get(season, []))


class FakePositions:
    """Records get_player_positions calls; can fail chosen seasons."""

    def __init__(
        self,
        positions: dict[str, list[PlayerPosition]] | None = None,
        errors: dict[str, Exception] | None = None,
    ) -> None:
        self.positions = default_positions() if positions is None else positions
        self.errors = errors or {}
        self.calls: list[str] = []

    def get_player_positions(self, season: str) -> list[PlayerPosition]:
        self.calls.append(season)
        if season in self.errors:
            raise self.errors[season]
        return list(self.positions.get(season, []))


def past_config(count: int) -> BotConfig:
    return dataclasses.replace(config(), backfill_past_seasons=count)
