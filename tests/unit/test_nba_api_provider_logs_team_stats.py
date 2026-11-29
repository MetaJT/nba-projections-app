"""Unit tests for NbaApiStatsProvider game logs and team stats (saved fixtures, no network)."""

import copy
import json
import logging
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import requests

import nba_bot.providers.nba_api_provider as mod
from nba_bot.domain import PlayerGameLog
from nba_bot.providers.base import ProviderError, StatsProvider
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_team_stats,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
REG = "Regular Season"

Raw = dict[str, Any]


def load(name: str) -> Raw:
    data: Raw = json.loads((FIXTURES / name).read_text())
    return data


@pytest.fixture
def logs_raw() -> Raw:
    return load("league_game_log_players.json")


@pytest.fixture
def adv_raw() -> Raw:
    return load("league_dash_team_stats_advanced.json")


@pytest.fixture
def opp_raw() -> Raw:
    return load("league_dash_team_stats_opponent_per100.json")


@pytest.fixture
def teams_by_abbr() -> dict[str, int]:
    return {t.abbr: t.team_id for t in parse_teams(NbaApiStatsProvider().fetch_teams())}


def rows_of(raw: Raw) -> list[dict[str, Any]]:
    rs = raw["resultSets"][0]
    return [dict(zip(rs["headers"], r, strict=True)) for r in rs["rowSet"]]


def set_value(raw: Raw, index: int, column: str, value: object) -> None:
    rs = raw["resultSets"][0]
    rs["rowSet"][index][rs["headers"].index(column)] = value


def permute(raw: Raw) -> Raw:
    out = copy.deepcopy(raw)
    rs = out["resultSets"][0]
    order = list(reversed(range(len(rs["headers"]))))
    rs["headers"] = [rs["headers"][i] for i in order]
    rs["rowSet"] = [[row[i] for i in order] for row in raw["resultSets"][0]["rowSet"]][::-1]
    return out


class FakeEndpoint:
    def __init__(self, body: Raw | None = None, errors: list[Exception] | None = None) -> None:
        self.body = body
        self.errors = list(errors or [])
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kwargs: object) -> "FakeEndpoint":
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return self

    def get_dict(self) -> Raw:
        assert self.body is not None
        return self.body


class TeamStatsFake(FakeEndpoint):
    def __init__(self, advanced: Raw, opponent: Raw) -> None:
        super().__init__()
        self.bodies = {"Advanced": advanced, "Opponent": opponent}
        self.current: Raw = {}

    def __call__(self, **kwargs: object) -> "TeamStatsFake":
        self.calls.append(kwargs)
        self.current = self.bodies[str(kwargs["measure_type_detailed_defense"])]
        return self

    def get_dict(self) -> Raw:
        return self.current


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def provider() -> tuple[NbaApiStatsProvider, Sleeps]:
    sleeps = Sleeps()
    return NbaApiStatsProvider(sleep=sleeps), sleeps


# Criterion 1
def test_parse_logs_one_per_row(logs_raw: Raw, teams_by_abbr: dict[str, int]) -> None:
    logs = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    assert len(logs) == len(rows_of(logs_raw))
    assert {log.season for log in logs} == {SEASON}
    assert len({(log.game_id, log.player_id) for log in logs}) == len(logs)
    assert all(isinstance(log.minutes, float) for log in logs)


# Criteria 2 and 3
def test_parse_logs_home_away_and_first_row_fields(
    logs_raw: Raw, teams_by_abbr: dict[str, int]
) -> None:
    logs = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    rows = rows_of(logs_raw)
    homes = 0
    aways = 0
    for row, log in zip(rows, logs, strict=True):
        home = " vs. " in row["MATCHUP"]
        homes += home
        aways += not home
        assert log.is_home is home
        sep = " vs. " if home else " @ "
        assert log.opponent_team_id == teams_by_abbr[row["MATCHUP"].split(sep)[1]]
    assert homes > 0 and aways > 0
    row = rows[0]
    assert logs[0] == PlayerGameLog(
        game_id=row["GAME_ID"],
        player_id=row["PLAYER_ID"],
        team_id=row["TEAM_ID"],
        opponent_team_id=teams_by_abbr[
            row["MATCHUP"].split(" vs. " if " vs. " in row["MATCHUP"] else " @ ")[1]
        ],
        season=SEASON,
        game_date=date.fromisoformat(row["GAME_DATE"]),
        is_home=" vs. " in row["MATCHUP"],
        minutes=float(row["MIN"]),
        pts=row["PTS"],
        reb=row["REB"],
        ast=row["AST"],
        oreb=row["OREB"],
        dreb=row["DREB"],
        fgm=row["FGM"],
        fga=row["FGA"],
        fg3m=row["FG3M"],
        fg3a=row["FG3A"],
        ftm=row["FTM"],
        fta=row["FTA"],
        stl=row["STL"],
        blk=row["BLK"],
        tov=row["TOV"],
        pf=row["PF"],
        plus_minus=row["PLUS_MINUS"],
    )


