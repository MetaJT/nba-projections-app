"""Unit tests for the PlayerIndex position provider, parse functions and hand-made fixtures."""

import copy
import json
import logging
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import requests
from nba_api.stats.endpoints import PlayerIndex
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

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
G, F, C = PositionGroup.GUARD, PositionGroup.FORWARD, PositionGroup.CENTER

Raw = dict[str, Any]

# Ids of the rows made empty and null on purpose in player_index.json.
EMPTY_ID = 1631172
NULL_ID = 1631250


def load(name: str) -> Raw:
    data: Raw = json.loads((FIXTURES / name).read_text())
    return data


@pytest.fixture
def index_raw() -> Raw:
    return load("player_index.json")


def rows_of(raw: Raw) -> list[list[Any]]:
    rows: list[list[Any]] = raw["resultSets"][0]["rowSet"]
    return rows


def col(raw: Raw, name: str) -> int:
    headers: list[str] = raw["resultSets"][0]["headers"]
    return headers.index(name)


def set_value(raw: Raw, index: int, column: str, value: object) -> None:
    rows_of(raw)[index][col(raw, column)] = value


class Fake:
    def __init__(self, bodies: list[Raw | Exception]) -> None:
        self.bodies = list(bodies)
        self.calls: list[dict[str, object]] = []

    def __call__(self, **kwargs: object) -> "Fake":
        self.calls.append(kwargs)
        self.current = self.bodies.pop(0)
        if isinstance(self.current, Exception):
            raise self.current
        return self

    def get_dict(self) -> Raw:
        assert not isinstance(self.current, Exception)
        return self.current


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def provider(timeout_s: float = 30.0) -> tuple[NbaApiStatsProvider, Sleeps]:
    sleeps = Sleeps()
    return NbaApiStatsProvider(timeout_s=timeout_s, sleep=sleeps), sleeps


# parse_position


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("F-C", (F, C)),
        ("Guard-Forward", (G, F)),
        ("C", (C,)),
        ("C-F", (C, F)),
        (" g - F ", (G, F)),
        ("CENTER", (C,)),
        ("G-G", (G,)),
        ("F-Forward", (F,)),
        ("G-F-C", (G, F, C)),
        ("", ()),
        ("G-X", ()),
        ("X-G", ()),
        ("F-", ()),
        ("PG", ()),
    ],
)
def test_parse_position_reads_each_text_to_its_groups(
    text: str, expected: tuple[PositionGroup, ...]
) -> None:
    result = parse_position(text)
    assert result == expected
    assert [type(g) for g in result] == [PositionGroup] * len(expected)


# parse_player_positions on the fixture


def test_parse_player_positions_one_per_parseable_row_in_row_order(index_raw: Raw) -> None:
    result = parse_player_positions(index_raw, SEASON)
    rows = rows_of(index_raw)
    kept = [r for r in rows if r[0] not in (EMPTY_ID, NULL_ID)]
    assert len(rows) == 322
    assert len(result) == 320
    assert [p.player_id for p in result] == [r[0] for r in kept]
    assert [p.position_raw for p in result] == [r[col(index_raw, "POSITION")] for r in kept]
    assert [p.groups for p in result] == [
        parse_position(r[col(index_raw, "POSITION")]) for r in kept
    ]
    assert {p.season for p in result} == {SEASON}


def test_parse_player_positions_hand_computed_rows(index_raw: Raw) -> None:
    by_id = {p.player_id: p for p in parse_player_positions(index_raw, SEASON)}
    assert by_id[1629029] == PlayerPosition(1629029, "G", (G,), SEASON)
    assert by_id[1628983] == PlayerPosition(1628983, "F-C", (F, C), SEASON)
    assert by_id[203999] == PlayerPosition(203999, "C-F", (C, F), SEASON)
    assert by_id[1643520] == PlayerPosition(1643520, "Guard-Forward", (G, F), SEASON)
    assert by_id[1629012] == PlayerPosition(1629012, "Center", (C,), SEASON)
    assert EMPTY_ID not in by_id and NULL_ID not in by_id


def test_parse_player_positions_season_is_the_argument(index_raw: Raw) -> None:
    result = parse_player_positions(index_raw, "1999-00")
    assert {p.season for p in result} == {"1999-00"}


def test_one_warning_with_the_count_of_ids_without_a_readable_row(
    index_raw: Raw, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        parse_player_positions(index_raw, SEASON)
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "skipped 2 player ids with no readable position")
    ]


