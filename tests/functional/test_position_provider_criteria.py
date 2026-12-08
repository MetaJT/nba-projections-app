"""Validator tests for ticket projection-data/04 (PositionProvider, PlayerIndex parse, fixtures).

Each test names the acceptance criterion it checks (c1 to c21). Parse behaviour is checked on
small inputs built in the test, so it does not depend on the hand-made POSITION values; the
fixtures are read only where a criterion is about the fixtures. No network, no real sleeping.
"""

from __future__ import annotations

import ast
import copy
import inspect
import json
import logging
import re
import socket
import subprocess
import sys
import textwrap
import tomllib
import typing
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, NoReturn

import pytest
import requests
from nba_api.stats.endpoints import PlayerIndex as RealPlayerIndex
from nba_api.stats.static import teams as static_teams

import nba_bot.providers.nba_api_provider as mod
from nba_bot.domain import PlayerPosition, PositionGroup
from nba_bot.providers.base import PositionProvider, ProviderError, StatsProvider
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_player_positions,
    parse_position,
    parse_teams,
)
from nba_bot.providers.retry import RetryPolicy

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
G, F, C = PositionGroup.GUARD, PositionGroup.FORWARD, PositionGroup.CENTER
SEASON = "2026-27"
PAST = "2023-24"
NEW_FIXTURES = (
    "player_index.json",
    "player_index_2023-24.json",
    "league_game_log_players_2023-24.json",
)


def load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIX / name).read_text(encoding="utf-8"))
    return data


def rs(raw: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = raw["resultSets"][0]
    return result


def rows(raw: dict[str, Any]) -> list[list[Any]]:
    out: list[list[Any]] = rs(raw)["rowSet"]
    return out


def col(raw: dict[str, Any], name: str) -> int:
    idx: int = rs(raw)["headers"].index(name)
    return idx


def small(pairs: list[tuple[Any, Any]]) -> dict[str, Any]:
    """A minimal PlayerIndex payload: (PERSON_ID, POSITION) rows, extra column first."""
    return {
        "resource": "playerindex",
        "parameters": {"Season": SEASON, "LeagueID": "00"},
        "resultSets": [
            {
                "name": "PlayerIndex",
                "headers": ["PLAYER_LAST_NAME", "PERSON_ID", "POSITION"],
                "rowSet": [["X", pid, pos] for pid, pos in pairs],
            }
        ],
    }


# An independent re-statement of the parse rules, used only to compute expectations by hand.
_WORDS = {"g": G, "guard": G, "f": F, "forward": F, "c": C, "center": C}


def expected_groups(text: str | None) -> tuple[PositionGroup, ...]:
    if not text:
        return ()
    out: list[PositionGroup] = []
    for part in text.split("-"):
        key = part.strip().casefold()
        if key not in _WORDS:
            return ()
        if _WORDS[key] not in out:
            out.append(_WORDS[key])
    return tuple(out)


class Recorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def __call__(self, s: float) -> None:
        self.sleeps.append(s)


def make_fake(payload: object = None) -> type[Any]:
    class Fake:
        calls: list[dict[str, object]] = []

        def __init__(self, **kwargs: object) -> None:
            type(self).calls.append(kwargs)

        def get_dict(self) -> object:
            return copy.deepcopy(payload)

    Fake.calls = []
    return Fake


def make_flaky(failures: int, payload: object) -> type[Any]:
    class Fake:
        calls: list[dict[str, object]] = []

        def __init__(self, **kwargs: object) -> None:
            type(self).calls.append(kwargs)
            if len(type(self).calls) <= failures:
                raise requests.exceptions.ConnectionError("down")

        def get_dict(self) -> object:
            return copy.deepcopy(payload)

    Fake.calls = []
    return Fake


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.fixture
def pidx() -> dict[str, Any]:
    return load("player_index.json")


def winning_rows(raw: dict[str, Any]) -> list[list[Any]]:
    """Rule 4 (R32), restated for the test: each id's first readable row, in row order."""
    pi, po = col(raw, "PERSON_ID"), col(raw, "POSITION")
    seen: set[int] = set()
    out: list[list[Any]] = []
    for r in rows(raw):
        if r[pi] not in seen and expected_groups(r[po]) != ():
            seen.add(r[pi])
            out.append(r)
    return out


def skipped_in(raw: dict[str, Any]) -> int:
    """Distinct PERSON_IDs with no readable row (the WARNING's count)."""
    pi = col(raw, "PERSON_ID")
    won = {r[pi] for r in winning_rows(raw)}
    return len({r[pi] for r in rows(raw)} - won)


def drop_unparseable(raw: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(raw)
    po = col(out, "POSITION")
    rs(out)["rowSet"] = [r for r in rows(out) if expected_groups(r[po]) != ()]
    return out


# ---------------- criteria 1 and 2: the protocol ----------------


def _public(cls: type) -> set[str]:
    return {n for n in dir(cls) if not n.startswith("_")}


def test_c1_position_provider_has_exactly_one_method_with_the_given_signature() -> None:
    assert _public(PositionProvider) == {"get_player_positions"}
    fn = PositionProvider.get_player_positions
    assert list(inspect.signature(fn).parameters) == ["self", "season"]
    assert typing.get_type_hints(fn) == {"season": str, "return": list[PlayerPosition]}


def test_c1_stats_provider_still_has_exactly_the_five_built_methods() -> None:
    assert _public(StatsProvider) == {
        "get_season_schedule",
        "get_teams",
        "get_players",
        "get_player_game_logs",
        "get_team_stats",
    }


SCRATCH_OK = textwrap.dedent(
    """
    from nba_bot.providers.base import PositionProvider, StatsProvider
    from nba_bot.providers.nba_api_provider import NbaApiStatsProvider

    p: PositionProvider = NbaApiStatsProvider()
    s: StatsProvider = NbaApiStatsProvider()
    """
)
SCRATCH_BAD = textwrap.dedent(
    """
    from nba_bot.domain import PlayerPosition
    from nba_bot.providers.base import PositionProvider

    class NoPositions:
        def get_players(self, season: str) -> list[PlayerPosition]:
            return []

    p: PositionProvider = NoPositions()
    """
)


def _mypy_strict(tmp_path: Path, source: str) -> subprocess.CompletedProcess[str]:
    scratch = tmp_path / "scratch_positions.py"
    scratch.write_text(source)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--disable-error-code=import-untyped",
            "--config-file=",
            str(scratch),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )


def test_c2_provider_is_a_position_provider_and_a_stats_provider_under_mypy_strict(
    tmp_path: Path,
) -> None:
    result = _mypy_strict(tmp_path, SCRATCH_OK)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1].startswith("Success: no issues found in 1 source file")