# Criterion 4
def test_tracked_players_have_logs(logs_raw: Raw, teams_by_abbr: dict[str, int]) -> None:
    config = tomllib.loads((ROOT / "config" / "bot.toml").read_text())
    counts: dict[int, int] = {}
    for log in parse_player_game_logs(logs_raw, SEASON, teams_by_abbr):
        counts[log.player_id] = counts.get(log.player_id, 0) + 1
    tracked = [p["id"] for p in config["players"]]
    assert all(counts.get(i, 0) >= 1 for i in tracked)
    assert any(1 <= counts[i] <= 4 for i in tracked)


# Criterion 5
def test_parse_team_stats(adv_raw: Raw, opp_raw: Raw) -> None:
    stats = parse_team_stats(adv_raw, opp_raw, SEASON)
    ids = [s.team_id for s in stats]
    assert len(stats) == 30
    assert ids == sorted(ids)
    assert len(set(ids)) == 30
    adv = rows_of(adv_raw)[0]
    opp = {r["TEAM_ID"]: r for r in rows_of(opp_raw)}[adv["TEAM_ID"]]
    team = next(s for s in stats if s.team_id == adv["TEAM_ID"])
    assert team.season == SEASON
    assert team.games_played == adv["GP"]
    assert team.pace == adv["PACE"]
    assert team.def_rating == adv["DEF_RATING"]
    assert team.opp_pts_per100 == opp["OPP_PTS"]
    assert team.opp_reb_per100 == opp["OPP_REB"]
    assert team.opp_ast_per100 == opp["OPP_AST"]


# Criterion 6
def test_permuted_columns_and_rows(
    logs_raw: Raw, adv_raw: Raw, opp_raw: Raw, teams_by_abbr: dict[str, int]
) -> None:
    original = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    permuted = parse_player_game_logs(permute(logs_raw), SEASON, teams_by_abbr)
    assert sorted(permuted, key=lambda x: (x.game_id, x.player_id)) == sorted(
        original, key=lambda x: (x.game_id, x.player_id)
    )
    assert parse_team_stats(permute(adv_raw), permute(opp_raw), SEASON) == parse_team_stats(
        adv_raw, opp_raw, SEASON
    )


# Criterion 7
def test_get_player_game_logs(monkeypatch: pytest.MonkeyPatch, logs_raw: Raw) -> None:
    fake = FakeEndpoint(logs_raw)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    p, _ = provider()
    teams = {t.abbr: t.team_id for t in parse_teams(p.fetch_teams())}
    assert p.get_player_game_logs(SEASON, REG) == parse_player_game_logs(logs_raw, SEASON, teams)
    assert fake.calls == [
        {
            "player_or_team_abbreviation": "P",
            "season": SEASON,
            "season_type_all_star": REG,
            "timeout": 30.0,
        }
    ]


# Criterion 8
def test_get_team_stats(monkeypatch: pytest.MonkeyPatch, adv_raw: Raw, opp_raw: Raw) -> None:
    fake = TeamStatsFake(adv_raw, opp_raw)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    p, _ = provider()
    assert p.get_team_stats(SEASON, REG) == parse_team_stats(adv_raw, opp_raw, SEASON)
    assert len(fake.calls) == 2
    assert fake.calls[1]["per_mode_detailed"] == "Per100Possessions"
    assert all(c["season_type_all_star"] == REG and c["timeout"] == 30.0 for c in fake.calls)


# Criterion 9
def test_five_calls_spaced(
    monkeypatch: pytest.MonkeyPatch, logs_raw: Raw, adv_raw: Raw, opp_raw: Raw
) -> None:
    schedule = load("schedule_league_v2.json")
    players = load("common_all_players.json")
    fakes = [
        FakeEndpoint(schedule),
        FakeEndpoint(players),
        FakeEndpoint(logs_raw),
        TeamStatsFake(adv_raw, opp_raw),
    ]
    for name, fake in zip(
        ("ScheduleLeagueV2", "CommonAllPlayers", "LeagueGameLog", "LeagueDashTeamStats"),
        fakes,
        strict=True,
    ):
        monkeypatch.setattr(mod, name, fake)
    p, sleeps = provider()
    p.get_season_schedule(SEASON)
    assert sleeps.calls == []
    p.get_teams()
    p.get_players(SEASON)
    p.get_player_game_logs(SEASON, REG)
    p.get_team_stats(SEASON, REG)
    assert sum(len(f.calls) for f in fakes) == 5
    assert len(sleeps.calls) == 4
    assert all(0 < s <= 0.7 for s in sleeps.calls)


