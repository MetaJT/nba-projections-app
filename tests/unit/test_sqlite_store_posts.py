"""Unit tests for post claims, marks, stale claims, and the eval listing in SqliteStore."""

import inspect
import sqlite3
from dataclasses import FrozenInstanceError, fields, replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from nba_bot.domain import GameStatus, PostKind, PostStatus, ScheduledGame
from nba_bot.storage.base import PostRecord, Store, StoreConflictError
from nba_bot.storage.migrations import MIGRATIONS
from nba_bot.storage.sqlite_store import SqliteStore

T = datetime(2026, 11, 27, 23, 35, tzinfo=UTC)
T2 = datetime(2026, 11, 27, 23, 36, tzinfo=UTC)


def pre(key: str, run: str = "100-1", at: datetime = T, **kw: object) -> PostRecord:
    base: dict[str, object] = {
        "post_key": key,
        "kind": PostKind.PREGAME,
        "content": "text",
        "status": PostStatus.CLAIMED,
        "run_id": run,
        "claimed_at": at,
        "game_id": "0022600301",
        "player_id": 203999,
        "projection_id": 1,
    }
    base.update(kw)
    return PostRecord(**base)  # type: ignore[arg-type]


def _count(store: SqliteStore) -> int:
    return int(store._conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0])


def test_schema() -> None:
    conn = SqliteStore(":memory:")._conn
    cols = [(r[1], r[2], r[3], r[5]) for r in conn.execute("PRAGMA table_info(posts)")]
    assert [c[0] for c in cols] == [
        "post_key", "kind", "game_id", "player_id", "eval_date", "projection_id", "content",
        "status", "run_id", "claimed_at", "sent_at", "failed_at", "discord_message_id", "error",
    ]  # fmt: skip
    notnull = {c[0] for c in cols if c[2]}
    assert notnull == {"kind", "content", "status", "run_id", "claimed_at"}
    assert [c[0] for c in cols if c[3]] == ["post_key"]
    idx = [r[1] for r in conn.execute("PRAGMA index_list(posts)") if r[3] == "c"]
    assert len(idx) == 1
    assert [r[2] for r in conn.execute(f"PRAGMA index_info({idx[0]})")] == ["run_id", "status"]


