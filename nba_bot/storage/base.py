"""The Store protocol: every read and write the bot makes goes through it."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from nba_bot.domain import PlayerInfo, Team


class Store(Protocol):
    # reference data
    def upsert_teams(self, teams: Sequence[Team]) -> None: ...

    def get_team(self, team_id: int) -> Team | None: ...

    def upsert_players(self, players: Sequence[PlayerInfo], at: datetime) -> None: ...

    def get_player(self, player_id: int) -> PlayerInfo | None: ...

    # freshness
    def last_fetched(self, resource: str) -> datetime | None: ...

    def mark_fetched(self, resource: str, at: datetime) -> None: ...
