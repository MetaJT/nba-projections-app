"""Validator tests for cleanup ticket projection-data/02.

Request spacing from the end of the last call, typed `parse_teams`, readable probe failures.
Each test names the acceptance criterion it checks (c1 to c9; criterion 10 is the CI gates).
Fixtures only: no network, no real sleeping, no real clock.
"""

from __future__ import annotations

import json
import types
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import requests

import nba_bot.cli as cli_mod
import nba_bot.providers.nba_api_provider as mod
from nba_bot.cli import main
from nba_bot.clock import SystemClock
from nba_bot.domain import Team
from nba_bot.providers.base import ProviderError
from nba_bot.providers.espn_status_provider import EspnStatusProvider
from nba_bot.providers.nba_api_provider import NbaApiStatsProvider, parse_teams

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures"
SEASON = "2026-27"
Event = tuple[str, object]


def load(rel: str) -> dict[str, Any]:
    body: dict[str, Any] = json.loads((FIX / rel).read_text(encoding="utf-8"))
    return body


# ---- spacing harness: a fake clock that the fake sleep advances ----


class World:
    """A fake clock, an event log, and fake endpoints that take fake time per attempt."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1000.0
        self.events: list[Event] = []
        # Replace the provider module's `time` so the real time module is untouched.
        monkeypatch.setattr(mod, "time", types.SimpleNamespace(monotonic=lambda: self.now))
        self.monkeypatch = monkeypatch

    def sleep(self, seconds: float) -> None:
        self.events.append(("sleep", seconds))
        self.now += seconds

    def provider(self, min_interval_s: float = 0.7) -> NbaApiStatsProvider:
        return NbaApiStatsProvider(min_interval_s=min_interval_s, sleep=self.sleep)

    def endpoint(
        self,
        attr: str,
        duration: float,
        payload: object = None,
        error: Callable[[], BaseException] | None = None,
    ) -> None:
        world = self

        class Fake:
            def __init__(self, **kwargs: object) -> None:
                world.events.append(("construct", attr))
                world.now += duration
                if error is not None:
                    raise error()

            def get_dict(self) -> object:
                return payload

        self.monkeypatch.setattr(mod, attr, Fake)

    def spacing_sleeps_after(self, index: int) -> list[float]:
        return [float(s) for kind, s in self.events[index:] if kind == "sleep"]  # type: ignore[arg-type]


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


# ---- Spacing ----


def test_c1_spacing_measured_from_end_of_a_failed_retried_call(world: World) -> None:
    """Criterion 1: after a call that retried and failed, the next call waits 0.7 s first."""
    world.endpoint(
        "CommonAllPlayers", 1.0, error=lambda: requests.exceptions.ConnectionError("down")
    )
    world.endpoint("ScheduleLeagueV2", 1.0, payload=load("nba_api/schedule_league_v2.json"))
    p = world.provider()
    with pytest.raises(ProviderError):
        p.get_players(SEASON)
    last_players_attempt = max(
        i for i, e in enumerate(world.events) if e == ("construct", "CommonAllPlayers")
    )
    # The failing call retried: more than one attempt, with backoff sleeps between them.
    assert sum(1 for e in world.events if e == ("construct", "CommonAllPlayers")) > 1
    p.get_season_schedule(SEASON)
    tail = world.events[last_players_attempt + 1 :]
    assert [kind for kind, _ in tail] == ["sleep", "construct"]
    assert tail[1] == ("construct", "ScheduleLeagueV2")
    assert tail[0][0] == "sleep"
    assert abs(float(tail[0][1]) - 0.7) < 1e-9  # type: ignore[arg-type]


def test_c2_spacing_measured_from_end_of_schedule_call_not_its_start(world: World) -> None:
    """Criterion 2: with 0.2 s calls the gap is 0.7 (from the end), not 0.5 (from the start)."""
    world.endpoint("ScheduleLeagueV2", 0.2, payload=load("nba_api/schedule_league_v2.json"))
    world.endpoint("CommonAllPlayers", 0.2, payload=load("nba_api/common_all_players.json"))
    p = world.provider()
    p.get_season_schedule(SEASON)
    p.get_players(SEASON)
    sleeps = [e for e in world.events if e[0] == "sleep"]
    assert len(sleeps) == 1
    assert abs(float(sleeps[0][1]) - 0.7) < 1e-9  # type: ignore[arg-type]
    # the sleep sits between the two calls
    assert [e for e in world.events] == [
        ("construct", "ScheduleLeagueV2"),
        sleeps[0],
        ("construct", "CommonAllPlayers"),
    ]


def test_c3a_first_fetch_call_of_a_provider_never_sleeps_for_spacing(world: World) -> None:
    """Criterion 3 (first call): no spacing sleep before the first fetch call of its life."""
    world.endpoint("ScheduleLeagueV2", 0.2, payload=load("nba_api/schedule_league_v2.json"))
    world.provider().get_season_schedule(SEASON)
    assert world.events == [("construct", "ScheduleLeagueV2")]


def test_c3b_no_spacing_sleep_when_gap_between_calls_already_exceeds_interval(
    world: World,
) -> None:
    """Criterion 3 (gap): 0.9 s between the end of one call and the start of the next."""
    world.endpoint("ScheduleLeagueV2", 0.2, payload=load("nba_api/schedule_league_v2.json"))
    world.endpoint("CommonAllPlayers", 0.2, payload=load("nba_api/common_all_players.json"))
    p = world.provider()
    p.get_season_schedule(SEASON)
    world.now += 0.9
    p.get_players(SEASON)
    assert world.events == [("construct", "ScheduleLeagueV2"), ("construct", "CommonAllPlayers")]


def test_c3c_partial_gap_sleeps_only_the_remainder(world: World) -> None:
    """Criterion 1 formula: a 0.3 s gap sleeps min_interval_s - 0.3 = 0.4 s."""
    world.endpoint("ScheduleLeagueV2", 0.2, payload=load("nba_api/schedule_league_v2.json"))
    world.endpoint("CommonAllPlayers", 0.2, payload=load("nba_api/common_all_players.json"))
    p = world.provider()
    p.get_season_schedule(SEASON)
    world.now += 0.3
    p.get_players(SEASON)
    sleeps = [float(s) for k, s in world.events if k == "sleep"]  # type: ignore[arg-type]
    assert len(sleeps) == 1
    assert abs(sleeps[0] - 0.4) < 1e-9


# ---- parse_teams ----


def static_teams() -> list[dict[str, Any]]:
    return [dict(t) for t in NbaApiStatsProvider().fetch_teams()]


@pytest.mark.parametrize(
    ("field", "value", "other"),
    [
        ("abbreviation", None, "full_name"),
        ("full_name", None, "abbreviation"),
        ("abbreviation", 7, "full_name"),
        ("full_name", 7, "abbreviation"),
    ],
)
def test_c4_parse_teams_non_str_field_raises_type_error_naming_it(
    field: str, value: object, other: str
) -> None:
    """Criterion 4: a None (or int) abbreviation or full_name is a TypeError naming the field."""
    raw = static_teams()
    raw[3][field] = value
    with pytest.raises(TypeError) as info:
        parse_teams(raw)
    assert field in str(info.value)
    assert other not in str(info.value)


def test_c5_get_teams_wraps_null_full_name_as_malformed_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Criterion 5: get_teams raises ProviderError 'malformed response' chained from TypeError."""
    raw = static_teams()
    raw[5]["full_name"] = None
    p = NbaApiStatsProvider()
    monkeypatch.setattr(p, "fetch_teams", lambda: raw)
    with pytest.raises(ProviderError) as info:
        p.get_teams()
    assert str(info.value).startswith("get_teams: malformed response:")
    assert isinstance(info.value.__cause__, TypeError)
    assert "full_name" in str(info.value.__cause__)


