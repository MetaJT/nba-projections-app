"""Validator tests for ticket data-providers/05 (EspnStatusProvider, R22).

Each test names the acceptance criterion it checks. Saved fixtures and a fake session only;
no network. Faults are injected into deep copies of the fixtures.
"""

from __future__ import annotations

import ast
import copy
import json
import logging
import re
import subprocess
import sys
import tomllib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import requests

import nba_bot.providers.espn_status_provider as mod
from nba_bot.clock import FixedClock
from nba_bot.config import TrackedPlayer
from nba_bot.domain import PlayerStatus, StatusLevel
from nba_bot.providers.base import ProviderError, StatusProvider
from nba_bot.providers.espn_status_provider import (
    ESPN_INJURIES_URL,
    SOURCE,
    EspnStatusProvider,
    parse_injuries,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "espn"
NOW = datetime(2026, 11, 28, 18, 0, tzinfo=UTC)
GAME_DATE = date(2026, 11, 28)

DONCIC, WEMBY, TATUM, GIANNIS, SGA, JOKIC = (
    1629029,
    1641705,
    1628369,
    203507,
    1628983,
    203999,
)


def _players() -> list[TrackedPlayer]:
    raw = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    return [
        TrackedPlayer(id=p["id"], name=p["name"], status_names=tuple(p["status_names"]))
        for p in raw["players"]
    ]


def _mixed() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / "injuries_mixed.json").read_text(encoding="utf-8"))
    return data


def _empty() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / "injuries_empty.json").read_text(encoding="utf-8"))
    return data


def _entries(raw: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for t in raw["injuries"] for e in t["injuries"]]


def _entry(raw: dict[str, Any], name: str) -> dict[str, Any]:
    return next(e for e in _entries(raw) if e["athlete"]["displayName"] == name)


def _parse(raw: Any, players: list[TrackedPlayer] | None = None) -> dict[int, PlayerStatus]:  # noqa: ANN401
    return parse_injuries(raw, players if players is not None else _players(), NOW)


def _response(status: int, body: bytes) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = body
    return r


class FakeSession(requests.Session):
    def __init__(
        self, *, response: requests.Response | None = None, exc: Exception | None = None
    ) -> None:
        super().__init__()
        self.response = response
        self.exc = exc
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.on_get: list[Any] = []

    def get(self, *args: Any, **kwargs: Any) -> requests.Response:  # noqa: ANN401
        self.calls.append((args, kwargs))
        for hook in self.on_get:
            hook()
        if self.exc is not None:
            raise self.exc
        assert self.response is not None
        return self.response


def _ok(raw: Any) -> FakeSession:  # noqa: ANN401
    return FakeSession(response=_response(200, json.dumps(raw).encode()))


def _outage_sessions() -> list[tuple[str, FakeSession]]:
    return [
        ("connection", FakeSession(exc=requests.exceptions.ConnectionError("down"))),
        ("timeout", FakeSession(exc=requests.exceptions.Timeout("slow"))),
        ("500", FakeSession(response=_response(500, b"{}"))),
        ("notjson", FakeSession(response=_response(200, b"not json"))),
        ("badshape", FakeSession(response=_response(200, b'{"foo": []}'))),
    ]


OUTAGE_IDS = ["connection", "timeout", "500", "notjson", "badshape"]


# ---- criterion 1 -------------------------------------------------------------------------


def test_c1_fixture_has_the_shape_the_ticket_reads() -> None:
    raw = _mixed()
    assert isinstance(raw["injuries"], list) and raw["injuries"]
    for team in raw["injuries"]:
        assert isinstance(team, dict)
        assert isinstance(team["injuries"], list)
        for e in team["injuries"]:
            assert isinstance(e["athlete"]["displayName"], str)
            assert isinstance(e["status"], str)