def test_c2_mypy_scratch_check_rejects_a_class_without_get_player_positions(
    tmp_path: Path,
) -> None:
    result = _mypy_strict(tmp_path, SCRATCH_BAD)
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'Incompatible types in assignment (expression has type "NoPositions"' in result.stdout


def test_c2_constructing_the_provider_opens_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_init: Callable[..., None] = socket.socket.__init__

    def spy_init(self: socket.socket, *args: object, **kwargs: object) -> None:
        opened.append("socket")
        real_init(self, *args, **kwargs)

    def spy_resolve(*args: object, **kwargs: object) -> NoReturn:
        opened.append("getaddrinfo")
        raise OSError("blocked")

    monkeypatch.setattr(socket.socket, "__init__", spy_init)
    monkeypatch.setattr(socket, "getaddrinfo", spy_resolve)
    monkeypatch.setattr(socket, "create_connection", spy_resolve)
    NbaApiStatsProvider()
    assert opened == []
    socket.socket()  # control: the spy does see a socket being opened
    assert opened == ["socket"]


# ---------------- criterion 3: parse_position ----------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("F-C", (F, C)),
        ("Guard-Forward", (G, F)),
        ("C", (C,)),
        ("C-F", (C, F)),
        (" g - F ", (G, F)),
        ("CENTER", (C,)),
        ("G-G", (G,)),
        ("F-Forward", (F,)),
        ("", ()),
        ("G-X", ()),
        ("F-", ()),
        ("PG", ()),
    ],
)
def test_c3_parse_position_returns_the_exact_tuple(
    text: str, want: tuple[PositionGroup, ...]
) -> None:
    got = parse_position(text)
    assert type(got) is tuple
    assert got == want
    assert [type(g) for g in got] == [PositionGroup] * len(want)


# ---------------- criteria 4 to 10: parse_player_positions ----------------


def test_c4_one_position_per_distinct_id_with_a_readable_row_in_winning_row_order(
    pidx: dict[str, Any],
) -> None:
    out = parse_player_positions(pidx, SEASON)
    pi, po = col(pidx, "PERSON_ID"), col(pidx, "POSITION")
    kept = winning_rows(pidx)
    assert len(kept) == len(rows(pidx)) - 2
    assert out == [
        PlayerPosition(
            player_id=r[pi], position_raw=r[po], groups=expected_groups(r[po]), season=SEASON
        )
        for r in kept
    ]
    by_raw = {p.position_raw: p for p in out}
    assert by_raw["F-C"].groups == (F, C)
    assert by_raw["Guard-Forward"].groups == (G, F)
    assert "" not in by_raw
    assert None not in by_raw


