"""Validator tests for ticket data-providers/03 (NbaApiStatsProvider schedule, teams, players).

Each test names the acceptance criterion it checks. Fixtures only, no network, no real
sleeping. NOTE: the postponed game (0022600327) is hand-edited in the fixture to
postponedStatus "P"; the real raw value for a postponed game is an unconfirmed assumption.
"""

from __future__ import annotations

import ast
import copy
import json
import logging
import re
import tomllib
import unicodedata
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import requests

import nba_bot.providers.nba_api_provider as mod
from nba_bot.domain import GameStatus, PlayerInfo, Team
from nba_bot.providers.base import ProviderError
from nba_bot.providers.nba_api_provider import (
    REGULAR_SEASON_GAME_ID_PREFIX,
    NbaApiStatsProvider,
    parse_players,
    parse_schedule,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
POSTPONED_ID = "0022600327"
MALFORMED = (KeyError, IndexError, TypeError, ValueError)


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    return data


def entries(raw: dict[str, Any]) -> list[dict[str, Any]]:
    return [g for d in raw["leagueSchedule"]["gameDates"] for g in d["games"]]


def add_entries(raw: dict[str, Any], extra: list[dict[str, Any]]) -> None:
    raw["leagueSchedule"]["gameDates"][0]["games"].extend(extra)


class Recorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, s: float) -> None:
        self.sleeps.append(s)


class FakeEndpoint:
    calls: list[dict[str, object]]
    payload: object = None
    errors: list[BaseException]
    always: Callable[[], BaseException] | None = None

    def __init__(self, **kwargs: object) -> None:
        type(self).calls.append(kwargs)
        factory = type(self).always
        if factory is not None:
            raise factory()
        if type(self).errors:
            raise type(self).errors.pop(0)

    def get_dict(self) -> object:
        return copy.deepcopy(type(self).payload)


def make_fake(
    payload: object = None, errors: list[BaseException] | None = None
) -> type[FakeEndpoint]:
    class Fake(FakeEndpoint):
        pass

    Fake.calls = []
    Fake.payload = payload
    Fake.errors = list(errors or [])
    return Fake


def always_fail(exc_factory: Callable[[], BaseException]) -> type[FakeEndpoint]:
    fake = make_fake()
    fake.always = exc_factory
    return fake


@pytest.fixture
def sched() -> dict[str, Any]:
    return load("schedule_league_v2.json")


@pytest.fixture
def players_raw() -> dict[str, Any]:
    return load("common_all_players.json")


def tracked() -> list[dict[str, Any]]:
    cfg = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    players: list[dict[str, Any]] = cfg["players"]
    return players


def fold(s: str) -> str:
    d = unicodedata.normalize("NFKD", s)
    return "".join(c for c in d if not unicodedata.combining(c)).casefold()


# ---- criteria 1-4: teams and players ----


def test_c1_teams_30_distinct_with_denver_and_no_socket() -> None:
    teams = parse_teams(NbaApiStatsProvider().fetch_teams())
    assert len(teams) == 30
    assert len({t.team_id for t in teams}) == 30
    assert len({t.abbr for t in teams}) == 30
    assert Team(1610612743, "DEN", "Denver Nuggets") in teams


def test_c2_players_one_per_row_int_ids_free_agent_none(players_raw: dict[str, Any]) -> None:
    rs = players_raw["resultSets"][0]
    h = rs["headers"]
    out = parse_players(players_raw)
    assert len(out) == len(rs["rowSet"])
    zero_rows = [r for r in rs["rowSet"] if r[h.index("TEAM_ID")] == 0]
    assert zero_rows
    for p, r in zip(out, rs["rowSet"], strict=True):
        assert isinstance(p.player_id, int)
        if r[h.index("TEAM_ID")] == 0:
            assert p.team_id is None
        else:
            assert isinstance(p.team_id, int)
            assert p.team_id == r[h.index("TEAM_ID")]


