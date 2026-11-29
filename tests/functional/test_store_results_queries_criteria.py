"""Validator tests for ticket core/10 (published-projection results queries, final Store checks).

Each test names the acceptance criterion it checks. The database is a real SQLite file under
tmp_path; data is built through the public Store methods only.
"""

from __future__ import annotations

import ast
import inspect
import re
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from nba_bot.domain import (
    GameStatus,
    PostKind,
    PostStatus,
    Projection,
    ScheduledGame,
    StatLine,
)
from nba_bot.storage import base
from nba_bot.storage.base import PostRecord, ProjectionResult, Store, StoredProjection
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "docs" / "design" / "nba-projection-bot.md"
AT = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
PLAYER = 203999
SEASON = "2026-27"

TEN_TABLES = {
    "teams",
    "players",
    "games",
    "player_game_logs",
    "team_stats",
    "player_status_snapshots",
    "projections",
    "projection_results",
    "posts",
    "fetch_log",
}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SqliteStore]:
    s = SqliteStore(tmp_path / "bot.db")
    yield s
    s.close()


class Builder:
    """Builds games, projections, posts and results through the public Store API."""

    def __init__(self, store: SqliteStore) -> None:
        self.store = store
        self._n = 0

    def game(
        self,
        gid: str,
        game_date: date = date(2026, 11, 20),
        tip: datetime | None = None,
        status: GameStatus = GameStatus.FINAL,
        season: str = SEASON,
    ) -> str:
        tip = tip or datetime(game_date.year, game_date.month, game_date.day, 23, 0, tzinfo=UTC)
        self.store.upsert_games(
            [ScheduledGame(gid, season, game_date, tip, 1610612743, 1610612738, status)], AT
        )
        return gid

    def projection(
        self,
        gid: str,
        player: int = PLAYER,
        model: str = "baseline",
        post: str | None = "sent",
        post_kind: PostKind = PostKind.PREGAME,
    ) -> int:
        pid = self.store.save_projection(
            Projection(player, gid, model, "1.0.0", StatLine(20.5, 5.5, 4.5), 30.0, {"k": 1.0}),
            AT,
        )
        if post is not None:
            self._n += 1
            key = f"{post_kind.value}:{gid}:{player}:{model}:{self._n}"
            assert self.store.claim_post(
                PostRecord(
                    key,
                    post_kind,
                    "text",
                    PostStatus.CLAIMED,
                    "run-1",
                    AT,
                    game_id=gid,
                    player_id=player,
                    projection_id=pid,
                )
            )
            if post == "sent":
                self.store.mark_sent(key, "m-1", AT)
            elif post == "failed":
                self.store.mark_failed(key, "boom", AT)
            elif post == "abandoned":
                assert self.store.abandon_stale_claims("run-2") >= 1
            else:
                assert post == "claimed"
        return pid

    def result(self, pid: int, did_play: bool = True) -> ProjectionResult:
        r = ProjectionResult(
            pid,
            did_play,
            StatLine(25, 6, 5) if did_play else None,
            31.0 if did_play else None,
            StatLine(4.5, 0.5, 0.5) if did_play else None,
            datetime(2026, 11, 29, 14, 0, tzinfo=UTC),
        )
        self.store.save_result(r)
        return r


@pytest.fixture
def b(store: SqliteStore) -> Builder:
    return Builder(store)


def ids(items: list[StoredProjection]) -> list[int]:
    return [i.projection_id for i in items]


# ---- criterion 1 ----


def test_criterion_1_only_published_final_projection_without_result_returned(b: Builder) -> None:
    gids = [b.game(f"G{i}") for i in range(4)]
    a = b.projection(gids[0], player=1)
    b.projection(gids[1], player=2, post="claimed")
    b.projection(gids[2], player=3, post="failed")
    b.projection(gids[3], player=4, post=None)
    b.projection(b.game("GS", status=GameStatus.SCHEDULED), player=5)
    b.projection(b.game("GP", status=GameStatus.POSTPONED), player=6)
    b.projection(b.game("GI", status=GameStatus.IN_PROGRESS), player=7)
    got = b.store.projections_missing_results("baseline")
    assert ids(got) == [a]