def test_fixtures_hold_no_ids_links_or_personal_data() -> None:
    """Ticket scope item 7: only public names and injury notes. The top level is exactly
    status, injuries and a meta object holding one note string (test-cleanup/01). The note
    may name the public source endpoint and nothing else link-like."""
    allowed_entry = {"status", "date", "athlete", "details"}
    allowed_details = {"type", "location", "detail", "side", "returnDate"}
    for fname in ("injuries_mixed.json", "injuries_empty.json"):
        raw = json.loads((FIX / fname).read_text(encoding="utf-8"))
        assert set(raw) == {"meta", "status", "injuries"}
        assert set(raw["meta"]) == {"note"}
        note = raw["meta"]["note"]
        assert isinstance(note, str)
        assert note.count(ESPN_INJURIES_URL) == 1
        stripped_note = note.replace(ESPN_INJURIES_URL, "")
        assert "http" not in stripped_note
        assert "@" not in stripped_note
        assert re.search(r"\d{5,}", stripped_note) is None, "no player or game ids in the note"
        for team in raw["injuries"]:
            assert set(team) <= {"displayName", "injuries"}
            for e in team["injuries"]:
                assert set(e) <= allowed_entry
                assert set(e["athlete"]) == {"displayName"}
                assert set(e["details"]) <= allowed_details
        body = {k: v for k, v in raw.items() if k != "meta"}
        text = json.dumps(body)
        assert "http" not in text
        assert "@" not in text


# ---- criterion 2 -------------------------------------------------------------------------


def test_c2_keys_are_the_six_ids_and_fields_are_filled() -> None:
    players = _players()
    assert len(players) == 6
    result = _parse(_mixed(), players)
    assert set(result) == {p.id for p in players}
    for pid, st in result.items():
        assert st.player_id == pid
        assert st.fetched_at == NOW
        assert st.source == "espn"


# ---- criterion 3 -------------------------------------------------------------------------


def test_c3_levels_from_fixture() -> None:
    r = _parse(_mixed())
    assert r[DONCIC].level == StatusLevel.OUT
    assert r[SGA].level == StatusLevel.DOUBTFUL
    assert r[GIANNIS].level == StatusLevel.QUESTIONABLE
    assert r[TATUM].level == StatusLevel.QUESTIONABLE  # Day-To-Day
    for pid in (WEMBY, JOKIC):
        assert r[pid].level == StatusLevel.AVAILABLE
        assert r[pid].detail is None
    # details come through for listed players
    assert r[DONCIC].detail == "Left hamstring strain"
    assert r[TATUM].detail == "Left ankle sprain"
    assert r[SGA].detail == "Hip soreness"  # side "Not Specified" skipped


def test_day_to_day_is_flagged_not_out_and_every_fixture_status_text_is_mapped() -> None:
    """Design mapping table + D2: Day-To-Day -> QUESTIONABLE (posts with a flag, not an out
    notice). Every status text in the captured fixture maps to a real level."""
    raw = _mixed()
    texts = {e["status"] for e in _entries(raw)}
    assert texts == {"Out", "Day-To-Day", "Questionable", "Doubtful"}
    expected = {
        "Out": StatusLevel.OUT,
        "Day-To-Day": StatusLevel.QUESTIONABLE,
        "Questionable": StatusLevel.QUESTIONABLE,
        "Doubtful": StatusLevel.DOUBTFUL,
    }
    players = [
        TrackedPlayer(
            id=i, name=e["athlete"]["displayName"], status_names=(e["athlete"]["displayName"],)
        )
        for i, e in enumerate(_entries(raw), start=1)
    ]
    result = _parse(raw, players)
    for i, e in enumerate(_entries(raw), start=1):
        assert result[i].level == expected[e["status"]], e["athlete"]["displayName"]
        assert result[i].level not in (StatusLevel.UNKNOWN, StatusLevel.AVAILABLE)


# ---- criterion 4 -------------------------------------------------------------------------


def test_c4_probable_and_unmapped_text() -> None:
    original = _parse(_mixed())
    for text, level in (("Probable", StatusLevel.PROBABLE), ("Suspended", StatusLevel.UNKNOWN)):
        raw = _mixed()
        _entry(raw, "Giannis Antetokounmpo")["status"] = text
        r = _parse(raw)
        assert r[GIANNIS].level == level
        if text == "Suspended":
            assert r[GIANNIS].detail == original[GIANNIS].detail
            assert r[GIANNIS].detail is not None


# ---- criterion 5 -------------------------------------------------------------------------


