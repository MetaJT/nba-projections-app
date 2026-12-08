"""Unit tests for NbaApiStatsProvider schedule, teams and players (saved fixtures, no network)."""

import copy
import json
import logging
import tomllib
import types
import unicodedata
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import requests

import nba_bot.providers.nba_api_provider as mod
from nba_bot.domain import GameStatus, Team
from nba_bot.providers.base import ProviderError
from nba_bot.providers.nba_api_provider import (
    REGULAR_SEASON_GAME_ID_PREFIX,
    NbaApiStatsProvider,
    parse_players,
    parse_schedule,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
POSTPONED_GAME_ID = "0022600327"
DEN = 1610612743

Raw = dict[str, Any]


def load(name: str) -> Raw:
    data: Raw = json.loads((FIXTURES / name).read_text())
    return data


@pytest.fixture
def schedule_raw() -> Raw:
    return load("schedule_league_v2.json")


@pytest.fixture
def players_raw() -> Raw:
    return load("common_all_players.json")


def raw_entries(raw: Raw) -> list[Raw]:
    return [g for d in raw["leagueSchedule"]["gameDates"] for g in d["games"]]


class FakeEndpoint:
    """Stands in for an nba_api endpoint class; records constructor kwargs."""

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


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def provider_with(
    monkeypatch: pytest.MonkeyPatch,
    schedule: FakeEndpoint | None = None,
    players: FakeEndpoint | None = None,
) -> tuple[NbaApiStatsProvider, Sleeps]:
    if schedule is not None:
        monkeypatch.setattr(mod, "ScheduleLeagueV2", schedule)
    if players is not None:
        monkeypatch.setattr(mod, "CommonAllPlayers", players)
    sleeps = Sleeps()
    return NbaApiStatsProvider(sleep=sleeps), sleeps


# Criterion 1
def test_parse_teams_from_static_list() -> None:
    teams = parse_teams(NbaApiStatsProvider().fetch_teams())
    assert len(teams) == 30
    assert len({t.team_id for t in teams}) == 30
    assert len({t.abbr for t in teams}) == 30
    assert Team(1610612743, "DEN", "Denver Nuggets") in teams


# Criteria 2 to 4
def test_parse_players_rows_and_free_agents(players_raw: Raw) -> None:
    players = parse_players(players_raw)
    rows = players_raw["resultSets"][0]["rowSet"]
    assert len(players) == len(rows)
    assert all(isinstance(p.player_id, int) for p in players)
    assert all(p.team_id is None or isinstance(p.team_id, int) for p in players)
    free = [r for r in rows if r[8] == 0]
    assert free
    assert sum(p.team_id is None for p in players) == len(free)


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def test_tracked_players_match_config(players_raw: Raw) -> None:
    config = tomllib.loads((ROOT / "config" / "bot.toml").read_text())
    by_id = {p.player_id: p for p in parse_players(players_raw)}
    assert len(config["players"]) == 6
    for tracked in config["players"]:
        assert tracked["id"] in by_id
        assert fold(by_id[tracked["id"]].full_name) == fold(tracked["name"])


def test_parse_players_ignores_column_order(players_raw: Raw) -> None:
    permuted = copy.deepcopy(players_raw)
    result_set = permuted["resultSets"][0]
    order = list(reversed(range(len(result_set["headers"]))))
    result_set["headers"] = [result_set["headers"][i] for i in order]
    result_set["rowSet"] = [[row[i] for i in order] for row in result_set["rowSet"]]
    assert parse_players(permuted) == parse_players(players_raw)


def test_parse_players_empty_rows(players_raw: Raw) -> None:
    players_raw["resultSets"][0]["rowSet"] = []
    assert parse_players(players_raw) == []


def test_parse_players_null_person_id_is_malformed(players_raw: Raw) -> None:
    players_raw["resultSets"][0]["rowSet"][0][0] = None
    with pytest.raises(TypeError):
        parse_players(players_raw)


def test_parse_players_row_length_mismatch_is_malformed(players_raw: Raw) -> None:
    players_raw["resultSets"][0]["rowSet"][0].pop()
    with pytest.raises(ValueError):
        parse_players(players_raw)


# Criteria 5 to 7, 10
def test_schedule_times_and_dates(schedule_raw: Raw) -> None:
    games = parse_schedule(schedule_raw, SEASON)
    assert games
    for g in games:
        assert g.season == SEASON
        assert g.tipoff_utc.utcoffset() == timedelta(0)
        assert g.game_date == g.tipoff_utc.astimezone(ZoneInfo("America/New_York")).date()


def test_schedule_status_mapping(schedule_raw: Raw) -> None:
    games = {g.game_id: g for g in parse_schedule(schedule_raw, SEASON)}
    assert len(games) == len(parse_schedule(schedule_raw, SEASON))
    assert games[POSTPONED_GAME_ID].status is GameStatus.POSTPONED
    seen = set()
    for entry in raw_entries(schedule_raw):
        game = games.get(entry["gameId"])
        if game is None or entry["gameId"] == POSTPONED_GAME_ID:
            continue
        expected = {1: GameStatus.SCHEDULED, 3: GameStatus.FINAL}.get(entry["gameStatus"])
        if expected is not None:
            assert game.status is expected
            seen.add(expected)
    assert seen == {GameStatus.SCHEDULED, GameStatus.FINAL}


def test_schedule_in_progress_status(schedule_raw: Raw) -> None:
    entry = next(g for g in raw_entries(schedule_raw) if g["gameId"] == "0022600327")
    entry["postponedStatus"] = "N"
    entry["gameStatus"] = 2
    games = {g.game_id: g for g in parse_schedule(schedule_raw, SEASON)}
    assert games["0022600327"].status is GameStatus.IN_PROGRESS


def test_schedule_game_values_and_back_to_back(schedule_raw: Raw) -> None:
    games = parse_schedule(schedule_raw, SEASON)
    entry = next(g for g in raw_entries(schedule_raw) if g["gameId"].startswith("002"))
    game = next(g for g in games if g.game_id == entry["gameId"])
    assert game.home_team_id == entry["homeTeam"]["teamId"]
    assert game.away_team_id == entry["awayTeam"]["teamId"]
    assert game.tipoff_utc.isoformat() == entry["gameDateTimeUTC"].replace("Z", "+00:00")
    den_dates = sorted({g.game_date for g in games if DEN in (g.home_team_id, g.away_team_id)})
    assert any(b - a == timedelta(days=1) for a, b in zip(den_dates, den_dates[1:], strict=False))


def test_schedule_only_regular_season_with_teams(schedule_raw: Raw) -> None:
    games = parse_schedule(schedule_raw, SEASON)
    assert all(g.game_id.startswith("002") for g in games)
    assert all(g.home_team_id and g.away_team_id for g in games)
    # The fixture holds real placeholders: a 002 Cup knockout and the 006 final with no teams.
    ids = {e["gameId"] for e in raw_entries(schedule_raw)}
    assert {"0022601229", "0062600001"} <= ids
    assert not ids & {g.game_id for g in games if g.game_id in ("0022601229", "0062600001")}


def extended(schedule_raw: Raw) -> Raw:
    raw = copy.deepcopy(schedule_raw)
    template = next(g for g in raw_entries(raw) if g["gameId"].startswith("002"))
    extra: list[Raw] = []
    for i, prefix in enumerate(("001", "004", "005", "006")):
        e = copy.deepcopy(template)
        e["gameId"] = f"{prefix}2600{900 + i}"
        extra.append(e)
    away0 = copy.deepcopy(template)
    away0["gameId"] = "0022609001"
    away0["awayTeam"]["teamId"] = 0
    extra.append(away0)
    no_home = copy.deepcopy(template)
    no_home["gameId"] = "0022609002"
    del no_home["homeTeam"]["teamId"]
    extra.append(no_home)
    raw["leagueSchedule"]["gameDates"][0]["games"].extend(extra)
    return raw


# Criteria 8 and 9
def test_schedule_drops_other_season_types_and_placeholders(
    schedule_raw: Raw, caplog: pytest.LogCaptureFixture
) -> None:
    assert REGULAR_SEASON_GAME_ID_PREFIX == "002"
    with caplog.at_level(logging.DEBUG):
        result = parse_schedule(extended(schedule_raw), SEASON)
    assert result == parse_schedule(schedule_raw, SEASON)
    assert caplog.records == []


def test_schedule_null_game_id_is_malformed(schedule_raw: Raw) -> None:
    next(g for g in raw_entries(schedule_raw) if g["gameId"].startswith("002"))["gameId"] = None
    with pytest.raises(TypeError):
        parse_schedule(schedule_raw, SEASON)


def test_schedule_bad_tip_time_and_status(schedule_raw: Raw) -> None:
    entries = [g for g in raw_entries(schedule_raw) if g["gameId"].startswith("002")]
    bad_time = copy.deepcopy(schedule_raw)
    next(g for g in raw_entries(bad_time) if g["gameId"] == entries[0]["gameId"])[
        "gameDateTimeUTC"
    ] = "2026-11-20T23:00:00"
    with pytest.raises(ValueError):
        parse_schedule(bad_time, SEASON)
    bad_status = copy.deepcopy(schedule_raw)
    next(g for g in raw_entries(bad_status) if g["gameId"] == entries[0]["gameId"])[
        "gameStatus"
    ] = 9
    with pytest.raises(KeyError):
        parse_schedule(bad_status, SEASON)
    null_time = copy.deepcopy(schedule_raw)
    next(g for g in raw_entries(null_time) if g["gameId"] == entries[0]["gameId"])[
        "gameDateTimeUTC"
    ] = None
    with pytest.raises(TypeError):
        parse_schedule(null_time, SEASON)


# Criteria 11 and 12
def test_get_season_schedule_uses_fetch_then_parse(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw
) -> None:
    fake = FakeEndpoint(schedule_raw)
    provider, _ = provider_with(monkeypatch, schedule=fake)
    assert provider.get_season_schedule(SEASON) == parse_schedule(schedule_raw, SEASON)
    assert fake.calls == [{"season": SEASON, "timeout": 30.0}]


def test_get_players_uses_fetch_then_parse(
    monkeypatch: pytest.MonkeyPatch, players_raw: Raw
) -> None:
    fake = FakeEndpoint(players_raw)
    provider, _ = provider_with(monkeypatch, players=fake)
    assert provider.get_players(SEASON) == parse_players(players_raw)
    assert fake.calls == [{"is_only_current_season": 1, "season": SEASON, "timeout": 30.0}]


# Criteria 13 and 14
def test_retries_then_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeEndpoint(errors=[requests.exceptions.Timeout() for _ in range(4)])
    provider, sleeps = provider_with(monkeypatch, schedule=fake)
    with pytest.raises(ProviderError) as info:
        provider.get_season_schedule(SEASON)
    assert len(fake.calls) == 4
    assert sleeps.calls == [2.0, 4.0, 8.0]
    assert isinstance(info.value.__cause__, requests.exceptions.Timeout)


def test_retry_then_success(monkeypatch: pytest.MonkeyPatch, players_raw: Raw) -> None:
    fake = FakeEndpoint(players_raw, errors=[requests.exceptions.ConnectionError()])
    provider, sleeps = provider_with(monkeypatch, players=fake)
    assert provider.get_players(SEASON) == parse_players(players_raw)
    assert sleeps.calls == [2.0]


def test_json_decode_error_is_retried(monkeypatch: pytest.MonkeyPatch, players_raw: Raw) -> None:
    fake = FakeEndpoint(players_raw, errors=[json.JSONDecodeError("bad", "", 0)])
    provider, sleeps = provider_with(monkeypatch, players=fake)
    provider.get_players(SEASON)
    assert sleeps.calls == [2.0]


# Criteria 15 and 16
def test_request_spacing(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw, players_raw: Raw
) -> None:
    provider, sleeps = provider_with(
        monkeypatch, schedule=FakeEndpoint(schedule_raw), players=FakeEndpoint(players_raw)
    )
    provider.get_season_schedule(SEASON)
    assert sleeps.calls == []
    provider.get_players(SEASON)
    assert 0.6 < sum(sleeps.calls) <= 0.7


def test_teams_are_not_a_network_fetch(monkeypatch: pytest.MonkeyPatch, players_raw: Raw) -> None:
    provider, sleeps = provider_with(monkeypatch, players=FakeEndpoint(players_raw))
    provider.get_teams()
    provider.get_teams()
    provider.get_players(SEASON)
    assert sleeps.calls == []


# Criterion 17
def test_provider_source_has_no_pandas() -> None:
    source = Path(mod.__file__).read_text()
    for banned in ("get_data_frames", "get_data_frame", "pandas"):
        assert banned not in source


# Criteria 18 to 22
def test_empty_schedule_response_is_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeEndpoint({})
    provider, sleeps = provider_with(monkeypatch, schedule=fake)
    with pytest.raises(ProviderError, match="^get_season_schedule: malformed response: ") as info:
        provider.get_season_schedule(SEASON)
    assert isinstance(info.value.__cause__, KeyError)
    assert len(fake.calls) == 1
    assert sleeps.calls == []


def test_players_missing_header_or_null_id_is_malformed(
    monkeypatch: pytest.MonkeyPatch, players_raw: Raw
) -> None:
    no_team = copy.deepcopy(players_raw)
    result_set = no_team["resultSets"][0]
    col = result_set["headers"].index("TEAM_ID")
    del result_set["headers"][col]
    for row in result_set["rowSet"]:
        del row[col]
    null_id = copy.deepcopy(players_raw)
    null_id["resultSets"][0]["rowSet"][3][0] = None
    for body in (no_team, null_id):
        fake = FakeEndpoint(body)
        provider, sleeps = provider_with(monkeypatch, players=fake)
        with pytest.raises(ProviderError, match="^get_players: malformed response: ") as info:
            provider.get_players(SEASON)
        assert isinstance(info.value.__cause__, (KeyError, IndexError, TypeError, ValueError))
        assert len(fake.calls) == 1
        assert sleeps.calls == []


def test_null_game_id_is_malformed(monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw) -> None:
    next(g for g in raw_entries(schedule_raw) if g["gameId"].startswith("002"))["gameId"] = None
    fake = FakeEndpoint(schedule_raw)
    provider, _ = provider_with(monkeypatch, schedule=fake)
    with pytest.raises(ProviderError, match="malformed response") as info:
        provider.get_season_schedule(SEASON)
    assert isinstance(info.value.__cause__, (KeyError, IndexError, TypeError, ValueError))
    assert len(fake.calls) == 1


def test_get_teams_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = NbaApiStatsProvider(sleep=Sleeps())
    monkeypatch.setattr(provider, "fetch_teams", lambda: [{}])
    with pytest.raises(ProviderError, match="^get_teams: malformed response: ") as info:
        provider.get_teams()
    assert isinstance(info.value.__cause__, KeyError)


def test_get_teams_returns_teams() -> None:
    assert len(NbaApiStatsProvider().get_teams()) == 30


def test_empty_players_row_list(monkeypatch: pytest.MonkeyPatch, players_raw: Raw) -> None:
    players_raw["resultSets"][0]["rowSet"] = []
    provider, _ = provider_with(monkeypatch, players=FakeEndpoint(players_raw))
    assert provider.get_players(SEASON) == []


def test_fetch_schedule_returns_raw_dict(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw
) -> None:
    provider, _ = provider_with(monkeypatch, schedule=FakeEndpoint(schedule_raw))
    assert provider.fetch_schedule(SEASON) == schedule_raw


class FakeClock:
    """A monotonic clock that only moves when a fake sleep or a fake endpoint moves it."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.events: list[tuple[str, float]] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.events.append(("sleep", seconds))
        self.now += seconds


class TimedEndpoint(FakeEndpoint):
    """A FakeEndpoint whose every attempt takes ``duration`` fake seconds."""

    def __init__(
        self,
        clock: FakeClock,
        name: str,
        duration: float,
        body: Raw | None = None,
        errors: list[Exception] | None = None,
    ) -> None:
        super().__init__(body, errors)
        self.clock = clock
        self.name = name
        self.duration = duration

    def __call__(self, **kwargs: object) -> "TimedEndpoint":
        self.clock.events.append((self.name, 0.0))
        self.clock.now += self.duration
        super().__call__(**kwargs)
        return self


def timed_provider(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> NbaApiStatsProvider:
    monkeypatch.setattr(mod, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    return NbaApiStatsProvider(min_interval_s=0.7, sleep=clock.sleep)


# Spacing criterion 1
def test_spacing_after_a_failed_call_runs_from_its_last_attempt(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw
) -> None:
    clock = FakeClock()
    errors: list[Exception] = [requests.exceptions.ConnectionError() for _ in range(4)]
    players = TimedEndpoint(clock, "players", 1.0, errors=errors)
    schedule = TimedEndpoint(clock, "schedule", 0.0, body=schedule_raw)
    monkeypatch.setattr(mod, "CommonAllPlayers", players)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", schedule)
    provider = timed_provider(monkeypatch, clock)
    with pytest.raises(ProviderError):
        provider.get_players(SEASON)
    provider.get_season_schedule(SEASON)
    names = [name for name, _ in clock.events]
    sleeps = [seconds for name, seconds in clock.events if name == "sleep"]
    assert len(sleeps) == 4
    assert sleeps[:3] == [2.0, 4.0, 8.0]
    assert sleeps[3] == pytest.approx(0.7, abs=1e-9)
    assert names[-2:] == ["sleep", "schedule"]


# Spacing criterion 2
def test_spacing_is_measured_from_the_end_of_the_previous_call(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw, players_raw: Raw
) -> None:
    clock = FakeClock()
    monkeypatch.setattr(
        mod, "ScheduleLeagueV2", TimedEndpoint(clock, "schedule", 0.2, schedule_raw)
    )
    monkeypatch.setattr(mod, "CommonAllPlayers", TimedEndpoint(clock, "players", 0.2, players_raw))
    provider = timed_provider(monkeypatch, clock)
    provider.get_season_schedule(SEASON)
    provider.get_players(SEASON)
    sleeps = [seconds for name, seconds in clock.events if name == "sleep"]
    assert len(sleeps) == 1
    assert sleeps[0] == pytest.approx(0.7, abs=1e-9)


# Spacing criterion 3
def test_no_spacing_sleep_for_the_first_call_or_after_a_long_gap(
    monkeypatch: pytest.MonkeyPatch, schedule_raw: Raw, players_raw: Raw
) -> None:
    clock = FakeClock()
    monkeypatch.setattr(
        mod, "ScheduleLeagueV2", TimedEndpoint(clock, "schedule", 0.2, schedule_raw)
    )
    monkeypatch.setattr(mod, "CommonAllPlayers", TimedEndpoint(clock, "players", 0.2, players_raw))
    provider = timed_provider(monkeypatch, clock)
    provider.get_season_schedule(SEASON)
    assert [n for n, _ in clock.events] == ["schedule"]
    clock.now += 0.9
    provider.get_players(SEASON)
    assert [n for n, _ in clock.events] == ["schedule", "players"]


# parse_teams criterion 4
@pytest.mark.parametrize(
    ("field", "value"),
    [("abbreviation", None), ("full_name", None), ("abbreviation", 7)],
)
def test_parse_teams_rejects_a_non_string_name_or_abbreviation(field: str, value: object) -> None:
    raw = NbaApiStatsProvider().fetch_teams()
    raw[3] = {**raw[3], field: value}
    with pytest.raises(TypeError, match=field):
        parse_teams(raw)


# parse_teams criterion 5
def test_get_teams_null_full_name_is_malformed(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = NbaApiStatsProvider(sleep=Sleeps())
    raw = provider.fetch_teams()
    raw[0] = {**raw[0], "full_name": None}
    monkeypatch.setattr(provider, "fetch_teams", lambda: raw)
    with pytest.raises(ProviderError, match="^get_teams: malformed response: ") as info:
        provider.get_teams()
    assert type(info.value.__cause__) is TypeError


# parse_teams criterion 6
def test_parse_teams_values_and_order_match_the_static_list() -> None:
    raw = NbaApiStatsProvider().fetch_teams()
    teams = parse_teams(raw)
    assert teams == [
        Team(team_id=t["id"], abbr=t["abbreviation"], name=t["full_name"]) for t in raw
    ]
    assert len(teams) == 30