def test_c6_parse_teams_unmodified_list_returns_30_same_teams_in_order() -> None:
    """Criterion 6: the unmodified static list gives 30 Team records, same ids/abbrs/names/order."""
    raw = static_teams()
    out = parse_teams(raw)
    assert len(out) == 30
    assert out == [Team(team_id=t["id"], abbr=t["abbreviation"], name=t["full_name"]) for t in raw]
    assert all(isinstance(t.abbr, str) and isinstance(t.name, str) for t in out)
    assert "None" not in {t.abbr for t in out} | {t.name for t in out}
    assert len({t.team_id for t in out}) == 30


# ---- Probe ----


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every fetch method faked from saved fixtures, as in tests/unit/test_cli_probe.py."""
    monkeypatch.chdir(ROOT)
    for name in ("BOT_CONFIG_PATH", "BOT_DB_PATH", "DISCORD_WEBHOOK_URL"):
        monkeypatch.delenv(name, raising=False)

    def fake(result: object) -> Callable[..., object]:
        return lambda self, *args: result

    for attr, rel in [
        ("fetch_schedule", "nba_api/schedule_league_v2.json"),
        ("fetch_players", "nba_api/common_all_players.json"),
        ("fetch_player_game_logs", "nba_api/league_game_log_players.json"),
    ]:
        monkeypatch.setattr(NbaApiStatsProvider, attr, fake(load(rel)))
    pair = (
        load("nba_api/league_dash_team_stats_advanced.json"),
        load("nba_api/league_dash_team_stats_opponent_per100.json"),
    )
    monkeypatch.setattr(NbaApiStatsProvider, "fetch_team_stats", fake(pair))
    monkeypatch.setattr(
        EspnStatusProvider, "fetch_injuries", fake(load("espn/injuries_mixed.json"))
    )
    monkeypatch.setattr(
        NbaApiStatsProvider,
        "fetch_player_positions",
        lambda self, season: load(
            "nba_api/player_index_2023-24.json"
            if season == "2023-24"
            else "nba_api/player_index.json"
        ),
    )
    monkeypatch.setattr(
        SystemClock, "now", lambda self: datetime.fromisoformat("2026-11-28T18:00:00+00:00")
    )


def raising(exc: BaseException) -> Callable[..., object]:
    def _f(*args: object, **kwargs: object) -> object:
        raise exc

    return _f


def test_c7_probe_names_type_of_non_provider_error(
    probe: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 7: a KeyError from parse_players prints 'KeyError: 'TEAM_ID'' and returns 1."""
    monkeypatch.setattr(cli_mod, "parse_players", raising(KeyError("TEAM_ID")))
    assert main(["probe"]) == 1
    assert capsys.readouterr().err == "probe failed: get_players: KeyError: 'TEAM_ID'\n"


