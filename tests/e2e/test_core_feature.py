"""End-to-end checks for the core feature: config, clock, and store working together.

No network. Uses the real config/bot.toml and a SqliteStore on a file under tmp_path.
"""

import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import load_workflow

from nba_bot.clock import FixedClock
from nba_bot.config import load_config
from nba_bot.domain import (
    GameStatus,
    PlayerGameLog,
    PlayerInfo,
    PlayerStatus,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
    StatusLevel,
    Team,
    TeamSeasonStats,
)
from nba_bot.seasons import nba_date, season_for
from nba_bot.storage.base import PostRecord, ProjectionResult, Store, StoreConflictError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
SEASON = "2025-26"
LUKA = 1629029
DAL, BOS = 1610612742, 1610612738
NOW = datetime(2026, 1, 10, 22, 0, tzinfo=UTC)
TIP = datetime(2026, 1, 11, 0, 30, tzinfo=UTC)  # 19:30 Eastern on Jan 10
GAME_ID = "0022500500"


def _game(status: GameStatus = GameStatus.SCHEDULED) -> ScheduledGame:
    return ScheduledGame(
        game_id=GAME_ID,
        season=SEASON,
        game_date=date(2026, 1, 10),
        tipoff_utc=TIP,
        home_team_id=DAL,
        away_team_id=BOS,
        status=status,
    )


def _log(game_id: str, d: date, pts: int) -> PlayerGameLog:
    return PlayerGameLog(
        game_id=game_id,
        player_id=LUKA,
        team_id=DAL,
        opponent_team_id=BOS,
        season=SEASON,
        game_date=d,
        is_home=True,
        minutes=35.0,
        pts=pts,
        reb=8,
        ast=9,
        oreb=1,
        dreb=7,
        fgm=10,
        fga=20,
        fg3m=3,
        fg3a=8,
        ftm=5,
        fta=6,
        stl=1,
        blk=0,
        tov=3,
        pf=2,
        plus_minus=4,
    )


def _projection() -> Projection:
    return Projection(
        player_id=LUKA,
        game_id=GAME_ID,
        model_name="baseline",
        model_version="1.0.0",
        stats=StatLine(pts=30.5, reb=8.0, ast=9.0),
        expected_minutes=36.0,
        details={"last5": 31.0},
    )


def _post(key: str, run_id: str, projection_id: int | None) -> PostRecord:
    return PostRecord(
        post_key=key,
        kind=PostKind.PREGAME,
        content="Luka projection",
        status=PostStatus.CLAIMED,
        run_id=run_id,
        claimed_at=NOW,
        game_id=GAME_ID,
        player_id=LUKA,
        projection_id=projection_id,
    )


def _populate(store: SqliteStore) -> int:
    store.upsert_teams([Team(DAL, "DAL", "Dallas Mavericks"), Team(BOS, "BOS", "Boston Celtics")])
    store.upsert_players([PlayerInfo(LUKA, "Luka Doncic", DAL)], NOW)
    store.upsert_games([_game()], NOW)
    store.upsert_player_game_logs([_log("0022500400", date(2026, 1, 5), 28)])
    store.save_team_stats(
        [TeamSeasonStats(BOS, SEASON, 38, 99.1, 110.2, 112.0, 43.0, 24.0)],
        date(2026, 1, 9),
        NOW,
    )
    store.record_status(GAME_ID, PlayerStatus(LUKA, StatusLevel.PROBABLE, "knee", "test", NOW))
    return store.save_projection(_projection(), NOW)


def test_real_config_loads_and_drives_the_clock_and_season_helpers() -> None:
    cfg = load_config(ROOT / "config/bot.toml", {})
    assert len(cfg.players) == 6
    assert LUKA in {p.id for p in cfg.players}
    assert cfg.published_model == "baseline"
    assert cfg.window_min == timedelta(minutes=45) and cfg.window_max == timedelta(minutes=75)
    assert cfg.season_type == "Regular Season"
    assert cfg.league_tz.key == "America/New_York"
    assert cfg.discord_webhook_url is None
    clock = FixedClock(TIP)
    local = nba_date(clock.now(), cfg.league_tz)
    assert local == date(2026, 1, 10)
    assert season_for(local) == SEASON


def test_config_secret_stays_out_of_repr() -> None:
    cfg = load_config(
        ROOT / "config/bot.toml", {"DISCORD_WEBHOOK_URL": "https://example.test/hook-secret"}
    )
    assert cfg.discord_webhook_url == "https://example.test/hook-secret"
    assert "hook-secret" not in repr(cfg)