# Criterion 10
def test_game_logs_timeout_gives_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeEndpoint({}, errors=[requests.exceptions.Timeout()] * 10)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    p, _ = provider()
    with pytest.raises(ProviderError):
        p.get_player_game_logs(SEASON, REG)
    assert len(fake.calls) == 4


# Criterion 11
def test_satisfies_stats_provider() -> None:
    stats_provider: StatsProvider = NbaApiStatsProvider()
    assert stats_provider is not None


# Criteria 12 to 14
def test_null_stat_skips_row_with_warning(
    logs_raw: Raw, teams_by_abbr: dict[str, int], caplog: pytest.LogCaptureFixture
) -> None:
    original = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    row = rows_of(logs_raw)[3]
    set_value(logs_raw, 3, "PTS", None)
    with caplog.at_level(logging.WARNING):
        result = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    assert result == original[:3] + original[4:]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert row["GAME_ID"] in message and str(row["PLAYER_ID"]) in message and "PTS" in message


def test_null_minutes_skips_row_and_names_first_column(
    logs_raw: Raw, teams_by_abbr: dict[str, int], caplog: pytest.LogCaptureFixture
) -> None:
    set_value(logs_raw, 2, "MIN", None)
    set_value(logs_raw, 2, "REB", None)
    with caplog.at_level(logging.WARNING):
        result = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    assert len(result) == len(rows_of(logs_raw)) - 1
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "MIN" in warnings[0].getMessage()


def test_null_unstored_column_is_ignored(
    logs_raw: Raw, teams_by_abbr: dict[str, int], caplog: pytest.LogCaptureFixture
) -> None:
    original = parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    set_value(logs_raw, 0, "FG_PCT", None)
    with caplog.at_level(logging.WARNING):
        assert parse_player_game_logs(logs_raw, SEASON, teams_by_abbr) == original
    assert not caplog.records


# Criteria 15 and 16
def test_unknown_opponent_raises(logs_raw: Raw, teams_by_abbr: dict[str, int]) -> None:
    set_value(logs_raw, 0, "MATCHUP", "DEN vs. XYZ")
    game_id = rows_of(logs_raw)[0]["GAME_ID"]
    with pytest.raises(ProviderError) as info:
        parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    assert "XYZ" in str(info.value) and game_id in str(info.value)


def test_unreadable_matchup_raises(logs_raw: Raw, teams_by_abbr: dict[str, int]) -> None:
    set_value(logs_raw, 0, "MATCHUP", "DEN - LAL")
    game_id = rows_of(logs_raw)[0]["GAME_ID"]
    with pytest.raises(ProviderError) as info:
        parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)
    assert "DEN - LAL" in str(info.value) and game_id in str(info.value)


@pytest.mark.parametrize("column", ["GAME_ID", "PLAYER_ID", "TEAM_ID", "GAME_DATE", "MATCHUP"])
def test_null_identity_is_malformed(
    logs_raw: Raw, teams_by_abbr: dict[str, int], column: str
) -> None:
    set_value(logs_raw, 0, column, None)
    with pytest.raises((KeyError, IndexError, TypeError, ValueError)):
        parse_player_game_logs(logs_raw, SEASON, teams_by_abbr)


# Criterion 17
def drop_team(raw: Raw, team_id: int) -> None:
    rs = raw["resultSets"][0]
    i = rs["headers"].index("TEAM_ID")
    rs["rowSet"] = [r for r in rs["rowSet"] if r[i] != team_id]


def test_team_stats_missing_from_opponent(adv_raw: Raw, opp_raw: Raw) -> None:
    team_id = rows_of(opp_raw)[4]["TEAM_ID"]
    drop_team(opp_raw, team_id)
    with pytest.raises(ProviderError, match=str(team_id)):
        parse_team_stats(adv_raw, opp_raw, SEASON)


def test_team_stats_missing_from_advanced(adv_raw: Raw, opp_raw: Raw) -> None:
    team_id = rows_of(adv_raw)[4]["TEAM_ID"]
    drop_team(adv_raw, team_id)
    with pytest.raises(ProviderError, match=str(team_id)):
        parse_team_stats(adv_raw, opp_raw, SEASON)


