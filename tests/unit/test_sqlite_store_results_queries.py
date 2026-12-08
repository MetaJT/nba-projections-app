"""Unit tests for the published-projection results queries in SqliteStore."""

import inspect
from datetime import UTC, date, datetime, timedelta

from nba_bot.domain import (
    GameStatus,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
)
from nba_bot.storage.base import PostRecord, ProjectionResult, Store
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

AT = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TIP = datetime(2026, 11, 20, 0, 30, tzinfo=UTC)


def _game(
    gid: str,
    day: date = date(2026, 11, 20),
    status: GameStatus = GameStatus.FINAL,
    season: str = "2026-27",
    tip: datetime = TIP,
) -> ScheduledGame:
    return ScheduledGame(gid, season, day, tip, 1, 2, status)


def _proj(
    store: SqliteStore,
    gid: str,
    pid: int = 203999,
    model: str = "baseline",
    post: PostStatus | None = PostStatus.SENT,
    kind: PostKind = PostKind.PREGAME,
) -> int:
    projection_id = store.save_projection(
        Projection(pid, gid, model, "1", StatLine(20.0, 5.0, 5.0), 30.0, {}), AT
    )
    if post is not None:
        key = f"{kind}-{projection_id}"
        store.claim_post(
            PostRecord(
                key,
                kind,
                "t",
                PostStatus.CLAIMED,
                "r1",
                AT,
                game_id=gid,
                player_id=pid,
                projection_id=projection_id,
            )  # fmt: skip
        )
        if post == PostStatus.SENT:
            store.mark_sent(key, "m", AT)
        elif post == PostStatus.FAILED:
            store.mark_failed(key, "e", AT)
    return projection_id


def _result(projection_id: int, did_play: bool = True) -> ProjectionResult:
    if not did_play:
        return ProjectionResult(projection_id, False, None, None, None, AT)
    return ProjectionResult(
        projection_id, True, StatLine(22.0, 4.0, 6.0), 31.5, StatLine(2.0, -1.0, 1.0), AT
    )


def _store(*games: ScheduledGame) -> SqliteStore:
    store = SqliteStore(":memory:")
    store.upsert_games(list(games), AT)
    return store


def _ids(store: SqliteStore, model: str = "baseline") -> list[int]:
    return [s.projection_id for s in store.projections_missing_results(model)]


def test_missing_results_filters() -> None:
    store = _store(
        _game("f"),
        _game("s", status=GameStatus.SCHEDULED),
        _game("p", status=GameStatus.POSTPONED),
        _game("i", status=GameStatus.IN_PROGRESS),
    )
    a = _proj(store, "f", 1)
    _proj(store, "f", 2, post=PostStatus.CLAIMED)
    _proj(store, "f", 3, post=PostStatus.FAILED)
    _proj(store, "f", 4, post=None)
    _proj(store, "s", 5)
    _proj(store, "p", 6)
    _proj(store, "i", 7)
    assert _ids(store) == [a]


def test_missing_results_excludes_saved_result() -> None:
    store = _store(_game("f"))
    a = _proj(store, "f", 1)
    b = _proj(store, "f", 2)
    store.save_result(_result(a))
    assert _ids(store) == [b]


def test_missing_results_requires_pregame_post() -> None:
    store = _store(_game("f"))
    _proj(store, "f", 1, kind=PostKind.OUT)
    assert _ids(store) == []


def test_missing_results_model_filter() -> None:
    store = _store(_game("f"))
    _proj(store, "f", 1, model="baseline")
    m = _proj(store, "f", 2, model="ml_v1")
    assert _ids(store, "ml_v1") == [m]


def test_missing_results_order_and_equality() -> None:
    store = _store(
        _game("late", tip=TIP + timedelta(hours=3)),
        _game("early"),
    )
    x = _proj(store, "late", 1)
    y = _proj(store, "late", 2)
    z = _proj(store, "early", 3)
    got = store.projections_missing_results("baseline")
    assert [s.projection_id for s in got] == [z, x, y]
    for s in got:
        assert s == store.get_projection(s.projection_id)


def test_missing_results_empty() -> None:
    assert SqliteStore(":memory:").projections_missing_results("baseline") == []