def test_c3_six_config_players_present_with_matching_names(players_raw: dict[str, Any]) -> None:
    cfg = tracked()
    assert len(cfg) == 6
    by_id = {p.player_id: p for p in parse_players(players_raw)}
    for c in cfg:
        assert c["id"] in by_id, c
        assert fold(by_id[c["id"]].full_name) == fold(c["name"])


def test_c4_header_and_row_permutation_invariant(players_raw: dict[str, Any]) -> None:
    perm = copy.deepcopy(players_raw)
    rs = perm["resultSets"][0]
    order = list(reversed(range(len(rs["headers"]))))
    rs["headers"] = [rs["headers"][i] for i in order]
    rs["rowSet"] = [[r[i] for i in order] for r in rs["rowSet"]]
    assert parse_players(perm) == parse_players(players_raw)


# ---- criteria 5-10: schedule ----


def test_c5_season_utc_and_eastern_date(sched: dict[str, Any]) -> None:
    games = parse_schedule(sched, SEASON)
    assert games
    for g in games:
        assert g.season == SEASON
        assert g.tipoff_utc.utcoffset() == timedelta(0)
        assert g.game_date == g.tipoff_utc.astimezone(ZoneInfo("America/New_York")).date()


def test_c6_status_mapping_and_distinct_ids(sched: dict[str, Any]) -> None:
    games = {g.game_id: g for g in parse_schedule(sched, SEASON)}
    assert len(games) == len(parse_schedule(sched, SEASON))
    assert games[POSTPONED_ID].status is GameStatus.POSTPONED
    checked = {1: 0, 3: 0}
    for e in entries(sched):
        if e["gameId"] not in games or e["gameId"] == POSTPONED_ID:
            continue
        if e["postponedStatus"] != "N":
            continue
        if e["gameStatus"] == 3:
            assert games[e["gameId"]].status is GameStatus.FINAL
            checked[3] += 1
        elif e["gameStatus"] == 1:
            assert games[e["gameId"]].status is GameStatus.SCHEDULED
            checked[1] += 1
    assert checked[1] > 0 and checked[3] > 0


def test_c6b_in_progress_maps_from_raw_status_2(sched: dict[str, Any]) -> None:
    e = next(e for e in entries(sched) if e["gameStatus"] == 1 and e["postponedStatus"] == "N")
    e["gameStatus"] = 2
    g = {x.game_id: x for x in parse_schedule(sched, SEASON)}[e["gameId"]]
    assert g.status is GameStatus.IN_PROGRESS


def test_c7_named_game_values_and_back_to_back(
    sched: dict[str, Any], players_raw: dict[str, Any]
) -> None:
    games = {g.game_id: g for g in parse_schedule(sched, SEASON)}
    for e in entries(sched):
        if e["gameId"] not in games:
            continue
        g = games[e["gameId"]]
        assert g.home_team_id == e["homeTeam"]["teamId"]
        assert g.away_team_id == e["awayTeam"]["teamId"]
        assert g.tipoff_utc.strftime("%Y-%m-%dT%H:%M:%SZ") == e["gameDateTimeUTC"]
    pteam = {p.player_id: p.team_id for p in parse_players(players_raw)}
    team_ids = {pteam[c["id"]] for c in tracked()}
    found = False
    for tid in team_ids:
        dates = sorted(
            g.game_date
            for g in games.values()
            if tid in (g.home_team_id, g.away_team_id) and g.status is not GameStatus.POSTPONED
        )
        if any((b - a) == timedelta(days=1) for a, b in zip(dates, dates[1:], strict=False)):
            found = True
    assert found, "no back-to-back for a tracked player's team"