def test_sqlite_store_satisfies_store_protocol(tmp_path: Path) -> None:
    store: Store = SqliteStore(tmp_path / "bot.db")
    assert store.get_team(DAL) is None


def test_migrations_run_from_empty_and_reopen_is_idempotent(tmp_path: Path) -> None:
    db = tmp_path / "bot.db"
    SqliteStore(db).close()
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "teams",
        "players",
        "fetch_log",
        "games",
        "player_game_logs",
        "team_stats",
        "player_status_snapshots",
        "projections",
        "projection_results",
        "posts",
    } <= tables
    conn.close()
    SqliteStore(db).close()  # second open applies nothing and does not fail
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    conn.close()


def test_full_flow_from_empty_db_to_season_results(tmp_path: Path) -> None:
    db = tmp_path / "bot.db"
    store = SqliteStore(db)
    pid = _populate(store)

    # reads of what was written
    assert store.get_team(DAL) == Team(DAL, "DAL", "Dallas Mavericks")
    assert store.get_player(LUKA) is not None
    assert store.get_game(GAME_ID) == _game()
    assert [g.game_id for g in store.games_on(date(2026, 1, 10))] == [GAME_ID]
    assert store.team_played_on(DAL, date(2026, 1, 10))
    assert [lg.pts for lg in store.player_logs_before(LUKA, SEASON, date(2026, 1, 10))] == [28]
    assert store.team_stats_as_of(SEASON, date(2026, 1, 10))[BOS].pace == 99.1
    stored = store.get_projection(pid)
    assert stored is not None and stored.projection == _projection()

    # half-open window
    assert store.games_tipping_between(TIP - timedelta(minutes=45), TIP + timedelta(minutes=1))
    assert store.games_tipping_between(TIP - timedelta(hours=1), TIP) == []

    # not published yet: no post, game not final
    assert store.projections_missing_results("baseline") == []

    # claim and send the pregame post
    key = f"pregame:{GAME_ID}:{LUKA}"
    assert store.claim_post(_post(key, "run-1", pid)) is True
    assert [p.post_key for p in store.claimed_posts("run-1")] == [key]
    assert store.sent_pregame_posts_on(date(2026, 1, 10)) == []
    store.mark_sent(key, "discord-123", NOW + timedelta(minutes=1))
    sent = store.sent_pregame_posts_on(date(2026, 1, 10))
    assert [p.post_key for p in sent] == [key]
    assert sent[0].discord_message_id == "discord-123" and sent[0].status is PostStatus.SENT
    assert store.claimed_posts("run-1") == []

    # still not evaluable: game not final
    assert store.projections_missing_results("baseline") == []

    # game goes final
    store.upsert_games([_game(GameStatus.FINAL)], NOW + timedelta(hours=4))
    missing = store.projections_missing_results("baseline")
    assert [m.projection_id for m in missing] == [pid]
    assert store.projections_missing_results("other-model") == []

    result = ProjectionResult(
        projection_id=pid,
        did_play=True,
        actual=StatLine(33.0, 7.0, 10.0),
        actual_minutes=37.0,
        error=StatLine(2.5, -1.0, 1.0),
        evaluated_at=NOW + timedelta(hours=5),
    )
    store.save_result(result)
    assert store.projections_missing_results("baseline") == []
    assert store.season_results(SEASON, "baseline", LUKA, date(2026, 1, 10)) == [result]
    assert store.season_results(SEASON, "baseline", LUKA, date(2026, 1, 9)) == []
    assert store.season_results(SEASON, "baseline", 999, date(2026, 1, 10)) == []

    # write-once
    with pytest.raises(StoreConflictError):
        store.save_result(result)
    store.close()

    # everything survives a reopen
    again = SqliteStore(db)
    assert again.season_results(SEASON, "baseline", LUKA, date(2026, 1, 10)) == [result]
    again.close()


def test_unpublished_projection_never_enters_results(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "bot.db")
    pid = _populate(store)
    store.upsert_games([_game(GameStatus.FINAL)], NOW)
    key = f"pregame:{GAME_ID}:{LUKA}"
    store.claim_post(_post(key, "run-1", pid))
    store.mark_failed(key, "discord 500", NOW)  # failed, so never published
    assert store.projections_missing_results("baseline") == []
    store.close()


