"""Validator tests for projection-data ticket 01 (typed store row helpers, keyword TeamSeasonStats).

Each test names the acceptance criterion it checks. Criterion 1 (the existing suite still
passes) and criterion 8 (the four gates and 80% coverage) are the full-suite run and the CI
gates themselves; no single test can stand for them. Criteria 2 to 4 read the source of
nba_bot/storage/sqlite_store.py; criteria 5 to 7 round-trip every record type through a real
SQLite file under tmp_path. Nothing here calls the NBA API or Discord.
"""

from __future__ import annotations

import ast
import dataclasses
import io
import sqlite3
import tokenize
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
    TeamSeasonStats,
)
from nba_bot.storage.base import PostRecord, ProjectionResult, StoredProjection
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
STORE_SOURCE = ROOT / "nba_bot" / "storage" / "sqlite_store.py"

SEASON = "2026-27"
GAME_DAY = date(2026, 11, 27)
TIP = datetime(2026, 11, 28, 0, 30, tzinfo=UTC)
T1 = datetime(2026, 11, 27, 23, 35, 1, tzinfo=UTC)
T2 = datetime(2026, 11, 27, 23, 36, 2, tzinfo=UTC)
T3 = datetime(2026, 11, 28, 5, 7, 8, tzinfo=UTC)
T4 = datetime(2026, 11, 28, 5, 9, 10, tzinfo=UTC)


@pytest.fixture
def store(tmp_path: Path) -> SqliteStore:
    return SqliteStore(tmp_path / "bot.db")


def _tree() -> ast.Module:
    return ast.parse(STORE_SOURCE.read_text(encoding="utf-8"))


def _call_name(call: ast.Call) -> str | None:
    return call.func.id if isinstance(call.func, ast.Name) else None


# ---- criterion 2: no `type: ignore` comment ----


def test_criterion_2_no_comment_contains_type_ignore() -> None:
    source = STORE_SOURCE.read_text(encoding="utf-8")
    comments = [
        tok.string
        for tok in tokenize.generate_tokens(io.StringIO(source).readline)
        if tok.type == tokenize.COMMENT
    ]
    assert comments, "the module should still have comments, or this check reads nothing"
    offending = [c for c in comments if "type: ignore" in c]
    assert offending == []


# ---- criterion 3: no int(str(...)) or float(str(...)) ----


def test_criterion_3_no_int_or_float_of_str_call() -> None:
    offending: list[int] = []
    int_float_calls = 0
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Call) and _call_name(node) in ("int", "float"):
            int_float_calls += 1
            for arg in [*node.args, *(k.value for k in node.keywords)]:
                if isinstance(arg, ast.Call) and _call_name(arg) == "str":
                    offending.append(node.lineno)
    assert int_float_calls > 0, (
        "the module should still call int/float, or this check reads nothing"
    )
    assert offending == []


# ---- criterion 4: TeamSeasonStats is only ever called with keyword arguments ----


def test_criterion_4_team_season_stats_calls_use_keywords_only() -> None:
    calls = [
        node
        for node in ast.walk(_tree())
        if isinstance(node, ast.Call) and _call_name(node) == "TeamSeasonStats"
    ]
    assert calls, "the module must still build TeamSeasonStats"
    bad = [c.lineno for c in calls if c.args or any(k.arg is None for k in c.keywords)]
    assert bad == []


# ---- criterion 5: team_stats_as_of round trip ----


def _stats(team_id: int, season: str, games_played: int, base: float) -> TeamSeasonStats:
    return TeamSeasonStats(
        team_id=team_id,
        season=season,
        games_played=games_played,
        pace=base + 1.5,
        def_rating=base + 2.25,
        opp_pts_per100=base + 3.5,
        opp_reb_per100=base + 4.75,
        opp_ast_per100=base + 5.5,
    )


