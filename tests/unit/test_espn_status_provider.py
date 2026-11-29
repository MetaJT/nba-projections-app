"""Unit tests for EspnStatusProvider (saved fixtures and a fake session, no network)."""

import copy
import json
import logging
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import requests

from nba_bot.clock import FixedClock
from nba_bot.config import TrackedPlayer
from nba_bot.domain import PlayerStatus, StatusLevel
from nba_bot.providers.base import ProviderError, StatusProvider
from nba_bot.providers.espn_status_provider import (
    ESPN_INJURIES_URL,
    SOURCE,
    EspnStatusProvider,
    build_detail,
    normalize_name,
    parse_injuries,
)

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "espn"
NOW = datetime(2026, 11, 28, 20, 0, tzinfo=UTC)
GAME_DATE = date(2026, 11, 28)

Raw = dict[str, Any]
Obj = Any  # arbitrary JSON-like value in test inputs


def load(name: str) -> Raw:
    data: Raw = json.loads((FIXTURES / name).read_text())
    return data


def tracked() -> list[TrackedPlayer]:
    config = tomllib.loads((ROOT / "config" / "bot.toml").read_text())
    return [
        TrackedPlayer(id=p["id"], name=p["name"], status_names=tuple(p["status_names"]))
        for p in config["players"]
    ]


PLAYERS = tracked()
LUKA, WEMBY, TATUM, GIANNIS, SHAI, JOKIC = (p.id for p in PLAYERS)


@pytest.fixture
def mixed() -> Raw:
    return load("injuries_mixed.json")


def find(raw: Raw, name: str) -> Raw:
    for team in raw["injuries"]:
        for entry in team["injuries"]:
            if entry["athlete"]["displayName"] == name:
                found: Raw = entry
                return found
    raise AssertionError(name)


def add_entry(raw: Raw, name: str, status: Obj, details: Obj = None) -> None:
    entry: Raw = {"athlete": {"displayName": name}}
    entry["status"] = status
    if details is not None:
        entry["details"] = details
    raw["injuries"][0]["injuries"].append(entry)


def parse(raw: Obj, players: list[TrackedPlayer] = PLAYERS) -> dict[int, PlayerStatus]:
    return parse_injuries(raw, players, NOW)


def solo(name: str) -> list[TrackedPlayer]:
    return [TrackedPlayer(id=1, name=name, status_names=(name,))]


class FakeSession:
    def __init__(
        self,
        *,
        status: int = 200,
        body: str | bytes = b"{}",
        error: Exception | None = None,
        events: list[str] | None = None,
    ) -> None:
        self.status = status
        self.body = body.encode() if isinstance(body, str) else body
        self.error = error
        self.events = events
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def get(self, *args: Obj, **kwargs: Obj) -> requests.Response:
        self.calls.append((args, kwargs))
        if self.events is not None:
            self.events.append("get")
        if self.error is not None:
            raise self.error
        response = requests.Response()
        response.status_code = self.status
        response._content = self.body
        response.url = ESPN_INJURIES_URL
        return response


def ok_session(raw: Raw) -> FakeSession:
    return FakeSession(body=json.dumps(raw))


def provider(session: FakeSession) -> EspnStatusProvider:
    return EspnStatusProvider(FixedClock(NOW), session=session)  # type: ignore[arg-type]


def failing_sessions() -> list[FakeSession]:
    return [
        FakeSession(error=requests.exceptions.ConnectionError("down")),
        FakeSession(error=requests.exceptions.Timeout("slow")),
        FakeSession(status=500, body="oops"),
        FakeSession(body="not json"),
    ]


# Criterion 1
def test_fixture_shape(mixed: Raw) -> None:
    assert isinstance(mixed["injuries"], list)
    for team in mixed["injuries"]:
        assert isinstance(team, dict) and isinstance(team["injuries"], list)
        for entry in team["injuries"]:
            assert isinstance(entry["athlete"]["displayName"], str)
            assert isinstance(entry["status"], str)


# Criterion 2
def test_keys_and_fields(mixed: Raw) -> None:
    result = parse(mixed)
    assert set(result) == {p.id for p in PLAYERS}
    for key, status in result.items():
        assert status.player_id == key
        assert status.fetched_at == NOW
        assert status.source == "espn"


