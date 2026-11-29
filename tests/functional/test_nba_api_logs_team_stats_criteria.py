"""Validator tests for ticket data-providers/04 (game logs and team stats, R20 and R21).

Each test names the acceptance criterion it checks. Real fixtures only, no network, no real
sleeping. Faults are injected into deep copies of the fixtures.
"""

from __future__ import annotations

import copy
import json
import logging
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import requests

import nba_bot.providers.nba_api_provider as mod
from nba_bot.domain import PlayerGameLog, TeamSeasonStats
from nba_bot.providers.base import ProviderError, StatsProvider
from nba_bot.providers.nba_api_provider import (
    NbaApiStatsProvider,
    parse_player_game_logs,
    parse_players,
    parse_schedule,
    parse_team_stats,
    parse_teams,
)

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "tests" / "fixtures" / "nba_api"
SEASON = "2026-27"
STYPE = "Regular Season"
MALFORMED = (KeyError, IndexError, TypeError, ValueError)
INT_STATS = [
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
]

# criterion 11: a typed assignment that mypy strict checks as part of the gate
_PROVIDER_IS_A_STATS_PROVIDER: StatsProvider = NbaApiStatsProvider()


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


def rowdict(raw: dict[str, Any], i: int) -> dict[str, Any]:
    return dict(zip(rs(raw)["headers"], rows(raw)[i], strict=True))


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


def make_stats_fake(advanced: object, opponent: object) -> type[Any]:
    class Fake:
        calls: list[dict[str, object]] = []

        def __init__(self, **kwargs: object) -> None:
            type(self).calls.append(kwargs)
            self.kind = kwargs["measure_type_detailed_defense"]

        def get_dict(self) -> object:
            return copy.deepcopy(advanced if self.kind == "Advanced" else opponent)

    Fake.calls = []
    return Fake


def make_raising(factory: Callable[[], BaseException]) -> type[Any]:
    class Fake:
        calls: list[dict[str, object]] = []

        def __init__(self, **kwargs: object) -> None:
            type(self).calls.append(kwargs)
            raise factory()

    Fake.calls = []
    return Fake


@pytest.fixture
def teams_by_abbr() -> dict[str, int]:
    return {t.abbr: t.team_id for t in parse_teams(NbaApiStatsProvider().fetch_teams())}


@pytest.fixture
def glog() -> dict[str, Any]:
    return load("league_game_log_players.json")


@pytest.fixture
def adv() -> dict[str, Any]:
    return load("league_dash_team_stats_advanced.json")


@pytest.fixture
def opp() -> dict[str, Any]:
    return load("league_dash_team_stats_opponent_per100.json")


@pytest.fixture
def base_logs(glog: dict[str, Any], teams_by_abbr: dict[str, int]) -> list[PlayerGameLog]:
    return parse_player_game_logs(glog, SEASON, teams_by_abbr)


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


# ---------------- criteria 1-6: parsing the fixtures ----------------


def test_c1_one_log_per_row_distinct_float_minutes(
    glog: dict[str, Any], base_logs: list[PlayerGameLog]
) -> None:
    assert len(base_logs) == len(rows(glog)) > 0
    assert all(g.season == SEASON for g in base_logs)
    assert len({(g.game_id, g.player_id) for g in base_logs}) == len(base_logs)
    assert all(isinstance(g.minutes, float) for g in base_logs)


def test_c2_home_away_and_opponent_from_matchup(
    glog: dict[str, Any], base_logs: list[PlayerGameLog], teams_by_abbr: dict[str, int]
) -> None:
    mi = col(glog, "MATCHUP")
    homes = aways = 0
    for raw_row, log in zip(rows(glog), base_logs, strict=True):
        m = raw_row[mi]
        if " vs. " in m:
            homes += 1
            assert log.is_home is True
            assert log.opponent_team_id == teams_by_abbr[m.split(" vs. ")[1]]
        else:
            assert " @ " in m
            aways += 1
            assert log.is_home is False
            assert log.opponent_team_id == teams_by_abbr[m.split(" @ ")[1]]
    assert homes >= 1 and aways >= 1