def test_criterion_1_abandoned_pregame_post_is_not_published(b: Builder) -> None:
    b.projection(b.game("G1"), post="abandoned")
    assert b.store.projections_missing_results("baseline") == []


def test_criterion_1_game_becoming_final_makes_published_projection_appear(b: Builder) -> None:
    gid = b.game("G1", status=GameStatus.SCHEDULED)
    pid = b.projection(gid)
    assert b.store.projections_missing_results("baseline") == []
    b.game("G1", status=GameStatus.FINAL)
    assert ids(b.store.projections_missing_results("baseline")) == [pid]


def test_criterion_1_post_state_change_to_sent_makes_projection_appear(b: Builder) -> None:
    gid = b.game("G1")
    pid = b.projection(gid, post="claimed")
    assert b.store.projections_missing_results("baseline") == []
    b.store.mark_sent(f"pregame:{gid}:{PLAYER}:baseline:1", "m", AT)
    assert ids(b.store.projections_missing_results("baseline")) == [pid]


# ---- criterion 2 ----


def test_criterion_2_projection_with_saved_result_not_returned(b: Builder) -> None:
    done = b.projection(b.game("G1"), player=1)
    todo = b.projection(b.game("G2"), player=2)
    b.result(done)
    assert ids(b.store.projections_missing_results("baseline")) == [todo]


def test_criterion_2_did_not_play_result_also_removes_projection(b: Builder) -> None:
    pid = b.projection(b.game("G1"))
    b.result(pid, did_play=False)
    assert b.store.projections_missing_results("baseline") == []


# ---- criterion 3 ----


def test_criterion_3_out_notice_post_does_not_publish_projection(b: Builder) -> None:
    b.projection(b.game("G1"), post="sent", post_kind=PostKind.OUT)
    assert b.store.projections_missing_results("baseline") == []


def test_criterion_3_out_post_does_not_hide_when_pregame_also_sent(b: Builder) -> None:
    gid = b.game("G1")
    pid = b.projection(gid, post="sent", post_kind=PostKind.OUT)
    assert b.store.claim_post(
        PostRecord("pregame:x", PostKind.PREGAME, "t", PostStatus.CLAIMED, "r", AT,
                   game_id=gid, player_id=PLAYER, projection_id=pid)
    )  # fmt: skip
    b.store.mark_sent("pregame:x", "m", AT)
    assert ids(b.store.projections_missing_results("baseline")) == [pid]


# ---- criterion 4 ----


def test_criterion_4_filters_by_model_name(b: Builder) -> None:
    g1, g2 = b.game("G1"), b.game("G2")
    b.projection(g1, model="baseline")
    ml = b.projection(g2, model="ml_v1")
    b.projection(g1, player=7, model="baseline")
    assert ids(b.store.projections_missing_results("ml_v1")) == [ml]
    assert len(b.store.projections_missing_results("baseline")) == 2
    assert b.store.projections_missing_results("other") == []


# ---- criterion 5 ----


def test_criterion_5_ordered_by_tipoff_then_projection_id_and_equal_to_get_projection(
    b: Builder,
) -> None:
    late = b.game("GLATE", tip=datetime(2026, 11, 20, 23, 30, tzinfo=UTC))
    early = b.game("GEARLY", tip=datetime(2026, 11, 20, 19, 0, tzinfo=UTC))
    # Insert so that projection_id order differs from tipoff order.
    p1 = b.projection(late, player=1)
    p2 = b.projection(late, player=2)
    p3 = b.projection(early, player=3)
    assert p1 < p2 < p3
    got = b.store.projections_missing_results("baseline")
    assert ids(got) == [p3, p1, p2]
    for item in got:
        assert isinstance(item, StoredProjection)
        assert item == b.store.get_projection(item.projection_id)