def test_c4_season_on_each_record_is_the_argument_not_the_file() -> None:
    out = parse_player_positions(small([(1, "G"), (2, "F-C")]), "1999-00")
    assert [(p.player_id, p.position_raw, p.groups, p.season) for p in out] == [
        (1, "G", (G,), "1999-00"),
        (2, "F-C", (F, C), "1999-00"),
    ]


def test_c4_position_raw_is_the_source_text_as_given() -> None:
    out = parse_player_positions(small([(5, " g - F ")]), SEASON)
    assert out == [PlayerPosition(5, " g - F ", (G, F), SEASON)]


def test_c5_fixture_logs_exactly_one_warning_with_the_skipped_count(
    pidx: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    n = skipped_in(pidx)
    assert n == 2
    caplog.set_level(logging.DEBUG)
    parse_player_positions(pidx, SEASON)
    recs = warnings_of(caplog)
    assert len(recs) == 1
    assert recs[0].levelno == logging.WARNING
    assert re.search(r"(?<!\d)2(?!\d)", recs[0].getMessage())


def test_c5_warning_count_follows_the_number_of_skipped_rows(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = small([(1, "G"), (2, ""), (3, None), (4, "PG"), (5, "F-X"), (6, "C"), (7, "G-F")])
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(raw, SEASON)
    assert [p.player_id for p in out] == [1, 6, 7]
    recs = warnings_of(caplog)
    assert len(recs) == 1
    assert re.search(r"(?<!\d)4(?!\d)", recs[0].getMessage())


def test_c5_count_is_players_with_no_readable_row_not_rows(
    caplog: pytest.LogCaptureFixture,
) -> None:
    raw = small([(1, ""), (1, None), (2, "C"), (3, "X"), (4, ""), (4, "G")])
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(raw, SEASON)
    assert out == [PlayerPosition(2, "C", (C,), SEASON), PlayerPosition(4, "G", (G,), SEASON)]
    recs = warnings_of(caplog)
    assert len(recs) == 1
    msg = recs[0].getMessage()
    assert re.search(r"(?<!\d)2(?!\d)", msg)
    assert not re.search(r"(?<!\d)[34](?!\d)", msg)


def test_c5_a_single_skipped_row_still_logs_exactly_one_warning_with_count_one(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(1, "G"), (2, "PG"), (3, "F")]), SEASON)
    assert [p.player_id for p in out] == [1, 3]
    recs = warnings_of(caplog)
    assert len(recs) == 1
    assert re.search(r"(?<!\d)1(?!\d)", recs[0].getMessage())


def _permuted(raw: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(raw)
    rs(out)["headers"].reverse()
    for r in rows(out):
        r.reverse()
    return out


def test_c6_column_order_does_not_change_the_result(pidx: dict[str, Any]) -> None:
    other = _permuted(pidx)
    assert rs(other)["headers"] != rs(pidx)["headers"]
    assert rs(other)["headers"].index("POSITION") != rs(pidx)["headers"].index("POSITION")
    want = parse_player_positions(pidx, SEASON)
    assert len(want) > 0
    assert parse_player_positions(other, SEASON) == want


def test_c7_repeated_person_id_keeps_the_first_row(pidx: dict[str, Any]) -> None:
    pi, po = col(pidx, "PERSON_ID"), col(pidx, "POSITION")
    first = rows(pidx)[0]
    assert expected_groups(first[po]) != ()
    dup = copy.deepcopy(first)
    dup[po] = "C" if first[po] != "C" else "G"
    raw = copy.deepcopy(pidx)
    rows(raw).append(dup)
    base = parse_player_positions(pidx, SEASON)
    out = parse_player_positions(raw, SEASON)
    assert out == base
    mine = [p for p in out if p.player_id == first[pi]]
    assert mine == [PlayerPosition(first[pi], first[po], expected_groups(first[po]), SEASON)]


def test_c7_repeat_on_a_small_input_keeps_first_position_and_order() -> None:
    out = parse_player_positions(small([(1, "G"), (2, "F"), (1, "C"), (3, "C-F")]), SEASON)
    assert out == [
        PlayerPosition(1, "G", (G,), SEASON),
        PlayerPosition(2, "F", (F,), SEASON),
        PlayerPosition(3, "C-F", (C, F), SEASON),
    ]


def test_c7a_unreadable_row_before_the_winner_is_dropped_and_not_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(7, ""), (7, "F-C")]), SEASON)
    assert out == [PlayerPosition(7, "F-C", (F, C), SEASON)]
    assert warnings_of(caplog) == []