@pytest.mark.parametrize("sep", [" vs. ", " @ "])
def test_c3_every_field_of_a_named_row(
    glog: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
    sep: str,
) -> None:
    i = next(k for k in range(len(rows(glog))) if sep in rowdict(glog, k)["MATCHUP"])
    raw = rowdict(glog, i)
    log = base_logs[i]
    assert log.game_id == raw["GAME_ID"]
    assert log.player_id == raw["PLAYER_ID"]
    assert log.team_id == raw["TEAM_ID"]
    assert log.season == SEASON
    assert log.game_date == date.fromisoformat(raw["GAME_DATE"])
    assert log.minutes == float(raw["MIN"])
    for name in INT_STATS:
        assert getattr(log, name.lower()) == raw[name], name
    assert log.is_home is (sep == " vs. ")
    assert log.opponent_team_id == teams_by_abbr[raw["MATCHUP"].split(sep)[1]]


def test_c4_tracked_players_have_logs_and_one_has_fewer_than_five(
    base_logs: list[PlayerGameLog],
) -> None:
    cfg = tomllib.loads((ROOT / "config" / "bot.toml").read_text(encoding="utf-8"))
    ids = [p["id"] for p in cfg["players"]]
    assert len(ids) == 6
    counts = Counter(g.player_id for g in base_logs)
    assert all(counts[i] >= 1 for i in ids)
    assert any(1 <= counts[i] <= 4 for i in ids)


def test_c5_team_stats_30_ordered_and_named_team_matches(
    adv: dict[str, Any], opp: dict[str, Any]
) -> None:
    out = parse_team_stats(adv, opp, SEASON)
    assert len(out) == 30
    ids = [t.team_id for t in out]
    assert ids == sorted(ids) and len(set(ids)) == 30
    a = {r[col(adv, "TEAM_ID")]: dict(zip(rs(adv)["headers"], r, strict=True)) for r in rows(adv)}
    o = {r[col(opp, "TEAM_ID")]: dict(zip(rs(opp)["headers"], r, strict=True)) for r in rows(opp)}
    for t in out:
        assert t.season == SEASON
        assert t.games_played == a[t.team_id]["GP"]
        assert t.pace == a[t.team_id]["PACE"]
        assert t.def_rating == a[t.team_id]["DEF_RATING"]
        assert t.opp_pts_per100 == o[t.team_id]["OPP_PTS"]
        assert t.opp_reb_per100 == o[t.team_id]["OPP_REB"]
        assert t.opp_ast_per100 == o[t.team_id]["OPP_AST"]