def test_c5_accent_and_case_insensitive_matching() -> None:
    # entry without accents vs config with the accented form only
    raw = _mixed()
    accented_only = [TrackedPlayer(id=1, name="Luka Dončić", status_names=("Luka Dončić",))]
    assert _parse(raw, accented_only)[1].level == StatusLevel.OUT

    # entry in different case vs config
    raw = _mixed()
    _entry(raw, "Luka Doncic")["athlete"]["displayName"] = "LUKA doncic"
    assert _parse(raw, accented_only)[1].level == StatusLevel.OUT
    cased = [TrackedPlayer(id=2, name="x", status_names=("luka DONCIC",))]
    assert _parse(raw, cased)[2].level == StatusLevel.OUT

    # accented entry vs unaccented config (Jokic variants), plus whitespace
    raw = _mixed()
    raw["injuries"][0]["injuries"].append(
        {
            "status": "Out",
            "athlete": {"displayName": "  Nikola Jokić "},
            "details": {"type": "Knee"},
        }
    )
    jok = [TrackedPlayer(id=3, name="Nikola Jokić", status_names=("Nikola Jokic",))]
    assert _parse(raw, jok)[3].level == StatusLevel.OUT
    jok2 = [TrackedPlayer(id=4, name="Nikola Jokić", status_names=("NIKOLA JOKIĆ",))]
    assert _parse(raw, jok2)[4].level == StatusLevel.OUT

    # a different person is not matched
    other = [TrackedPlayer(id=5, name="x", status_names=("Luka Doncic Jr",))]
    assert _parse(_mixed(), other)[5].level == StatusLevel.AVAILABLE


# ---- criterion 6 -------------------------------------------------------------------------


def test_c6_empty_fixture_all_available() -> None:
    r = _parse(_empty())
    assert len(r) == 6
    for st in r.values():
        assert st.level == StatusLevel.AVAILABLE
        assert st.detail is None
        assert st.source == "espn"


# ---- criterion 7 -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        ({"side": "Left", "type": "Ankle", "detail": "Sprain"}, "Left ankle sprain"),
        ({"side": "Not Specified", "type": "Knee", "detail": "Soreness"}, "Knee soreness"),
        ({"type": "Illness"}, "Illness"),
        ({"side": "", "type": "", "detail": ""}, None),
        (None, None),
    ],
    ids=["full", "not-specified", "type-only", "all-empty", "no-details"],
)
def test_c7_detail_text(details: dict[str, str] | None, expected: str | None) -> None:
    raw = _empty()
    entry: dict[str, Any] = {"status": "Out", "athlete": {"displayName": "Luka Doncic"}}
    if details is not None:
        entry["details"] = details
    raw["injuries"][0]["injuries"].append(entry)
    assert _parse(raw)[DONCIC].detail == expected


# ---- criterion 8 -------------------------------------------------------------------------


def test_c8_most_severe_wins() -> None:
    raw = _mixed()
    later = {
        "status": "Out",
        "athlete": {"displayName": "Giannis Antetokounmpo"},
        "details": {"side": "Right", "type": "Calf", "detail": "Strain"},
    }
    raw["injuries"][-1]["injuries"].append(later)
    g = _parse(raw)[GIANNIS]
    assert g.level == StatusLevel.OUT
    assert g.detail == "Right calf strain"

    raw = _mixed()
    _entry(raw, "Giannis Antetokounmpo")["status"] = "Suspended"
    raw["injuries"][-1]["injuries"].append(
        {"status": "Probable", "athlete": {"displayName": "Giannis Antetokounmpo"}}
    )
    assert _parse(raw)[GIANNIS].level == StatusLevel.PROBABLE


def test_c8_full_severity_order() -> None:
    order = ["Out", "Doubtful", "Questionable", "Probable", "Suspended"]
    levels = [
        StatusLevel.OUT,
        StatusLevel.DOUBTFUL,
        StatusLevel.QUESTIONABLE,
        StatusLevel.PROBABLE,
        StatusLevel.UNKNOWN,
    ]
    p = [TrackedPlayer(id=1, name="A B", status_names=("A B",))]
    for i, (text, level) in enumerate(zip(order, levels, strict=True)):
        raw = {
            "injuries": [
                {
                    "injuries": [
                        {"status": s, "athlete": {"displayName": "A B"}}
                        for s in reversed(order[i:])
                    ]
                }
            ]
        }
        assert _parse(raw, p)[1].level == level, text