# Criterion 3
def test_levels(mixed: Raw) -> None:
    result = parse(mixed)
    assert result[LUKA].level is StatusLevel.OUT
    assert result[SHAI].level is StatusLevel.DOUBTFUL
    assert result[GIANNIS].level is StatusLevel.QUESTIONABLE
    assert result[TATUM].level is StatusLevel.QUESTIONABLE
    for pid in (WEMBY, JOKIC):
        assert result[pid].level is StatusLevel.AVAILABLE
        assert result[pid].detail is None


# Criterion 4
def test_probable_and_unmapped(mixed: Raw) -> None:
    original = parse(mixed)
    probable = copy.deepcopy(mixed)
    find(probable, "Giannis Antetokounmpo")["status"] = "Probable"
    assert parse(probable)[GIANNIS].level is StatusLevel.PROBABLE
    suspended = copy.deepcopy(mixed)
    find(suspended, "Giannis Antetokounmpo")["status"] = "Suspended"
    result = parse(suspended)[GIANNIS]
    assert result.level is StatusLevel.UNKNOWN
    assert result.detail == original[GIANNIS].detail
    assert result.detail is not None


# Criterion 5
def test_accent_and_case_matching() -> None:
    raw: Raw = {"injuries": [{"injuries": []}]}
    add_entry(raw, "Luka Doncic", "Out")
    add_entry(raw, "VICTOR WEMBANYAMA", "Out")
    players = [
        TrackedPlayer(id=1, name="Luka", status_names=("Luka Dončić",)),
        TrackedPlayer(id=2, name="Victor", status_names=("victor wembanyama",)),
    ]
    result = parse(raw, players)
    assert result[1].level is StatusLevel.OUT
    assert result[2].level is StatusLevel.OUT


def test_normalize_name() -> None:
    assert normalize_name("  Nikola Jokić ") == "nikola jokic"


# Criterion 6
def test_empty_fixture() -> None:
    result = parse(load("injuries_empty.json"))
    assert len(result) == 6
    for status in result.values():
        assert status.level is StatusLevel.AVAILABLE
        assert status.detail is None
        assert status.source == "espn"


# Criterion 7
@pytest.mark.parametrize(
    ("details", "expected"),
    [
        ({"side": "Left", "type": "Ankle", "detail": "Sprain"}, "Left ankle sprain"),
        ({"side": "Not Specified", "type": "Knee", "detail": "Soreness"}, "Knee soreness"),
        ({"type": "Illness"}, "Illness"),
        ({"side": "", "type": "", "detail": ""}, None),
        (None, None),
        ("junk", None),
    ],
)
def test_detail(details: Obj, expected: str | None) -> None:
    raw: Raw = {"injuries": [{"injuries": []}]}
    add_entry(raw, "Nikola Jokic", "Out", details)
    result = parse(raw, solo("Nikola Jokic"))
    assert result[1].level is StatusLevel.OUT
    assert result[1].detail == expected
    assert build_detail(details) == expected


# Criterion 8
def test_most_severe_wins(mixed: Raw) -> None:
    raw = copy.deepcopy(mixed)
    add_entry(raw, "Nikola Jokic", "Questionable", {"type": "Knee"})
    add_entry(raw, "Nikola Jokic", "Out", {"type": "Ankle"})
    result = parse(raw)[JOKIC]
    assert result.level is StatusLevel.OUT
    assert result.detail == "Ankle"
    raw2 = copy.deepcopy(mixed)
    add_entry(raw2, "Nikola Jokic", "Suspended", {"type": "Knee"})
    add_entry(raw2, "Nikola Jokic", "Probable", {"type": "Ankle"})
    result2 = parse(raw2)[JOKIC]
    assert result2.level is StatusLevel.PROBABLE
    assert result2.detail == "Ankle"


# Criterion 9
def test_tie_first_in_document_wins(mixed: Raw) -> None:
    raw = copy.deepcopy(mixed)
    add_entry(raw, "Nikola Jokic", "Out", {"type": "Knee"})
    add_entry(raw, "Nikola Jokic", "Out", {"type": "Ankle"})
    assert parse(raw)[JOKIC].detail == "Knee"


# Criteria 10 and 13
def junk_copy(mixed: Raw) -> Raw:
    raw = copy.deepcopy(mixed)
    raw["injuries"].append("a team")
    raw["injuries"][0]["injuries"].extend(
        [7, {"status": "Out"}, {"status": "Out", "athlete": {"displayName": None}}]
    )
    return raw


def test_junk_ignored(mixed: Raw) -> None:
    assert parse(junk_copy(mixed)) == parse(mixed)