def test_warning_counts_each_id_without_a_readable_row(
    index_raw: Raw, caplog: pytest.LogCaptureFixture
) -> None:
    set_value(index_raw, 0, "POSITION", "PG")
    set_value(index_raw, 1, "POSITION", "G-X")
    with caplog.at_level(logging.WARNING):
        result = parse_player_positions(index_raw, SEASON)
    assert len(result) == 318
    assert [r.getMessage() for r in caplog.records] == [
        "skipped 4 player ids with no readable position"
    ]


def test_column_order_does_not_change_the_result(index_raw: Raw) -> None:
    original = parse_player_positions(index_raw, SEASON)
    shuffled = copy.deepcopy(index_raw)
    rs = shuffled["resultSets"][0]
    order = list(reversed(range(len(rs["headers"]))))
    rs["headers"] = [rs["headers"][i] for i in order]
    rs["rowSet"] = [[row[i] for i in order] for row in rows_of(index_raw)]
    assert rs["headers"][0] == "TO_YEAR"
    assert parse_player_positions(shuffled, SEASON) == original


def id_text_raw(rows: list[tuple[object, object]]) -> Raw:
    """A minimal PlayerIndex response holding only the given (PERSON_ID, POSITION) rows."""
    return {
        "resultSets": [
            {
                "name": "PlayerIndex",
                "headers": ["PERSON_ID", "POSITION"],
                "rowSet": [list(r) for r in rows],
            }
        ]
    }


def pos(player_id: int, text: str, groups: tuple[PositionGroup, ...]) -> PlayerPosition:
    return PlayerPosition(player_id, text, groups, SEASON)


# (rows, expected result, number of ids with no readable row) for the R32 duplicate-id rule.
DUPLICATE_CASES = [
    pytest.param([(7, ""), (7, "F-C")], [pos(7, "F-C", (F, C))], 0, id="unreadable-then-readable"),
    pytest.param([(7, "G"), (7, "F-C")], [pos(7, "G", (G,))], 0, id="both-readable-first-wins"),
    pytest.param([(7, "G"), (7, "")], [pos(7, "G", (G,))], 0, id="readable-then-unreadable"),
    pytest.param([(7, ""), (7, None), (7, "X")], [], 1, id="all-unreadable-count-once"),
    pytest.param(
        [(5, ""), (6, "C"), (5, "F"), (8, "G")],
        [pos(6, "C", (C,)), pos(5, "F", (F,)), pos(8, "G", (G,))],
        0,
        id="output-in-winning-row-order",
    ),
    pytest.param(
        [(1, ""), (1, None), (2, "C"), (3, "X"), (4, ""), (4, "G")],
        [pos(2, "C", (C,)), pos(4, "G", (G,))],
        2,
        id="count-ids-not-rows",
    ),
    pytest.param(
        [(7, "F"), (7, "X"), (7, "G"), (7, "")], [pos(7, "F", (F,))], 0, id="many-rows-one-id"
    ),
]