def _polluted(sched: dict[str, Any]) -> dict[str, Any]:
    raw = copy.deepcopy(sched)
    base = next(e for e in entries(raw) if e["gameId"].startswith("002"))
    extra = []
    for pre in ("001", "004", "005", "006"):
        c = copy.deepcopy(base)
        c["gameId"] = pre + "2600999"
        extra.append(c)
    c = copy.deepcopy(base)
    c["gameId"] = "0022600998"
    c["awayTeam"]["teamId"] = 0
    extra.append(c)
    c = copy.deepcopy(base)
    c["gameId"] = "0022600997"
    del c["homeTeam"]["teamId"]
    extra.append(c)
    add_entries(raw, extra)
    return raw


def test_c8_non_regular_and_placeholder_entries_dropped(sched: dict[str, Any]) -> None:
    assert REGULAR_SEASON_GAME_ID_PREFIX == "002"
    assert parse_schedule(_polluted(sched), SEASON) == parse_schedule(sched, SEASON)


def test_c8b_home_team_object_removed_also_dropped(sched: dict[str, Any]) -> None:
    raw = copy.deepcopy(sched)
    c = copy.deepcopy(next(e for e in entries(raw) if e["gameId"].startswith("002")))
    c["gameId"] = "0022600996"
    del c["homeTeam"]
    add_entries(raw, [c])
    assert parse_schedule(raw, SEASON) == parse_schedule(sched, SEASON)


