"""nba_api stats provider: schedule, teams, players, game logs and team stats.

This is the only module that imports nba_api. Every method is a fetch step (the raw dict from
``get_dict()``) followed by a pure ``parse_*`` function.
"""

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

import requests
from nba_api.stats.endpoints import (
    CommonAllPlayers,
    LeagueDashTeamStats,
    LeagueGameLog,
    PlayerIndex,
    ScheduleLeagueV2,
)
from nba_api.stats.static import teams as static_teams

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerInfo,
    PlayerPosition,
    PositionGroup,
    ScheduledGame,
    Team,
    TeamSeasonStats,
)
from nba_bot.providers.base import ProviderError
from nba_bot.providers.retry import RetryPolicy, with_retries

T = TypeVar("T")

logger = logging.getLogger(__name__)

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
            abbr=_as_str(t["abbreviation"], "abbreviation"),
            name=_as_str(t["full_name"], "full_name"),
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


def _as_float(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{what} must be a number, got {value!r}")
    return float(value)


def _as_str(value: object, what: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{what} must be a str, got {value!r}")
    return value


# Game-log columns stored as integers, in the order the first null is reported (R20 rule 1).
_LOG_INT_COLUMNS = (
    "PTS",
    "REB",
    "AST",
    "OREB",
    "DREB",
    "FGM",
    "FGA",
    "FG3M",
    "FG3A",
    "FTM",
    "FTA",
    "STL",
    "BLK",
    "TOV",
    "PF",
    "PLUS_MINUS",
)
_HOME_SEPARATOR = " vs. "
_AWAY_SEPARATOR = " @ "


def _parse_matchup(
    matchup: str, game_id: str, teams_by_abbr: Mapping[str, int]
) -> tuple[bool, int]:
    """Return (is_home, opponent team id) from ``"XXX vs. YYY"`` or ``"XXX @ YYY"``."""
    if _HOME_SEPARATOR in matchup:
        is_home, separator = True, _HOME_SEPARATOR
    elif _AWAY_SEPARATOR in matchup:
        is_home, separator = False, _AWAY_SEPARATOR
    else:
        raise ProviderError(f"unreadable MATCHUP {matchup!r} in game {game_id}")
    opponent = matchup.split(separator, 1)[1].strip()
    if opponent not in teams_by_abbr:
        raise ProviderError(f"unknown opponent abbreviation {opponent!r} in game {game_id}")
    return is_home, teams_by_abbr[opponent]


def parse_player_game_logs(
    raw: Mapping[str, Any], season: str, teams_by_abbr: Mapping[str, int]
) -> list[PlayerGameLog]:
    logs: list[PlayerGameLog] = []
    for row in _result_set_rows(raw, "LeagueGameLog"):
        game_id = _as_str(row["GAME_ID"], "GAME_ID")
        player_id = _as_int(row["PLAYER_ID"], "PLAYER_ID")
        team_id = _as_int(row["TEAM_ID"], "TEAM_ID")
        game_date = date.fromisoformat(_as_str(row["GAME_DATE"], "GAME_DATE"))
        matchup = _as_str(row["MATCHUP"], "MATCHUP")
        null_column = next((c for c in ("MIN", *_LOG_INT_COLUMNS) if row[c] is None), None)
        if null_column is not None:
            logger.warning(
                "skipping game log row: game_id=%s player_id=%s null column %s",
                game_id,
                player_id,
                null_column,
            )
            continue
        is_home, opponent_team_id = _parse_matchup(matchup, game_id, teams_by_abbr)
        stats = {c: _as_int(row[c], c) for c in _LOG_INT_COLUMNS}
        logs.append(
            PlayerGameLog(
                game_id=game_id,
                player_id=player_id,
                team_id=team_id,
                opponent_team_id=opponent_team_id,
                season=season,
                game_date=game_date,
                is_home=is_home,
                minutes=_as_float(row["MIN"], "MIN"),
                pts=stats["PTS"],
                reb=stats["REB"],
                ast=stats["AST"],
                oreb=stats["OREB"],
                dreb=stats["DREB"],
                fgm=stats["FGM"],
                fga=stats["FGA"],
                fg3m=stats["FG3M"],
                fg3a=stats["FG3A"],
                ftm=stats["FTM"],
                fta=stats["FTA"],
                stl=stats["STL"],
                blk=stats["BLK"],
                tov=stats["TOV"],
                pf=stats["PF"],
                plus_minus=stats["PLUS_MINUS"],
            )
        )
    return logs


def _rows_by_team(raw: Mapping[str, Any], label: str) -> dict[int, dict[str, Any]]:
    by_team: dict[int, dict[str, Any]] = {}
    for row in _result_set_rows(raw, "LeagueDashTeamStats"):
        team_id = _as_int(row["TEAM_ID"], "TEAM_ID")
        if team_id in by_team:
            raise ProviderError(f"team {team_id} appears twice in the {label} team stats")
        by_team[team_id] = row
    return by_team


def parse_team_stats(
    advanced_raw: Mapping[str, Any], opponent_raw: Mapping[str, Any], season: str
) -> list[TeamSeasonStats]:
    advanced = _rows_by_team(advanced_raw, "advanced")
    opponent = _rows_by_team(opponent_raw, "opponent")
    if advanced.keys() != opponent.keys():
        missing = sorted(advanced.keys() ^ opponent.keys())
        raise ProviderError(
            f"team stats cover different teams, missing from one response: {missing}"
        )
    stats: list[TeamSeasonStats] = []
    for team_id in sorted(advanced):
        adv, opp = advanced[team_id], opponent[team_id]
        for source, columns in (
            (adv, ("GP", "PACE", "DEF_RATING")),
            (opp, ("OPP_PTS", "OPP_REB", "OPP_AST")),
        ):
            for column in columns:
                if source[column] is None:
                    raise ProviderError(f"team {team_id} has a null {column} in the team stats")
        stats.append(
            TeamSeasonStats(
                team_id=team_id,
                season=season,
                games_played=_as_int(adv["GP"], "GP"),
                pace=_as_float(adv["PACE"], "PACE"),
                def_rating=_as_float(adv["DEF_RATING"], "DEF_RATING"),
                opp_pts_per100=_as_float(opp["OPP_PTS"], "OPP_PTS"),
                opp_reb_per100=_as_float(opp["OPP_REB"], "OPP_REB"),
                opp_ast_per100=_as_float(opp["OPP_AST"], "OPP_AST"),
            )
        )
    return stats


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


_POSITION_GROUPS = {
    "g": PositionGroup.GUARD,
    "guard": PositionGroup.GUARD,
    "f": PositionGroup.FORWARD,
    "forward": PositionGroup.FORWARD,
    "c": PositionGroup.CENTER,
    "center": PositionGroup.CENTER,
}


def parse_position(text: str) -> tuple[PositionGroup, ...]:
    """Read ``"F-C"`` or ``"Guard-Forward"`` into groups; ``()`` if any part is unreadable."""
    groups: list[PositionGroup] = []
    for part in text.split("-"):
        group = _POSITION_GROUPS.get(part.strip().casefold())
        if group is None:
            return ()
        if group not in groups:
            groups.append(group)
    return tuple(groups)


def parse_player_positions(raw: Mapping[str, Any], season: str) -> list[PlayerPosition]:
    positions: list[PlayerPosition] = []
    won: set[int] = set()
    listed: set[int] = set()
    for row in _result_set_rows(raw, "PlayerIndex"):
        player_id = _as_int(row["PERSON_ID"], "PERSON_ID")
        listed.add(player_id)
        if player_id in won:
            continue  # R32: the first readable row of an id wins; later rows are dropped
        text = row["POSITION"]
        position_raw = "" if text is None else _as_str(text, "POSITION")
        groups = parse_position(position_raw)
        if groups:
            won.add(player_id)
            positions.append(PlayerPosition(player_id, position_raw, groups, season))
    unreadable = len(listed - won)
    if unreadable:
        logger.warning("skipped %d player ids with no readable position", unreadable)
    return positions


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
        self._last_fetch_end: float | None = None

    def _space_requests(self) -> None:
        """Sleep so two requests are at least ``min_interval_s`` apart, end to start."""
        if self._last_fetch_end is not None:
            wait = self.min_interval_s - (time.monotonic() - self._last_fetch_end)
            if wait > 0:
                self.sleep(wait)

    def _fetch(self, call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        self._space_requests()
        try:
            return with_retries(call, self.retry, self.sleep, _FETCH_RETRY_ON)
        finally:
            self._last_fetch_end = time.monotonic()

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

    def fetch_player_game_logs(self, season: str, season_type: str) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            result: dict[str, Any] = LeagueGameLog(
                player_or_team_abbreviation="P",
                season=season,
                season_type_all_star=season_type,
                timeout=self.timeout_s,
            ).get_dict()
            return result

        return self._fetch(call)

    def fetch_team_stats(
        self, season: str, season_type: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Advanced and opponent-per-100 team stats: two network calls."""

        def advanced() -> dict[str, Any]:
            result: dict[str, Any] = LeagueDashTeamStats(
                measure_type_detailed_defense="Advanced",
                season=season,
                season_type_all_star=season_type,
                timeout=self.timeout_s,
            ).get_dict()
            return result

        def opponent() -> dict[str, Any]:
            result: dict[str, Any] = LeagueDashTeamStats(
                measure_type_detailed_defense="Opponent",
                per_mode_detailed="Per100Possessions",
                season=season,
                season_type_all_star=season_type,
                timeout=self.timeout_s,
            ).get_dict()
            return result

        return self._fetch(advanced), self._fetch(opponent)

    def fetch_player_positions(self, season: str) -> dict[str, Any]:
        def call() -> dict[str, Any]:
            result: dict[str, Any] = PlayerIndex(
                season=season, league_id="00", timeout=self.timeout_s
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

    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]:
        raw = self.fetch_player_game_logs(season, season_type)

        def parse() -> list[PlayerGameLog]:
            teams_by_abbr = {t.abbr: t.team_id for t in parse_teams(self.fetch_teams())}
            return parse_player_game_logs(raw, season, teams_by_abbr)

        return self._parse("get_player_game_logs", parse)

    def get_team_stats(self, season: str, season_type: str) -> list[TeamSeasonStats]:
        advanced, opponent = self.fetch_team_stats(season, season_type)
        return self._parse("get_team_stats", lambda: parse_team_stats(advanced, opponent, season))

    def get_player_positions(self, season: str) -> list[PlayerPosition]:
        raw = self.fetch_player_positions(season)
        return self._parse("get_player_positions", lambda: parse_player_positions(raw, season))