def permute(raw: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(raw)
    n = len(rs(out)["headers"])
    order = list(range(n))[::-1]
    order = order[1:] + order[:1]
    rs(out)["headers"] = [rs(raw)["headers"][k] for k in order]
    rs(out)["rowSet"] = [[r[k] for k in order] for r in rows(raw)]
    assert rs(out)["headers"] != rs(raw)["headers"]
    return out


def test_c6_column_permutation_gives_same_results(
    glog: dict[str, Any],
    adv: dict[str, Any],
    opp: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
) -> None:
    assert parse_player_game_logs(permute(glog), SEASON, teams_by_abbr) == base_logs
    assert parse_team_stats(permute(adv), permute(opp), SEASON) == parse_team_stats(
        adv, opp, SEASON
    )


# ---------------- criteria 7-11: fetch args, spacing, retry, typing ----------------


def test_c7_game_log_fetch_args_and_result(
    monkeypatch: pytest.MonkeyPatch, glog: dict[str, Any], base_logs: list[PlayerGameLog]
) -> None:
    fake = make_fake(glog)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    out = NbaApiStatsProvider(sleep=Recorder()).get_player_game_logs(SEASON, STYPE)
    assert out == base_logs
    assert fake.calls == [
        {
            "player_or_team_abbreviation": "P",
            "season": SEASON,
            "season_type_all_star": STYPE,
            "timeout": 30.0,
        }
    ]


def test_c8_team_stats_fetch_args_and_result(
    monkeypatch: pytest.MonkeyPatch, adv: dict[str, Any], opp: dict[str, Any]
) -> None:
    fake = make_stats_fake(adv, opp)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    out = NbaApiStatsProvider(sleep=Recorder()).get_team_stats(SEASON, STYPE)
    assert out == parse_team_stats(adv, opp, SEASON)
    assert len(fake.calls) == 2
    by_kind = {c["measure_type_detailed_defense"]: c for c in fake.calls}
    assert set(by_kind) == {"Advanced", "Opponent"}
    assert by_kind["Opponent"]["per_mode_detailed"] == "Per100Possessions"
    for c in fake.calls:
        assert c["season"] == SEASON
        assert c["season_type_all_star"] == STYPE
        assert c["timeout"] == 30.0


def test_c9_five_constructions_and_spacing_before_all_but_first(
    monkeypatch: pytest.MonkeyPatch, adv: dict[str, Any], opp: dict[str, Any]
) -> None:
    sched = make_fake(load("schedule_league_v2.json"))
    players = make_fake(load("common_all_players.json"))
    logs = make_fake(load("league_game_log_players.json"))
    stats = make_stats_fake(adv, opp)
    monkeypatch.setattr(mod, "ScheduleLeagueV2", sched)
    monkeypatch.setattr(mod, "CommonAllPlayers", players)
    monkeypatch.setattr(mod, "LeagueGameLog", logs)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", stats)
    rec = Recorder()
    p = NbaApiStatsProvider(sleep=rec)
    p.get_season_schedule(SEASON)
    p.get_teams()
    p.get_players(SEASON)
    p.get_player_game_logs(SEASON, STYPE)
    p.get_team_stats(SEASON, STYPE)
    total = len(sched.calls) + len(players.calls) + len(logs.calls) + len(stats.calls)
    assert total == 5
    assert len(rec.sleeps) == 4
    assert all(0 < s <= 0.7 for s in rec.sleeps)


def test_c9_game_logs_does_not_hit_network_for_teams(
    monkeypatch: pytest.MonkeyPatch, glog: dict[str, Any]
) -> None:
    """get_player_game_logs builds teams_by_abbr with no extra network call or spacing."""
    fake = make_fake(glog)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    rec = Recorder()
    NbaApiStatsProvider(sleep=rec).get_player_game_logs(SEASON, STYPE)
    assert len(fake.calls) == 1
    assert rec.sleeps == []


def test_c10_timeout_retried_then_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = make_raising(requests.exceptions.Timeout)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_player_game_logs(SEASON, STYPE)
    assert len(fake.calls) == 4
    assert isinstance(ei.value.__cause__, requests.exceptions.Timeout)


def test_c10_team_stats_timeout_retried_then_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = make_raising(requests.exceptions.Timeout)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    with pytest.raises(ProviderError):
        NbaApiStatsProvider(sleep=Recorder()).get_team_stats(SEASON, STYPE)
    assert len(fake.calls) == 4  # the first (Advanced) fetch exhausts its retries


def test_c11_provider_satisfies_stats_provider_under_mypy_strict(tmp_path: Path) -> None:
    src = tmp_path / "check_protocol.py"
    src.write_text(
        "from nba_bot.providers.base import StatsProvider\n"
        "from nba_bot.providers.nba_api_provider import NbaApiStatsProvider\n"
        "p: StatsProvider = NbaApiStatsProvider()\n"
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
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------- criteria 12-19: bad rows (R20) ----------------


def test_c12_null_stat_skips_row_with_one_warning(
    glog: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad = copy.deepcopy(glog)
    i = 5
    info = rowdict(glog, i)
    rows(bad)[i][col(bad, "PTS")] = None
    with caplog.at_level(logging.DEBUG):
        out = parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert out == base_logs[:i] + base_logs[i + 1 :]
    ws = warnings_of(caplog)
    assert len(ws) == 1 and ws[0].levelno == logging.WARNING
    msg = ws[0].getMessage()
    assert info["GAME_ID"] in msg and str(info["PLAYER_ID"]) in msg and "PTS" in msg


@pytest.mark.parametrize("nulls", [["MIN"], ["MIN", "REB"]])
def test_c13_null_minutes_skips_row_with_one_warning(
    glog: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
    nulls: list[str],
) -> None:
    bad = copy.deepcopy(glog)
    i = 7
    for n in nulls:
        rows(bad)[i][col(bad, n)] = None
    with caplog.at_level(logging.DEBUG):
        out = parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert out == base_logs[:i] + base_logs[i + 1 :]
    ws = warnings_of(caplog)
    assert len(ws) == 1
    assert nulls[0] in ws[0].getMessage()


@pytest.mark.parametrize("name", INT_STATS)
def test_c12_every_stored_stat_column_triggers_skip(
    glog: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
    name: str,
) -> None:
    bad = copy.deepcopy(glog)
    rows(bad)[3][col(bad, name)] = None
    with caplog.at_level(logging.DEBUG):
        out = parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert out == base_logs[:3] + base_logs[4:]
    ws = warnings_of(caplog)
    assert len(ws) == 1 and name in ws[0].getMessage()


def test_c14_null_in_unstored_column_ignored(
    glog: dict[str, Any],
    base_logs: list[PlayerGameLog],
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad = copy.deepcopy(glog)
    for r in rows(bad):
        r[col(bad, "FG_PCT")] = None
        r[col(bad, "FANTASY_PTS")] = None
        r[col(bad, "WL")] = None
    with caplog.at_level(logging.DEBUG):
        out = parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert out == base_logs
    assert warnings_of(caplog) == []


def test_c15_unknown_opponent_raises_naming_abbr_and_game(
    glog: dict[str, Any], teams_by_abbr: dict[str, int]
) -> None:
    bad = copy.deepcopy(glog)
    i = 11
    info = rowdict(glog, i)
    rows(bad)[i][col(bad, "MATCHUP")] = "DEN vs. XYZ"
    with pytest.raises(ProviderError) as ei:
        parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert "XYZ" in str(ei.value) and info["GAME_ID"] in str(ei.value)


def test_c16_matchup_without_separator_raises_naming_text_and_game(
    glog: dict[str, Any], teams_by_abbr: dict[str, int]
) -> None:
    bad = copy.deepcopy(glog)
    i = 12
    info = rowdict(glog, i)
    rows(bad)[i][col(bad, "MATCHUP")] = "DEN - LAL"
    with pytest.raises(ProviderError) as ei:
        parse_player_game_logs(bad, SEASON, teams_by_abbr)
    assert "DEN - LAL" in str(ei.value) and info["GAME_ID"] in str(ei.value)


def test_c15_bad_row_after_a_skipped_row_still_raises(
    glog: dict[str, Any], teams_by_abbr: dict[str, int]
) -> None:
    """R20: the whole resource fails; a skipped null row must not mask a bad opponent."""
    bad = copy.deepcopy(glog)
    rows(bad)[2][col(bad, "PTS")] = None
    rows(bad)[20][col(bad, "MATCHUP")] = "DEN vs. XYZ"
    with pytest.raises(ProviderError, match="XYZ"):
        parse_player_game_logs(bad, SEASON, teams_by_abbr)


def test_c17_team_stats_inconsistencies_raise_naming_team(
    adv: dict[str, Any], opp: dict[str, Any]
) -> None:
    tid = rows(adv)[4][col(adv, "TEAM_ID")]

    # (a) missing from opponent
    o = copy.deepcopy(opp)
    rs(o)["rowSet"] = [r for r in rows(o) if r[col(o, "TEAM_ID")] != tid]
    with pytest.raises(ProviderError, match=str(tid)):
        parse_team_stats(adv, o, SEASON)

    # (b) missing from advanced
    a = copy.deepcopy(adv)
    rs(a)["rowSet"] = [r for r in rows(a) if r[col(a, "TEAM_ID")] != tid]
    with pytest.raises(ProviderError, match=str(tid)):
        parse_team_stats(a, opp, SEASON)

    # (c) duplicated row
    a = copy.deepcopy(adv)
    rows(a).append(list(rows(a)[4]))
    with pytest.raises(ProviderError, match=str(tid)):
        parse_team_stats(a, opp, SEASON)

    # (c') duplicated row in the opponent response
    o = copy.deepcopy(opp)
    rows(o).append(list(rows(o)[4]))
    with pytest.raises(ProviderError, match=str(tid)):
        parse_team_stats(adv, o, SEASON)


@pytest.mark.parametrize(
    ("which", "column"),
    [
        ("adv", "GP"),
        ("adv", "PACE"),
        ("adv", "DEF_RATING"),
        ("opp", "OPP_PTS"),
        ("opp", "OPP_REB"),
        ("opp", "OPP_AST"),
    ],
)
def test_c17_null_in_read_column_raises_naming_team(
    adv: dict[str, Any], opp: dict[str, Any], which: str, column: str
) -> None:
    a, o = copy.deepcopy(adv), copy.deepcopy(opp)
    target = a if which == "adv" else o
    tid = rows(target)[9][col(target, "TEAM_ID")]
    rows(target)[9][col(target, column)] = None
    with pytest.raises(ProviderError, match=str(tid)):
        parse_team_stats(a, o, SEASON)


def test_c18_null_in_unread_team_column_ignored(adv: dict[str, Any], opp: dict[str, Any]) -> None:
    base = parse_team_stats(adv, opp, SEASON)
    a, o = copy.deepcopy(adv), copy.deepcopy(opp)
    for c in ("W", "PIE", "TEAM_NAME"):
        rows(a)[3][col(a, c)] = None
    rows(o)[3][col(o, "OPP_FG_PCT")] = None
    out = parse_team_stats(a, o, SEASON)
    assert out == base and len(out) == 30
    assert all(isinstance(t, TeamSeasonStats) for t in out)


def test_c19_empty_row_lists_parse_to_empty_without_warning(
    glog: dict[str, Any],
    adv: dict[str, Any],
    opp: dict[str, Any],
    teams_by_abbr: dict[str, int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    g, a, o = copy.deepcopy(glog), copy.deepcopy(adv), copy.deepcopy(opp)
    for raw in (g, a, o):
        rs(raw)["rowSet"] = []
    with caplog.at_level(logging.DEBUG):
        assert parse_player_game_logs(g, SEASON, teams_by_abbr) == []
        assert parse_team_stats(a, o, SEASON) == []
    assert warnings_of(caplog) == []


# ---------------- criteria 20-22: through the provider ----------------


def test_c20_game_log_provider_error_passes_through_unchanged(
    monkeypatch: pytest.MonkeyPatch, glog: dict[str, Any]
) -> None:
    bad = copy.deepcopy(glog)
    rows(bad)[11][col(bad, "MATCHUP")] = "DEN vs. XYZ"
    fake = make_fake(bad)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_player_game_logs(SEASON, STYPE)
    assert "XYZ" in str(ei.value)
    assert "malformed response" not in str(ei.value)
    assert len(fake.calls) == 1
    assert rec.sleeps == []


def test_c20_team_stats_provider_error_passes_through_unchanged(
    monkeypatch: pytest.MonkeyPatch, adv: dict[str, Any], opp: dict[str, Any]
) -> None:
    tid = rows(adv)[4][col(adv, "TEAM_ID")]
    o = copy.deepcopy(opp)
    rs(o)["rowSet"] = [r for r in rows(o) if r[col(o, "TEAM_ID")] != tid]
    fake = make_stats_fake(adv, o)
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_team_stats(SEASON, STYPE)
    assert str(tid) in str(ei.value) and "malformed response" not in str(ei.value)
    assert len(fake.calls) == 2
    assert len(rec.sleeps) == 1 and 0 < rec.sleeps[0] <= 0.7


def assert_malformed(exc: ProviderError, method: str) -> None:
    assert str(exc).startswith(f"{method}: malformed response: ")
    assert isinstance(exc.__cause__, MALFORMED)


def test_c21_empty_resultsets_is_malformed_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = make_fake({"resultSets": []})
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_player_game_logs(SEASON, STYPE)
    assert_malformed(ei.value, "get_player_game_logs")
    assert len(fake.calls) == 1
    assert rec.sleeps == []


@pytest.mark.parametrize("name", ["PLAYER_ID", "GAME_ID", "TEAM_ID", "GAME_DATE", "MATCHUP"])
def test_c21_null_identity_column_is_malformed_not_skipped(
    monkeypatch: pytest.MonkeyPatch,
    glog: dict[str, Any],
    teams_by_abbr: dict[str, int],
    name: str,
) -> None:
    bad = copy.deepcopy(glog)
    rows(bad)[6][col(bad, name)] = None
    with pytest.raises(MALFORMED):
        parse_player_game_logs(bad, SEASON, teams_by_abbr)
    fake = make_fake(bad)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_player_game_logs(SEASON, STYPE)
    assert_malformed(ei.value, "get_player_game_logs")
    assert len(fake.calls) == 1
    assert rec.sleeps == []


def test_c21_missing_identity_column_is_malformed(
    monkeypatch: pytest.MonkeyPatch, glog: dict[str, Any]
) -> None:
    bad = copy.deepcopy(glog)
    k = col(bad, "GAME_ID")
    rs(bad)["headers"].pop(k)
    for r in rows(bad):
        r.pop(k)
    fake = make_fake(bad)
    monkeypatch.setattr(mod, "LeagueGameLog", fake)
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=Recorder()).get_player_game_logs(SEASON, STYPE)
    assert_malformed(ei.value, "get_player_game_logs")


def test_c22_team_stats_body_without_resultsets_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = make_stats_fake({}, {})
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_team_stats(SEASON, STYPE)
    assert_malformed(ei.value, "get_team_stats")
    assert len(fake.calls) == 2
    assert len(rec.sleeps) == 1 and rec.sleeps[0] <= 0.7


def test_c22_one_good_one_empty_response_is_malformed(
    monkeypatch: pytest.MonkeyPatch, adv: dict[str, Any]
) -> None:
    fake = make_stats_fake(adv, {})
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    rec = Recorder()
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=rec).get_team_stats(SEASON, STYPE)
    assert_malformed(ei.value, "get_team_stats")
    assert len(fake.calls) == 2
    assert len(rec.sleeps) == 1 and rec.sleeps[0] <= 0.7


def test_c22_empty_resultsets_list_is_malformed_for_team_stats(
    monkeypatch: pytest.MonkeyPatch, adv: dict[str, Any]
) -> None:
    fake = make_stats_fake(adv, {"resultSets": []})
    monkeypatch.setattr(mod, "LeagueDashTeamStats", fake)
    with pytest.raises(ProviderError) as ei:
        NbaApiStatsProvider(sleep=Recorder()).get_team_stats(SEASON, STYPE)
    assert_malformed(ei.value, "get_team_stats")
    assert len(fake.calls) == 2


# ---------------- ticket 03 regression guard: other parsers untouched ----------------


def test_ticket03_parsers_still_exported() -> None:
    assert callable(parse_players) and callable(parse_schedule)