def test_criterion_5_team_stats_as_of_returns_saved_record_exactly(store: SqliteStore) -> None:
    older = _stats(1610612743, SEASON, 10, 100.0)
    newer = TeamSeasonStats(
        team_id=1610612743,
        season=SEASON,
        games_played=11,
        pace=101.5,
        def_rating=112.25,
        opp_pts_per100=113.5,
        opp_reb_per100=44.75,
        opp_ast_per100=25.5,
    )
    other_team = _stats(1610612738, SEASON, 12, 90.0)
    store.save_team_stats([older, other_team], date(2026, 11, 20), T1)
    store.save_team_stats([newer], date(2026, 11, 25), T2)

    got = store.team_stats_as_of(SEASON, date(2026, 11, 26))

    assert set(got) == {1610612743, 1610612738}
    result = got[1610612743]
    assert result == newer
    assert other_team == got[1610612738]
    for field in dataclasses.fields(TeamSeasonStats):
        assert getattr(result, field.name) == getattr(newer, field.name), field.name
    assert type(result.team_id) is int
    assert type(result.season) is str
    assert type(result.games_played) is int
    for name in ("pace", "def_rating", "opp_pts_per100", "opp_reb_per100", "opp_ast_per100"):
        assert type(getattr(result, name)) is float, name


# ---- criterion 6: PlayerGameLog round trip ----


def _log() -> PlayerGameLog:
    return PlayerGameLog(
        game_id="0022600301",
        player_id=203999,
        team_id=1610612743,
        opponent_team_id=1610612738,
        season=SEASON,
        game_date=GAME_DAY,
        is_home=True,
        minutes=31.0,
        pts=27,
        reb=11,
        ast=9,
        oreb=3,
        dreb=8,
        fgm=10,
        fga=19,
        fg3m=2,
        fg3a=5,
        ftm=4,
        fta=6,
        stl=12,
        blk=1,
        tov=13,
        pf=14,
        plus_minus=-7,
    )


def _assert_log_types(log: PlayerGameLog) -> None:
    assert type(log.game_date) is date
    assert type(log.is_home) is bool
    assert type(log.minutes) is float
    for field in dataclasses.fields(PlayerGameLog):
        if field.name in {"game_id", "season"}:
            assert type(getattr(log, field.name)) is str, field.name
        elif field.name not in {"game_date", "is_home", "minutes"}:
            assert type(getattr(log, field.name)) is int, field.name


def test_criterion_6_game_log_round_trips_through_both_readers(store: SqliteStore) -> None:
    saved = _log()
    values = [getattr(saved, f.name) for f in dataclasses.fields(PlayerGameLog)]
    assert len(values) == 24
    ints = [v for v in values if type(v) is int]
    assert len(ints) == len(set(ints)), "stat and id fields must all be distinct"
    store.upsert_player_game_logs([saved])

    by_key = store.get_game_log(saved.game_id, saved.player_id)
    before = store.player_logs_before(saved.player_id, SEASON, date(2026, 11, 28))

    assert by_key == saved
    assert before == [saved]
    assert by_key is not None
    _assert_log_types(by_key)
    _assert_log_types(before[0])
    for field in dataclasses.fields(PlayerGameLog):
        assert getattr(by_key, field.name) == getattr(saved, field.name), field.name
        assert getattr(before[0], field.name) == getattr(saved, field.name), field.name


def test_criterion_6_is_home_false_and_fractional_minutes_round_trip(store: SqliteStore) -> None:
    saved = dataclasses.replace(_log(), is_home=False, minutes=28.5, plus_minus=12)
    store.upsert_player_game_logs([saved])
    got = store.get_game_log(saved.game_id, saved.player_id)
    assert got == saved
    assert got is not None
    assert got.is_home is False
    assert got.minutes == 28.5
    assert got.plus_minus == 12


# ---- criterion 7: projections, results, posts ----