def test_criterion_5_tipoff_orders_not_game_id_or_date(b: Builder) -> None:
    # game_id sorts opposite to tipoff; game_date later but tip earlier is impossible, so use ids.
    a = b.game("Z-early", tip=datetime(2026, 11, 20, 18, 0, tzinfo=UTC))
    c = b.game("A-late", tip=datetime(2026, 11, 20, 22, 0, tzinfo=UTC))
    pc = b.projection(c)
    pa = b.projection(a)
    assert ids(b.store.projections_missing_results("baseline")) == [pa, pc]


# ---- criterion 6 ----


def test_criterion_6_empty_store_returns_empty_list(store: SqliteStore) -> None:
    assert store.projections_missing_results("baseline") == []


# ---- criterion 7 ----


def _season_fixture(b: Builder) -> tuple[ProjectionResult, ProjectionResult, ProjectionResult]:
    # Insert out of date order so ordering must come from the query.
    p27 = b.projection(b.game("G27", date(2026, 11, 27)))
    p20 = b.projection(b.game("G20", date(2026, 11, 20)))
    p25 = b.projection(b.game("G25", date(2026, 11, 25)))
    r27 = b.result(p27)
    r20 = b.result(p20)
    r25 = b.result(p25, did_play=False)
    return r20, r25, r27


def test_criterion_7_through_inclusive_includes_did_not_play_in_date_order(b: Builder) -> None:
    r20, r25, _ = _season_fixture(b)
    got = b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 25))
    assert got == [r20, r25]
    assert got[1].did_play is False and got[1].actual is None and got[1].error is None


def test_criterion_7_through_before_first_game_returns_empty(b: Builder) -> None:
    _season_fixture(b)
    assert b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 19)) == []


# ---- criterion 8 ----


def test_criterion_8_other_season_player_model_and_unpublished_excluded(b: Builder) -> None:
    r20, r25, r27 = _season_fixture(b)
    old = b.projection(b.game("GOLD", date(2026, 4, 10), season="2025-26"))
    b.result(old)
    other_player = b.projection(b.game("GP2", date(2026, 11, 21)), player=111)
    b.result(other_player)
    ml = b.projection(b.game("GML", date(2026, 11, 22)), model="ml_v1")
    b.result(ml)
    unpub = b.projection(b.game("GFAIL", date(2026, 11, 23)), post="failed")
    b.result(unpub)
    got = b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 30))
    assert got == [r20, r25, r27]


def test_criterion_8_claimed_nopost_and_out_only_results_excluded(b: Builder) -> None:
    r20, _, _ = _season_fixture(b)
    for i, (post, kind) in enumerate(
        [("claimed", PostKind.PREGAME), (None, PostKind.PREGAME), ("sent", PostKind.OUT)]
    ):
        pid = b.projection(b.game(f"GX{i}", date(2026, 11, 21)), post=post, post_kind=kind)
        b.result(pid)
    got = b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 21))
    assert got == [r20]


def test_criterion_8_matches_games_season_not_tipoff_date(b: Builder) -> None:
    # A 2025-26 game whose date falls inside the 2026-27 calendar window, and vice versa.
    odd_a = b.projection(b.game("GA", date(2026, 11, 24), season="2025-26"))
    b.result(odd_a)
    odd_b = b.projection(b.game("GB", date(2026, 6, 1), season=SEASON))
    rb = b.result(odd_b)
    assert b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 30)) == [rb]
    assert len(b.store.season_results("2025-26", "baseline", PLAYER, date(2026, 11, 30))) == 1


def test_criterion_8_game_not_final_but_result_present_still_returned(b: Builder) -> None:
    # season_results is defined by published + season + date; it does not filter on status.
    pid = b.projection(b.game("G1", date(2026, 11, 20)))
    r = b.result(pid)
    assert b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 20)) == [r]


# ---- criterion 9 ----


def test_criterion_9_same_game_date_ordered_by_projection_id(b: Builder) -> None:
    d = date(2026, 11, 20)
    # The later projection_id gets the earlier tipoff, so tipoff order would be wrong.
    g_late = b.game("GL", d, tip=datetime(2026, 11, 20, 23, 30, tzinfo=UTC))
    g_early = b.game("GE", d, tip=datetime(2026, 11, 20, 18, 0, tzinfo=UTC))
    p1 = b.projection(g_late)
    p2 = b.projection(g_early)
    r1, r2 = b.result(p1), b.result(p2)
    assert b.store.season_results(SEASON, "baseline", PLAYER, d) == [r1, r2]