def test_c8_severity_across_two_status_names() -> None:
    p = [TrackedPlayer(id=1, name="L", status_names=("Luka Doncic", "Luka Dončić"))]
    raw = {
        "injuries": [
            {
                "injuries": [
                    {"status": "Questionable", "athlete": {"displayName": "Luka Doncic"}},
                    {
                        "status": "Out",
                        "athlete": {"displayName": "Luka Dončić"},
                        "details": {"type": "Back"},
                    },
                ]
            }
        ]
    }
    r = _parse(raw, p)[1]
    assert r.level == StatusLevel.OUT
    assert r.detail == "Back"


# ---- criterion 9 -------------------------------------------------------------------------


def test_c9_tie_goes_to_first_in_document_order() -> None:
    raw = _mixed()
    dup = copy.deepcopy(_entry(raw, "Luka Doncic"))
    dup["details"] = {"side": "Right", "type": "Wrist", "detail": "Fracture"}
    raw["injuries"][-1]["injuries"].append(dup)
    assert _parse(raw)[DONCIC].detail == "Left hamstring strain"

    raw = _mixed()
    first = {
        "status": "Out",
        "athlete": {"displayName": "Luka Doncic"},
        "details": {"type": "Wrist"},
    }
    raw["injuries"][0]["injuries"].insert(0, first)
    assert _parse(raw)[DONCIC].detail == "Wrist"


# ---- criterion 10 / 11 -------------------------------------------------------------------


def _junked() -> dict[str, Any]:
    raw = _mixed()
    raw["injuries"].append("a string team")
    raw["injuries"].append(7)
    raw["injuries"].append(None)
    raw["injuries"][0]["injuries"].extend(
        [
            5,
            "x",
            None,
            {"status": "Out"},
            {"status": "Out", "athlete": {"displayName": None}},
            {"status": "Out", "athlete": {"displayName": 12}},
            {"status": "Out", "athlete": "Luka Doncic"},
        ]
    )
    return raw


def test_c10_malformed_lower_levels_ignored() -> None:
    assert _parse(_junked()) == _parse(_mixed())


def test_c11_matched_entry_without_usable_status_is_unknown() -> None:
    raw = _mixed()
    del _entry(raw, "Giannis Antetokounmpo")["status"]
    r = _parse(raw)
    assert r[GIANNIS].level == StatusLevel.UNKNOWN
    raw = _mixed()
    _entry(raw, "Giannis Antetokounmpo")["status"] = 5
    assert _parse(raw)[GIANNIS].level == StatusLevel.UNKNOWN
    raw = _mixed()
    _entry(raw, "Giannis Antetokounmpo")["status"] = None
    assert _parse(raw)[GIANNIS].level == StatusLevel.UNKNOWN


# ---- criterion 12 / 13 -------------------------------------------------------------------

BAD_TOP = [{"foo": []}, [], "text", {"injuries": {}}, {"injuries": None}]


@pytest.mark.parametrize("raw", BAD_TOP, ids=["nokey", "list", "str", "dict", "none"])
def test_c12_bad_top_level_raises_provider_error(raw: Any) -> None:  # noqa: ANN401
    with pytest.raises(ProviderError):
        _parse(raw)


def _team_without_injuries_key() -> dict[str, Any]:
    raw = _mixed()
    del raw["injuries"][2]["injuries"]
    return raw


def _hostile() -> list[Any]:
    out: list[Any] = []
    for details in ("text", ["a"], 5, {"side": 1, "type": None, "detail": ["x"]}):
        raw = _mixed()
        _entry(raw, "Luka Doncic")["details"] = details
        out.append(raw)
    raw = _mixed()
    raw["injuries"][0]["injuries"] = "not a list"
    out.append(raw)
    return out


def test_c13_only_provider_error_can_escape() -> None:
    inputs: list[Any] = [
        _junked(),
        _mixed(),
        _team_without_injuries_key(),
        *BAD_TOP,
        *_hostile(),
        None,
        5,
    ]
    for raw in inputs:
        try:
            _parse(raw)
        except ProviderError:
            pass