def test_team_stats_duplicate_row(adv_raw: Raw, opp_raw: Raw) -> None:
    rs = adv_raw["resultSets"][0]
    team_id = rows_of(adv_raw)[2]["TEAM_ID"]
    rs["rowSet"].append(list(rs["rowSet"][2]))
    with pytest.raises(ProviderError, match=str(team_id)):
        parse_team_stats(adv_raw, opp_raw, SEASON)


@pytest.mark.parametrize(("which", "column"), [("adv", "PACE"), ("opp", "OPP_AST")])
def test_team_stats_null_read_column(adv_raw: Raw, opp_raw: Raw, which: str, column: str) -> None:
    raw = adv_raw if which == "adv" else opp_raw
    team_id = rows_of(raw)[1]["TEAM_ID"]
    set_value(raw, 1, column, None)
    with pytest.raises(ProviderError, match=str(team_id)):
        parse_team_stats(adv_raw, opp_raw, SEASON)


# Criterion 18
def test_team_stats_null_unread_column(adv_raw: Raw, opp_raw: Raw) -> None:
    original = parse_team_stats(adv_raw, opp_raw, SEASON)
    set_value(adv_raw, 0, "W", None)
    assert parse_team_stats(adv_raw, opp_raw, SEASON) == original


# Criterion 19
def test_empty_row_lists(
    logs_raw: Raw,
    adv_raw: Raw,
    opp_raw: Raw,
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    for raw in (logs_raw, adv_raw, opp_raw):
        raw["resultSets"][0]["rowSet"] = []
    with caplog.at_level(logging.WARNING):
        assert parse_player_game_logs(logs_raw, SEASON, teams_by_abbr) == []
        assert parse_team_stats(adv_raw, opp_raw, SEASON) == []
    assert not caplog.records


# Criterion 20
def test_provider_passes_parse_provider_error_through(
    monkeypatch: pytest.MonkeyPatch, logs_raw: Raw, adv_raw: Raw, opp_raw: Raw
) -> None:
    set_value(logs_raw, 0, "MATCHUP", "DEN vs. XYZ")
    fake = FakeEndpoint(logs_raw)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    p, sleeps = provider()
    with pytest.raises(ProviderError) as info:
        p.get_player_game_logs(SEASON, REG)
    assert "XYZ" in str(info.value) and "malformed response" not in str(info.value)
    assert len(fake.calls) == 1 and sleeps.calls == []

    drop_team(opp_raw, rows_of(opp_raw)[0]["TEAM_ID"])
    stats_fake = TeamStatsFake(adv_raw, opp_raw)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", stats_fake)
    p, sleeps = provider()
    with pytest.raises(ProviderError) as info2:
        p.get_team_stats(SEASON, REG)
    assert "malformed response" not in str(info2.value)
    assert len(stats_fake.calls) == 2
    assert len(sleeps.calls) == 1 and sleeps.calls[0] <= 0.7


# Criterion 21
def test_game_logs_malformed_response(monkeypatch: pytest.MonkeyPatch, logs_raw: Raw) -> None:
    null_player = copy.deepcopy(logs_raw)
    set_value(null_player, 0, "PLAYER_ID", None)
    bodies: list[Raw] = [{"resultSets": []}, null_player]
    for body in bodies:
        fake = FakeEndpoint(body)
        monkeypatch.setattr(mod, "LeagueGameLog", fake)
        p, sleeps = provider()
        with pytest.raises(ProviderError) as info:
            p.get_player_game_logs(SEASON, REG)
        assert str(info.value).startswith("get_player_game_logs: malformed response: ")
        assert isinstance(info.value.__cause__, (KeyError, IndexError, TypeError, ValueError))
        assert len(fake.calls) == 1 and sleeps.calls == []


# Criterion 22
def test_team_stats_malformed_response(monkeypatch: pytest.MonkeyPatch, adv_raw: Raw) -> None:
    for advanced in ({}, adv_raw):
        fake = TeamStatsFake(advanced, {})
        monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
        p, sleeps = provider()
        with pytest.raises(ProviderError) as info:
            p.get_team_stats(SEASON, REG)
        assert str(info.value).startswith("get_team_stats: malformed response: ")
        assert isinstance(info.value.__cause__, (KeyError, IndexError, TypeError, ValueError))
        assert len(fake.calls) == 2
        assert len(sleeps.calls) == 1 and sleeps.calls[0] <= 0.7