def _seed_game(store: SqliteStore) -> None:
    store.upsert_games(
        [
            ScheduledGame(
                "0022600301",
                SEASON,
                GAME_DAY,
                TIP,
                1610612743,
                1610612738,
                GameStatus.FINAL,
            ),
            ScheduledGame(
                "0022600302",
                SEASON,
                GAME_DAY,
                TIP,
                1610612744,
                1610612739,
                GameStatus.FINAL,
            ),
        ],
        T1,
    )


def _projection(game_id: str, player_id: int, pts: float) -> Projection:
    return Projection(
        player_id=player_id,
        game_id=game_id,
        model_name="baseline",
        model_version="v7",
        stats=StatLine(pts=pts, reb=7.25, ast=5.5),
        expected_minutes=33.75,
        details={"pace_factor": 1.0625, "minutes_trend": -0.5},
    )


def _publish(store: SqliteStore, projection_id: int, game_id: str, player_id: int) -> None:
    key = f"pregame:{game_id}:{player_id}"
    store.claim_post(
        PostRecord(
            post_key=key,
            kind=PostKind.PREGAME,
            content="c",
            status=PostStatus.CLAIMED,
            run_id="run-1",
            claimed_at=T2,
            game_id=game_id,
            player_id=player_id,
            projection_id=projection_id,
        )
    )
    store.mark_sent(key, "m-" + key, T3)


def test_criterion_7_projection_round_trips_with_exact_types(store: SqliteStore) -> None:
    _seed_game(store)
    projection = _projection("0022600301", 203999, 24.5)
    pid = store.save_projection(projection, T1)

    got = store.get_projection(pid)

    assert got == StoredProjection(projection_id=pid, projection=projection, created_at=T1)
    assert got is not None
    assert type(got.projection_id) is int
    assert type(got.projection.player_id) is int
    assert type(got.projection.stats.pts) is float
    assert type(got.projection.stats.reb) is float
    assert type(got.projection.stats.ast) is float
    assert type(got.projection.expected_minutes) is float
    assert got.created_at.tzinfo is not None
    assert got.created_at.utcoffset() is not None
    assert dict(got.projection.details) == {"pace_factor": 1.0625, "minutes_trend": -0.5}
    assert all(type(v) is float for v in got.projection.details.values())


def test_criterion_7_results_with_and_without_play_round_trip(store: SqliteStore) -> None:
    _seed_game(store)
    played_id = store.save_projection(_projection("0022600301", 203999, 24.5), T1)
    dnp_id = store.save_projection(_projection("0022600302", 203999, 20.25), T1)
    _publish(store, played_id, "0022600301", 203999)
    _publish(store, dnp_id, "0022600302", 203999)
    played = ProjectionResult(
        projection_id=played_id,
        did_play=True,
        actual=StatLine(pts=30.0, reb=6.5, ast=8.25),
        actual_minutes=35.5,
        error=StatLine(pts=5.5, reb=-0.75, ast=2.75),
        evaluated_at=T4,
    )
    dnp = ProjectionResult(
        projection_id=dnp_id,
        did_play=False,
        actual=None,
        actual_minutes=None,
        error=None,
        evaluated_at=T4,
    )
    assert {r.projection_id for r in store.projections_missing_results("baseline")} == {
        played_id,
        dnp_id,
    }
    store.save_result(played)
    store.save_result(dnp)

    got = store.season_results(SEASON, "baseline", 203999, GAME_DAY)

    assert sorted(got, key=lambda r: r.projection_id) == [played, dnp]
    by_id = {r.projection_id: r for r in got}
    p, d = by_id[played_id], by_id[dnp_id]
    assert type(p.projection_id) is int
    assert p.did_play is True
    assert p.actual is not None and p.error is not None
    for line in (p.actual, p.error):
        assert type(line.pts) is float
        assert type(line.reb) is float
        assert type(line.ast) is float
    assert type(p.actual_minutes) is float
    assert p.evaluated_at.utcoffset() is not None
    assert d.did_play is False
    assert d.actual is None
    assert d.actual_minutes is None
    assert d.error is None
    assert d.evaluated_at == T4
    assert store.projections_missing_results("baseline") == []