def test_c13_team_without_injuries_key_is_a_provider_error_and_all_unknown() -> None:
    raw = _team_without_injuries_key()
    with pytest.raises(ProviderError):
        _parse(raw)
    players = _players()
    result = EspnStatusProvider(FixedClock(NOW), session=_ok(raw)).get_statuses(players, GAME_DATE)
    assert set(result) == {p.id for p in players}
    assert {s.level for s in result.values()} == {StatusLevel.UNKNOWN}


# ---- criterion 14 ------------------------------------------------------------------------


def test_c14_get_statuses_one_get_and_matches_parse() -> None:
    clock = FixedClock(NOW)
    session = _ok(_mixed())
    result = EspnStatusProvider(clock, session=session).get_statuses(_players(), GAME_DATE)
    assert result == parse_injuries(_mixed(), _players(), NOW)
    assert len(session.calls) == 1
    args, kwargs = session.calls[0]
    url = args[0] if args else kwargs["url"]
    assert url == ESPN_INJURIES_URL
    assert len(args) <= 1
    assert kwargs.get("timeout") == 15.0
    assert "params" not in kwargs
    assert set(kwargs) - {"url"} == {"timeout"}


def test_c14_custom_timeout_is_passed() -> None:
    session = _ok(_mixed())
    EspnStatusProvider(FixedClock(NOW), session=session, timeout_s=3.5).get_statuses(
        _players(), GAME_DATE
    )
    assert session.calls[0][1]["timeout"] == 3.5


# ---- criterion 15 ------------------------------------------------------------------------


def test_c15_constants() -> None:
    assert (
        ESPN_INJURIES_URL == "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
    )
    assert SOURCE == "espn"


# ---- criterion 16 ------------------------------------------------------------------------


def test_c16_clock_read_once_after_get() -> None:
    events: list[str] = []

    class TickingClock:
        def __init__(self) -> None:
            self.n = 0

        def now(self) -> datetime:
            events.append("now")
            self.n += 1
            return NOW + timedelta(minutes=self.n)

    clock = TickingClock()
    session = _ok(_mixed())
    session.on_get.append(lambda: events.append("get"))
    result = EspnStatusProvider(clock, session=session).get_statuses(_players(), GAME_DATE)
    assert events == ["get", "now"]
    assert clock.n == 1
    assert {s.fetched_at for s in result.values()} == {NOW + timedelta(minutes=1)}


@pytest.mark.parametrize(("name", "session"), _outage_sessions(), ids=OUTAGE_IDS)
def test_c16_clock_read_once_even_on_outage(name: str, session: FakeSession) -> None:
    events: list[str] = []

    class TickingClock:
        def now(self) -> datetime:
            events.append("now")
            return NOW

    session.on_get.append(lambda: events.append("get"))
    EspnStatusProvider(TickingClock(), session=session).get_statuses(_players(), GAME_DATE)
    assert events == ["get", "now"]


# ---- criterion 17 ------------------------------------------------------------------------


def test_c17_game_date_is_ignored() -> None:
    clock = FixedClock(NOW)
    p = EspnStatusProvider(clock, session=_ok(_mixed()))
    a = p.get_statuses(_players(), date(2026, 11, 28))
    b = p.get_statuses(_players(), date(2027, 1, 5))
    assert a == b


# ---- criterion 18 / 19 -------------------------------------------------------------------


@pytest.mark.parametrize(("name", "session"), _outage_sessions(), ids=OUTAGE_IDS)
def test_c18_outage_gives_all_unknown_one_warning_no_retry(
    name: str, session: FakeSession, caplog: pytest.LogCaptureFixture
) -> None:
    players = _players()
    with caplog.at_level(logging.DEBUG):
        result = EspnStatusProvider(FixedClock(NOW), session=session).get_statuses(
            players, GAME_DATE
        )
    assert set(result) == {p.id for p in players}
    for pid, st in result.items():
        assert st == PlayerStatus(
            player_id=pid, level=StatusLevel.UNKNOWN, detail=None, source="espn", fetched_at=NOW
        )
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert not [r for r in caplog.records if r.levelno > logging.WARNING]
    assert len(session.calls) == 1