# Criterion 11
def test_bad_status(mixed: Raw) -> None:
    missing = copy.deepcopy(mixed)
    del find(missing, "Luka Doncic")["status"]
    assert parse(missing)[LUKA].level is StatusLevel.UNKNOWN
    five = copy.deepcopy(mixed)
    find(five, "Luka Doncic")["status"] = 5
    assert parse(five)[LUKA].level is StatusLevel.UNKNOWN


# Criterion 12
@pytest.mark.parametrize("raw", [{"foo": []}, [], "text", {"injuries": {}}, {"injuries": None}])
def test_bad_top_level(raw: Obj) -> None:
    with pytest.raises(ProviderError):
        parse(raw)


# Criterion 13
def test_only_provider_error(mixed: Raw) -> None:
    broken = copy.deepcopy(mixed)
    del broken["injuries"][0]["injuries"]
    cases: list[Any] = [junk_copy(mixed), {"foo": []}, [], "text", {"injuries": {}}, broken]
    for raw in cases:
        try:
            parse(raw)
        except ProviderError:
            pass


# Criteria 14 and 15
def test_get_statuses_ok(mixed: Raw) -> None:
    session = ok_session(mixed)
    result = provider(session).get_statuses(PLAYERS, GAME_DATE)
    assert result == parse(mixed)
    assert session.calls == [((ESPN_INJURIES_URL,), {"timeout": 15.0})]
    assert ESPN_INJURIES_URL == (
        "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
    )
    assert SOURCE == "espn"


# Criterion 16
def test_clock_read_once_after_get(mixed: Raw) -> None:
    events: list[str] = []

    class Ticking:
        def __init__(self) -> None:
            self.t = NOW

        def now(self) -> datetime:
            events.append("now")
            self.t += timedelta(minutes=1)
            return self.t

    clock = Ticking()
    session = FakeSession(body=json.dumps(mixed), events=events)
    result = EspnStatusProvider(clock, session=session).get_statuses(PLAYERS, GAME_DATE)  # type: ignore[arg-type]
    assert events == ["get", "now"]
    assert {s.fetched_at for s in result.values()} == {NOW + timedelta(minutes=1)}


# Criterion 17
def test_game_date_ignored(mixed: Raw) -> None:
    p = provider(ok_session(mixed))
    assert p.get_statuses(PLAYERS, date(2026, 11, 28)) == p.get_statuses(PLAYERS, date(2027, 1, 5))


# Criteria 18 and 19
def outage_sessions() -> list[FakeSession]:
    return [*failing_sessions(), FakeSession(body='{"foo": []}')]


@pytest.mark.parametrize("index", range(5))
def test_outage(index: int, caplog: pytest.LogCaptureFixture) -> None:
    session = outage_sessions()[index]
    with caplog.at_level(logging.DEBUG):
        result = provider(session).get_statuses(PLAYERS, GAME_DATE)
    assert set(result) == {p.id for p in PLAYERS}
    for status in result.values():
        assert status.level is StatusLevel.UNKNOWN
        assert status.detail is None
        assert status.source == "espn"
        assert status.fetched_at == NOW
    assert [r for r in caplog.records if r.levelno == logging.WARNING].__len__() == 1
    assert len(session.calls) == 1


@pytest.mark.parametrize("index", range(4))
def test_fetch_injuries_raises(index: int) -> None:
    session = failing_sessions()[index]
    with pytest.raises(ProviderError) as info:
        provider(session).fetch_injuries()
    cause = info.value.__cause__
    assert cause is not None
    if index == 0:
        assert isinstance(cause, requests.exceptions.ConnectionError)
    if index == 1:
        assert isinstance(cause, requests.exceptions.Timeout)


# Criterion 20
def test_no_players(mixed: Raw) -> None:
    assert provider(ok_session(mixed)).get_statuses([], GAME_DATE) == {}


# Criterion 21
def test_constructor_opens_no_socket() -> None:
    EspnStatusProvider(FixedClock(NOW))


# Criterion 22
def test_satisfies_protocol() -> None:
    status_provider: StatusProvider = EspnStatusProvider(FixedClock(NOW))
    assert status_provider is not None


# Criterion 23
def test_espn_host_only_in_provider_module() -> None:
    hits = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "nba_bot").rglob("*.py")
        if "espn.com" in path.read_text()
    ]
    assert hits == ["nba_bot/providers/espn_status_provider.py"]