def test_crash_reopen_keeps_at_most_once(tmp_path: Path) -> None:
    db = tmp_path / "bot.db"
    key = f"pregame:{GAME_ID}:{LUKA}"

    # Run 1 claims, then "crashes" before mark_sent (no close, no mark).
    run1 = SqliteStore(db)
    pid = _populate(run1)
    assert run1.claim_post(_post(key, "run-1", pid)) is True
    del run1

    # Run 2 reopens the same file.
    run2 = SqliteStore(db)
    record = run2.get_post(key)
    assert record is not None and record.status is PostStatus.CLAIMED
    # A claimed-but-unsent post is not claimable again, by any run, before abandonment.
    assert run2.claim_post(_post(key, "run-2", pid)) is False
    assert run2.sent_pregame_posts_on(date(2026, 1, 10)) == []
    # run-1 claim is not visible as run-2 work.
    assert run2.claimed_posts("run-2") == []

    assert run2.abandon_stale_claims("run-2") == 1
    abandoned = run2.get_post(key)
    assert abandoned is not None and abandoned.status is PostStatus.ABANDONED
    # An abandoned post is never claimable or sendable again, and cannot be marked sent.
    assert run2.claim_post(_post(key, "run-2", pid)) is False
    with pytest.raises(StoreConflictError):
        run2.mark_sent(key, "m", NOW)
    assert run2.sent_pregame_posts_on(date(2026, 1, 10)) == []
    assert run2.claimed_posts("run-1") == [] and run2.claimed_posts("run-2") == []
    assert run2.abandon_stale_claims("run-3") == 0
    run2.close()

    run3 = SqliteStore(db)
    final = run3.get_post(key)
    assert final is not None and final.status is PostStatus.ABANDONED
    assert run3.claim_post(_post(key, "run-3", pid)) is False
    run3.close()


def test_sent_post_survives_reopen_and_is_never_reclaimed_or_resent(tmp_path: Path) -> None:
    db = tmp_path / "bot.db"
    key = f"pregame:{GAME_ID}:{LUKA}"
    run1 = SqliteStore(db)
    pid = _populate(run1)
    assert run1.claim_post(_post(key, "run-1", pid))
    run1.mark_sent(key, "m-1", NOW)
    run1.close()

    run2 = SqliteStore(db)
    assert run2.claim_post(_post(key, "run-2", pid)) is False
    assert run2.abandon_stale_claims("run-2") == 0  # sent is not stale
    with pytest.raises(StoreConflictError):
        run2.mark_sent(key, "m-2", NOW)
    with pytest.raises(StoreConflictError):
        run2.mark_failed(key, "late", NOW)
    posts = run2.sent_pregame_posts_on(date(2026, 1, 10))
    assert [(p.post_key, p.discord_message_id) for p in posts] == [(key, "m-1")]
    run2.close()


def test_two_open_connections_one_claim_wins(tmp_path: Path) -> None:
    db = tmp_path / "bot.db"
    a = SqliteStore(db)
    pid = _populate(a)
    b = SqliteStore(db)
    key = f"pregame:{GAME_ID}:{LUKA}"
    results = [a.claim_post(_post(key, "run-a", pid)), b.claim_post(_post(key, "run-b", pid))]
    assert results == [True, False]
    a.close()
    b.close()


def test_clock_drives_status_and_post_timestamps(tmp_path: Path) -> None:
    clock = FixedClock(NOW)
    store = SqliteStore(tmp_path / "bot.db")
    pid = _populate(store)
    key = f"pregame:{GAME_ID}:{LUKA}"
    store.claim_post(_post(key, "run-1", pid))
    clock.advance(timedelta(minutes=2))
    store.mark_sent(key, "m", clock.now())
    rec = store.get_post(key)
    assert rec is not None and rec.sent_at == NOW + timedelta(minutes=2)
    assert rec.sent_at is not None and rec.sent_at.tzinfo is not None
    store.close()


def test_scaffold_pieces_still_hold() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text()
    assert re.search(r"^name: CI$", ci, re.M)
    assert "pytest --cov=nba_bot --cov-branch --cov-fail-under=80" in ci
    assert "permissions:" in ci
    ship_path = ROOT / ".github/workflows/ship.yml"
    ship = ship_path.read_text()
    for n in range(1, 8):
        assert ship.count(f"# Guard {n}:") == 1
    ship_job = next(iter(load_workflow(ship_path)["jobs"].values()))
    script = next(s["run"] for s in ship_job["steps"] if "run" in s)
    assert "--match-head-commit" in script
    assert "isCrossRepository" in script
    lines = (ROOT / ".gitignore").read_text().splitlines()
    for entry in ("state/", "telemetry/output/", ".claude/worktrees/"):
        assert entry in lines
    assert (ROOT / "telemetry/run_claude.py").is_file()
    assert not (ROOT / ".claude/settings.json").exists()