def _season_store() -> tuple[SqliteStore, list[ProjectionResult]]:
    store = _store(
        _game("g20", date(2026, 11, 20)),
        _game("g25", date(2026, 11, 25)),
        _game("g27", date(2026, 11, 27)),
        _game("old", date(2026, 3, 1), season="2025-26"),
        _game("g26", date(2026, 11, 26)),
    )
    saved = [
        _result(_proj(store, "g27")),
        _result(_proj(store, "g20")),
        _result(_proj(store, "g25"), did_play=False),
    ]
    for r in saved:
        store.save_result(r)
    saved.sort(key=lambda r: r.projection_id)
    return store, saved


def test_season_results_through_inclusive_and_dnp() -> None:
    store, (r27, r20, r25) = _season_store()
    got = store.season_results("2026-27", "baseline", 203999, date(2026, 11, 25))
    assert got == [r20, r25]
    assert got[1].did_play is False and got[1].actual is None


def test_season_results_excludes_other_data() -> None:
    store, (r27, r20, r25) = _season_store()
    for r in (
        _result(_proj(store, "old")),
        _result(_proj(store, "g20", 5)),
        _result(_proj(store, "g20", model="ml_v1")),
        _result(_proj(store, "g26", post=PostStatus.FAILED)),
    ):
        store.save_result(r)
    got = store.season_results("2026-27", "baseline", 203999, date(2026, 11, 30))
    assert got == [r20, r25, r27]


def test_season_results_tie_breaks_on_projection_id() -> None:
    store = _store(_game("a", tip=TIP + timedelta(hours=3)), _game("b"))
    first = _proj(store, "a")
    second = _proj(store, "b")
    for pid in (second, first):
        store.save_result(_result(pid))
    got = store.season_results("2026-27", "baseline", 203999, date(2026, 11, 20))
    assert [r.projection_id for r in got] == sorted([first, second])


def test_season_results_empty() -> None:
    store = SqliteStore(":memory:")
    assert store.season_results("2026-27", "baseline", 1, date(2026, 12, 1)) == []


def test_store_protocol_methods_and_schema() -> None:
    _store: Store = SqliteStore(":memory:")
    # mypy checks that SqliteStore conforms to Store; nothing to assert at runtime.
    expected = {
        "upsert_teams": ["teams"],
        "get_team": ["team_id"],
        "upsert_players": ["players", "at"],
        "get_player": ["player_id"],
        "upsert_games": ["games", "at"],
        "get_game": ["game_id"],
        "games_tipping_between": ["start_utc", "end_utc"],
        "games_on": ["game_date"],
        "team_played_on": ["team_id", "game_date"],
        "upsert_player_game_logs": ["logs"],
        "player_logs_before": ["player_id", "season", "before"],
        "get_game_log": ["game_id", "player_id"],
        "save_team_stats": ["stats", "as_of", "at"],
        "team_stats_as_of": ["season", "on_or_before"],
        "last_fetched": ["resource"],
        "mark_fetched": ["resource", "at"],
        "record_status": ["game_id", "status"],
        "save_projection": ["projection", "at"],
        "get_projection": ["projection_id"],
        "projections_missing_results": ["model_name"],
        "save_result": ["result"],
        "season_results": ["season", "model_name", "player_id", "through"],
        "get_post": ["post_key"],
        "claim_post": ["post"],
        "claimed_posts": ["run_id"],
        "abandon_stale_claims": ["current_run_id"],
        "mark_sent": ["post_key", "message_id", "at"],
        "mark_failed": ["post_key", "error", "at"],
        "sent_pregame_posts_on": ["game_date"],
        "upsert_player_positions": ["positions", "at"],
        "player_positions": [],
        "league_logs_before": ["season", "before"],
        "team_logs_before": ["team_id", "season", "before"],
        "game_logs": ["game_id"],
    }
    declared = {
        n: m for n, m in vars(Store).items() if not n.startswith("_") and inspect.isfunction(m)
    }
    assert set(expected) <= set(declared)
    for name in expected:
        func = declared[name]
        sig = inspect.signature(func)
        assert [p for p in sig.parameters if p != "self"] == expected[name], name
        # The implementation carries the same annotations as the protocol.
        assert inspect.signature(getattr(SqliteStore, name)) == sig, name


def test_ten_tables_plus_positions_and_version() -> None:
    conn = SqliteStore(":memory:")._conn
    names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'sqlite_sequence'"
        )
    }
    assert names >= {
        "teams", "players", "games", "player_game_logs", "team_stats",
        "player_status_snapshots", "projections", "projection_results", "posts", "fetch_log",
        "player_positions",
    }  # fmt: skip
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