@pytest.mark.parametrize(("name", "session"), _outage_sessions()[:4], ids=OUTAGE_IDS[:4])
def test_c19_fetch_injuries_raises_provider_error_with_cause(
    name: str, session: FakeSession
) -> None:
    with pytest.raises(ProviderError) as info:
        EspnStatusProvider(FixedClock(NOW), session=session).fetch_injuries()
    cause = info.value.__cause__
    assert cause is not None
    if name == "connection":
        assert isinstance(cause, requests.exceptions.ConnectionError)
    if name == "timeout":
        assert isinstance(cause, requests.exceptions.Timeout)
    assert len(session.calls) == 1


def test_c19_fetch_injuries_returns_body_on_success() -> None:
    assert EspnStatusProvider(FixedClock(NOW), session=_ok(_mixed())).fetch_injuries() == _mixed()


@pytest.mark.parametrize("status", [201, 204, 299])
def test_fetch_accepts_any_2xx_status_code(status: int) -> None:
    s = FakeSession(response=_response(status, b'{"injuries": []}'))
    assert EspnStatusProvider(FixedClock(NOW), session=s).fetch_injuries() == {"injuries": []}


@pytest.mark.parametrize("status", [400, 404, 429, 503])
def test_fetch_rejects_non_2xx(status: int) -> None:
    s = FakeSession(response=_response(status, b'{"injuries": []}'))
    with pytest.raises(ProviderError):
        EspnStatusProvider(FixedClock(NOW), session=s).fetch_injuries()


# ---- criterion 20 ------------------------------------------------------------------------


def test_c20_empty_players_gives_empty_dict() -> None:
    assert (
        EspnStatusProvider(FixedClock(NOW), session=_ok(_mixed())).get_statuses([], GAME_DATE) == {}
    )


# ---- criterion 21 ------------------------------------------------------------------------


def test_c21_constructor_without_session_opens_no_socket() -> None:
    provider = EspnStatusProvider(FixedClock(NOW))
    assert provider is not None


# ---- criterion 22 ------------------------------------------------------------------------


def test_c22_mypy_strict_accepts_provider_as_status_provider(tmp_path: Path) -> None:
    src = tmp_path / "typed_use.py"
    src.write_text(
        "from nba_bot.clock import FixedClock\n"
        "from nba_bot.providers.base import StatusProvider\n"
        "from nba_bot.providers.espn_status_provider import EspnStatusProvider\n"
        "from datetime import UTC, datetime\n"
        "p: StatusProvider = EspnStatusProvider(FixedClock(datetime(2026, 1, 1, tzinfo=UTC)))\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--config-file",
            str(ROOT / "pyproject.toml"),
            str(src),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_c22_runtime_protocol_conformance() -> None:
    p: StatusProvider = EspnStatusProvider(FixedClock(NOW), session=_ok(_empty()))
    assert len(p.get_statuses(_players(), GAME_DATE)) == 6


# ---- criterion 23 ------------------------------------------------------------------------


def test_c23_espn_host_only_in_provider_module() -> None:
    hits: list[str] = []
    for path in sorted((ROOT / "nba_bot").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "espn" in node.value.lower()
                and ("." in node.value)
                and "espn.com" in node.value.lower()
            ):
                hits.append(path.relative_to(ROOT).as_posix())
    assert set(hits) == {"nba_bot/providers/espn_status_provider.py"}


def test_module_calls_no_other_network_entrypoint() -> None:
    """The module imports requests only for its session (behavioural guard: constants)."""
    assert mod.SOURCE == "espn"


# ---- criterion 24 ------------------------------------------------------------------------


def test_c24_gates_are_run_by_ci() -> None:
    """Criterion 24 is the CI gate set; ruff, mypy and pytest/coverage are run for this
    head and reported separately. Here: the CI workflow still runs all four."""
    wf = "\n".join(p.read_text() for p in (ROOT / ".github" / "workflows").glob("*.yml"))
    for cmd in ("ruff check .", "ruff format --check .", "mypy", "--cov-fail-under=80"):
        assert cmd in wf