@pytest.mark.parametrize(("rows", "expected", "unreadable"), DUPLICATE_CASES)
def test_duplicate_ids_first_readable_row_wins_in_winning_row_order(
    rows: list[tuple[object, object]],
    expected: list[PlayerPosition],
    unreadable: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        result = parse_player_positions(id_text_raw(rows), SEASON)
    assert result == expected
    logged = [(r.levelno, r.getMessage()) for r in caplog.records]
    if unreadable:
        message = f"skipped {unreadable} player ids with no readable position"
        assert logged == [(logging.WARNING, message)]
    else:
        assert logged == []


def test_empty_row_set_gives_empty_list_and_no_warning(
    index_raw: Raw, caplog: pytest.LogCaptureFixture
) -> None:
    index_raw["resultSets"][0]["rowSet"] = []
    with caplog.at_level(logging.WARNING):
        assert parse_player_positions(index_raw, SEASON) == []
    assert caplog.records == []


def test_nothing_skipped_logs_no_warning(index_raw: Raw, caplog: pytest.LogCaptureFixture) -> None:
    rs = index_raw["resultSets"][0]
    rs["rowSet"] = [r for r in rs["rowSet"] if r[0] not in (EMPTY_ID, NULL_ID)]
    with caplog.at_level(logging.WARNING):
        result = parse_player_positions(index_raw, SEASON)
    assert len(result) == 320
    assert caplog.records == []


def malformed_copies(raw: Raw) -> list[tuple[Raw, type[Exception]]]:
    no_set = copy.deepcopy(raw)
    no_set["resultSets"][0]["name"] = "Other"
    no_header = copy.deepcopy(raw)
    no_header["resultSets"][0]["headers"][col(raw, "POSITION")] = "POS"
    null_id = copy.deepcopy(raw)
    set_value(null_id, 3, "PERSON_ID", None)
    str_id = copy.deepcopy(raw)
    set_value(str_id, 3, "PERSON_ID", "203999")
    return [(no_set, KeyError), (no_header, KeyError), (null_id, TypeError), (str_id, TypeError)]


def test_malformed_index_raises_key_error_or_type_error(index_raw: Raw) -> None:
    for body, error in malformed_copies(index_raw):
        with pytest.raises(error) as info:
            parse_player_positions(body, SEASON)
        assert type(info.value) is error


def test_bool_person_id_is_type_error(index_raw: Raw) -> None:
    set_value(index_raw, 0, "PERSON_ID", True)
    with pytest.raises(TypeError, match=r"^PERSON_ID must be an int, got True$"):
        parse_player_positions(index_raw, SEASON)


def test_non_string_position_is_type_error(index_raw: Raw) -> None:
    set_value(index_raw, 0, "POSITION", 7)
    with pytest.raises(TypeError, match=r"^POSITION must be a str, got 7$"):
        parse_player_positions(index_raw, SEASON)


# fetch and get


def test_fetch_player_positions_calls_player_index_once_and_returns_its_dict(
    monkeypatch: pytest.MonkeyPatch, index_raw: Raw
) -> None:
    fake = Fake([index_raw])
    monkeypatch.setattr(mod, "PlayerIndex", fake)
    p, _ = provider(timeout_s=12.5)
    assert p.fetch_player_positions("2023-24") is index_raw
    assert fake.calls == [{"season": "2023-24", "league_id": "00", "timeout": 12.5}]


def test_get_player_positions_retries_connection_errors_then_parses(
    monkeypatch: pytest.MonkeyPatch, index_raw: Raw
) -> None:
    boom = requests.exceptions.ConnectionError("down")
    fake = Fake([boom, boom, index_raw])
    monkeypatch.setattr(mod, "PlayerIndex", fake)
    p, sleeps = provider()
    assert p.get_player_positions(SEASON) == parse_player_positions(index_raw, SEASON)
    assert len(fake.calls) == 3
    assert sleeps.calls == [2.0, 4.0]


def test_get_player_positions_is_spaced_after_a_previous_call(
    monkeypatch: pytest.MonkeyPatch, index_raw: Raw
) -> None:
    order: list[str] = []
    players = Fake([load("common_all_players.json")])
    index = Fake([index_raw])

    def players_call(**kwargs: object) -> Fake:
        order.append("players")
        return players(**kwargs)

    def index_call(**kwargs: object) -> Fake:
        order.append("index")
        return index(**kwargs)

    monkeypatch.setattr(mod, "CommonAllPlayers", players_call)
    monkeypatch.setattr(mod, "PlayerIndex", index_call)
    p, sleeps = provider()
    sleeps_at: list[int] = []
    real_sleep = p.sleep

    def recording_sleep(seconds: float) -> None:
        sleeps_at.append(len(order))
        real_sleep(seconds)

    p.sleep = recording_sleep
    p.get_players(SEASON)
    p.get_player_positions(SEASON)
    assert order == ["players", "index"]
    assert len(sleeps.calls) == 1
    assert 0 < sleeps.calls[0] <= p.min_interval_s
    assert sleeps_at == [1]


def test_get_player_positions_malformed_response_is_provider_error_not_retried(
    monkeypatch: pytest.MonkeyPatch, index_raw: Raw
) -> None:
    for body, error in malformed_copies(index_raw):
        fake = Fake([body])
        monkeypatch.setattr(mod, "PlayerIndex", fake)
        p, sleeps = provider()
        with pytest.raises(ProviderError) as info:
            p.get_player_positions(SEASON)
        assert str(info.value).startswith("get_player_positions: malformed response: ")
        assert type(info.value.__cause__) is error
        assert len(fake.calls) == 1
        assert sleeps.calls == []


def test_position_provider_protocol_has_only_get_player_positions() -> None:
    # mypy checks that NbaApiStatsProvider fits both protocols; these two assignments fail the
    # type gate if it stops fitting either.
    _positions: PositionProvider = NbaApiStatsProvider()
    _stats: StatsProvider = NbaApiStatsProvider()
    assert {n for n in vars(PositionProvider) if not n.startswith("_")} == {"get_player_positions"}


# fixtures


def meta_note(name: str) -> str:
    meta = load(name)["meta"]
    assert list(meta) == ["note"]
    note: str = meta["note"]
    return note


@pytest.mark.parametrize(
    ("name", "season"), [("player_index.json", SEASON), ("player_index_2023-24.json", "2023-24")]
)
def test_index_fixtures_match_the_nba_api_shape(name: str, season: str) -> None:
    raw = load(name)
    assert raw["resource"] == "playerindex"
    assert raw["parameters"] == {"LeagueID": "00", "Season": season}
    assert len(raw["resultSets"]) == 1
    result_set = raw["resultSets"][0]
    assert result_set["name"] == "PlayerIndex"
    assert result_set["headers"] == PlayerIndex.expected_data["PlayerIndex"]
    assert {len(r) for r in result_set["rowSet"]} == {len(result_set["headers"])}


def test_player_index_covers_tracked_players_and_the_game_log_players(index_raw: Raw) -> None:
    config = tomllib.loads((ROOT / "config" / "bot.toml").read_text())
    tracked = {p["id"] for p in config["players"]}
    log = load("league_game_log_players.json")
    log_ids = {r[1] for r in rows_of(log)}
    ids = [r[0] for r in rows_of(index_raw)]
    assert len(tracked) == 6
    assert tracked <= set(ids)
    assert log_ids <= set(ids)
    assert len(ids) == len(set(ids)) == len(tracked | log_ids)
    texts = [r[col(index_raw, "POSITION")] for r in rows_of(index_raw)]
    assert "" in texts and None in texts
    assert "F-C" in texts and "Guard-Forward" in texts


def test_past_season_log_fixture_parses_to_one_log_per_row() -> None:
    raw = load("league_game_log_players_2023-24.json")
    current = load("league_game_log_players.json")
    assert list(raw) == list(current)
    assert raw["resource"] == current["resource"]
    assert raw["parameters"] == {**current["parameters"], "Season": "2023-24"}
    assert raw["resultSets"][0]["headers"] == current["resultSets"][0]["headers"]
    teams = {t.abbr: t.team_id for t in parse_teams(static_teams.get_teams())}
    logs = parse_player_game_logs(raw, "2023-24", teams)
    assert len(logs) == len(rows_of(raw))
    assert {log.season for log in logs} == {"2023-24"}
    assert all(date(2023, 10, 24) <= log.game_date <= date(2024, 4, 14) for log in logs)
    game_ids = {r[col(raw, "GAME_ID")] for r in rows_of(raw)}
    assert len(game_ids) == 3
    config = tomllib.loads((ROOT / "config" / "bot.toml").read_text())
    tracked = {p["id"] for p in config["players"]}
    for game_id in game_ids:
        in_game = [r for r in rows_of(raw) if r[col(raw, "GAME_ID")] == game_id]
        assert game_id.startswith("00223")
        assert {r[col(raw, "SEASON_ID")] for r in in_game} == {"22023"}
        assert len({r[col(raw, "TEAM_ID")] for r in in_game}) == 2
        assert tracked & {r[col(raw, "PLAYER_ID")] for r in in_game}


def test_past_season_index_and_log_cover_the_same_players() -> None:
    index = load("player_index_2023-24.json")
    log = load("league_game_log_players_2023-24.json")
    index_ids = [r[0] for r in rows_of(index)]
    assert len(index_ids) == len(set(index_ids))
    assert set(index_ids) == {r[col(log, "PLAYER_ID")] for r in rows_of(log)}


@pytest.mark.parametrize(
    ("name", "shape_source"),
    [
        ("player_index.json", "PlayerIndex.expected_data"),
        ("player_index_2023-24.json", "PlayerIndex.expected_data"),
        ("league_game_log_players_2023-24.json", "league_game_log_players.json"),
    ],
)
def test_hand_made_fixtures_are_labelled(name: str, shape_source: str) -> None:
    note = meta_note(name)
    assert note.startswith("HAND-MADE")
    assert "not captured" in note
    assert "7.3 item 3" in note
    assert shape_source in note


def test_warnings_has_a_projection_data_04_row_naming_all_three_fixtures() -> None:
    paths = [
        f"tests/fixtures/nba_api/{n}"
        for n in (
            "player_index.json",
            "player_index_2023-24.json",
            "league_game_log_players_2023-24.json",
        )
    ]
    lines = (ROOT / "docs" / "factory" / "warnings.md").read_text().splitlines()
    cells = [line.split("|") for line in lines]
    matching = [
        c for c in cells if c[1:2] == [" projection-data/04 "] and all(p in c[2] for p in paths)
    ]
    assert len(matching) >= 1
