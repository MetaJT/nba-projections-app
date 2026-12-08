"""Unit tests for the typed row helpers in sqlite_store: exact values and exact types."""

from dataclasses import replace
from datetime import UTC, date, datetime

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
from nba_bot.storage.base import PostRecord, ProjectionResult
from nba_bot.storage.sqlite_store import SqliteStore, _float, _int

AT = datetime(2026, 11, 28, 1, 0, tzinfo=UTC)
LATER = datetime(2026, 11, 29, 2, 3, 4, tzinfo=UTC)
FAILED_AT = datetime(2026, 11, 30, 5, 6, 7, tzinfo=UTC)


def _assert_types(obj: object, expected: dict[str, type]) -> None:
    for name, typ in expected.items():
        assert type(getattr(obj, name)) is typ, name


def test_int_and_float_helpers_return_exact_types() -> None:
    assert type(_int(5)) is int
    assert type(_float(2.5)) is float
    assert _float(3) == 3.0
    assert type(_float(3)) is float


def test_team_stats_round_trip_all_fields_distinct() -> None:
    store = SqliteStore(":memory:")
    early = TeamSeasonStats(7, "2026-27", 10, 99.0, 110.0, 111.0, 43.0, 24.0)
    late = TeamSeasonStats(7, "2026-27", 11, 101.5, 112.25, 113.5, 44.75, 25.5)
    store.save_team_stats([early], date(2026, 11, 20), AT)
    store.save_team_stats([late], date(2026, 11, 25), AT)
    got = store.team_stats_as_of("2026-27", date(2026, 11, 30))
    assert got == {7: late}
    _assert_types(
        got[7],
        {
            "team_id": int,
            "season": str,
            "games_played": int,
            "pace": float,
            "def_rating": float,
            "opp_pts_per100": float,
            "opp_reb_per100": float,
            "opp_ast_per100": float,
        },
    )


def test_game_log_round_trip_all_fields_distinct() -> None:
    store = SqliteStore(":memory:")
    log = PlayerGameLog(
        "g9", 101, 102, 103, "2026-27", date(2026, 11, 20), True, 31.0,
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, -7,
    )  # fmt: skip
    store.upsert_player_game_logs([log])
    for got in (
        store.get_game_log("g9", 101),
        store.player_logs_before(101, "2026-27", date(2026, 11, 21))[0],
    ):
        assert got == log
        assert got is not None
        _assert_types(
            got,
            {"game_date": date, "is_home": bool, "minutes": float, "plus_minus": int}
            | {f: int for f in ("pts", "reb", "ast", "oreb", "dreb", "fgm", "fga", "fg3m")}
            | {f: int for f in ("fg3a", "ftm", "fta", "stl", "blk", "tov", "pf")},
        )


def test_game_log_away_game_is_false_bool() -> None:
    store = SqliteStore(":memory:")
    log = PlayerGameLog(
        "g1", 1, 2, 3, "2026-27", date(2026, 11, 1), False, 20.0,
        *range(1, 17),
    )  # fmt: skip
    store.upsert_player_game_logs([log])
    got = store.get_game_log("g1", 1)
    assert got == log
    assert got is not None and got.is_home is False


def _sent_pregame(store: SqliteStore, pid: int, game_id: str, player_id: int) -> None:
    key = f"pregame:{game_id}:{player_id}"
    store.claim_post(
        PostRecord(
            key, PostKind.PREGAME, "t", PostStatus.CLAIMED, "1-1", AT, game_id, player_id, None, pid
        )
    )
    store.mark_sent(key, "m1", AT)


def test_projection_and_results_round_trip() -> None:
    store = SqliteStore(":memory:")
    day = date(2026, 11, 20)
    store.upsert_games(
        [
            ScheduledGame("g1", "2026-27", day, AT, 1, 2, GameStatus.FINAL),
            ScheduledGame("g2", "2026-27", day, AT, 3, 4, GameStatus.FINAL),
        ],
        AT,
    )
    proj = Projection(21, "g1", "baseline", "1.0.0", StatLine(27.5, 12.25, 9.5), 35.5, {"a": 0.5})
    other = Projection(22, "g2", "baseline", "1.0.0", StatLine(1.5, 2.5, 3.5), 10.5, {})
    pid, pid2 = store.save_projection(proj, AT), store.save_projection(other, AT)
    stored = store.get_projection(pid)
    assert stored is not None
    assert stored.projection == proj and stored.created_at == AT
    assert type(stored.projection_id) is int and type(stored.projection.player_id) is int
    _assert_types(stored.projection.stats, {"pts": float, "reb": float, "ast": float})
    assert type(stored.projection.expected_minutes) is float
    _sent_pregame(store, pid, "g1", 21)
    _sent_pregame(store, pid2, "g2", 22)
    assert store.projections_missing_results("baseline") == [stored, store.get_projection(pid2)]

    played = ProjectionResult(
        pid, True, StatLine(31, 10, 8), 36.5, StatLine(3.5, -2.25, -1.5), LATER
    )
    dnp = ProjectionResult(pid2, False, None, None, None, AT)
    store.save_result(played)
    store.save_result(dnp)
    (got,) = store.season_results("2026-27", "baseline", 21, date(2026, 12, 31))
    assert got == played
    assert type(got.projection_id) is int and type(got.did_play) is bool
    assert type(got.actual_minutes) is float and type(got.evaluated_at) is datetime
    assert got.actual is not None and got.error is not None
    _assert_types(got.actual, {"pts": float, "reb": float, "ast": float})
    _assert_types(got.error, {"pts": float, "reb": float, "ast": float})
    (got2,) = store.season_results("2026-27", "baseline", 22, date(2026, 12, 31))
    assert got2 == dnp
    assert got2.actual is None and got2.actual_minutes is None and got2.error is None
    assert got2.did_play is False


def _post_round_trip(store: SqliteStore, post: PostRecord) -> PostRecord:
    assert store.claim_post(post) is True
    got = store.get_post(post.post_key)
    assert got is not None
    return got


def test_post_with_all_optionals_none_round_trips() -> None:
    store = SqliteStore(":memory:")
    post = PostRecord("k1", PostKind.EVAL, "recap", PostStatus.CLAIMED, "100-1", AT)
    got = _post_round_trip(store, post)
    assert got == post
    assert got.game_id is None and got.player_id is None and got.eval_date is None
    assert got.projection_id is None and got.sent_at is None and got.failed_at is None
    assert got.discord_message_id is None and got.error is None


def test_post_with_all_optionals_set_round_trips() -> None:
    store = SqliteStore(":memory:")
    claimed = PostRecord(
        "k2", PostKind.PREGAME, "text", PostStatus.CLAIMED, "100-2", AT,
        "g1", 203999, date(2026, 11, 27), 5,
    )  # fmt: skip
    assert store.claim_post(claimed) is True
    store.mark_sent("k2", "1310000000000000001", LATER)
    store._conn.execute("UPDATE posts SET failed_at = ?, error = 'boom'", (FAILED_AT.isoformat(),))
    got = store.get_post("k2")
    assert got == replace(
        claimed,
        status=PostStatus.SENT,
        sent_at=LATER,
        failed_at=FAILED_AT,
        discord_message_id="1310000000000000001",
        error="boom",
    )
    assert got is not None
    _assert_types(
        got,
        {"player_id": int, "projection_id": int, "eval_date": date, "sent_at": datetime}
        | {"claimed_at": datetime, "failed_at": datetime, "game_id": str, "error": str},
    )
    assert got.sent_at is not None and got.sent_at.tzinfo is not None