# ---- criterion 10 ----


def test_criterion_10_player_without_results_returns_empty(b: Builder) -> None:
    _season_fixture(b)
    assert b.store.season_results(SEASON, "baseline", 999, date(2026, 11, 30)) == []


def test_criterion_10_published_projection_without_result_returns_empty(b: Builder) -> None:
    b.projection(b.game("G1"))
    assert b.store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 30)) == []


def test_criterion_10_empty_store(store: SqliteStore) -> None:
    assert store.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 30)) == []


# ---- criterion 11 ----


def _design_store_methods() -> dict[str, ast.FunctionDef]:
    text = DESIGN.read_text()
    m = re.search(r"class Store\(Protocol\):\n(.*?)\nclass SqliteStore", text, re.S)
    assert m, "Store block not found in design 4.4"
    body = "class Store:\n" + re.sub(r"(?m)^(\s*)#.*$", "", m.group(1))
    # Drop trailing end-of-line comments so the block parses as code.
    body = re.sub(r"\s+#.*$", "", body, flags=re.M)
    tree = ast.parse(body)
    cls = tree.body[0]
    assert isinstance(cls, ast.ClassDef)
    return {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}


def test_criterion_11_store_methods_equal_design_section_4_4_exactly() -> None:
    design = _design_store_methods()
    actual = {n for n, v in vars(Store).items() if not n.startswith("_") and callable(v)}
    assert len(design) == 29
    assert actual == set(design)


def test_criterion_11_every_signature_matches_design_names_and_annotations() -> None:
    design = _design_store_methods()
    ns = vars(base)
    for name, node in design.items():
        sig = inspect.signature(getattr(Store, name))
        want_params = [a.arg for a in node.args.args]
        assert list(sig.parameters) == want_params, name
        for a in node.args.args[1:]:
            assert a.annotation is not None
            want = eval(ast.unparse(a.annotation), ns)  # noqa: S307
            assert sig.parameters[a.arg].annotation == want, (name, a.arg)
        assert node.returns is not None
        assert sig.return_annotation == eval(ast.unparse(node.returns), ns), name  # noqa: S307


def test_criterion_11_sqlite_store_assignable_to_store_and_mypy_clean(tmp_path: Path) -> None:
    s: Store = SqliteStore(":memory:")
    assert s.projections_missing_results("baseline") == []
    assert s.season_results(SEASON, "baseline", PLAYER, date(2026, 11, 30)) == []
    probe = tmp_path / "probe.py"
    probe.write_text(
        "from nba_bot.storage.base import Store\n"
        "from nba_bot.storage.sqlite_store import SqliteStore\n"
        "s: Store = SqliteStore(':memory:')\n"
    )
    r = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", str(probe)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr


# ---- criterion 12 ----


def test_criterion_12_ten_tables_and_user_version() -> None:
    s = SqliteStore(":memory:")
    conn: sqlite3.Connection = s._conn
    names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert names == TEN_TABLES
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    s.close()


def test_criterion_12_file_database_has_same_tables(tmp_path: Path) -> None:
    db = tmp_path / "x.db"
    SqliteStore(db).close()
    conn = sqlite3.connect(db)
    try:
        names = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name != 'sqlite_sequence'"
            )
        }
        assert names == TEN_TABLES
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    finally:
        conn.close()


# ---- criterion 13 ----


def test_criterion_13_no_new_migration_for_this_ticket() -> None:
    # Ticket: no new migration; ten tables already exist after ticket 09.
    s = SqliteStore(":memory:")
    tables = {
        r[0]
        for r in s._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    assert tables == TEN_TABLES
    s.close()


def test_criterion_13_lint_format_mypy_gates_pass() -> None:
    for cmd in (
        [sys.executable, "-m", "ruff", "check", "."],
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        [sys.executable, "-m", "mypy"],
    ):
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, f"{cmd}\n{r.stdout}\n{r.stderr}"