def test_c8_probe_provider_error_line_has_no_type_name(
    probe: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 8: a ProviderError prints 'probe failed: <method>: <message>' only."""
    monkeypatch.setattr(
        NbaApiStatsProvider, "fetch_player_game_logs", raising(ProviderError("down"))
    )
    assert main(["probe"]) == 1
    assert capsys.readouterr().err == "probe failed: get_player_game_logs: down\n"


def test_c9a_probe_provider_error_newlines_become_single_spaces(
    probe: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 9 (ProviderError): \\n, \\r\\n become one space each; one stderr line."""
    monkeypatch.setattr(
        EspnStatusProvider, "fetch_injuries", raising(ProviderError("espn\ndown\r\nagain"))
    )
    assert main(["probe"]) == 1
    assert capsys.readouterr().err == "probe failed: get_statuses: espn down again\n"


def test_c9b_probe_other_error_newlines_become_single_spaces(
    probe: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 9 (non-provider error): ValueError('bad\\ndate') prints on one line."""
    monkeypatch.setattr(cli_mod, "parse_schedule", raising(ValueError("bad\ndate")))
    assert main(["probe"]) == 1
    assert capsys.readouterr().err == "probe failed: get_season_schedule: ValueError: bad date\n"


def test_c9c_probe_lone_carriage_return_becomes_one_space(
    probe: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 9 (\\r alone): a lone carriage return is replaced by one space."""
    monkeypatch.setattr(cli_mod, "parse_schedule", raising(ValueError("a\rb\r\nc\nd")))
    assert main(["probe"]) == 1
    assert capsys.readouterr().err == "probe failed: get_season_schedule: ValueError: a b c d\n"