def test_c9_drops_not_logged_and_do_not_raise(
    sched: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    raw = _polluted(sched)
    with caplog.at_level(logging.DEBUG):
        parse_schedule(raw, SEASON)
    assert caplog.records == []


def test_c9b_season_type_config_never_read() -> None:
    """Criterion 9: the provider never reads the season type from config.

    AST check over nba_bot/providers/nba_api_provider.py: no `ast.Attribute` node has
    `attr == "season_type"` (whatever its owner is called); the module imports neither
    `nba_bot.config` nor `tomllib`; and no string constant in it contains `bot.toml`.
    A `season_type` parameter or keyword argument is legitimate (it is passed in).
    """
    tree = ast.parse((ROOT / "nba_bot" / "providers" / "nba_api_provider.py").read_text())
    for node in ast.walk(tree):
        assert not (isinstance(node, ast.Attribute) and node.attr == "season_type")
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert not module.startswith("nba_bot.config")
            assert module != "tomllib"
            if module == "nba_bot":
                assert all(a.name != "config" for a in node.names)
        if isinstance(node, ast.Import):
            for a in node.names:
                assert not a.name.startswith("nba_bot.config")
                assert a.name != "tomllib"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "bot.toml" not in node.value


def test_c10_only_002_and_nonzero_int_teams(sched: dict[str, Any]) -> None:
    games = parse_schedule(sched, SEASON)
    assert games
    for g in games:
        assert g.game_id.startswith("002")
        for t in (g.home_team_id, g.away_team_id):
            assert isinstance(t, int) and t != 0
    # the fixture holds a Cup final placeholder (006) which must be absent
    assert any(e["gameId"].startswith("006") for e in entries(sched))
    assert not any(g.game_id.startswith("006") for g in games)


# ---- criteria 11-17: fetch, retry, spacing ----


def test_c11_schedule_fetch_args_and_result(
    monkeypatch: pytest.MonkeyPatch, sched: dict[str, Any]
) -> None:
    fake = make_fake(sched)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", fake)
    out = NbaApiStatsProvider(sleep=Recorder()).get_season_schedule(SEASON)
    assert out == parse_schedule(sched, SEASON)
    assert fake.calls == [{"season": SEASON, "timeout": 30.0}]


def test_c12_players_fetch_args_and_result(
    monkeypatch: pytest.MonkeyPatch, players_raw: dict[str, Any]
) -> None:
    fake = make_fake(players_raw)
    monkeypatch.setattr(mod, "CommonAllPlayers", fake)
    out = NbaApiStatsProvider(sleep=Recorder()).get_players(SEASON)
    assert out == parse_players(players_raw)
    assert fake.calls == [{"is_only_current_season": 1, "season": SEASON, "timeout": 30.0}]


def test_c13_timeout_retried_with_backoff_then_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = always_fail(requests.exceptions.Timeout)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_season_schedule(SEASON)
    assert len(fake.calls) == 4
    assert rec.sleeps == [2.0, 4.0, 8.0]
    assert isinstance(ei.value.__cause__, requests.exceptions.Timeout)


def test_c14_connection_error_once_then_success(
    monkeypatch: pytest.MonkeyPatch, players_raw: dict[str, Any]
) -> None:
    fake = make_fake(players_raw, [requests.exceptions.ConnectionError()])
    monkeypatch.setattr(mod, "CommonAllPlayers", fake)
    rec = Recorder()
    out = NbaApiStatsProvider(sleep=rec).get_players(SEASON)
    assert out == parse_players(players_raw)
    assert rec.sleeps == [2.0]


def test_c14b_json_decode_error_retried(
    monkeypatch: pytest.MonkeyPatch, players_raw: dict[str, Any]
) -> None:
    fake = make_fake(players_raw, [json.JSONDecodeError("x", "", 0)])
    monkeypatch.setattr(mod, "CommonAllPlayers", fake)
    rec = Recorder()
    assert NbaApiStatsProvider(sleep=rec).get_players(SEASON)
    assert rec.sleeps == [2.0]


def test_c15_spacing_between_two_fetches(
    monkeypatch: pytest.MonkeyPatch, sched: dict[str, Any], players_raw: dict[str, Any]
) -> None:
    monkeypatch.setattr(mod, "ScheduleLeagueV2", make_fake(sched))
    monkeypatch.setattr(mod, "CommonAllPlayers", make_fake(players_raw))
    rec = Recorder()
    p = NbaApiStatsProvider(sleep=rec)
    p.get_season_schedule(SEASON)
    assert rec.sleeps == []
    p.get_players(SEASON)
    assert 0.6 < sum(rec.sleeps) <= 0.7


def test_c16_get_teams_never_sleeps(
    monkeypatch: pytest.MonkeyPatch, players_raw: dict[str, Any]
) -> None:
    monkeypatch.setattr(mod, "CommonAllPlayers", make_fake(players_raw))
    rec = Recorder()
    p = NbaApiStatsProvider(sleep=rec)
    p.get_teams()
    p.get_teams()
    p.get_players(SEASON)
    assert rec.sleeps == []


def test_c17_no_dataframes_or_pandas() -> None:
    src = (ROOT / "nba_bot" / "providers" / "nba_api_provider.py").read_text()
    for banned in ("get_data_frames", "get_data_frame", "pandas"):
        assert banned not in src


def test_nba_api_imported_only_in_provider_module() -> None:
    offenders = []
    for path in (ROOT / "nba_bot").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for n in ast.walk(tree):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module:
                names = [n.module]
            if any(x == "nba_api" or x.startswith("nba_api.") for x in names):
                offenders.append(path.name)
    assert set(offenders) == {"nba_api_provider.py"}


# ---- criteria 18-22: malformed ----


def test_c18_empty_schedule_dict_malformed_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = make_fake({})
    monkeypatch.setattr(mod, "ScheduleLeagueV2", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_season_schedule(SEASON)
    assert str(ei.value).startswith("get_season_schedule: malformed response: ")
    assert isinstance(ei.value.__cause__, KeyError)
    assert len(fake.calls) == 1
    assert rec.sleeps == []


def _players_without_team_id(raw: dict[str, Any]) -> dict[str, Any]:
    r = copy.deepcopy(raw)
    rs = r["resultSets"][0]
    i = rs["headers"].index("TEAM_ID")
    del rs["headers"][i]
    for row in rs["rowSet"]:
        del row[i]
    return r


def _players_null_id(raw: dict[str, Any]) -> dict[str, Any]:
    r = copy.deepcopy(raw)
    rs = r["resultSets"][0]
    rs["rowSet"][3][rs["headers"].index("PERSON_ID")] = None
    return r


@pytest.mark.parametrize("make", [_players_without_team_id, _players_null_id])
def test_c19_players_malformed_not_retried(
    monkeypatch: pytest.MonkeyPatch,
    players_raw: dict[str, Any],
    make: Callable[[dict[str, Any]], dict[str, Any]],
) -> None:
    fake = make_fake(make(players_raw))
    monkeypatch.setattr(mod, "CommonAllPlayers", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_players(SEASON)
    assert str(ei.value).startswith("get_players: malformed response: ")
    assert isinstance(ei.value.__cause__, MALFORMED)
    assert len(fake.calls) == 1
    assert rec.sleeps == []


def test_c19b_missing_result_sets_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = make_fake({"resultSets": []})
    monkeypatch.setattr(mod, "CommonAllPlayers", fake)
    rec = Recorder()
    with pytest.raises(ProviderError, match="get_players: malformed response: "):
        NbaApiStatsProvider(sleep=rec).get_players(SEASON)
    assert len(fake.calls) == 1 and rec.sleeps == []


def test_c20_null_game_id_malformed(monkeypatch: pytest.MonkeyPatch, sched: dict[str, Any]) -> None:
    raw = copy.deepcopy(sched)
    next(e for e in entries(raw) if e["gameId"].startswith("002"))["gameId"] = None
    fake = make_fake(raw)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_season_schedule(SEASON)
    assert "malformed response" in str(ei.value)
    assert isinstance(ei.value.__cause__, MALFORMED)
    assert len(fake.calls) == 1 and rec.sleeps == []


@pytest.mark.parametrize("field", ["gameDateTimeUTC", "gameId"])
def test_c20b_missing_identity_value_malformed(
    monkeypatch: pytest.MonkeyPatch, sched: dict[str, Any], field: str
) -> None:
    raw = copy.deepcopy(sched)
    del next(e for e in entries(raw) if e["gameId"].startswith("002"))[field]
    fake = make_fake(raw)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", fake)
    with pytest.raises(ProviderError, match="malformed response"):
        NbaApiStatsProvider(sleep=Recorder()).get_season_schedule(SEASON)
    assert len(fake.calls) == 1


def test_c21_teams_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    p = NbaApiStatsProvider(sleep=Recorder())
    monkeypatch.setattr(p, "fetch_teams", lambda: [{}])
    with pytest.raises(ProviderError) as ei:
        p.get_teams()
    assert str(ei.value).startswith("get_teams: malformed response: ")
    assert isinstance(ei.value.__cause__, KeyError)


def test_c22_empty_players_returns_empty_list(
    monkeypatch: pytest.MonkeyPatch, players_raw: dict[str, Any]
) -> None:
    raw = copy.deepcopy(players_raw)
    raw["resultSets"][0]["rowSet"] = []
    monkeypatch.setattr(mod, "CommonAllPlayers", make_fake(raw))
    assert NbaApiStatsProvider(sleep=Recorder()).get_players(SEASON) == []


# ---- fixtures hygiene (ticket scope item 3) ----


def test_fixtures_hold_no_secrets_or_personal_data() -> None:
    pat = re.compile(
        r"discord(app)?\.com|webhook|token|secret|api[_-]?key|password|bearer|"
        r"@[A-Za-z0-9.-]+\.[a-z]{2,}|https?://|\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b",
        re.I,
    )
    for f in FIX.glob("*.json"):
        text = f.read_text(encoding="utf-8")
        assert not pat.search(text), (f.name, pat.search(text))


def test_players_fixture_only_public_player_fields(players_raw: dict[str, Any]) -> None:
    headers = set(players_raw["resultSets"][0]["headers"])
    assert not headers & {"EMAIL", "PHONE", "ADDRESS", "BIRTHDATE", "SSN"}
    assert all(isinstance(p, PlayerInfo) for p in parse_players(players_raw))