def test_c7b_when_both_rows_are_readable_the_first_wins(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(7, "G"), (7, "F-C")]), SEASON)
    assert out == [PlayerPosition(7, "G", (G,), SEASON)]
    assert warnings_of(caplog) == []


def test_c7c_unreadable_row_after_the_winner_is_dropped_and_not_counted(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(7, "G"), (7, "")]), SEASON)
    assert out == [PlayerPosition(7, "G", (G,), SEASON)]
    assert warnings_of(caplog) == []


def test_c7d_an_id_with_only_unreadable_rows_gives_nothing_and_counts_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(7, ""), (7, None), (7, "X")]), SEASON)
    assert out == []
    recs = warnings_of(caplog)
    assert len(recs) == 1
    msg = recs[0].getMessage()
    assert re.search(r"(?<!\d)1(?!\d)", msg)
    assert not re.search(r"(?<!\d)3(?!\d)", msg)


def test_c7e_output_order_is_each_ids_winning_row_not_first_seen(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(small([(5, ""), (6, "C"), (5, "F"), (8, "G")]), SEASON)
    assert out == [
        PlayerPosition(6, "C", (C,), SEASON),
        PlayerPosition(5, "F", (F,), SEASON),
        PlayerPosition(8, "G", (G,), SEASON),
    ]
    assert warnings_of(caplog) == []


def test_c8_empty_rowset_returns_empty_list_and_logs_no_warning(
    pidx: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    raw = copy.deepcopy(pidx)
    rs(raw)["rowSet"] = []
    caplog.set_level(logging.DEBUG)
    assert parse_player_positions(raw, SEASON) == []
    assert warnings_of(caplog) == []


def test_c9_nothing_skipped_returns_one_position_per_distinct_id_and_logs_no_warning(
    pidx: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    raw = drop_unparseable(pidx)
    assert len(rows(raw)) == len(rows(pidx)) - 2
    pi = col(raw, "PERSON_ID")
    ids = [r[pi] for r in rows(raw)]
    extra = copy.deepcopy(rows(raw)[0])
    extra[col(raw, "POSITION")] = "C" if extra[col(raw, "POSITION")] != "C" else "G"
    rows(raw).append(extra)  # a repeated id: still one entry for it
    caplog.set_level(logging.DEBUG)
    out = parse_player_positions(raw, SEASON)
    assert [p.player_id for p in out] == ids
    assert warnings_of(caplog) == []


def _malformed_copies(pidx: dict[str, Any]) -> dict[str, tuple[dict[str, Any], type[Exception]]]:
    po = col(pidx, "POSITION")
    pi = col(pidx, "PERSON_ID")
    assert expected_groups(rows(pidx)[0][po]) != ()
    a = copy.deepcopy(pidx)
    rs(a)["name"] = "PlayerIndexX"
    b = copy.deepcopy(pidx)
    rs(b)["headers"][po] = "POS"
    c = copy.deepcopy(pidx)
    rows(c)[0][pi] = None
    d = copy.deepcopy(pidx)
    rows(d)[0][pi] = "203999"
    return {
        "a_no_result_set": (a, KeyError),
        "b_no_position_header": (b, KeyError),
        "c_null_person_id": (c, TypeError),
        "d_string_person_id": (d, TypeError),
    }


@pytest.mark.parametrize("case", ["a_no_result_set", "b_no_position_header"])
def test_c10_missing_result_set_or_header_raises_key_error(pidx: dict[str, Any], case: str) -> None:
    raw, _ = _malformed_copies(pidx)[case]
    with pytest.raises(KeyError):
        parse_player_positions(raw, SEASON)


@pytest.mark.parametrize("case", ["c_null_person_id", "d_string_person_id"])
def test_c10_null_or_string_person_id_raises_type_error(pidx: dict[str, Any], case: str) -> None:
    raw, _ = _malformed_copies(pidx)[case]
    with pytest.raises(TypeError):
        parse_player_positions(raw, SEASON)


def test_c10_the_unmodified_fixture_raises_nothing(pidx: dict[str, Any]) -> None:
    assert len(parse_player_positions(pidx, SEASON)) > 0


# ---------------- criteria 11 to 14: fetch and get ----------------


def test_c11_fetch_constructs_playerindex_once_with_the_given_arguments_and_returns_dict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {"resultSets": [{"name": "PlayerIndex", "headers": [], "rowSet": []}], "k": 1}
    fake = make_fake(payload)
    monkeypatch.setattr(mod, "PlayerIndex", fake)
    got = NbaApiStatsProvider(timeout_s=12.5, sleep=Recorder()).fetch_player_positions("2019-20")
    assert fake.calls == [{"season": "2019-20", "league_id": "00", "timeout": 12.5}]
    assert got == payload


def test_c12_connection_errors_are_retried_with_default_backoff_then_parsed(
    monkeypatch: pytest.MonkeyPatch, pidx: dict[str, Any]
) -> None:
    fake = make_flaky(2, pidx)
    monkeypatch.setattr(mod, "PlayerIndex", fake)
    rec = Recorder()
    got = NbaApiStatsProvider(sleep=rec, retry=RetryPolicy()).get_player_positions(SEASON)
    assert len(fake.calls) == 3
    assert rec.sleeps == [2.0, 4.0]
    assert got == parse_player_positions(pidx, SEASON)
    assert len(got) > 0


def test_c13_get_player_positions_is_spaced_after_a_previous_fetch(
    monkeypatch: pytest.MonkeyPatch, pidx: dict[str, Any]
) -> None:
    events: list[tuple[str, float]] = []

    class FakeAll:
        def __init__(self, **kwargs: object) -> None:
            events.append(("all_players", 0.0))

        def get_dict(self) -> object:
            return load("common_all_players.json")

    class FakeIndex:
        def __init__(self, **kwargs: object) -> None:
            events.append(("player_index", 0.0))

        def get_dict(self) -> object:
            return copy.deepcopy(pidx)

    def sleep(s: float) -> None:
        events.append(("sleep", s))

    monkeypatch.setattr(mod, "CommonAllPlayers", FakeAll)
    monkeypatch.setattr(mod, "PlayerIndex", FakeIndex)
    provider = NbaApiStatsProvider(sleep=sleep)
    provider.get_players(SEASON)
    provider.get_player_positions(SEASON)
    assert [e[0] for e in events] == ["all_players", "sleep", "player_index"]
    waited = events[1][1]
    assert 0 < waited <= provider.min_interval_s


@pytest.mark.parametrize(
    "case",
    ["a_no_result_set", "b_no_position_header", "c_null_person_id", "d_string_person_id"],
)
def test_c14_malformed_response_is_a_provider_error_chained_and_not_retried(
    monkeypatch: pytest.MonkeyPatch, pidx: dict[str, Any], case: str
) -> None:
    raw, cause = _malformed_copies(pidx)[case]
    fake = make_fake(raw)
    monkeypatch.setattr(mod, "PlayerIndex", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_player_positions(SEASON)
    assert str(ei.value).startswith("get_player_positions: malformed response: ")
    assert type(ei.value.__cause__) is cause
    assert len(fake.calls) == 1
    assert rec.sleeps == []


# ---------------- criteria 15 to 19: fixtures ----------------


@pytest.mark.parametrize(
    ("name", "season"), [("player_index.json", SEASON), ("player_index_2023-24.json", PAST)]
)
def test_c15_player_index_fixtures_have_the_real_shape(name: str, season: str) -> None:
    raw = load(name)
    assert len(raw["resultSets"]) == 1
    assert rs(raw)["name"] == "PlayerIndex"
    headers = rs(raw)["headers"]
    assert headers == RealPlayerIndex.expected_data["PlayerIndex"]
    assert len(rows(raw)) > 0
    assert [len(r) for r in rows(raw)] == [len(headers)] * len(rows(raw))
    assert raw["parameters"]["Season"] == season


def test_c16_player_index_holds_tracked_and_game_log_players_and_the_four_position_cases(
    pidx: dict[str, Any],
) -> None:
    ids = [r[col(pidx, "PERSON_ID")] for r in rows(pidx)]
    cfg = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    tracked = {p["id"] for p in cfg["players"]}
    assert len(tracked) == 6
    glog = load("league_game_log_players.json")
    log_ids = {r[col(glog, "PLAYER_ID")] for r in rows(glog)}
    assert tracked <= set(ids)
    assert log_ids <= set(ids)
    assert len(ids) == len(set(ids))
    texts = [r[col(pidx, "POSITION")] for r in rows(pidx)]
    assert any(t is not None and len(expected_groups(t)) == 2 for t in texts)
    assert any(t is not None and re.search("Guard|Forward|Center", t) for t in texts)
    assert texts.count("") >= 1
    assert texts.count(None) >= 1


def test_c17_past_season_game_log_has_the_log_shape_and_parses_to_one_log_per_row() -> None:
    raw = load("league_game_log_players_2023-24.json")
    base = load("league_game_log_players.json")
    assert rs(raw)["headers"] == rs(base)["headers"]
    assert set(raw) == set(base)
    assert raw["parameters"]["Season"] == PAST
    assert raw["parameters"]["SeasonType"] == "Regular Season"
    gi, ti, pi = col(raw, "GAME_ID"), col(raw, "TEAM_ID"), col(raw, "PLAYER_ID")
    games = {r[gi] for r in rows(raw)}
    assert len(games) in (2, 3)
    cfg = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    tracked = {p["id"] for p in cfg["players"]}
    for g in games:
        in_game = [r for r in rows(raw) if r[gi] == g]
        assert g.startswith("00223")
        assert len({r[ti] for r in in_game}) == 2
        assert {r[pi] for r in in_game} & tracked
    by_abbr = {t.abbr: t.team_id for t in parse_teams(static_teams.get_teams())}
    logs = parse_player_game_logs(raw, PAST, by_abbr)
    assert len(logs) == len(rows(raw))
    assert {g.season for g in logs} == {PAST}
    assert all(date(2023, 10, 24) <= g.game_date <= date(2024, 4, 14) for g in logs)
    si = col(raw, "SEASON_ID")
    assert {r[si] for r in rows(raw)} == {"22023"}


def test_c18_past_season_index_and_log_cover_the_same_players() -> None:
    idx = load("player_index_2023-24.json")
    log = load("league_game_log_players_2023-24.json")
    idx_ids = [r[col(idx, "PERSON_ID")] for r in rows(idx)]
    assert set(idx_ids) == {r[col(log, "PLAYER_ID")] for r in rows(log)}
    assert len(idx_ids) == len(set(idx_ids))


def _warning_rows() -> list[list[str]]:
    out = []
    for line in (
        (ROOT / "docs" / "factory" / "warnings.md").read_text(encoding="utf-8").splitlines()
    ):
        if line.startswith("|"):
            out.append([c.strip() for c in line.strip().strip("|").split("|")])
    return out


@pytest.mark.parametrize(
    ("name", "shape_source"),
    [
        ("player_index.json", "PlayerIndex.expected_data"),
        ("player_index_2023-24.json", "PlayerIndex.expected_data"),
        ("league_game_log_players_2023-24.json", "league_game_log_players.json"),
    ],
)
def test_c19_fixture_meta_labels_the_file_as_hand_made(name: str, shape_source: str) -> None:
    meta = load(name)["meta"]
    assert list(meta) == ["note"]
    note = meta["note"]
    assert note.startswith("HAND-MADE")
    assert "not captured" in note
    assert "7.3 item 3" in note
    assert shape_source in note


def _naming_all_three(row: list[str]) -> bool:
    files = row[1].split(", ")
    return all(f"tests/fixtures/nba_api/{name}" in files for name in NEW_FIXTURES)


def test_c19_warnings_has_a_projection_data_04_row_naming_all_three_fixtures() -> None:
    rows_04 = [r for r in _warning_rows() if r[0] == "projection-data/04"]
    assert len([r for r in rows_04 if _naming_all_three(r)]) >= 1


# ---------------- criterion 20: import scan ----------------


def test_c20_only_the_provider_module_imports_nba_api() -> None:
    offenders: set[str] = set()
    for path in (ROOT / "nba_bot").rglob("*.py"):
        for n in ast.walk(ast.parse(path.read_text())):
            names: list[str] = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module:
                names = [n.module]
            if any(x == "nba_api" or x.startswith("nba_api.") for x in names):
                offenders.add(path.relative_to(ROOT).as_posix())
    assert offenders == {"nba_bot/providers/nba_api_provider.py"}


def test_c20_provider_module_imports_playerindex() -> None:
    names = {
        a.name
        for n in ast.walk(ast.parse(Path(mod.__file__).read_text()))
        if isinstance(n, ast.ImportFrom) and n.module == "nba_api.stats.endpoints"
        for a in n.names
    }
    assert "PlayerIndex" in names


# criterion 21 is the CI gate itself (ruff, mypy, pytest, coverage); see the run in the report.