def test_criterion_7_claimed_post_with_every_optional_field_none(store: SqliteStore) -> None:
    claimed = PostRecord(
        post_key="eval:2026-11-27",
        kind=PostKind.EVAL,
        content="eval body",
        status=PostStatus.CLAIMED,
        run_id="run-9",
        claimed_at=T2,
    )
    assert store.claim_post(claimed) is True

    got = store.get_post("eval:2026-11-27")

    assert got == claimed
    assert got is not None
    assert got.game_id is None
    assert got.player_id is None
    assert got.eval_date is None
    assert got.projection_id is None
    assert got.sent_at is None
    assert got.failed_at is None
    assert got.discord_message_id is None
    assert got.error is None
    assert got.status is PostStatus.CLAIMED
    assert got.kind is PostKind.EVAL
    assert got.claimed_at.utcoffset() is not None
    assert [p.post_key for p in store.claimed_posts("run-9")] == ["eval:2026-11-27"]


def test_criterion_7_sent_post_with_every_optional_field_set(
    store: SqliteStore, tmp_path: Path
) -> None:
    _seed_game(store)
    pid = store.save_projection(_projection("0022600301", 203999, 24.5), T1)
    full = PostRecord(
        post_key="pregame:0022600301:203999",
        kind=PostKind.PREGAME,
        content="full body",
        status=PostStatus.CLAIMED,
        run_id="run-3",
        claimed_at=T2,
        game_id="0022600301",
        player_id=203999,
        eval_date=GAME_DAY,
        projection_id=pid,
    )
    assert store.claim_post(full) is True
    # The Store API sets sent_at and the message id (mark_sent) or failed_at and the error
    # (mark_failed), never both; a row with every optional field set can only be made with raw
    # SQL, which is the case the ticket asks to pin.
    conn = sqlite3.connect(tmp_path / "bot.db")
    try:
        conn.execute(
            "UPDATE posts SET status = ?, sent_at = ?, failed_at = ?, "
            "discord_message_id = ?, error = ? WHERE post_key = ?",
            (
                "sent",
                T3.isoformat(),
                T4.isoformat(),
                "1234567890123",
                "earlier attempt failed",
                full.post_key,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    expected = dataclasses.replace(
        full,
        status=PostStatus.SENT,
        sent_at=T3,
        failed_at=T4,
        discord_message_id="1234567890123",
        error="earlier attempt failed",
    )

    got = store.get_post(full.post_key)

    assert got == expected
    assert got is not None
    assert type(got.player_id) is int
    assert type(got.projection_id) is int
    assert got.projection_id == pid
    assert type(got.eval_date) is date
    assert got.eval_date == GAME_DAY
    assert got.sent_at is not None and got.sent_at.utcoffset() is not None
    assert got.failed_at is not None and got.failed_at.utcoffset() is not None
    assert got.claimed_at.utcoffset() is not None
    assert got.status is PostStatus.SENT
    assert got.kind is PostKind.PREGAME
    assert type(got.discord_message_id) is str
    assert type(got.error) is str


def test_criterion_7_sent_post_through_mark_sent_round_trips(store: SqliteStore) -> None:
    _seed_game(store)
    pid = store.save_projection(_projection("0022600301", 203999, 24.5), T1)
    _publish(store, pid, "0022600301", 203999)

    got = store.get_post("pregame:0022600301:203999")

    assert got == PostRecord(
        post_key="pregame:0022600301:203999",
        kind=PostKind.PREGAME,
        content="c",
        status=PostStatus.SENT,
        run_id="run-1",
        claimed_at=T2,
        game_id="0022600301",
        player_id=203999,
        eval_date=None,
        projection_id=pid,
        sent_at=T3,
        failed_at=None,
        discord_message_id="m-pregame:0022600301:203999",
        error=None,
    )
