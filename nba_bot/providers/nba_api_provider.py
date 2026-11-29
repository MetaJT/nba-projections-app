"""nba_api stats provider: schedule, teams and players.

This is the only module that imports nba_api. Every method is a fetch step (the raw dict from
``get_dict()``) followed by a pure ``parse_*`` function.
"""

import json
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

import requests
from nba_api.stats.endpoints import CommonAllPlayers, ScheduleLeagueV2
from nba_api.stats.static import teams as static_teams

from nba_bot.domain import GameStatus, PlayerInfo, ScheduledGame, Team
from nba_bot.providers.base import ProviderError
from nba_bot.providers.retry import RetryPolicy, with_retries

T = TypeVar("T")

# Regular season game ids start with "002" (design R19, decision D9). Preseason is 001,
# All-Star 003, playoffs 004, play-in 005 and the NBA Cup final 006.
REGULAR_SEASON_GAME_ID_PREFIX = "002"

_EASTERN = ZoneInfo("America/New_York")
_DEFAULT_RETRY = RetryPolicy()
_MALFORMED = (KeyError, IndexError, TypeError, ValueError)
_FETCH_RETRY_ON: tuple[type[BaseException], ...] = (
    requests.exceptions.RequestException,
    json.JSONDecodeError,
)

# ScheduleLeagueV2 `gameStatus`: 1 scheduled, 2 in progress, 3 final.
# Postponed: the raw field is `postponedStatus`. The live schedule holds "N" for every game
# (no postponed game was available when the fixture was captured), so any other non-empty
# value is read as postponed. The fixture's postponed game is hand-edited to "P".
_STATUS_BY_CODE = {1: GameStatus.SCHEDULED, 2: GameStatus.IN_PROGRESS, 3: GameStatus.FINAL}
_NOT_POSTPONED = ("N", "", None)


def _as_int(value: object, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be an int, got {value!r}")
    return value


def parse_teams(raw: Sequence[Mapping[str, Any]]) -> list[Team]:
    return [
        Team(
            team_id=_as_int(t["id"], "team id"),
            abbr=str(t["abbreviation"]),
            name=str(t["full_name"]),
        )
        for t in raw
    ]


def _result_set_rows(raw: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """Return the rows of the named result set as dicts keyed by header name."""
    for result_set in raw["resultSets"]:
        if result_set["name"] == name:
            headers = list(result_set["headers"])
            return [dict(zip(headers, row, strict=True)) for row in result_set["rowSet"]]
    raise KeyError(f"result set {name!r}")


def parse_players(raw: Mapping[str, Any]) -> list[PlayerInfo]:
    players: list[PlayerInfo] = []
    for row in _result_set_rows(raw, "CommonAllPlayers"):
        name = row["DISPLAY_FIRST_LAST"]
        if not isinstance(name, str):
            raise TypeError(f"DISPLAY_FIRST_LAST must be a str, got {name!r}")
        team_id = _as_int(row["TEAM_ID"], "TEAM_ID")
        players.append(
            PlayerInfo(
                player_id=_as_int(row["PERSON_ID"], "PERSON_ID"),
                full_name=name,
                team_id=team_id or None,
            )
        )
    return players


def _parse_tipoff(value: object) -> datetime:
    if not isinstance(value, str):
        raise TypeError(f"tip time must be a str, got {value!r}")
    tipoff = datetime.fromisoformat(value)
    if tipoff.tzinfo is None:
        raise ValueError(f"tip time has no timezone: {value!r}")
    return tipoff.astimezone(UTC)


def _entry_team_id(entry: Mapping[str, Any], side: str) -> object:
    team = entry.get(side)
    return team.get("teamId") if isinstance(team, Mapping) else None


def parse_schedule(raw: Mapping[str, Any], season: str) -> list[ScheduledGame]:
    games: list[ScheduledGame] = []
    for day in raw["leagueSchedule"]["gameDates"]:
        for entry in day["games"]:
            game_id = entry["gameId"]
            if not isinstance(game_id, str):
                raise TypeError(f"gameId must be a str, got {game_id!r}")
            if not game_id.startswith(REGULAR_SEASON_GAME_ID_PREFIX):
                continue
            home = _entry_team_id(entry, "homeTeam")
            away = _entry_team_id(entry, "awayTeam")
            if not home or not away:
                continue  # knockout placeholder, teams not set yet
            tipoff = _parse_tipoff(entry["gameDateTimeUTC"])
            if entry["postponedStatus"] not in _NOT_POSTPONED:
                status = GameStatus.POSTPONED
            else:
                status = _STATUS_BY_CODE[_as_int(entry["gameStatus"], "gameStatus")]
            games.append(
                ScheduledGame(
                    game_id=game_id,
                    season=season,
                    game_date=tipoff.astimezone(_EASTERN).date(),
                    tipoff_utc=tipoff,
                    home_team_id=_as_int(home, "home team id"),
                    away_team_id=_as_int(away, "away team id"),
                    status=status,
                )
            )
    return games


class NbaApiStatsProvider:
    def __init__(
        self,
        timeout_s: float = 30.0,
        min_interval_s: float = 0.7,
        retry: RetryPolicy = _DEFAULT_RETRY,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.timeout_s = timeout_s
        self.min_interval_s = min_interval_s
        self.retry = retry
        self.sleep = sleep
        self._last_fetch_start: float | None = None

    def _space_requests(self) -> None:
        now = time.monotonic()
        if self._last_fetch_start is not None:
            wait = self.min_interval_s - (now - self._last_fetch_start)
            if wait > 0:
                self.sleep(wait)
        self._last_fetch_start = time.monotonic()

    def _fetch(self, call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        self._space_requests()
        return with_retries(call, self.retry, self.sleep, _FETCH_RETRY_ON)

    def fetch_schedule(self, season: str) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            result: dict[str, Any] = ScheduleLeagueV2(
                season=season, timeout=self.timeout_s
            ).get_dict()
            return result

        return self._fetch(call)

    def fetch_teams(self) -> list[dict[str, Any]]:
        """Static team list. No network, so no spacing and no retry."""
        return list(static_teams.get_teams())

    def fetch_players(self, season: str) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            result: dict[str, Any] = CommonAllPlayers(
                is_only_current_season=1, season=season, timeout=self.timeout_s
            ).get_dict()
            return result

        return self._fetch(call)

    @staticmethod
    def _parse(method: str, parse: Callable[[], T]) -> T:
        try:
            return parse()
        except _MALFORMED as exc:
            raise ProviderError(f"{method}: malformed response: {exc}") from exc

    def get_season_schedule(self, season: str) -> list[ScheduledGame]:
        raw = self.fetch_schedule(season)
        return self._parse("get_season_schedule", lambda: parse_schedule(raw, season))

    def get_teams(self) -> list[Team]:
        raw = self.fetch_teams()
        return self._parse("get_teams", lambda: parse_teams(raw))

    def get_players(self, season: str) -> list[PlayerInfo]:
        raw = self.fetch_players(season)
        return self._parse("get_players", lambda: parse_players(raw))