def test_migration_5_applies_to_v4_file(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite3"
    conn = sqlite3.connect(path, isolation_level=None)
    for i in range(4):
        conn.executescript(f"BEGIN;\n{MIGRATIONS[i]}\nPRAGMA user_version = {i + 1};\nCOMMIT;")
    conn.close()
    store = SqliteStore(path)
    assert store._conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    assert store.get_post("x") is None


def test_post_record_shape() -> None:
    names = [f.name for f in fields(PostRecord)]
    assert names[:6] == ["post_key", "kind", "content", "status", "run_id", "claimed_at"]
    assert names[6:] == [
        "game_id", "player_id", "eval_date", "projection_id",
        "sent_at", "failed_at", "discord_message_id", "error",
    ]  # fmt: skip
    r = pre("k")
    with pytest.raises(FrozenInstanceError):
        r.content = "x"  # type: ignore[misc]


def test_claim_and_read_back() -> None:
    store = SqliteStore(":memory:")
    r = pre("pregame:0022600301:203999")
    assert store.claim_post(r) is True
    got = store.get_post(r.post_key)
    assert got == r
    assert got is not None
    assert isinstance(got.kind, PostKind) and isinstance(got.status, PostStatus)
    assert got.claimed_at.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    stored = store._conn.execute("SELECT claimed_at FROM posts").fetchone()[0]
    assert stored == "2026-11-27T23:35:00+00:00"


def test_claim_eval_post() -> None:
    store = SqliteStore(":memory:")
    r = PostRecord(
        "eval:2026-11-27", PostKind.EVAL, "recap", PostStatus.CLAIMED, "100-1", T,
        eval_date=date(2026, 11, 27),
    )  # fmt: skip
    assert store.claim_post(r)
    assert store.get_post(r.post_key) == r
    assert store._conn.execute("SELECT eval_date FROM posts").fetchone()[0] == "2026-11-27"


def test_claim_existing_key_returns_false_and_keeps_row() -> None:
    store = SqliteStore(":memory:")
    r = pre("k")
    assert store.claim_post(r)
    assert store.claim_post(pre("k", run="200-1", content="other")) is False
    assert store.get_post("k") == r


@pytest.mark.parametrize("final", ["sent", "failed", "abandoned"])
def test_claim_on_final_status_returns_false_and_keeps_row(final: str) -> None:
    store = SqliteStore(":memory:")
    assert store.claim_post(pre("k"))
    if final == "sent":
        store.mark_sent("k", "m1", T2)
    elif final == "failed":
        store.mark_failed("k", "boom", T2)
    else:
        assert store.abandon_stale_claims("other") == 1
    before = store.get_post("k")
    assert store.claim_post(pre("k", run="300-1", content="new")) is False
    assert store.get_post("k") == before
    assert before is not None and before.status.value == final


@pytest.mark.parametrize(
    "change",
    [
        {"status": PostStatus.SENT},
        {"status": PostStatus.FAILED},
        {"status": PostStatus.ABANDONED},
        {"sent_at": T},
        {"failed_at": T},
        {"discord_message_id": "1"},
        {"error": "e"},
    ],
)
def test_claim_rejects_non_fresh_records(change: dict[str, object]) -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(ValueError):
        store.claim_post(replace(pre("k"), **change))  # type: ignore[arg-type]
    assert _count(store) == 0


def test_claim_rejects_naive_claimed_at() -> None:
    store = SqliteStore(":memory:")
    with pytest.raises(ValueError):
        store.claim_post(pre("k", at=datetime(2026, 11, 27, 23, 35)))
    assert _count(store) == 0


def test_claim_does_not_check_kind_fields() -> None:
    store = SqliteStore(":memory:")
    assert store.claim_post(pre("a", projection_id=None))
    assert store.claim_post(pre("b", kind=PostKind.OUT, projection_id=None))


def test_failed_claim_write_leaves_nothing() -> None:
    store = SqliteStore(":memory:")
    # A None content violates NOT NULL; the call must roll back and leave no row.
    with pytest.raises(sqlite3.IntegrityError):
        store.claim_post(pre("k", content=None))
    assert _count(store) == 0
    assert not store._conn.in_transaction
    assert store.claim_post(pre("k"))


def test_get_post_missing() -> None:
    assert SqliteStore(":memory:").get_post("missing") is None


def test_claimed_posts_order_and_filter() -> None:
    store = SqliteStore(":memory:")
    t30 = datetime(2026, 11, 27, 23, 30, tzinfo=UTC)
    for key, run, at in [
        ("pregame:b", "100-1", T), ("pregame:c", "100-1", t30), ("pregame:a", "100-1", T),
        ("pregame:d", "99-1", T), ("pregame:e", "100-1", T),
    ]:  # fmt: skip
        assert store.claim_post(pre(key, run, at))
    store.mark_sent("pregame:e", "m", T2)
    assert [p.post_key for p in store.claimed_posts("100-1")] == [
        "pregame:c", "pregame:a", "pregame:b",
    ]  # fmt: skip


def test_abandon_stale_claims() -> None:
    store = SqliteStore(":memory:")
    for key, run in [("a", "99-1"), ("b", "99-1"), ("c", "100-1"), ("d", "99-1"), ("e", "99-1")]:
        assert store.claim_post(pre(key, run))
    store.mark_sent("d", "m", T2)
    store.mark_failed("e", "boom", T2)
    sent, failed = store.get_post("d"), store.get_post("e")
    assert store.abandon_stale_claims("100-1") == 2
    for key in ("a", "b"):
        assert store.get_post(key) == replace(pre(key, "99-1"), status=PostStatus.ABANDONED)
    assert store.get_post("c") == pre("c", "100-1")
    assert store.get_post("d") == sent
    assert store.get_post("e") == failed
    assert store.abandon_stale_claims("100-1") == 0


def test_mark_sent() -> None:
    store = SqliteStore(":memory:")
    store.claim_post(pre("k"))
    store.mark_sent("k", "1310000000000000001", T2)
    assert store.get_post("k") == replace(
        pre("k"), status=PostStatus.SENT, discord_message_id="1310000000000000001", sent_at=T2
    )


def test_mark_failed() -> None:
    store = SqliteStore(":memory:")
    store.claim_post(pre("k"))
    store.mark_failed("k", "HTTP 500", T2)
    assert store.get_post("k") == replace(
        pre("k"), status=PostStatus.FAILED, error="HTTP 500", failed_at=T2
    )


def test_marks_reject_naive_datetime_and_change_nothing() -> None:
    store = SqliteStore(":memory:")
    store.claim_post(pre("k"))
    naive = datetime(2026, 11, 27, 23, 36)
    with pytest.raises(ValueError):
        store.mark_sent("k", "m", naive)
    with pytest.raises(ValueError):
        store.mark_failed("k", "e", naive)
    assert store.get_post("k") == pre("k")


def test_marks_conflict_on_final_or_missing() -> None:
    store = SqliteStore(":memory:")
    for key in ("sent", "failed", "abandoned"):
        store.claim_post(pre(key, run="99-1" if key == "abandoned" else "100-1"))
    store.mark_sent("sent", "first", T)
    store.mark_failed("failed", "first", T)
    store.abandon_stale_claims("100-1")
    before = {k: store.get_post(k) for k in ("sent", "failed", "abandoned")}
    assert before["sent"] is not None and before["sent"].status is PostStatus.SENT
    for key in (*before, "missing"):
        with pytest.raises(StoreConflictError):
            store.mark_sent(key, "second", T2)
        with pytest.raises(StoreConflictError):
            store.mark_failed(key, "second", T2)
    assert {k: store.get_post(k) for k in before} == before
    assert store.get_post("missing") is None
    assert not store._conn.in_transaction


def _game(game_id: str, game_date: date, tip: str) -> ScheduledGame:
    return ScheduledGame(
        game_id, "2026-27", game_date, datetime.fromisoformat(tip), 1, 2, GameStatus.SCHEDULED
    )


def test_sent_pregame_posts_on() -> None:
    store = SqliteStore(":memory:")
    d27, d28 = date(2026, 11, 27), date(2026, 11, 28)
    store.upsert_games(
        [
            _game("g0", d27, "2026-11-28T00:00:00+00:00"),
            _game("g1", d27, "2026-11-28T01:00:00+00:00"),
            _game("g2", d28, "2026-11-28T23:00:00+00:00"),
        ],
        T,
    )

    def put(key: str, game: str | None, kind: PostKind, final: str) -> None:
        assert store.claim_post(pre(key, game_id=game, kind=kind))
        if final == "sent":
            store.mark_sent(key, "m", T2)
        elif final == "failed":
            store.mark_failed(key, "e", T2)

    put("pregame:g1:a", "g1", PostKind.PREGAME, "sent")  # sorts first, tips later
    put("pregame:g0:z", "g0", PostKind.PREGAME, "sent")
    put("out:g0:1", "g0", PostKind.OUT, "sent")
    put("pregame:g0:c", "g0", PostKind.PREGAME, "claimed")
    put("pregame:g0:f", "g0", PostKind.PREGAME, "failed")
    put("pregame:g2:a", "g2", PostKind.PREGAME, "sent")
    put("eval:2026-11-27", None, PostKind.EVAL, "sent")
    assert [p.post_key for p in store.sent_pregame_posts_on(d27)] == [
        "pregame:g0:z", "pregame:g1:a",
    ]  # fmt: skip


def test_sent_pregame_posts_tie_breaks_on_post_key() -> None:
    store = SqliteStore(":memory:")
    store.upsert_games([_game("g0", date(2026, 11, 27), "2026-11-28T00:00:00+00:00")], T)
    for key in ("pregame:g0:b", "pregame:g0:a"):
        store.claim_post(pre(key, game_id="g0"))
        store.mark_sent(key, "m", T2)
    got = store.sent_pregame_posts_on(date(2026, 11, 27))
    assert [p.post_key for p in got] == ["pregame:g0:a", "pregame:g0:b"]


def test_store_protocol_signatures() -> None:
    s: Store = SqliteStore(":memory:")
    assert s.get_post("x") is None
    sigs = {
        n: list(inspect.signature(getattr(Store, n)).parameters)
        for n in (
            "get_post claim_post claimed_posts abandon_stale_claims mark_sent "
            "mark_failed sent_pregame_posts_on"
        ).split()
    }
    assert sigs["mark_sent"] == ["self", "post_key", "message_id", "at"]
    assert sigs["mark_failed"] == ["self", "post_key", "error", "at"]
    assert sigs["abandon_stale_claims"] == ["self", "current_run_id"]
    assert sigs["sent_pregame_posts_on"] == ["self", "game_date"]
    assert sigs["claim_post"] == ["self", "post"]
